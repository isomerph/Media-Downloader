"""Numbered batch links ([001-100]) and recognising files behind addresses with no extension."""
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
for p in (HERE.parent / "src", HERE.parent / "src" / "ui", HERE):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from _quiet_server import QuietThreadingHTTPServer
from core import utils
from core.utils import (PATTERN_LIMIT, check_link_smart, expand_url_pattern, extract_url_candidates, has_url_pattern,
                        probe_file_link)


class PatternTests(unittest.TestCase):
    def test_numbers_keep_their_zero_padding(self):
        self.assertEqual(expand_url_pattern("http://h/p[001-003].jpg"),
                         ["http://h/p001.jpg", "http://h/p002.jpg", "http://h/p003.jpg"])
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
        self.assertEqual(found, ["http://h/p08.zip", "http://h/p09.zip", "http://h/p10.zip", "http://h/p11.zip",
                                 "http://[::1]/x.zip"])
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
            self.send_response(404); self.send_header("Content-Length", "0"); self.end_headers(); return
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
        with patch.object(utils, "check_link_status", return_value=unsupported):
            self.assertTrue(check_link_smart(self.base + "/get?id=7")["direct"])
            self.assertFalse(check_link_smart(self.base + "/page")["valid"])
        other = {"valid": False, "error": "HTTP Error 403: Forbidden"}
        with patch.object(utils, "check_link_status", return_value=other), \
                patch.object(utils, "probe_file_link", side_effect=AssertionError("probed")):
            self.assertEqual(check_link_smart(self.base + "/get?id=7"), other)
        ok = {"valid": True}
        with patch.object(utils, "check_link_status", return_value=ok):
            self.assertEqual(check_link_smart("http://y/watch?v=1"), ok)


if __name__ == "__main__":
    unittest.main()
