"""Pressing Download right after a link check starts from what the check learned instead of asking the site again."""

import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from _testkit import QuietThreadingHTTPServer
from core.downloads import workers
from core.downloads.format_selection import check_link_status
from core.net import info_cache

BODY = b"\x00\x00\x00\x18ftypmp42" + b"x" * 200_000


class CacheUnitTests(unittest.TestCase):
    def setUp(self):
        info_cache.clear()
        self.addCleanup(info_cache.clear)
        self.info = {"id": "a", "formats": [{"format_id": "1"}]}

    def test_an_entry_is_used_once_and_is_a_copy(self):
        info_cache.put("u", self.info, {"proxy": "p"})
        first = info_cache.take("u", {"proxy": "p"})
        first["id"] = "changed"
        self.assertEqual(self.info["id"], "a")
        self.assertIsNone(info_cache.take("u", {"proxy": "p"}))

    def test_it_is_refused_when_the_setup_differs_or_it_is_old(self):
        info_cache.put("u", self.info, {"proxy": "p"}, now=100)
        self.assertIsNone(info_cache.take("u", {"proxy": "other"}, now=101))
        info_cache.put("u", self.info, {"proxy": "p"}, now=100)
        self.assertIsNone(info_cache.take("u", {"proxy": "p"}, now=100 + info_cache.TTL_SECONDS + 1))

    def test_playlists_and_stubs_are_not_kept(self):
        info_cache.put("p", {"_type": "playlist", "entries": [], "formats": [1]}, {})
        info_cache.put("s", {"id": "x"}, {})
        info_cache.put("n", None, {})
        self.assertIsNone(info_cache.take("p", {}))
        self.assertIsNone(info_cache.take("s", {}))

    def test_the_cache_stays_small(self):
        for i in range(info_cache.MAX_ENTRIES + 10):
            info_cache.put(f"u{i}", self.info, {}, now=float(i))
        self.assertLessEqual(len(info_cache._entries), info_cache.MAX_ENTRIES)


class Site:
    def __init__(self):
        self.page_requests = 0
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _send(self, body_too):
                if not self.headers.get("Range"):
                    outer.page_requests += 1
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(len(BODY)))
                self.end_headers()
                if body_too:
                    self.wfile.write(BODY)

            def do_GET(self):
                self._send(True)

            def do_HEAD(self):
                self._send(False)

        self.httpd = QuietThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/clip.mp4"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class WorkerUsesCacheTests(unittest.TestCase):
    def setUp(self):
        info_cache.clear()
        self.addCleanup(info_cache.clear)
        self.site = Site()
        self.addCleanup(self.site.close)

    def run_worker(self, tmp):
        options = {"outtmpl": str(Path(tmp) / "%(title)s.%(ext)s"), "quiet": True, "no_warnings": True}
        worker = workers.DownloadWorker("id", self.site.url, options, threading.Event(), lambda: False)
        worker.run()
        return list(Path(tmp).glob("*.mp4"))

    def test_download_after_a_check_does_not_look_the_link_up_again(self):
        result = check_link_status(self.site.url)
        if not result.get("valid"):
            self.skipTest("yt-dlp could not read the local test file here")
        looked_up = self.site.page_requests
        with tempfile.TemporaryDirectory() as tmp:
            files = self.run_worker(tmp)
            self.assertEqual(len(files), 1)
            self.assertEqual(files[0].read_bytes(), BODY)
        # The download fetched the media itself, but did not repeat the page lookups the check made.
        self.assertLessEqual(self.site.page_requests - looked_up, 1)

    def test_without_a_check_the_download_still_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.run_worker(tmp)[0].read_bytes(), BODY)


if __name__ == "__main__":
    unittest.main()
