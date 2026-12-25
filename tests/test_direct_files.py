"""Direct files tests (merged from: test_direct_download, test_direct_queue, test_network_policy, test_mirrors, test_sidecar_checksum, test_ftp_metalink, test_link_patterns_and_probe, test_window_link_routing).

- Direct-file engine against a local HTTP server with fault injection (no network needed).
- Direct-file jobs through the real QueueManager, plus link routing (no network needed).
- HostLimiter (shared per-server cap with 429 back-off) and NetworkPolicy.
- Alternate addresses for a file link: the next one is tried when the first fails.
- FTP engine against a real local FTP server, and Metalink parsing and routing (items 24 and 25).
- Numbered batch links ([001-100]) and recognising files behind addresses with no extension.
- The window's paste box sends plain-file links to the direct engine and media links to yt-dlp.
"""

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from _testkit import QuietThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))


from core.downloads import direct_download as ddm
from core.downloads import services as dd

DATA = os.urandom(5 * 1024 * 1024 + 123)


SHA = hashlib.sha256(DATA).hexdigest()


class Server:
    """Serves DATA at /file. Knobs: ranges, drop_after (bytes then hang up, first N requests), fail_503 (first N)."""

    def __init__(self, ranges=True, drop_after=None, drop_times=0, fail_503=0, etag="v1", slow=0.0, slow_first=0.0):
        self.ranges, self.drop_after, self.drop_times, self.fail_503 = ranges, drop_after, drop_times, fail_503
        self.etag, self.slow, self.slow_first = etag, slow, slow_first
        self.last_modified = ""  # sent as Last-Modified when set
        self.wrong_total = False  # answer ranges with a different total in Content-Range
        self.if_ranges: list = []
        self.max_conn = 0  # more simultaneous ranged requests than this get 429 (0 = no limit)
        self.refused = 0
        self.flip_after, self.ranged_seen = 0, 0  # change the ETag when the Nth ranged request arrives
        self.requests, self.max_parallel, self._parallel = [], 0, 0
        self.lock = threading.Lock()
        self.down_until = 0.0  # until this time (time.monotonic) every request is dropped: "offline"
        self.valid_tokens = None  # None = no expiry; else only /t/<token>/file with a token in this set works
        self.page_token = "new"  # the link /page offers
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _head_common(self, status, length, extra=None):
                self.send_response(status)
                self.send_header("Content-Length", str(length))
                if outer.etag:
                    self.send_header("ETag", outer.etag)
                if outer.last_modified:
                    self.send_header("Last-Modified", outer.last_modified)
                if outer.ranges:
                    self.send_header("Accept-Ranges", "bytes")
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()

            def _gate(self, head):
                """Offline window, expired link, and the page that offers the current link. True = handled."""
                if time.monotonic() < outer.down_until:
                    self.close_connection = True
                    self.connection.close()
                    return True
                if self.path == "/page" and not head:
                    body = f'<html><a href="/t/{outer.page_token}/file">download</a></html>'.encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return True
                if (
                    self.path.startswith("/t/")
                    and outer.valid_tokens is not None
                    and self.path.split("/")[2] not in outer.valid_tokens
                ):
                    self.send_response(403)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return True
                return False

            def do_HEAD(self):
                if self._gate(True):
                    return
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "/file")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self._head_common(
                    200, len(DATA), {"Content-Disposition": "attachment; filename*=UTF-8''my%20video.bin"}
                )

            def do_GET(self):
                if self._gate(False):
                    return
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "/file")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                rng = self.headers.get("Range")
                if_range = self.headers.get("If-Range")
                with outer.lock:
                    outer.requests.append(rng)
                    outer.if_ranges.append(if_range)
                    if outer.flip_after and rng and not rng.startswith("bytes=0-0"):
                        outer.ranged_seen += 1
                        if outer.ranged_seen == outer.flip_after:
                            outer.etag = "v2"  # the file is replaced while the download is running
                    if if_range and if_range not in (outer.etag, outer.last_modified):
                        rng = None  # RFC 9110: a failed If-Range is answered with the whole file, not a range
                    outer._parallel += 1
                    outer.max_parallel = max(outer.max_parallel, outer._parallel)
                    fail = outer.fail_503 > 0
                    if fail:
                        outer.fail_503 -= 1
                    if outer.max_conn and rng and not rng.startswith("bytes=0-0") and outer._parallel > outer.max_conn:
                        fail = True
                        outer.refused += 1
                    drop = (
                        outer.drop_after is not None
                        and outer.drop_times > 0
                        and rng
                        and not rng.startswith("bytes=0-0")
                    )
                    if drop:
                        outer.drop_times -= 1
                try:
                    if fail:
                        self.send_response(503)
                        self.send_header("Retry-After", "0")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    start, end = 0, len(DATA) - 1
                    m = re.match(r"bytes=(\d+)-(\d*)", rng or "")
                    if m and outer.ranges:
                        start = int(m.group(1))
                        end = int(m.group(2)) if m.group(2) else end
                        end = min(end, len(DATA) - 1)
                        self._head_common(
                            206,
                            end - start + 1,
                            {"Content-Range": f"bytes {start}-{end}/{len(DATA) + outer.wrong_total}"},
                        )
                    else:
                        self._head_common(200, len(DATA))
                    body = DATA[start : end + 1] if (m and outer.ranges) else DATA
                    if drop:
                        body = body[: outer.drop_after]
                    for i in range(0, len(body), 16384):
                        expired = (
                            outer.valid_tokens is not None
                            and self.path.startswith("/t/")
                            and self.path.split("/")[2] not in outer.valid_tokens
                        )
                        if (
                            expired or time.monotonic() < outer.down_until
                        ):  # a link expires or the network drops mid-transfer
                            self.close_connection = True
                            self.connection.close()
                            return
                        self.wfile.write(body[i : i + 16384])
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
    def url(self):
        return f"http://127.0.0.1:{self.port}/file"

    def token_url(self, token):
        return f"http://127.0.0.1:{self.port}/t/{token}/file"

    def page_url(self):
        return f"http://127.0.0.1:{self.port}/page"

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        from core.utils import HOST_LIMITER

        HOST_LIMITER._penalty.clear()  # a 429 in one test must not throttle the next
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
        s = self.serve(slow_first=0.01)  # slow first part, so the other connections surely overlap it
        r = self.dl(s, connections=4, expected_sha256=SHA).run()
        self.assertEqual(r.path.read_bytes(), DATA)
        self.assertEqual(r.path.name, "my video.bin")  # from Content-Disposition (RFC 5987)
        self.assertGreaterEqual(s.max_parallel, 2)
        self.assertEqual(list(self.tmp.glob("*.part")) + list(self.tmp.glob("*.mdu")), [])

    def test_many_drops_that_each_made_progress_do_not_use_up_the_retries(self):
        # Every connection hangs up after a slice of the file, many times in a row. Each one delivered data, so none
        # counts as a failed attempt and none waits: the file arrives even with only two retries allowed.
        s = self.serve(drop_after=len(DATA) // 40, drop_times=15)
        started = time.monotonic()
        r = self.dl(s, connections=1, retries=2, backoff=5.0, expected_sha256=SHA).run()
        self.assertEqual(r.path.read_bytes(), DATA)
        self.assertLess(time.monotonic() - started, 4.0, "a dropped connection that had made progress waited")

    def test_a_name_taken_while_downloading_is_not_overwritten(self):
        s = self.serve()
        downloader = self.dl(s, connections=1)
        original = downloader._run_segments
        rival = {}

        def rival_appears(part, state_path, probe):
            original(part, state_path, probe)
            rival["path"] = part.with_name(part.name[: -len(dd.PART_SUFFIX)])
            rival["path"].write_bytes(b"someone else's file")  # a second download finished first

        downloader._run_segments = rival_appears
        result = downloader.run()
        self.assertEqual(result.path.read_bytes(), DATA)
        self.assertEqual(rival["path"].read_bytes(), b"someone else's file")
        self.assertNotEqual(result.path, rival["path"])

    def test_work_stealing_keeps_connections_busy(self):
        s = self.serve(slow_first=0.01)  # the first quarter crawls; the others finish and must help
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
        self.assertGreater(time.monotonic() - t0, 0.8)  # ~5 MB at 2.5 MB/s with a 1 s burst allowance

    def test_only_http_links(self):
        for bad in ("file:///etc/passwd", "ftp://x/y", "javascript:1"):
            with self.assertRaises(dd.DownloadError):
                dd.DirectDownloader(bad, self.tmp)

    def test_server_error_is_reported(self):
        with self.assertRaises(dd.DownloadError):
            dd.DirectDownloader("http://127.0.0.1:1/x", self.tmp).run()


class ResumeStateValidationTests(Base):
    def _state(self, segments, size=100):
        part, state = self.tmp / "f.part", self.tmp / "f.mdu"
        part.write_bytes(b"\0" * size)
        state.write_text(json.dumps({"size": size, "etag": "e", "last_modified": "", "segments": segments}))
        probe = dd.Probe(url="http://x/f", size=size, ranges=True, etag="e", last_modified="", filename="f")
        return dd.DirectDownloader._load_state(state, part, probe)

    def test_a_clean_partition_is_accepted_in_any_order(self):
        self.assertIsNotNone(self._state([[50, 100, 50], [0, 50, 10]]))

    def test_an_overlap_with_a_compensating_gap_is_refused(self):
        self.assertIsNone(self._state([[0, 60, 0], [50, 90, 50]]))

    def test_a_gap_or_a_short_cover_is_refused(self):
        self.assertIsNone(self._state([[0, 40, 0], [60, 100, 60]]))
        self.assertIsNone(self._state([[10, 100, 10]]))


class ConcurrentSameNameTests(Base):
    def test_claim_output_numbers_a_name_another_running_download_holds(self):
        first = dd.claim_output(self.tmp / "video.zip")
        self.addCleanup(dd.release_output, first)
        second = dd.claim_output(self.tmp / "video.zip")
        self.addCleanup(dd.release_output, second)
        self.assertEqual((first.name, second.name), ("video.zip", "video (1).zip"))
        dd.release_output(first)
        self.assertEqual(dd.claim_output(self.tmp / "video.zip").name, "video.zip")

    def test_two_running_downloads_of_one_name_keep_separate_part_files(self):
        s = self.serve(slow=0.002)
        results, errors = [], []

        def go():
            try:
                results.append(self.dl(s, connections=2).run())
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=go) for _ in range(2)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(60)
        self.assertEqual(errors, [])
        self.assertEqual(len({r.path for r in results}), 2)
        for r in results:
            self.assertEqual(r.path.read_bytes(), DATA)
        self.assertEqual(list(self.tmp.glob("*.part")) + list(self.tmp.glob("*.mdu")), [])

    def test_a_name_taken_during_the_download_is_reserved_before_the_move(self):
        """The fallback name is held on the disk (O_EXCL) so two finishing downloads cannot both pick it."""
        base = self.tmp / "file.bin"
        base.write_bytes(b"existing")
        first = dd.claim_free_file(base)
        second = dd.claim_free_file(base)
        self.assertEqual((first.name, second.name), ("file (1).bin", "file (2).bin"))
        self.assertTrue(first.exists() and second.exists())
        dd.release_free_file(first)
        self.assertFalse(first.exists())
        second.write_bytes(b"data")
        dd.release_free_file(second)
        self.assertTrue(second.exists(), "a file with content is never removed by release")

    def test_finishing_next_to_a_file_that_appeared_meanwhile_keeps_both(self):
        s = self.serve(slow=0.002)
        target = self.tmp / "my video.bin"  # the name the server gives (Content-Disposition)

        def appear(progress):
            if progress["downloaded"] > 0 and not target.exists():
                target.write_bytes(b"someone else")  # another program writes the final name first

        result = self.dl(s, connections=1, expected_sha256=SHA, progress=appear).run()
        self.assertEqual(target.read_bytes(), b"someone else")
        self.assertEqual(result.path.name, "my video (1).bin")
        self.assertEqual(result.path.read_bytes(), DATA)


