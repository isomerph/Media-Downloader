"""Direct-file engine against a local HTTP server with fault injection (no network needed)."""
import hashlib
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler
from _quiet_server import QuietThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from core import services as dd

DATA = os.urandom(5 * 1024 * 1024 + 123)
SHA = hashlib.sha256(DATA).hexdigest()


class Server:
    """Serves DATA at /file. Knobs: ranges, drop_after (bytes then hang up, first N requests), fail_503 (first N)."""

    def __init__(self, ranges=True, drop_after=None, drop_times=0, fail_503=0, etag="v1", slow=0.0, slow_first=0.0):
        self.ranges, self.drop_after, self.drop_times, self.fail_503 = ranges, drop_after, drop_times, fail_503
        self.etag, self.slow, self.slow_first = etag, slow, slow_first
        self.requests, self.max_parallel, self._parallel = [], 0, 0
        self.lock = threading.Lock()
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *a): pass

            def _head_common(self, status, length, extra=None):
                self.send_response(status)
                self.send_header("Content-Length", str(length))
                self.send_header("ETag", outer.etag)
                if outer.ranges:
                    self.send_header("Accept-Ranges", "bytes")
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()

            def do_HEAD(self):
                if self.path == "/redirect":
                    self.send_response(302); self.send_header("Location", "/file"); self.send_header("Content-Length", "0"); self.end_headers(); return
                self._head_common(200, len(DATA), {"Content-Disposition": "attachment; filename*=UTF-8''my%20video.bin"})

            def do_GET(self):
                if self.path == "/redirect":
                    self.send_response(302); self.send_header("Location", "/file"); self.send_header("Content-Length", "0"); self.end_headers(); return
                rng = self.headers.get("Range")
                with outer.lock:
                    outer.requests.append(rng)
                    outer._parallel += 1
                    outer.max_parallel = max(outer.max_parallel, outer._parallel)
                    fail = outer.fail_503 > 0
                    if fail:
                        outer.fail_503 -= 1
                    drop = outer.drop_after is not None and outer.drop_times > 0 and rng and not rng.startswith("bytes=0-0")
                    if drop:
                        outer.drop_times -= 1
                try:
                    if fail:
                        self.send_response(503); self.send_header("Retry-After", "0"); self.send_header("Content-Length", "0"); self.end_headers(); return
                    start, end = 0, len(DATA) - 1
                    m = re.match(r"bytes=(\d+)-(\d*)", rng or "")
                    if m and outer.ranges:
                        start = int(m.group(1)); end = int(m.group(2)) if m.group(2) else end
                        end = min(end, len(DATA) - 1)
                        self._head_common(206, end - start + 1, {"Content-Range": f"bytes {start}-{end}/{len(DATA)}"})
                    else:
                        self._head_common(200, len(DATA))
                    body = DATA[start:end + 1] if (m and outer.ranges) else DATA
                    if drop:
                        body = body[:outer.drop_after]
                    for i in range(0, len(body), 16384):
                        self.wfile.write(body[i:i + 16384])
                        if outer.slow:
                            time.sleep(outer.slow)
                        if outer.slow_first and rng and rng.startswith("bytes=0-") and not rng.startswith("bytes=0-0"):
                            time.sleep(outer.slow_first)
                    if drop:
                        self.close_connection = True
                        self.wfile.flush()
                        self.connection.close()
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    with outer.lock:
                        outer._parallel -= 1

        self.httpd = QuietThreadingHTTPServer(("127.0.0.1", 0), H)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @property
    def url(self): return f"http://127.0.0.1:{self.port}/file"
    def stop(self): self.httpd.shutdown(); self.httpd.server_close()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        from core.utils import HOST_LIMITER
        HOST_LIMITER._penalty.clear()                 # a 429 in one test must not throttle the next
        HOST_LIMITER._in_use.clear()

    def serve(self, **kw):
        s = Server(**kw)
        self.addCleanup(s.stop)
        return s

    def dl(self, server, **kw):
        kw.setdefault("min_segment", 256 * 1024)
        kw.setdefault("backoff", 0.05)
        return dd.DirectDownloader(server.url, self.tmp, **kw)


