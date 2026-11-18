"""Alternate addresses for a file link: the next one is tried when the first fails."""
import hashlib
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _quiet_server import QuietThreadingHTTPServer  # noqa: E402
from core.services import DirectWorker  # noqa: E402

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
        worker = DirectWorker("1", url, {"_job_kind": "direct", "direct_folder": str(out),
                                         "direct_retries": 1, "direct_backoff": 0.01, **opts},
                              threading.Event(), lambda: False)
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


if __name__ == "__main__":
    unittest.main()