class WorkerChurnTests(Base):
    def test_a_refused_connection_slot_does_not_make_a_new_thread_every_100_ms(self):
        """When other downloads hold the shared per-server slots, extra workers used to be started and exit at once,
        about ten times a second. Now each refusal delays the next attempt."""
        refused = []

        class Crowded(HostLimiter):
            def try_acquire(self, host, force=False):
                if force:
                    return super().try_acquire(host, force=True)
                refused.append(time.monotonic())
                return False  # every extra connection is refused

        s = self.serve(slow=0.004)
        r = self.dl(s, connections=4, host_limiter=Crowded(default_cap=1), expected_sha256=SHA).run()
        self.assertEqual(r.path.read_bytes(), DATA)
        elapsed_estimate = max(1.0, (refused[-1] - refused[0]) if len(refused) > 1 else 1.0)
        self.assertLess(len(refused) / elapsed_estimate, 6.0, f"{len(refused)} refusals in {elapsed_estimate:.1f}s")


class ResumeTests(Base):
    def test_cancel_then_resume_finishes_without_refetching_everything(self):
        s = self.serve(slow=0.003)
        cancel = threading.Event()
        d = self.dl(
            s, connections=3, cancel=cancel, progress=lambda p: cancel.set() if p["downloaded"] > 1_500_000 else None
        )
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
        d = self.dl(
            s, connections=2, cancel=cancel, progress=lambda p: cancel.set() if p["downloaded"] > 800_000 else None
        )
        with self.assertRaises(dd.Cancelled):
            d.run()
        s.etag, s.slow = "v2", 0
        r = self.dl(s, connections=2).run()
        self.assertFalse(r.resumed)
        self.assertEqual(r.path.read_bytes(), DATA)

    def test_corrupt_state_file_is_ignored(self):
        s = self.serve(slow=0.003)
        cancel = threading.Event()
        d = self.dl(
            s, connections=2, cancel=cancel, progress=lambda p: cancel.set() if p["downloaded"] > 800_000 else None
        )
        with self.assertRaises(dd.Cancelled):
            d.run()
        next(self.tmp.glob("*.mdu")).write_text("{not json")
        s.slow = 0
        r = self.dl(s, connections=2).run()
        self.assertFalse(r.resumed)
        self.assertEqual(r.path.read_bytes(), DATA)


def _cancel_after(cancel, nbytes):
    return lambda p: cancel.set() if p["downloaded"] > nbytes else None


class DurableResumeTests(Base):
    """Q02-Q04: a saved state never claims bytes that were not written; changed content is never mixed in."""

    def _interrupt(self, s, after=800_000, **kw):
        cancel = threading.Event()
        d = self.dl(s, connections=2, cancel=cancel, progress=_cancel_after(cancel, after), **kw)
        with self.assertRaises(dd.Cancelled):
            d.run()

    def _ranged_if_ranges(self, s):
        return [ir for rng, ir in zip(s.requests, s.if_ranges, strict=False) if rng and not rng.startswith("bytes=0-0")]

    def test_every_ranged_request_carries_the_strong_etag_as_if_range(self):
        s = self.serve()
        s.etag = '"abc"'
        self.dl(s, connections=3, expected_sha256=SHA).run()
        sent = self._ranged_if_ranges(s)
        self.assertTrue(sent)
        self.assertEqual(set(sent), {'"abc"'})

    def test_a_weak_etag_is_not_used_but_last_modified_is(self):
        s = self.serve()
        s.etag, s.last_modified = 'W/"weak"', "Tue, 01 Dec 2026 10:00:00 GMT"
        self.dl(s, connections=2).run()
        self.assertEqual(set(self._ranged_if_ranges(s)), {"Tue, 01 Dec 2026 10:00:00 GMT"})

    def test_no_validator_means_no_if_range(self):
        s = self.serve()
        s.etag = ""
        self.dl(s, connections=2).run()
        self.assertEqual(set(self._ranged_if_ranges(s)), {None})

    def test_a_file_that_changes_while_downloading_starts_again_without_mixing(self):
        s = self.serve()
        s.flip_after = 2
        r = self.dl(s, connections=3, expected_sha256=SHA).run()
        self.assertFalse(r.resumed)
        self.assertEqual(r.path.read_bytes(), DATA)
        self.assertIn("v2", self._ranged_if_ranges(s))  # the second attempt used the new validator

    def test_a_different_total_in_content_range_is_never_accepted(self):
        s = self.serve()
        s.wrong_total = True
        with self.assertRaises(dd.DownloadError) as ctx:
            self.dl(s, connections=2).run()
        self.assertIn("keeps changing", str(ctx.exception))
        self.assertEqual(list(self.tmp.iterdir()), [])  # no half file and no state left behind

    def test_resume_without_any_validator_checks_the_saved_tail(self):
        s = self.serve(slow=0.003)
        s.etag = ""
        self._interrupt(s)
        s.slow = 0
        r = self.dl(s, connections=2, expected_sha256=SHA).run()
        self.assertTrue(r.resumed)
        self.assertEqual(r.path.read_bytes(), DATA)

    def test_resume_without_a_validator_refuses_bytes_that_no_longer_match(self):
        s = self.serve(slow=0.003)
        s.etag = ""
        self._interrupt(s)
        state = json.loads(next(self.tmp.glob("*.mdu")).read_text())
        seg = max(state["segments"], key=lambda r: r[2] - r[0])
        part = next(self.tmp.glob("*.part"))
        with open(part, "r+b") as fh:  # the server's file "changed": the last saved byte is now wrong
            fh.seek(seg[2] - 1)
            fh.write(bytes([DATA[seg[2] - 1] ^ 0xFF]))
        s.slow = 0
        r = self.dl(s, connections=2, expected_sha256=SHA).run()
        self.assertFalse(r.resumed)
        self.assertEqual(r.path.read_bytes(), DATA)

    def test_a_failed_flush_never_leaves_a_state_file(self):
        from unittest.mock import patch

        s = self.serve(slow=0.003)
        with patch("core.downloads.direct_download._fsync_path", side_effect=OSError("flush failed")):
            self._interrupt(s)
        self.assertEqual(list(self.tmp.glob("*.mdu")), [])

    def test_the_part_file_is_flushed_before_the_state_is_replaced(self):
        from unittest.mock import patch

        s = self.serve(slow=0.003)
        order = []
        real_replace, real_fsync = os.replace, ddm._fsync_path

        def fsync(path):
            order.append("fsync-part")
            real_fsync(path)

        def replace(src, dst):
            if str(dst).endswith(".mdu"):
                order.append("replace-state")
            real_replace(src, dst)

        with (
            patch("core.downloads.direct_download._fsync_path", side_effect=fsync),
            patch("core.downloads.direct_download.os.replace", side_effect=replace),
        ):
            self._interrupt(s)
        self.assertIn("replace-state", order)
        i = order.index("replace-state")
        self.assertEqual(order[i - 1], "fsync-part")

    def test_a_full_disk_is_reported_not_swallowed(self):
        from unittest.mock import patch

        s = self.serve()
        with patch("core.downloads.direct_download._write_all", side_effect=OSError(28, "No space left")):
            with self.assertRaises(dd.DownloadError) as ctx:
                self.dl(s, connections=2).run()
        self.assertIn("disk", str(ctx.exception).lower())

    def test_write_all_finishes_a_short_write(self):
        class Slow:
            def __init__(self):
                self.out = b""

            def write(self, view):
                self.out += bytes(view[:3])
                return min(3, len(view))

        fh = Slow()
        ddm._write_all(fh, b"0123456789")
        self.assertEqual(fh.out, b"0123456789")

    def test_the_state_file_keeps_no_query_string_or_login(self):
        s = self.serve(slow=0.003)
        cancel = threading.Event()
        d = dd.DirectDownloader(
            s.url + "?token=SECRET123",
            self.tmp,
            connections=2,
            min_segment=256 * 1024,
            cancel=cancel,
            progress=_cancel_after(cancel, 800_000),
        )
        with self.assertRaises(dd.Cancelled):
            d.run()
        text = next(self.tmp.glob("*.mdu")).read_text()
        self.assertNotIn("SECRET123", text)
        self.assertNotIn("token", text)
        self.assertEqual(json.loads(text)["v"], ddm.STATE_VERSION)

    def test_a_killed_process_never_leaves_a_state_ahead_of_the_file(self):
        import signal
        import subprocess

        s = self.serve(slow=0.05)
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]);"
            "from core.downloads import services as dd;"
            "dd.DirectDownloader(sys.argv[2], sys.argv[3], connections=3, min_segment=256*1024).run()"
        )
        src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src")
        proc = subprocess.Popen([sys.executable, "-I", "-c", code, src, s.url, str(self.tmp)])
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and not any(self.tmp.glob("*.mdu")):
                time.sleep(0.05)
            time.sleep(0.6)  # let it move on a little past the first checkpoint
        finally:
            proc.send_signal(signal.SIGKILL if hasattr(signal, "SIGKILL") else signal.SIGTERM)
            proc.wait(10)
        state_file = next(self.tmp.glob("*.mdu"))
        state, part = json.loads(state_file.read_text()), next(self.tmp.glob("*.part"))
        data = part.read_bytes()
        for start, _end, pos in state["segments"]:
            self.assertEqual(data[start:pos], DATA[start:pos], "the state claims bytes the file does not hold")
        s.slow = 0
        r = self.dl(s, connections=3, expected_sha256=SHA).run()
        self.assertTrue(r.resumed)
        self.assertEqual(r.path.read_bytes(), DATA)


