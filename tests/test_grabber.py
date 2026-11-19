"""Site grabber core: reading links from a page, filtering, size probing (local server, no network)."""
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path

HERE = Path(__file__).resolve().parent
for p in (HERE.parent / "src", HERE.parent / "src" / "ui", HERE):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from _quiet_server import QuietThreadingHTTPServer
from core import grabber
from core.grabber import GrabError, extract_links, filter_links, grab_page, kind_counts, probe_sizes

PAGE = """<html><head><base href="/files/"><link rel="alternate" href="feed.xml"></head><body>
<a href="Ubuntu.ISO" title="The ISO">Ubuntu <b>desktop</b></a>
<a href="docs/manual.pdf">Manual</a>
<a href="/abs/tool.zip#frag">Tool</a>
<a href="https://cdn.example.net/big.7z">Big</a>
<a href="about.html">About</a><a href="#top">Top</a><a href="mailto:x@y.z">Mail</a><a href="javascript:void(0)">JS</a>
<a href="Ubuntu.ISO">duplicate</a>
<img src="pic.png" alt="A picture"><img srcset="small.jpg 1x, large.jpg 2x">
<video src="clip.mp4"></video><a>no href</a>
<a href="get?id=5">Download</a>
</body></html>"""


class ExtractTests(unittest.TestCase):
    def setUp(self):
        self.links = extract_links(PAGE, "http://site.test/index.html")
        self.by_name = {l.name: l for l in self.links}

    def test_relative_links_resolve_against_the_base_tag(self):
        self.assertEqual(self.by_name["Ubuntu.ISO"].url, "http://site.test/files/Ubuntu.ISO")
        self.assertEqual(self.by_name["manual.pdf"].url, "http://site.test/files/docs/manual.pdf")
        self.assertEqual(self.by_name["tool.zip"].url, "http://site.test/abs/tool.zip")   # fragment dropped

    def test_junk_and_duplicates_are_dropped(self):
        urls = [l.url for l in self.links]
        self.assertEqual(len(urls), len(set(urls)))
        for bad in ("#top", "mailto", "javascript"):
            self.assertFalse(any(bad in u for u in urls), bad)

    def test_kinds_text_and_hosts(self):
        iso = self.by_name["Ubuntu.ISO"]
        self.assertEqual((iso.kind, iso.extension, iso.same_host), ("disc", ".iso", True))
        self.assertEqual(iso.text, "Ubuntu desktop")
        self.assertEqual(self.by_name["big.7z"].same_host, False)
        self.assertEqual(self.by_name["about.html"].kind, "page")
        self.assertEqual(self.by_name["get"].kind, "page")          # no extension: it may be a page or a file
        self.assertEqual(self.by_name["pic.png"].kind, "image")
        self.assertEqual(self.by_name["clip.mp4"].kind, "video")
        self.assertIn("large.jpg", self.by_name)                    # srcset candidates

    def test_broken_html_keeps_what_was_read(self):
        links = extract_links('<a href="/a.zip">A</a><a href="/b.zip"', "http://h/")
        self.assertEqual([l.name for l in links][:1], ["a.zip"])


class FilterTests(unittest.TestCase):
    def setUp(self):
        self.links = extract_links(PAGE, "http://site.test/index.html")

    def names(self, links):
        return sorted(l.name for l in links)

    def test_pages_are_dropped_unless_asked_for(self):
        self.assertNotIn("about.html", self.names(filter_links(self.links)))
        self.assertIn("about.html", self.names(filter_links(self.links, files_only=False)))

    def test_by_kind_and_extension(self):
        self.assertEqual(self.names(filter_links(self.links, kinds=["archive"])), ["big.7z", "tool.zip"])
        self.assertEqual(self.names(filter_links(self.links, extensions="PDF, .iso")), ["Ubuntu.ISO", "manual.pdf"])

    def test_regex_on_address_and_text_and_same_host(self):
        self.assertEqual(self.names(filter_links(self.links, include=r"desktop")), ["Ubuntu.ISO"])
        self.assertNotIn("tool.zip", self.names(filter_links(self.links, exclude=r"tool|pic|clip|jpg")))
        self.assertNotIn("big.7z", self.names(filter_links(self.links, same_host_only=True)))

    def test_bad_regex_is_reported_not_raised_as_re_error(self):
        with self.assertRaises(GrabError):
            filter_links(self.links, include="(")

    def test_size_limits_only_apply_to_known_sizes(self):
        for link in self.links:
            if link.name == "big.7z":
                link.size = 5_000_000
            if link.name == "tool.zip":
                link.size = 10
        names = self.names(filter_links(self.links, kinds=["archive"], min_size=100))
        self.assertEqual(names, ["big.7z"])
        names = self.names(filter_links(self.links, kinds=["archive"], max_size=100))
        self.assertEqual(names, ["tool.zip"])
        self.assertIn("manual.pdf", self.names(filter_links(self.links, min_size=100)))     # size unknown: kept

    def test_counts_follow_display_order(self):
        counts = kind_counts(self.links)
        self.assertEqual(list(counts)[0], "disc")
        self.assertEqual(counts["archive"], 2)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _reply(self, head):
        if self.path == "/page":
            body = b'<a href="/f/a.zip">a</a><a href="/f/b.pdf">b</a>'
            ctype = "text/html; charset=utf-8"
        elif self.path == "/file.zip":
            body, ctype = b"PK" * 10, "application/zip"
        elif self.path.startswith("/f/"):
            body, ctype = b"x" * (100 if self.path.endswith("zip") else 2000), "application/octet-stream"
        else:
            self.send_response(404); self.send_header("Content-Length", "0"); self.end_headers(); return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def do_HEAD(self):
        self._reply(True)

    def do_GET(self):
        self._reply(False)


class NetworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = QuietThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_grab_and_probe(self):
        links = grab_page(self.base + "/page")
        self.assertEqual([l.name for l in links], ["a.zip", "b.pdf"])
        seen = []
        probe_sizes(links, on_each=seen.append)
        self.assertEqual({l.name: l.size for l in links}, {"a.zip": 100, "b.pdf": 2000})
        self.assertEqual(len(seen), 2)

    def test_a_file_address_is_refused_with_a_clear_message(self):
        with self.assertRaises(GrabError) as ctx:
            grab_page(self.base + "/file.zip")
        self.assertIn("file", str(ctx.exception))

    def test_bad_addresses(self):
        for bad in ("ftp://h/x", "not a url", ""):
            with self.assertRaises(GrabError):
                grab_page(bad)
        with self.assertRaises(GrabError):
            grab_page(self.base + "/missing")

    def test_probe_can_be_stopped(self):
        links = [grabber.GrabbedLink(url=self.base + f"/f/{i}.zip", kind="archive") for i in range(5)]
        probe_sizes(links, should_stop=lambda: True)
        self.assertTrue(all(l.size is None for l in links))


if __name__ == "__main__":
    unittest.main()