class EngineTests(Base):
    def test_segmented_download_is_byte_exact_and_uses_several_connections(self):
        s = self.serve()
        r = self.dl(s, connections=4, expected_sha256=SHA).run()
        self.assertEqual(r.path.read_bytes(), DATA)
        self.assertEqual(r.path.name, "my video.bin")              # from Content-Disposition (RFC 5987)
        self.assertGreaterEqual(s.max_parallel, 2)
        self.assertEqual(list(self.tmp.glob("*.part")) + list(self.tmp.glob("*.mdu")), [])

    def test_work_stealing_keeps_connections_busy(self):
        s = self.serve(slow_first=0.01)                 # the first quarter crawls; the others finish and must help
        peak = []
        d = self.dl(s, connections=4, progress=lambda p: peak.append(p["connections"]))
        r = d.run()
        self.assertEqual(r.path.read_bytes(), DATA)
        self.assertGreaterEqual(s.max_parallel, 3)
        # more ranged requests than connections => segments were split when a connection ran dry
        ranged = [r for r in s.requests if r and not r.startswith("bytes=0-0")]
        self.assertGreater(len(ranged), 4)

    def test_no_range_support_falls_back_to_one_stream(self):
        s = self.serve(ranges=False)
        r = self.dl(s, connections=4).run()
        self.assertEqual(r.path.read_bytes(), DATA)
        self.assertEqual(r.connections_used, 1)

    def test_dropped_connections_are_retried(self):
        s = self.serve(drop_after=300_000, drop_times=3)
        r = self.dl(s, connections=3, retries=8).run()
        self.assertEqual(r.path.read_bytes(), DATA)

    def test_503_backs_off_instead_of_failing(self):
        s = self.serve(fail_503=3)
        r = self.dl(s, connections=4, retries=6).run()
        self.assertEqual(r.path.read_bytes(), DATA)

    def test_checksum_mismatch_is_rejected_and_nothing_is_left(self):
        s = self.serve()
        with self.assertRaises(dd.DownloadError) as ctx:
            self.dl(s, expected_sha256="0" * 64).run()
        self.assertIn("Checksum", str(ctx.exception))
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_existing_file_is_not_overwritten(self):
        (self.tmp / "my video.bin").write_bytes(b"keep me")
        s = self.serve()
        r = self.dl(s).run()
        self.assertEqual(r.path.name, "my video (1).bin")
        self.assertEqual((self.tmp / "my video.bin").read_bytes(), b"keep me")

    def test_redirects_are_followed(self):
        s = self.serve()
        url = s.url.replace("/file", "/redirect")
        r = dd.DirectDownloader(url, self.tmp, connections=2, min_segment=256 * 1024).run()
        self.assertEqual(r.path.read_bytes(), DATA)

    def test_speed_limit_slows_the_transfer(self):
        s = self.serve()
        t0 = time.monotonic()
        self.dl(s, connections=2, speed_limit=2_500_000).run()
        self.assertGreater(time.monotonic() - t0, 0.8)           # ~5 MB at 2.5 MB/s with a 1 s burst allowance

    def test_only_http_links(self):
        for bad in ("file:///etc/passwd", "ftp://x/y", "javascript:1"):
            with self.assertRaises(dd.DownloadError):
                dd.DirectDownloader(bad, self.tmp)

    def test_server_error_is_reported(self):
        with self.assertRaises(dd.DownloadError):
            dd.DirectDownloader("http://127.0.0.1:1/x", self.tmp).run()


class ResumeTests(Base):
    def test_cancel_then_resume_finishes_without_refetching_everything(self):
        s = self.serve(slow=0.003)
        cancel = threading.Event()
        d = self.dl(s, connections=3, cancel=cancel, progress=lambda p: cancel.set() if p["downloaded"] > 1_500_000 else None)
        with self.assertRaises(dd.Cancelled):
            d.run()
        part = list(self.tmp.glob("*.part"))
        state = list(self.tmp.glob("*.mdu"))
        self.assertEqual((len(part), len(state)), (1, 1))
        got_before = sum(1 for _ in s.requests)
        s.slow = 0
        r = self.dl(s, connections=3, expected_sha256=SHA).run()
        self.assertTrue(r.resumed)
        self.assertEqual(r.path.read_bytes(), DATA)
        # the resumed run asked only for the missing ranges (all requests after the first run start beyond byte 0 or are probes)
        later = [q for q in s.requests[got_before:] if q and not q.startswith("bytes=0-0")]
        self.assertTrue(all(not q.startswith("bytes=0-") for q in later) or len(later) <= 3, later)

    def test_changed_file_on_server_discards_old_progress(self):
        s = self.serve(slow=0.003)
        cancel = threading.Event()
        d = self.dl(s, connections=2, cancel=cancel, progress=lambda p: cancel.set() if p["downloaded"] > 800_000 else None)
        with self.assertRaises(dd.Cancelled):
            d.run()
        s.etag, s.slow = "v2", 0
        r = self.dl(s, connections=2).run()
        self.assertFalse(r.resumed)
        self.assertEqual(r.path.read_bytes(), DATA)

    def test_corrupt_state_file_is_ignored(self):
        s = self.serve(slow=0.003)
        cancel = threading.Event()
        d = self.dl(s, connections=2, cancel=cancel, progress=lambda p: cancel.set() if p["downloaded"] > 800_000 else None)
        with self.assertRaises(dd.Cancelled):
            d.run()
        next(self.tmp.glob("*.mdu")).write_text("{not json")
        s.slow = 0
        r = self.dl(s, connections=2).run()
        self.assertFalse(r.resumed)
        self.assertEqual(r.path.read_bytes(), DATA)


class HelperTests(unittest.TestCase):
    def test_filenames(self):
        f = dd.filename_from_headers
        self.assertEqual(f('attachment; filename="a b.zip"', "http://x/y"), "a b.zip")
        self.assertEqual(f("", "http://x/dir/some%20file.mp4?x=1"), "some file.mp4")
        self.assertEqual(f('attachment; filename="../../etc/passwd"', "http://x/"), "passwd")
        self.assertEqual(f("", "http://x/"), "download")
        self.assertEqual(dd.safe_filename("CON.txt"), "_CON.txt")
        self.assertEqual(dd.safe_filename('a<b>:c.txt'), "a_b__c.txt")

    def test_segment_plan_covers_the_file_exactly(self):
        d = dd.DirectDownloader("http://x/y", tempfile.gettempdir(), connections=5, min_segment=1000)
        for size in (1, 999, 1000, 4999, 5000, 123457):
            segs = d._plan(size)
            self.assertEqual(segs[0].start, 0)
            self.assertEqual(segs[-1].end, size)
            self.assertTrue(all(a.end == b.start for a, b in zip(segs, segs[1:])))


if __name__ == "__main__":
    unittest.main()