class ConnectionLimitTests(Base):
    def test_a_server_that_allows_a_few_connections_does_not_collapse_the_cap_to_one(self):
        from core.utils import HOST_LIMITER

        HOST_LIMITER.set_default_cap(16)
        self.addCleanup(HOST_LIMITER.set_default_cap, 8)
        s = self.serve(slow=0.01)
        s.max_conn = 4
        d = self.dl(s, connections=16, backoff=0.05, min_segment=128 * 1024, expected_sha256=SHA)
        seen = []
        d.progress = lambda p: seen.append(d._cap)
        r = d.run()
        self.assertEqual(r.path.read_bytes(), DATA)
        self.assertGreater(s.refused, 0)  # the server did push back
        self.assertTrue(seen)
        self.assertGreaterEqual(min(seen), 3)  # it learned about what the server accepts (4), not 1

    def _burst(self, d, flowing, after_close):
        """One refusal burst (three refusals) seen while ``flowing`` connections deliver data, then settled."""
        d._flowing = flowing
        d._last_response_end = time.monotonic() - (0.1 if after_close else 30.0)
        for _ in range(3):
            d._lower_cap()
        d._refused_at -= 1.0  # the burst is over
        d._settle_cap()

    def test_refusals_right_after_our_own_connections_closed_do_not_lower_what_the_server_accepts(self):
        d = self.dl(self.serve())
        d._cap, d._ok_floor = 4, 4
        for _ in range(6):  # parts that end together reopen together: seen over and over in a long download
            self._burst(d, flowing=0, after_close=True)
        self.assertEqual((d._cap, d._ok_floor, d._contradictions), (4, 4, 0))

    def test_refusals_with_few_connections_open_and_none_just_closed_still_lower_it_in_the_end(self):
        d = self.dl(self.serve())
        d._cap, d._ok_floor = 4, 4
        for _ in range(3):  # three times in a row the server refused although only one was open: believe it
            self._burst(d, flowing=1, after_close=False)
        self.assertEqual((d._cap, d._ok_floor), (1, 1))

    def test_the_cap_is_probed_upward_after_a_quiet_spell(self):
        d = self.dl(self.serve())
        d._cap, d._last_lower, d._regrow_at = 3, 1.0, 0.0
        d._maybe_regrow_cap()
        self.assertEqual(d._cap, 4)
        d._maybe_regrow_cap()  # the next probe waits
        self.assertEqual(d._cap, 4)


class SlowTailTests(Base):
    def _timed(self, tail_seconds):
        from unittest.mock import patch

        s = self.serve(slow_first=0.04)  # the request for the start of the file is slow, the others are not
        with patch("core.downloads.direct_download.TAIL_SLOW_SECONDS", tail_seconds):
            t = time.monotonic()
            r = self.dl(s, connections=4, min_segment=1024 * 1024, expected_sha256=SHA).run()
            took = time.monotonic() - t
        self.assertEqual(r.path.read_bytes(), DATA)
        r.path.unlink()
        return took, s

    def test_a_slow_last_part_is_shared_with_idle_connections(self):
        without, _ = self._timed(1e9)  # the old behaviour: nobody helps the slow part
        with_split, s = self._timed(1.5)
        self.assertLess(with_split, without * 0.8, (with_split, without))

    def test_splitting_the_tail_counts_every_byte_exactly_once(self):
        from unittest.mock import patch

        s = self.serve(slow_first=0.04)
        with patch("core.downloads.direct_download.TAIL_SLOW_SECONDS", 0.5):
            d = self.dl(s, connections=4, min_segment=1024 * 1024, expected_sha256=SHA)
            d.run()
        self.assertEqual(d._downloaded, len(DATA))  # the pieces tile the file: nothing missing, nothing written twice


class StateHardeningTests(Base):
    def _load(self, text, size=100):
        part, state = self.tmp / "f.part", self.tmp / "f.mdu"
        part.write_bytes(b"\0" * size)
        state.write_text(text)
        probe = dd.Probe(url="http://x/f", size=size, ranges=True, etag="e", last_modified="", filename="f")
        return dd.DirectDownloader._load_state(state, part, probe)

    def _doc(self, **kw):
        doc = {"v": 2, "size": 100, "etag": "e", "last_modified": "", "segments": [[0, 100, 10]]}
        doc.update(kw)
        return json.dumps(doc)

    def test_a_good_state_and_an_old_version_1_state_load(self):
        self.assertIsNotNone(self._load(self._doc()))
        old = json.loads(self._doc())
        del old["v"]
        self.assertIsNotNone(self._load(json.dumps(old)))

    def test_a_state_from_a_newer_version_is_refused(self):
        self.assertIsNone(self._load(self._doc(v=99)))

    def test_only_whole_numbers_are_accepted(self):
        for bad in ([["0", "100", "10"]], [[0, 100, 10.0]], [[0, 100, True]], [[0, 100]], [[0, 100, 10, 1]], ["x"]):
            self.assertIsNone(self._load(self._doc(segments=bad)), bad)

    def test_not_an_object_and_not_a_list_are_refused(self):
        self.assertIsNone(self._load("[1, 2, 3]"))
        self.assertIsNone(self._load(self._doc(segments={"a": 1})))

    def test_too_many_segments_are_refused(self):
        n = ddm.MAX_STATE_SEGMENTS + 1
        self.assertIsNone(self._load(self._doc(segments=[[i, i + 1, i] for i in range(n)], size=n), size=n))

    def test_an_oversized_state_file_is_refused_unread(self):
        self.assertIsNone(self._load(self._doc(pad="x" * (ddm.MAX_STATE_BYTES + 1))))

    def test_negative_and_out_of_range_positions_are_refused(self):
        self.assertIsNone(self._load(self._doc(segments=[[0, 100, -5]])))
        self.assertIsNone(self._load(self._doc(segments=[[0, 100, 150]])))
        self.assertIsNone(self._load(self._doc(segments=[[-10, 90, 0], [90, 100, 90]])))


class HelperTests(unittest.TestCase):
    def test_filenames(self):
        f = dd.filename_from_headers
        self.assertEqual(f('attachment; filename="a b.zip"', "http://x/y"), "a b.zip")
        self.assertEqual(f("", "http://x/dir/some%20file.mp4?x=1"), "some file.mp4")
        self.assertEqual(f('attachment; filename="../../etc/passwd"', "http://x/"), "passwd")
        self.assertEqual(f("", "http://x/"), "download")
        self.assertEqual(dd.safe_filename("CON.txt"), "_CON.txt")
        self.assertEqual(dd.safe_filename("a<b>:c.txt"), "a_b__c.txt")

    def test_segment_plan_covers_the_file_exactly(self):
        d = dd.DirectDownloader("http://x/y", tempfile.gettempdir(), connections=5, min_segment=1000)
        for size in (1, 999, 1000, 4999, 5000, 123457):
            segs = d._plan(size)
            self.assertEqual(segs[0].start, 0)
            self.assertEqual(segs[-1].end, size)
            self.assertTrue(all(a.end == b.start for a, b in zip(segs, segs[1:], strict=False)))


HERE = Path(__file__).resolve().parent


for p in (HERE.parent / "src", HERE):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


from core.base import SynchronousScheduler
from core.downloads.queue_manager import QueueManager
from core.downloads.services import DIRECT_KIND
from core.utils import DIRECT, MEDIA, classify_url, direct_filename, file_extension


