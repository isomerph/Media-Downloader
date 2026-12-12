"""A file link's size check hands what it learned to the download that follows, which then skips its own probe."""

import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from _testkit import QuietThreadingHTTPServer
from core.downloads import direct_download as dd
from core.net import info_cache
from core.net.link_router import check_direct_link

BODY = bytes(range(256)) * 2000


class RangeSite:
    def __init__(self):
        self.methods: list[str] = []
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _send(self, body_too):
                outer.methods.append(self.command + (" range" if self.headers.get("Range") else ""))
                start, end = 0, len(BODY) - 1
                rng = self.headers.get("Range")
                if rng:
                    a, _, b = rng.removeprefix("bytes=").partition("-")
                    start, end = int(a or 0), int(b) if b else len(BODY) - 1
                self.send_response(206 if rng else 200)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(end - start + 1))
                if rng:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(BODY)}")
                self.send_header("ETag", '"v1"')
                self.end_headers()
                if body_too:
                    self.wfile.write(BODY[start : end + 1])

            def do_GET(self):
                self._send(True)

            def do_HEAD(self):
                self._send(False)

        self.httpd = QuietThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/data.bin"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class ProbeCacheTests(unittest.TestCase):
    def setUp(self):
        info_cache.clear()
        self.addCleanup(info_cache.clear)
        self.site = RangeSite()
        self.addCleanup(self.site.close)

    def download(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = dd.DirectDownloader(self.site.url, tmp, connections=1, retries=1, backoff=0.01).run()
            return Path(result.path).read_bytes()

    def test_the_download_after_a_check_does_not_probe_again(self):
        check_direct_link(self.site.url)
        self.assertEqual(self.site.methods, ["HEAD"])
        self.assertEqual(self.download(), BODY)
        self.assertNotIn("HEAD", self.site.methods[1:])

    def test_without_a_check_the_download_probes_itself(self):
        self.assertEqual(self.download(), BODY)
        self.assertIn("HEAD", self.site.methods)

    def test_a_probe_is_used_once_and_expires(self):
        info_cache.put_probe("u", {"size": 5}, now=10)
        self.assertEqual(info_cache.take_probe("u", now=11), {"size": 5})
        self.assertIsNone(info_cache.take_probe("u", now=11))
        info_cache.put_probe("u", {"size": 5}, now=10)
        self.assertIsNone(info_cache.take_probe("u", now=10 + info_cache.PROBE_TTL_SECONDS + 1))


if __name__ == "__main__":
    unittest.main()