def wait_for(predicate, timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return False


class RouterTests(unittest.TestCase):
    never = staticmethod(lambda url: False)
    always = staticmethod(lambda url: True)

    def test_archives_and_installers_are_direct(self):
        for url in ("https://example.com/a/tool.zip", "https://example.com/Setup.EXE?x=1", "http://h/x.iso"):
            self.assertEqual(classify_url(url, self.never), DIRECT, url)

    def test_pages_and_media_stay_with_ytdlp(self):
        for url in ("https://example.com/watch?v=1", "https://example.com/", "https://example.com/clip.mp4"):
            self.assertEqual(classify_url(url, self.never), MEDIA, url)

    def test_a_site_with_its_own_extractor_wins(self):
        self.assertEqual(classify_url("https://example.com/a.zip", self.always), MEDIA)

    def test_only_http_and_ftp_are_direct(self):
        self.assertEqual(classify_url("file:///etc/a.zip", self.never), MEDIA)
        self.assertEqual(classify_url("ftp://example.com/a.zip", self.never), DIRECT)
        self.assertEqual(classify_url("ftp://example.com/dir/", self.never), MEDIA)

    def test_helpers(self):
        self.assertEqual(file_extension("https://h/p/My%20File.TAR.GZ"), ".gz")
        self.assertEqual(direct_filename("https://h/p/My%20File.zip"), "My File.zip")
        self.assertEqual(file_extension("https://h/p/"), "")


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(self.manager.shutdown, 500)
        self.history = []
        self.manager.history_entry.connect(lambda *a: self.history.append(a))

    def serve(self, **kw):
        s = Server(**kw)
        self.addCleanup(s.stop)
        return s

    def add(self, url, **extra):
        options = {"_job_kind": DIRECT_KIND, "direct_folder": str(self.tmp), "direct_connections": 4, **extra}
        return self.manager.enqueue(url, options, "file", str(self.tmp), website="test")

    def status(self, item_id):
        item = self.manager.get_item(item_id)
        return item["status"] if item else None

    def test_download_completes_and_records_result(self):
        s = self.serve()
        item_id = self.add(s.url, direct_sha256=SHA)
        self.assertTrue(
            wait_for(lambda: self.status(item_id) in ("Done", "Completed", "Finished")), self.status(item_id)
        )
        item = self.manager.get_item(item_id)
        self.assertEqual(Path(item["file_path"]).read_bytes(), DATA)
        self.assertEqual(item["file_size_bytes"], len(DATA))
        self.assertEqual(item["verification_status"], "passed")
        self.assertEqual(item["file_sha256"], SHA)
        self.assertTrue(self.history, "history entry was not emitted")

    def test_without_checksum_verification_is_marked_skipped(self):
        s = self.serve()
        item_id = self.add(s.url)
        self.assertTrue(wait_for(lambda: self.status(item_id) in ("Done", "Completed", "Finished")))
        self.assertEqual(self.manager.get_item(item_id)["verification_status"], "skipped")

    def test_media_operations_never_touch_a_plain_file(self):
        """Audio/video rules, remux, conversion and media verification must leave a zip or iso alone."""
        from unittest.mock import patch

        from core.processing import post_rules

        rules = [
            {"name": "any", "kind": "any", "action": "convert_audio"},
            {"name": "audio", "kind": "audio", "action": "convert_audio"},
            {"name": "video", "kind": "video", "action": "remux"},
        ]
        self.manager.set_post_download_rules_provider(lambda: rules)
        s = self.serve()
        with (
            patch.object(
                post_rules, "_apply_one", side_effect=AssertionError("a media rule ran on a plain file")
            ) as applied,
            patch(
                "core.downloads.completion._verify_downloaded_media",
                side_effect=AssertionError("media verification ran on a plain file"),
            ) as verified,
        ):
            item_id = self.add(s.url)
            self.assertTrue(
                wait_for(lambda: self.status(item_id) in ("Done", "Completed", "Finished")), self.status(item_id)
            )
            time.sleep(0.3)
            applied.assert_not_called()
            verified.assert_not_called()
        item = self.manager.get_item(item_id)
        self.assertEqual(Path(item["file_path"]).read_bytes(), DATA)

    def test_rule_kinds_never_match_archives_or_disc_images(self):
        from core.processing.media import rule_matches

        for name in ("a.zip", "b.iso", "c.exe", "d.pdf"):
            for kind in ("any", "audio", "video"):
                self.assertFalse(rule_matches({"kind": kind}, name, actual_kind=None), (name, kind))

    def test_wrong_checksum_fails_the_item(self):
        s = self.serve()
        item_id = self.add(s.url, direct_sha256="0" * 64, ratelimit=0)
        self.assertTrue(wait_for(lambda: self.status(item_id) == "Failed"), self.status(item_id))
        self.assertIn("Checksum", self.manager.get_item(item_id)["error"] or "")
        self.assertEqual(list(self.tmp.glob("file*")), [])

    def test_cancel_stops_the_transfer(self):
        s = self.serve(slow=0.02)
        item_id = self.add(s.url)
        self.assertTrue(wait_for(lambda: self.status(item_id) == "Downloading"))
        self.manager.cancel_item(item_id)
        self.assertTrue(wait_for(lambda: self.status(item_id) in ("Canceled", "Cancelled")), self.status(item_id))

    def test_pause_then_resume_finishes(self):
        s = self.serve(slow=0.01)
        item_id = self.add(s.url, direct_sha256=SHA)
        self.assertTrue(wait_for(lambda: self.status(item_id) == "Downloading"))
        self.manager.pause_item(item_id)
        self.assertTrue(wait_for(lambda: self.status(item_id) == "Paused"), self.status(item_id))
        self.manager.resume_item(item_id)
        self.assertTrue(
            wait_for(lambda: self.status(item_id) in ("Done", "Completed", "Finished"), 40), self.status(item_id)
        )
        self.assertEqual(Path(self.manager.get_item(item_id)["file_path"]).read_bytes(), DATA)

    def test_server_error_fails_cleanly(self):
        import socket

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()  # nothing listens here: connection refused
        item_id = self.add(f"http://127.0.0.1:{port}/file", direct_retries=1, direct_backoff=0.05)
        self.assertTrue(wait_for(lambda: self.status(item_id) == "Failed"), self.status(item_id))


sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


from core.utils import HostLimiter, NetworkPolicy


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class HostLimiterTests(unittest.TestCase):
    def test_cap_is_shared_across_downloads(self):
        lim = HostLimiter(default_cap=3)
        self.assertEqual([lim.try_acquire("h") for _ in range(4)], [True, True, True, False])
        lim.release("h")
        self.assertTrue(lim.try_acquire("h"))
        self.assertTrue(lim.try_acquire("other"))

    def test_force_always_gets_one_connection(self):
        lim = HostLimiter(default_cap=1)
        self.assertTrue(lim.try_acquire("h"))
        self.assertTrue(lim.try_acquire("h", force=True))

    def test_penalty_halves_then_recovers(self):
        clk = Clock()
        lim = HostLimiter(default_cap=8, recovery_seconds=30, clock=clk)
        self.assertEqual(lim.penalize("h"), 4)
        self.assertEqual(lim.penalize("h"), 2)
        self.assertEqual(lim.cap("h"), 2)
        clk.t = 65
        self.assertEqual(lim.cap("h"), 4)
        clk.t = 10_000
        self.assertEqual(lim.cap("h"), 8)

    def test_a_burst_of_complaints_halves_only_once(self):
        clk = Clock()
        lim = HostLimiter(default_cap=16, recovery_seconds=30, clock=clk)
        self.assertEqual(lim.penalize("h", burst_window=2.0), 8)
        for _ in range(11):  # the other refusals of the same burst
            self.assertEqual(lim.penalize("h", burst_window=2.0), 8)
        clk.t = 5  # a later complaint is a new burst
        self.assertEqual(lim.penalize("h", burst_window=2.0), 4)

    def test_cap_never_below_one(self):
        lim = HostLimiter(default_cap=2)
        for _ in range(5):
            lim.penalize("h")
        self.assertEqual(lim.cap("h"), 1)


class NetworkPolicyTests(unittest.TestCase):
    def test_from_options(self):
        p = NetworkPolicy.from_options(
            {"proxy": "http://127.0.0.1:8080", "direct_headers": {"X-A": "1"}, "ratelimit": 500}
        )
        self.assertEqual(p.proxy, "http://127.0.0.1:8080")
        self.assertEqual(p.header_dict(), {"X-A": "1"})
        self.assertEqual(p.rate_limit, 500)

    def test_opener_uses_proxy(self):
        import urllib.request

        op = NetworkPolicy(proxy="http://127.0.0.1:8080").opener()
        names = [type(h).__name__ for h in op.handlers]
        self.assertIn("ProxyHandler", names)
        self.assertIsInstance(op, urllib.request.OpenerDirector)


class DirectJobProxyTests(unittest.TestCase):
    def test_proxy_setting_reaches_direct_jobs(self):
        from core.downloads.queue_manager import SettingsPanel, build_direct_job

        panel = SettingsPanel({"proxy": "http://127.0.0.1:3128"})
        job = build_direct_job(panel, "/f", {}, "https://x.test/a.zip")
        self.assertEqual(NetworkPolicy.from_options(job.options).proxy, "http://127.0.0.1:3128")
        self.assertNotIn("proxy", build_direct_job(SettingsPanel({}), "/f", {}, "https://x.test/a.zip").options)


class YtDlpJobsShareTheCapTests(unittest.TestCase):
    def setUp(self):
        from core.utils import HOST_LIMITER

        self.limiter = HOST_LIMITER
        self.limiter._penalty.clear()
        self.limiter._in_use.clear()

    def _run(self, behaviour):
        import threading
        from unittest.mock import patch

        from core.downloads.services import DownloadWorker

        seen = {}

        class FakeYDL:
            def __init__(self, options):
                pass

            def download(self, urls):
                seen["in_use"] = self.outer.limiter.in_use("media.example.com")
                behaviour()

        FakeYDL.outer = self
        worker = DownloadWorker("id1", "https://media.example.com/watch?v=1", {}, threading.Event(), lambda: False)
        with patch("yt_dlp.YoutubeDL", FakeYDL):
            worker.run()
        return seen

    def test_running_job_holds_a_slot_and_releases_it(self):
        seen = self._run(lambda: None)
        self.assertEqual(seen["in_use"], 1)
        self.assertEqual(self.limiter.in_use("media.example.com"), 0)

    def test_429_halves_the_servers_cap_and_still_releases(self):
        def boom():
            raise RuntimeError("HTTP Error 429: Too Many Requests")

        self._run(boom)
        self.assertEqual(self.limiter.cap("media.example.com"), self.limiter.default_cap // 2)
        self.assertEqual(self.limiter.in_use("media.example.com"), 0)


class RecoveryTests(Base):
    """A big download must outlive a lost connection and an expired link."""

    def _go_offline_once(self, server, seconds, after_bytes=1024 * 1024):
        fired = []

        def progress(p):
            if not fired and p["downloaded"] > after_bytes:
                fired.append(True)
                server.down_until = time.monotonic() + seconds

        return progress, fired

    def test_a_lost_connection_is_waited_out_instead_of_failing(self):
        s = self.serve(slow=0.01)
        progress, fired = self._go_offline_once(s, 2.0)
        r = self.dl(s, connections=2, retries=1, patience=30, progress=progress, expected_sha256=SHA).run()
        self.assertTrue(fired)
        self.assertEqual(r.path.read_bytes(), DATA)

    def test_without_patience_the_same_outage_still_fails(self):
        s = self.serve(slow=0.01)
        progress, fired = self._go_offline_once(s, 2.0)
        with self.assertRaises(dd.DownloadError):
            self.dl(s, connections=2, retries=1, patience=0, progress=progress).run()

    def test_patience_runs_out_with_a_clear_message(self):
        s = self.serve(slow=0.01)
        progress, fired = self._go_offline_once(s, 60.0)
        with self.assertRaises(dd.DownloadError) as caught:
            self.dl(s, connections=2, retries=1, patience=1.0, progress=progress).run()
        self.assertIn("No connection for", str(caught.exception))

    def test_cancel_still_stops_a_download_that_is_waiting_for_the_network(self):
        s = self.serve(slow=0.01)
        cancel = threading.Event()
        fired = []

        def progress(p):
            if not fired and p["downloaded"] > 1024 * 1024:
                fired.append(True)
                s.down_until = time.monotonic() + 60
                threading.Timer(0.5, cancel.set).start()

        started = time.monotonic()
        with self.assertRaises(dd.Cancelled):
            self.dl(s, connections=2, retries=1, patience=300, progress=progress, cancel=cancel).run()
        self.assertLess(time.monotonic() - started, 20)

    def test_an_expired_link_is_replaced_from_the_page_it_came_from(self):
        s = self.serve(slow=0.01)
        s.valid_tokens = {"old", "new"}
        fired = []

        def progress(p):
            if not fired and p["downloaded"] > 1024 * 1024:
                fired.append(True)
                s.valid_tokens = {"new"}  # the signed link the download started with expires

        refresher = dd.page_link_refresher(s.page_url(), {})
        d = dd.DirectDownloader(
            s.token_url("old"),
            self.tmp,
            connections=2,
            min_segment=256 * 1024,
            backoff=0.05,
            progress=progress,
            refresh_url=refresher,
            expected_sha256=SHA,
        )
        r = d.run()
        self.assertTrue(fired)
        self.assertEqual(r.path.read_bytes(), DATA)
        self.assertEqual(d.url, s.token_url("new"))

    def test_without_a_page_to_ask_an_expired_link_fails_as_before(self):
        s = self.serve(slow=0.01)
        s.valid_tokens = {"old"}
        fired = []

        def progress(p):
            if not fired and p["downloaded"] > 1024 * 1024:
                fired.append(True)
                s.valid_tokens = set()

        self.assertIsNone(dd.page_link_refresher("", {}))
        with self.assertRaises(dd.DownloadError):
            dd.DirectDownloader(
                s.token_url("old"),
                self.tmp,
                connections=2,
                min_segment=256 * 1024,
                backoff=0.05,
                retries=1,
                progress=progress,
            ).run()

    def test_a_replacement_for_a_different_file_is_not_used(self):
        # The refreshed link answers with another size: its bytes must not be mixed into this file, and the old
        # address stays in place. (Tested on the refresh step itself; a full run would also depend on how many
        # retries are left when the link expires.)
        s = self.serve()
        d = dd.DirectDownloader(
            s.url, self.tmp, connections=2, min_segment=256 * 1024, refresh_url=lambda refused: refused + "?fresh"
        )
        d._segments = [dd._Segment(0, len(DATA))]
        d.probe = lambda: dd.Probe(url=d.url, size=len(DATA) + 1, ranges=True, filename="x.bin")
        refused = d.url
        self.assertFalse(d._refresh(refused))
        self.assertEqual(d.url, refused)
        d.probe = lambda: dd.Probe(url=d.url, size=len(DATA), ranges=True, filename="x.bin")
        self.assertTrue(d._refresh(refused))
        self.assertTrue(d.url.endswith("?fresh"))

    def test_the_page_refresher_matches_by_file_name_and_sends_the_cookie_only_to_its_own_site(self):
        seen = []
        import core.net.grabber as grabber

        real = grabber.grab_page

        def fake(url, options=None, timeout=15.0, headers=None):
            seen.append(dict(headers or {}))
            return [
                grabber.GrabbedLink(
                    url="https://cdn.example.com/dl/abc/Setup.EXE?sig=2",
                    text="",
                    kind="file",
                    extension="exe",
                    same_host=False,
                    source="a",
                )
            ]

        grabber.grab_page = fake
        self.addCleanup(setattr, grabber, "grab_page", real)
        same = dd.page_link_refresher(
            "https://site.example/page", {}, "s=1", "https://site.example/dl/abc/setup.exe?sig=1"
        )
        self.assertEqual(
            same("https://site.example/dl/abc/setup.exe?sig=1"), "https://cdn.example.com/dl/abc/Setup.EXE?sig=2"
        )
        self.assertEqual(seen[-1], {"Cookie": "s=1"})
        other = dd.page_link_refresher(
            "https://site.example/page", {}, "s=1", "https://cdn.example.com/dl/abc/setup.exe?sig=1"
        )
        other("https://cdn.example.com/dl/abc/setup.exe?sig=1")
        self.assertEqual(seen[-1], {})


class BenchmarkScriptTests(unittest.TestCase):
    """benchmarks/benchmark_downloads.py is what the README points at: it must run and show the gain."""

    def test_more_connections_finish_a_per_connection_throttled_download_faster(self):
        import importlib.util

        path = Path(__file__).resolve().parents[1] / "benchmarks" / "benchmark_downloads.py"
        spec = importlib.util.spec_from_file_location("benchmark_downloads", path)
        bench = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bench)
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        httpd = bench.start_server(os.urandom(4 * 1024 * 1024), 2 * 1024 * 1024)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)  # runs first: stop serving, then free the port
        url = f"http://127.0.0.1:{httpd.server_address[1]}/file.bin"
        one = bench.time_download(url, 1, folder)
        four = bench.time_download(url, 4, folder)
        self.assertGreater(one / four, 1.8, (one, four))


class LoggedInDirectDownloadTests(unittest.TestCase):
    """A file link downloads with the cookies the user picked, and never leaks them to another server."""

    def setUp(self):
        import tempfile
        import threading
        from http.server import BaseHTTPRequestHandler

        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from _testkit import QuietThreadingHTTPServer

        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)
        self.seen = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.seen.append((self.server.server_address[1], self.path, self.headers.get("Cookie")))
                if self.path == "/hop":
                    self.send_response(302)
                    self.send_header("Location", f"http://127.0.0.1:{outer.other.server_address[1]}/final.bin")
                    self.end_headers()
                    return
                if "session=abc" not in (self.headers.get("Cookie") or "") and self.server is outer.main:
                    self.send_response(403)
                    self.end_headers()
                    return
                body = b"x" * 2048
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.main = QuietThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.other = QuietThreadingHTTPServer(("127.0.0.1", 0), Handler)
        for server in (self.main, self.other):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
        self.cookies = self.tmp / "cookies.txt"
        self.cookies.write_text("# Netscape HTTP Cookie File\n127.0.0.1\tFALSE\t/\tFALSE\t4102444800\tsession\tabc\n")

    def _run(self, path, extra=None, cookies=True):
        import threading

        from core.downloads.services import DirectWorker

        url = f"http://127.0.0.1:{self.main.server_address[1]}{path}"
        out = self.tmp / "out"
        out.mkdir(exist_ok=True)
        events = []
        options = {"_job_kind": "direct", "direct_folder": str(out)}
        if cookies:
            options["direct_cookies"] = {"cookiefile": str(self.cookies)}
        options.update(extra or {})
        worker = DirectWorker("1", url, options, threading.Event(), lambda: False)
        worker.signals.finished.connect(lambda *a: events.append(a))
        worker.run()
        return events

    def test_cookie_header_for_reads_the_cookie_file(self):
        from core.utils import cookie_header_for

        self.assertEqual(cookie_header_for("http://127.0.0.1:1/x", {"cookiefile": str(self.cookies)}), "session=abc")
        self.assertEqual(cookie_header_for("http://127.0.0.1:1/x", {"cookiefile": str(self.tmp / "missing.txt")}), "")
        self.assertEqual(cookie_header_for("http://127.0.0.1:1/x", {}), "")

    def test_download_that_needs_a_login_works_with_the_cookie_source(self):
        events = self._run("/private.bin")
        self.assertTrue(events and events[0][1], events)
        self.assertTrue(all(c and "session=abc" in c for port, path, c in self.seen if path == "/private.bin"))

    def test_cookie_and_referer_from_the_browser_are_sent_and_not_saved(self):
        """The extension hands over the browser's own cookie and referrer for one download."""
        from core.base import _QUEUE_SECRET_OPTION_KEYS

        self.assertIn("direct_cookie_header", _QUEUE_SECRET_OPTION_KEYS)  # never written to the queue file
        events = self._run(
            "/private.bin",
            {"direct_cookie_header": "session=abc", "direct_headers": {"Referer": "https://site.example/page"}},
            cookies=False,
        )
        self.assertTrue(events and events[0][1], events)
        self.assertTrue(any(c == "session=abc" for port, path, c in self.seen if path == "/private.bin"), self.seen)

    def test_without_any_cookie_a_login_only_file_is_refused(self):
        events = self._run("/private.bin", cookies=False)
        self.assertFalse(events and events[0][1], events)

    def test_cookie_is_not_sent_to_a_different_server_after_a_redirect(self):
        events = self._run("/hop")
        self.assertTrue(events and events[0][1], events)
        other_port = self.other.server_address[1]
        self.assertTrue([c for port, path, c in self.seen if port == other_port])
        self.assertTrue(all(c is None for port, path, c in self.seen if port == other_port), self.seen)


class PerSiteProxyTests(unittest.TestCase):
    """A site profile that carries a proxy applies it to that site's links only."""

    def test_site_profile_proxy_reaches_a_direct_job_for_that_host_only(self):
        import json
        import shutil
        import tempfile
        from unittest.mock import patch

        from core import base
        from core.downloads.queue_manager import SettingsPanel, build_direct_job

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "profiles.json").write_text(
            json.dumps([{"id": "via-proxy", "name": "Via proxy", "settings": {"proxy": "http://proxy.local:3128"}}])
        )
        (tmp / "sites.json").write_text(json.dumps({"files.example.com": "via-proxy"}))
        with (
            patch.object(base, "DOWNLOAD_PROFILES_PATH", tmp / "profiles.json"),
            patch.object(base, "SITE_PROFILES_PATH", tmp / "sites.json"),
        ):
            hit = base.site_profile_for_url("https://files.example.com/a.zip")
            miss = base.site_profile_for_url("https://other.example.org/a.zip")
        self.assertIsNone(miss)
        self.assertEqual(hit["settings"]["proxy"], "http://proxy.local:3128")
        job = build_direct_job(
            SettingsPanel(hit["settings"]), str(tmp), None, "https://files.example.com/a.zip", "Direct"
        )
        self.assertEqual(job.options["proxy"], "http://proxy.local:3128")


sys.path.insert(0, str(Path(__file__).resolve().parent))


from core.downloads.services import DirectWorker  # noqa: E402

GOOD = b"g" * 4096


BAD = b"b" * 4096


class MirrorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.seen = []
        outer = self

        def make(body, status):
            class H(BaseHTTPRequestHandler):
                def do_GET(self):
                    outer.seen.append((self.server.server_address[1], self.headers.get("Cookie")))
                    if status != 200:
                        self.send_response(status)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

                def log_message(self, *a):
                    pass

            srv = QuietThreadingHTTPServer(("127.0.0.1", 0), H)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            self.addCleanup(srv.server_close)
            self.addCleanup(srv.shutdown)
            return f"http://127.0.0.1:{srv.server_address[1]}/f.bin"

        self.dead = make(b"", 404)
        self.good = make(GOOD, 200)
        self.bad = make(BAD, 200)

    def _run(self, url, **opts):
        out = self.tmp / "out"
        out.mkdir(exist_ok=True)
        events = []
        worker = DirectWorker(
            "1",
            url,
            {"_job_kind": "direct", "direct_folder": str(out), "direct_retries": 1, "direct_backoff": 0.01, **opts},
            threading.Event(),
            lambda: False,
        )
        worker.signals.finished.connect(lambda *a: events.append(a))
        worker.run()
        return events, out

    def test_second_address_is_used_when_the_first_fails(self):
        events, out = self._run(self.dead, direct_mirrors=[self.good])
        self.assertTrue(events and events[0][1], events)
        self.assertEqual((out / "f.bin").read_bytes(), GOOD)

    def test_a_mirror_serving_the_wrong_bytes_is_skipped_by_the_checksum(self):
        digest = hashlib.sha256(GOOD).hexdigest()
        events, out = self._run(self.bad, direct_mirrors=[self.good], direct_sha256=digest)
        self.assertTrue(events and events[0][1], events)
        self.assertEqual((out / "f.bin").read_bytes(), GOOD)

    def test_all_addresses_failing_reports_failure(self):
        events, _ = self._run(self.dead, direct_mirrors=[self.dead + "?2"])
        self.assertTrue(events and not events[0][1], events)

    def test_no_mirrors_behaves_as_before(self):
        events, _ = self._run(self.dead)
        self.assertFalse(events[0][1])


from http.server import ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


from core.utils import find_sidecar_checksum, parse_checksum_text  # noqa: E402

BODY = b"hello sidecar"


DIGEST = hashlib.sha256(BODY).hexdigest()


OTHER = "b" * 64


class _H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        files = {
            "/f.bin": BODY,
            "/f.bin.sha256": f"{DIGEST}  f.bin\n".encode(),
            "/g.bin.sha256sum": f"{OTHER} *other.bin\n{DIGEST} *g.bin\n".encode(),
        }
        data = files.get(self.path.split("?")[0])
        if data is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class ParseTests(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(parse_checksum_text(f"{DIGEST}  a.bin", "a.bin"), DIGEST)
        self.assertEqual(parse_checksum_text(f"SHA256 (a.bin) = {DIGEST}", "a.bin"), DIGEST)
        self.assertEqual(parse_checksum_text(DIGEST + "\n", "a.bin"), DIGEST)

    def test_never_wrong_file(self):
        self.assertEqual(parse_checksum_text(f"{DIGEST}  x.bin\n{OTHER}  y.bin", "a.bin"), "")
        self.assertEqual(parse_checksum_text(f"{DIGEST}  x.bin", "a.bin"), "")
        self.assertEqual(parse_checksum_text("garbage", "a.bin"), "")


class FindTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def test_sha256_file(self):
        self.assertEqual(find_sidecar_checksum(self.base + "/f.bin?x=1"), DIGEST)

    def test_sha256sum_picks_matching_line(self):
        self.assertEqual(find_sidecar_checksum(self.base + "/g.bin"), DIGEST)

    def test_missing(self):
        self.assertEqual(find_sidecar_checksum(self.base + "/none.bin"), "")


from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import ThreadedFTPServer

from core.downloads.services import Cancelled, DownloadError  # noqa: E402
from core.net import metalink  # noqa: E402
from core.net.ftp import FtpDownloader, is_ftp_url, split_ftp_url  # noqa: E402
from core.utils import check_direct_link, extract_urls_from_text  # noqa: E402

DATA_ftp_metalink = os.urandom(1024 * 1024 + 77)


SHA_ftp_metalink = hashlib.sha256(DATA_ftp_metalink).hexdigest()


class FtpServer:
    def __init__(self, root, user=None, password=None):
        auth = DummyAuthorizer()
        if user:
            auth.add_user(user, password, str(root), perm="elr")
        else:
            auth.add_anonymous(str(root), perm="elr")
        handler = type("H", (FTPHandler,), {"authorizer": auth})
        handler.passive_ports = range(45100, 45200)
        handler.auth_failed_timeout = 0
        self.server = ThreadedFTPServer(("127.0.0.1", 0), handler)
        self.port = self.server.address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.close_all()


class FtpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / "srv"
        (self.root / "sub").mkdir(parents=True)
        (self.root / "sub" / "big.bin").write_bytes(DATA_ftp_metalink)
        self.out = self.tmp / "out"

    def serve(self, **kw):
        s = FtpServer(self.root, **kw)
        self.addCleanup(s.stop)
        return s

    def test_anonymous_download_with_checksum_and_progress(self):
        s = self.serve()
        seen = []
        r = FtpDownloader(
            f"ftp://127.0.0.1:{s.port}/sub/big.bin",
            self.out,
            expected_sha256=SHA_ftp_metalink,
            progress=seen.append,
            retries=0,
        ).run()
        self.assertEqual(r.path.read_bytes(), DATA_ftp_metalink)
        self.assertEqual(r.sha256, SHA_ftp_metalink)
        self.assertEqual(seen[-1]["state"], "done")

    def test_login_from_url_and_wrong_password(self):
        s = self.serve(user="bob", password="pw")
        r = FtpDownloader(f"ftp://bob:pw@127.0.0.1:{s.port}/sub/big.bin", self.out, retries=0).run()
        self.assertEqual(r.size, len(DATA_ftp_metalink))
        with self.assertRaises(DownloadError) as ctx:
            FtpDownloader(f"ftp://bob:no@127.0.0.1:{s.port}/sub/big.bin", self.out, retries=0).run()
        self.assertIn("login", str(ctx.exception))

    def test_missing_file_and_wrong_checksum(self):
        s = self.serve()
        with self.assertRaises(DownloadError):
            FtpDownloader(f"ftp://127.0.0.1:{s.port}/nope.bin", self.out, retries=0).run()
        with self.assertRaises(DownloadError) as ctx:
            FtpDownloader(f"ftp://127.0.0.1:{s.port}/sub/big.bin", self.out, expected_sha256="0" * 64, retries=0).run()
        self.assertIn("Checksum", str(ctx.exception))
        self.assertEqual(list(self.out.glob("big.bin*")), [])

    def test_resume_from_part_file(self):
        s = self.serve()
        self.out.mkdir()
        (self.out / "big.bin.part").write_bytes(DATA_ftp_metalink[:300000])
        r = FtpDownloader(
            f"ftp://127.0.0.1:{s.port}/sub/big.bin", self.out, expected_sha256=SHA_ftp_metalink, retries=0
        ).run()
        self.assertTrue(r.resumed)
        self.assertEqual(r.path.read_bytes(), DATA_ftp_metalink)

    def test_cancel_keeps_part_file(self):
        s = self.serve()
        cancel = threading.Event()
        n = []

        def progress(d):
            n.append(1)
            if d["downloaded"] > 100000:
                cancel.set()

        with self.assertRaises(Cancelled):
            FtpDownloader(
                f"ftp://127.0.0.1:{s.port}/sub/big.bin",
                self.out,
                progress=progress,
                cancel=cancel,
                speed_limit=400000,
                retries=0,
            ).run()
        self.assertTrue((self.out / "big.bin.part").exists())

    def test_proxy_setting_is_refused_not_ignored(self):
        with self.assertRaises(DownloadError):
            FtpDownloader("ftp://h/a.bin", self.out, policy=NetworkPolicy(proxy="http://p:1"))

    def test_folder_address_and_non_ftp(self):
        with self.assertRaises(DownloadError):
            split_ftp_url("ftp://h/dir/")
        with self.assertRaises(DownloadError):
            split_ftp_url("http://h/a.bin")

    def test_routing_and_link_check(self):
        s = self.serve()
        url = f"ftp://127.0.0.1:{s.port}/sub/big.bin"
        self.assertEqual(classify_url(url), DIRECT)
        self.assertTrue(is_ftp_url(url))
        self.assertIn(url, extract_urls_from_text(f"get {url} now"))
        res = check_direct_link(url)
        self.assertTrue(res["direct"])
        self.assertEqual(res["size_bytes"], len(DATA_ftp_metalink))

    def test_queue_item_downloads_over_ftp(self):
        s = self.serve()
        manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(manager.shutdown, 500)
        item = manager.enqueue(
            f"ftp://127.0.0.1:{s.port}/sub/big.bin",
            {"_job_kind": DIRECT_KIND, "direct_folder": str(self.out), "direct_sha256": SHA_ftp_metalink},
            "file",
            str(self.out),
            website="test",
        )
        end = time.monotonic() + 30
        while time.monotonic() < end and (manager.get_item(item) or {}).get("status") not in ("Done", "Failed"):
            time.sleep(0.05)
        self.assertEqual(manager.get_item(item)["status"], "Done")
        self.assertEqual((self.out / "big.bin").read_bytes(), DATA_ftp_metalink)


V4 = b"""<?xml version="1.0"?>
<metalink xmlns="urn:ietf:params:xml:ns:metalink">
 <file name="tool.bin"><size>10</size><hash type="sha-256">%s</hash>
  <url priority="30">http://c.test/tool.bin</url><url priority="1" location="us">http://a.test/tool.bin</url>
  <url priority="5">ftp://b.test/tool.bin</url><url priority="2">gopher://x/tool.bin</url>
  <metaurl mediatype="torrent">http://a.test/t.torrent</metaurl></file>
 <file name="two.bin"><hash type="sha-1">aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa</hash><url>https://a.test/two.bin</url></file>
 <file name="nourl.bin"></file>
</metalink>""" % SHA_ftp_metalink.encode()


V3 = b"""<?xml version="1.0"?>
<metalink version="3.0" xmlns="http://www.metalinker.org/"><files>
 <file name="old.iso"><size>5</size><verification><hash type="sha256">%s</hash></verification>
  <resources><url type="http" preference="10">http://low.test/old.iso</url>
   <url type="https" preference="90">https://high.test/old.iso</url>
   <url type="bittorrent" preference="100">http://t.test/x.torrent</url></resources></file>
</files></metalink>""" % SHA_ftp_metalink.encode()


class MetalinkTests(unittest.TestCase):
    def test_v4_orders_mirrors_and_reads_hash(self):
        files = metalink.parse_metalink(V4)
        self.assertEqual([f.name for f in files], ["tool.bin", "two.bin"])
        first = files[0]
        self.assertEqual(first.urls, ["http://a.test/tool.bin", "ftp://b.test/tool.bin", "http://c.test/tool.bin"])
        self.assertEqual((first.size, first.sha256), (10, SHA_ftp_metalink))
        self.assertEqual(files[1].sha256, "")
        self.assertEqual(files[1].other_hash, "sha1:" + "a" * 40)

    def test_hostile_values_do_not_crash_and_folder_names_do_not_collide(self):
        doc = (
            b'<metalink xmlns="urn:ietf:params:xml:ns:metalink">'
            b'<file name="docs/readme.txt"><size>\xc2\xb2</size><hash type="md5">' + b"c" * 32 + b"</hash>"
            b'<hash type="sha-512">' + b"d" * 128 + b"</hash><url>http://[bad/x</url><url>http://m1.test/a</url></file>"
            b'<file name="../x/readme.txt"><url>http://m2.test/b</url></file>'
            b'<file name="docs\\readme.txt"><url>http://m3.test/c</url></file></metalink>'
        )
        files = metalink.parse_metalink(doc)
        self.assertEqual([f.name for f in files], ["docs_readme.txt", "x_readme.txt", "docs_readme (2).txt"])
        self.assertIsNone(files[0].size)  # "\u00b2" is not a number
        self.assertEqual(files[0].urls, ["http://m1.test/a"])  # the broken address is skipped
        self.assertEqual(files[0].other_hash, "sha512:" + "d" * 128)  # the strongest of the other checksums

    def test_version_three_is_recognised_by_its_attribute_and_other_checksums_reach_the_job(self):
        doc = (
            b'<metalink version="3.0"><file name="a"><url preference="10">http://a.test/1</url>'
            b'<url preference="90">http://b.test/2</url></file></metalink>'
        )
        self.assertEqual(metalink.parse_metalink(doc)[0].urls, ["http://b.test/2", "http://a.test/1"])

        class Job:
            options, title = {}, ""

        job = Job()
        job.options = {}
        metalink.apply_to_job(job, metalink.MetalinkFile("a", urls=["http://a.test/1"], other_hash="sha1:" + "e" * 40))
        self.assertEqual(job.options["direct_hash"], "sha1:" + "e" * 40)
        self.assertNotIn("direct_sha256", job.options)

    def test_v3_uses_preference_and_skips_torrent_urls(self):
        (f,) = metalink.parse_metalink(V3)
        self.assertEqual(f.urls, ["https://high.test/old.iso", "http://low.test/old.iso"])
        self.assertEqual(f.sha256, SHA_ftp_metalink)

    def test_rejects_garbage_entities_and_empty(self):
        for bad in (
            b"not xml",
            b"<html/>",
            b"<metalink xmlns='urn:ietf:params:xml:ns:metalink'></metalink>",
            b'<!DOCTYPE x [<!ENTITY a "b">]><metalink/>',
        ):
            with self.assertRaises(metalink.MetalinkError):
                metalink.parse_metalink(bad)

    def test_link_detection_and_routing(self):
        self.assertTrue(metalink.is_metalink_url("https://h/x.meta4?a=1"))
        self.assertTrue(metalink.is_metalink_url("https://h/x.METALINK"))
        self.assertFalse(metalink.is_metalink_url("https://h/x.zip"))
        self.assertEqual(classify_url("https://h/x.meta4", lambda u: False), DIRECT)

    def test_jobs_carry_mirrors_checksum_and_name(self):
        from core.downloads.queue_manager import build_metalink_jobs

        class Panel:
            def user_agent(self):
                return ""

            def referer(self):
                return ""

            def custom_headers(self):
                return ""

            def proxy(self):
                return ""

        from unittest import mock

        with mock.patch.object(metalink, "fetch_metalink", return_value=metalink.parse_metalink(V4)):
            jobs = build_metalink_jobs(Panel(), self.tmp_dir(), {}, "https://h/x.meta4")
        self.assertEqual(len(jobs), 2)
        j = jobs[0]
        self.assertEqual(j.url, "http://a.test/tool.bin")
        self.assertEqual(j.options["direct_mirrors"], ["ftp://b.test/tool.bin", "http://c.test/tool.bin"])
        self.assertEqual((j.options["direct_sha256"], j.options["direct_filename"]), (SHA_ftp_metalink, "tool.bin"))
        self.assertEqual(build_metalink_jobs(Panel(), ".", {}, "https://h/x.zip"), [])

    def tmp_dir(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        return d


from unittest.mock import patch

from core.net import link_router
from core.utils import (
    PATTERN_LIMIT,
    check_link_smart,
    expand_url_pattern,
    extract_url_candidates,
    has_url_pattern,
    probe_file_link,
)
from main_patch import main_patch


class PatternTests(unittest.TestCase):
    def test_numbers_keep_their_zero_padding(self):
        self.assertEqual(
            expand_url_pattern("http://h/p[001-003].jpg"),
            ["http://h/p001.jpg", "http://h/p002.jpg", "http://h/p003.jpg"],
        )
        self.assertEqual(expand_url_pattern("http://h/p[8-10].jpg")[-1], "http://h/p10.jpg")
        self.assertEqual(expand_url_pattern("http://h/p[08-10].jpg")[0], "http://h/p08.jpg")

    def test_steps_letters_lists_and_counting_down(self):
        self.assertEqual(expand_url_pattern("http://h/[1-9:4]"), ["http://h/1", "http://h/5", "http://h/9"])
        self.assertEqual(expand_url_pattern("http://h/[a-c]"), ["http://h/a", "http://h/b", "http://h/c"])
        self.assertEqual(expand_url_pattern("http://h/f.[zip,rar]"), ["http://h/f.zip", "http://h/f.rar"])
        self.assertEqual(expand_url_pattern("http://h/[3-1]"), ["http://h/3", "http://h/2", "http://h/1"])

    def test_groups_multiply(self):
        self.assertEqual(len(expand_url_pattern("http://h/[1-3]/[a-b].x")), 6)

    def test_things_that_are_not_patterns_are_left_alone(self):
        for url in ("http://[::1]:8080/a.zip", "http://h/a.zip", "http://h/q?x=[abc]", "http://h/a[1].zip"):
            self.assertEqual(expand_url_pattern(url), [url], url)
            self.assertFalse(has_url_pattern(url), url)

    def test_runaway_ranges_are_capped(self):
        self.assertEqual(expand_url_pattern("http://h/[1-999999]"), ["http://h/[1-999999]"])
        many = expand_url_pattern("http://h/[1-2000]/[1-2000]")
        self.assertEqual(len(many), PATTERN_LIMIT)

    def test_pasted_text_expands_and_has_no_stray_fragment(self):
        found = extract_url_candidates("grab http://h/p[08-11].zip please\nhttp://[::1]/x.zip")
        self.assertEqual(
            found,
            ["http://h/p08.zip", "http://h/p09.zip", "http://h/p10.zip", "http://h/p11.zip", "http://[::1]/x.zip"],
        )
        only_line = extract_url_candidates("http://h/p[1-2].zip")
        self.assertEqual(only_line, ["http://h/p1.zip", "http://h/p2.zip"])


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    ROUTES = {
        "/get?id=7": ("application/zip", {"Content-Disposition": 'attachment; filename="pack.zip"'}),
        "/dl": ("application/octet-stream", {}),
        "/disc": ("application/x-iso9660-image", {}),
        "/page": ("text/html; charset=utf-8", {}),
        "/watch": ("video/mp4", {}),
        "/feed": ("application/json", {}),
        "/csv?id=1": ("text/csv", {"Content-Disposition": "attachment; filename=data.csv"}),
    }

    def _send(self, head_only):
        route = self.ROUTES.get(self.path)
        if route is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        ctype, extra = route
        body = b"x" * 1234
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in extra.items():
            self.send_header(k, v)
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def do_HEAD(self):
        self._send(True)

    def do_GET(self):
        self._send(False)


class ProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = QuietThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_attachment_without_extension_is_a_file(self):
        result = probe_file_link(self.base + "/get?id=7")
        self.assertTrue(result["direct"])
        self.assertEqual(result["info"]["title"], "pack.zip")
        self.assertEqual(result["file_kind"], "archive")
        self.assertEqual(result["size_bytes"], 1234)

    def test_content_type_decides_when_there_is_no_name(self):
        result = probe_file_link(self.base + "/disc")
        self.assertEqual(result["file_kind"], "disc")
        self.assertTrue(probe_file_link(self.base + "/dl")["direct"])

    def test_pages_media_and_json_are_left_to_ytdlp(self):
        for path in ("/page", "/watch", "/feed", "/missing"):
            self.assertIsNone(probe_file_link(self.base + path), path)

    def test_a_text_attachment_with_a_name_is_still_a_file(self):
        self.assertEqual(probe_file_link(self.base + "/csv?id=1")["file_kind"], "document")

    def test_unreachable_or_odd_links_give_none(self):
        self.assertIsNone(probe_file_link("ftp://h/x"))
        self.assertIsNone(probe_file_link("http://127.0.0.1:9/nothing", timeout=1))

    def test_smart_check_falls_back_only_for_unsupported_links(self):
        unsupported = {"valid": False, "error": "ERROR: Unsupported URL: http://x/get?id=7"}
        with patch.object(link_router, "check_link_status", return_value=unsupported):
            self.assertTrue(check_link_smart(self.base + "/get?id=7")["direct"])
            self.assertFalse(check_link_smart(self.base + "/page")["valid"])
        other = {"valid": False, "error": "HTTP Error 403: Forbidden"}
        with (
            patch.object(link_router, "check_link_status", return_value=other),
            patch.object(link_router, "probe_file_link", side_effect=AssertionError("probed")),
        ):
            self.assertEqual(check_link_smart(self.base + "/get?id=7"), other)
        ok = {"valid": True}
        with patch.object(link_router, "check_link_status", return_value=ok):
            self.assertEqual(check_link_smart("http://y/watch?v=1"), ok)


import _testkit

_testkit.install_quiet_qt_handler()


from PySide6.QtWidgets import QApplication, QMessageBox

from ui.toolkit import kit as theme

app = None


def _setup_window_link_routing():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet("light"))


class _Handler(BaseHTTPRequestHandler):
    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Length", "1234")
        self.end_headers()

    def log_message(self, *args):
        pass


class WindowLinkRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui import main

        cls.patchers = [
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            main_patch("load_settings", return_value={}),
            main_patch("save_settings", return_value=True),
            main_patch("backup_config", return_value=None),
            patch("core.downloads.state_store.save_queue_state", return_value=True),
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
        ]
        for p in cls.patchers:
            p.start()
        cls.win = main.DownloaderWindow()
        cls.httpd = QuietThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.win._force_exit = True
        for p in cls.patchers:
            p.stop()
        cls.win.close()

    def _wait_for_check(self, url):
        deadline = time.time() + 15
        while time.time() < deadline:
            app.processEvents()
            tab = self.win.video_tabs.get(url)
            if tab is not None and tab.check_result:
                return tab.check_result
            time.sleep(0.02)
        self.fail("link check never finished")

    def test_file_link_is_checked_without_yt_dlp_and_queued_as_a_direct_job(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        self.win.folder_edit.setText(str(folder))
        url = self.base + "/archive.zip"
        self.win.url_text.setPlainText(url)
        self.win._scan_urls()
        result = self._wait_for_check(url)
        self.assertTrue(result["valid"] and result["direct"])
        self.assertEqual(result["size_bytes"], 1234)
        self.assertEqual(result["info"]["title"], "archive.zip")
        queued = []
        with patch(
            "core.downloads.queue_manager.DownloadJob.enqueue_with", lambda job, manager, **kw: queued.append(job)
        ):
            self.win._add_all_to_queue()
        self.assertEqual(len(queued), 1)
        job = queued[0]
        self.assertEqual(job.options["_job_kind"], "direct")
        self.assertEqual(job.url, url)
        self.assertEqual(job.options["direct_folder"], str(folder))
        self.win.url_text.setPlainText("")
        self.win._scan_urls()

    def test_a_sha256_after_the_link_is_passed_to_the_direct_job(self):
        digest = "cd" * 32
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        self.win.folder_edit.setText(str(folder))
        url = self.base + "/with-hash.zip"
        self.win.url_text.setPlainText(f"{url} sha256:{digest.upper()}")
        self.win._scan_urls()
        self._wait_for_check(url)
        queued = []
        with patch(
            "core.downloads.queue_manager.DownloadJob.enqueue_with", lambda job, manager, **kw: queued.append(job)
        ):
            self.win._add_all_to_queue()
        self.assertEqual(queued[0].options["direct_sha256"], digest)
        self.win.url_text.setPlainText("")
        self.win._scan_urls()

    def test_a_named_package_gets_its_own_folder_and_one_queue_group(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        self.win.folder_edit.setText(str(folder))
        urls = [self.base + "/one.zip", self.base + "/two.zip"]
        self.win.url_text.setPlainText("\n".join(urls))
        self.win._scan_urls()
        for url in urls:
            self._wait_for_check(url)
        self.win.package_edit.setText("  My: pack/../ ")
        queued = []
        with patch(
            "core.downloads.queue_manager.DownloadJob.enqueue_with", lambda job, manager, **kw: queued.append(job)
        ):
            self.win._add_all_to_queue()
        self.assertEqual(len(queued), 2)
        self.assertEqual({job.group_title for job in queued}, {"My pack"})
        self.assertEqual(len({job.group_id for job in queued}), 1)
        for job in queued:
            self.assertEqual(job.options["direct_folder"], str(folder / "My pack"))
        self.assertTrue((folder / "My pack").is_dir())
        self.assertEqual(self.win.package_edit.text(), "")  # the name is for one batch only
        self.win.url_text.setPlainText("")
        self.win._scan_urls()

    def test_without_a_package_name_nothing_is_grouped(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        self.win.folder_edit.setText(str(folder))
        url = self.base + "/solo.zip"
        self.win.url_text.setPlainText(url)
        self.win._scan_urls()
        self._wait_for_check(url)
        self.win.package_edit.clear()
        queued = []
        with patch(
            "core.downloads.queue_manager.DownloadJob.enqueue_with", lambda job, manager, **kw: queued.append(job)
        ):
            self.win._add_all_to_queue()
        self.assertIsNone(queued[0].group_id)
        self.assertEqual(queued[0].options["direct_folder"], str(folder))
        self.win.url_text.setPlainText("")
        self.win._scan_urls()


class ChecksumTextTests(unittest.TestCase):
    def test_only_unambiguous_lines_get_a_hash(self):
        from core.utils import checksums_from_text

        h = "ab" * 32
        text = (
            f"https://a.test/x.iso sha256:{h.upper()}\n"
            f"https://a.test/two {h} {h}\n"
            f"https://a.test/1 https://a.test/2 {h}\n"
            "https://a.test/plain\n"
            f"https://a.test/short {h[:63]}"
        )
        self.assertEqual(checksums_from_text(text), {"https://a.test/x.iso": h})


class ClassifyTests(unittest.TestCase):
    def test_media_pages_and_files(self):
        from core.utils import DIRECT, MEDIA, classify_url

        self.assertEqual(classify_url("https://example.com/a.zip", is_media_site=lambda u: False), DIRECT)
        self.assertEqual(classify_url("https://example.com/watch?v=1"), MEDIA)


def setUpModule():
    _setup_window_link_routing()


if __name__ == "__main__":
    unittest.main()
