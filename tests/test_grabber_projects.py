import shutil
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import _testkit  # noqa: F401
import core.base as base
from core.net import grabber as G
from core.net import grabber_projects as P


class _Quiet(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


class Site:
    """A small local site. ``seen`` records (path, Authorization header) of every request."""

    def __init__(self, routes):
        self.seen = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                outer.seen.append((self.path, self.headers.get("Authorization")))
                route = routes.get(self.path)
                if route is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                if isinstance(route, tuple):  # ("redirect", location)
                    self.send_response(302)
                    self.send_header("Location", route[1].replace("{port}", str(outer.port)))
                    self.end_headers()
                    return
                body = route.replace("{port}", str(outer.port)).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = _Quiet(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class ProjectStoreTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        p = patch.object(base, "HISTORY_PATH", self.dir / "h.json")
        p.start()
        self.addCleanup(p.stop)

    def test_create_list_update_delete(self):
        project = P.create_project("Docs", "https://example.com/files/", {"depth": 3, "bogus": 1})
        self.assertEqual(project.settings["depth"], 3)
        self.assertNotIn("bogus", project.settings)
        self.assertEqual([p.name for p in P.list_projects()], ["Docs"])
        P.update_project(project.id, name="Manuals", settings={"max_pages": 10})
        got = P.get_project(project.id)
        self.assertEqual((got.name, got.settings["max_pages"], got.settings["depth"]), ("Manuals", 10, 3))
        P.delete_project(project.id)
        self.assertEqual(P.list_projects(), [])
        with self.assertRaises(P.ProjectError):
            P.get_project(project.id)

    def test_settings_are_clamped_and_typed(self):
        s = P.clean_settings(
            {"depth": 99, "max_pages": -5, "workers": 50, "delay": "x", "render": "yes", "stay_under_path": True}
        )
        self.assertEqual((s["depth"], s["max_pages"], s["workers"]), (G.MAX_CRAWL_DEPTH, 1, G.MAX_CRAWL_WORKERS))
        self.assertEqual(s["delay"], P.DEFAULT_SETTINGS["delay"])
        self.assertIs(s["render"], False)  # a string is not a boolean
        self.assertIs(s["stay_under_path"], True)

    def test_secrets_never_reach_the_database(self):
        project = P.create_project(
            "x", "https://bob:hunter2@example.com/a", {"headers": {"Authorization": "Basic abc"}}
        )
        self.assertNotIn("hunter2", project.url)
        links = [G.GrabbedLink("https://carl:s3cret@example.com/f.zip", "f", "archive", ".zip")]
        P.save_results(project.id, links)
        raw = (self.dir / "mdu.sqlite3").read_bytes()
        for word in (b"hunter2", b"s3cret", b"Basic abc"):
            self.assertNotIn(word, raw)
        self.assertNotIn("s3cret", P.load_results(project.id)[0].url)

    def test_rejects_non_web_addresses(self):
        for bad in ("", "ftp://example.com/", "file:///etc/passwd", "javascript:alert(1)"):
            with self.assertRaises(P.ProjectError):
                P.create_project("x", bad)

    def test_project_limit(self):
        with patch.object(P, "MAX_PROJECTS", 2):
            P.create_project("a", "https://a.example/")
            P.create_project("b", "https://b.example/")
            with self.assertRaises(P.ProjectError):
                P.create_project("c", "https://c.example/")

    def test_save_load_keeps_order_and_reports_new_and_gone(self):
        project = P.create_project("x", "https://example.com/")
        first = [G.GrabbedLink(f"https://example.com/{n}.zip", n, "archive", ".zip") for n in "abc"]
        self.assertEqual(P.save_results(project.id, first), (3, 0))
        self.assertEqual([l.name for l in P.load_results(project.id)], ["a.zip", "b.zip", "c.zip"])
        second = [first[1], first[2], G.GrabbedLink("https://example.com/d.zip", "d", "archive", ".zip")]
        self.assertEqual(P.save_results(project.id, second), (1, 1))
        self.assertEqual([l.name for l in P.load_results(project.id)], ["b.zip", "c.zip", "d.zip"])

    def test_known_size_survives_a_rescan(self):
        project = P.create_project("x", "https://example.com/")
        P.save_results(project.id, [G.GrabbedLink("https://example.com/a.zip", "a", "archive", ".zip", size=1234)])
        P.save_results(project.id, [G.GrabbedLink("https://example.com/a.zip", "a", "archive", ".zip")])
        self.assertEqual(P.load_results(project.id)[0].size, 1234)

    def test_save_to_deleted_project_fails_cleanly(self):
        project = P.create_project("x", "https://example.com/")
        P.delete_project(project.id)
        with self.assertRaises(P.ProjectError):
            P.save_results(project.id, [])

    def test_stopped_run_does_not_replace_saved_results(self):
        project = P.create_project("x", "https://example.com/")
        P.save_results(project.id, [G.GrabbedLink("https://example.com/a.zip", "a", "archive", ".zip")])
        partial = lambda *a, **k: ([], G.CrawlReport())  # noqa: E731
        result = P.run_project(project.id, crawl=partial, should_stop=lambda: True)
        self.assertEqual(result.new, 0)
        self.assertEqual(len(P.load_results(project.id)), 1)

    def test_run_uses_saved_settings(self):
        project = P.create_project("x", "https://example.com/", {"depth": 2, "workers": 3, "stay_under_path": True})
        seen = {}

        def crawl(url, options, **kw):
            seen.update(kw, url=url)
            return [G.GrabbedLink("https://example.com/n.zip", "n", "archive", ".zip")], G.CrawlReport(pages_read=2)

        result = P.run_project(project.id, crawl=crawl)
        self.assertEqual((seen["depth"], seen["workers"], seen["stay_under_path"]), (2, 3, True))
        self.assertEqual((result.new, result.gone), (1, 0))
        self.assertEqual(P.get_project(project.id).last_report["pages_read"], 2)


class HostileRedirectTests(unittest.TestCase):
    """127.0.0.1 and localhost are the same machine but different host names, which is all a redirect check sees."""

    def setUp(self):
        self.sites = []
        self.addCleanup(lambda: [s.close() for s in self.sites])

    def site(self, routes):
        s = Site(routes)
        self.sites.append(s)
        return s

    def test_crawl_refuses_redirect_to_another_host(self):
        other = self.site({"/secret": '<a href="http://x/loot.zip">loot</a>'})
        home = self.site(
            {
                "/": '<a href="/go">go</a><a href="/f.zip">f</a>',
                "/go": ("redirect", f"http://localhost:{other.port}/secret"),
            }
        )
        links, report = G.crawl_site(f"http://127.0.0.1:{home.port}/", depth=2, respect_robots=False, delay=0)
        self.assertEqual(report.pages_failed, 1)
        self.assertEqual(other.seen, [])  # the other site was never contacted
        self.assertNotIn("loot.zip", [l.name for l in links])

    def test_redirect_inside_scope_is_followed(self):
        home = self.site(
            {
                "/": '<a href="/a">a</a>',
                "/a": ("redirect", "/b"),
                "/b": '<a href="/doc.pdf">d</a>',
            }
        )
        links, report = G.crawl_site(f"http://127.0.0.1:{home.port}/", depth=2, respect_robots=False, delay=0)
        self.assertIn("doc.pdf", [l.name for l in links])
        self.assertEqual(report.pages_failed, 0)

    def test_redirect_out_of_the_start_folder_is_refused_with_stay_under_path(self):
        home = self.site(
            {
                "/docs/": '<a href="/docs/a">a</a>',
                "/docs/a": ("redirect", "/private/x"),
                "/private/x": '<a href="/private/key.zip">k</a>',
            }
        )
        links, report = G.crawl_site(
            f"http://127.0.0.1:{home.port}/docs/", depth=2, stay_under_path=True, respect_robots=False, delay=0
        )
        self.assertEqual(report.pages_failed, 1)
        self.assertNotIn("/private/x", [p for p, _ in home.seen])

    def test_start_page_redirecting_away_is_an_error(self):
        other = self.site({"/": "<a href='/x.zip'>x</a>"})
        home = self.site({"/": ("redirect", f"http://localhost:{other.port}/")})
        with self.assertRaises(G.GrabError):
            G.crawl_site(f"http://127.0.0.1:{home.port}/", depth=2, respect_robots=False, delay=0)
        self.assertEqual(other.seen, [])

    def test_saved_login_is_not_sent_to_the_redirect_target(self):
        other = self.site({"/": "<html></html>"})
        home = self.site({"/": ("redirect", f"http://localhost:{other.port}/")})
        fake = {"Authorization": "Basic c2VjcmV0"}
        with patch.object(G, "auth_headers_for", return_value=fake):
            G.grab_page(f"http://127.0.0.1:{home.port}/")  # no scope: the redirect is followed
        self.assertEqual(home.seen[0][1], "Basic c2VjcmV0")
        self.assertEqual(other.seen[0][1], None)

    def test_scope_check_that_raises_refuses(self):
        other = self.site({"/": "<html></html>"})
        home = self.site({"/": ("redirect", f"http://localhost:{other.port}/")})

        def broken(url):
            raise RuntimeError("bug")

        with self.assertRaises(G.GrabError):
            G.grab_page(f"http://127.0.0.1:{home.port}/", redirect_allowed=broken)
        self.assertEqual(other.seen, [])

    def test_redirect_to_non_web_scheme_is_refused(self):
        home = self.site({"/": ("redirect", "file:///etc/passwd")})
        with self.assertRaises(G.GrabError):
            G.grab_page(f"http://127.0.0.1:{home.port}/")

    def test_www_and_bare_host_are_one_site(self):
        self.assertEqual(G._site_key("WWW.Example.com."), G._site_key("example.com"))
        self.assertNotEqual(G._site_key("example.com"), G._site_key("example.com.evil.test"))


class BoundedConcurrencyTests(unittest.TestCase):
    def _pages(self, n):
        index = "".join(f'<a href="https://s.test/p{i}">p</a>' for i in range(n))
        return {"https://s.test/": index}

    def test_never_more_than_workers_at_once_and_order_is_stable(self):
        lock = threading.Lock()
        state = {"now": 0, "peak": 0}
        index = "".join(f'<a href="https://s.test/p{i}">p</a>' for i in range(8))

        def fetch(url):
            with lock:
                state["now"] += 1
                state["peak"] = max(state["peak"], state["now"])
            threading.Event().wait(0.05)
            with lock:
                state["now"] -= 1
            if url == "https://s.test/":
                return G.extract_links(index, url)
            return G.extract_links(f'<a href="{url}/f.zip">f</a>', url)

        links, report = G.crawl_site(
            "https://s.test/", depth=2, max_pages=20, respect_robots=False, delay=0, workers=3, fetch=fetch
        )
        self.assertEqual(report.pages_read, 9)
        self.assertLessEqual(state["peak"], 3)
        self.assertGreater(state["peak"], 1)
        zips = [l.url for l in links if l.url.endswith(".zip")]
        self.assertEqual(zips, [f"https://s.test/p{i}/f.zip" for i in range(8)])

    def test_page_limit_holds_with_workers(self):
        calls = []

        def fetch(url):
            calls.append(url)
            return G.extract_links("".join(f'<a href="/x{i}">p</a>' for i in range(10)), "https://s.test/")

        _, report = G.crawl_site(
            "https://s.test/", depth=3, max_pages=5, respect_robots=False, delay=0, workers=4, fetch=fetch
        )
        self.assertEqual(len(calls), 5)
        self.assertTrue(report.stopped_at_limit)

    def test_request_starts_are_spaced_by_the_delay(self):
        import time

        starts = []

        def fetch(url):
            starts.append(time.monotonic())
            return G.extract_links("".join(f'<a href="/x{i}">p</a>' for i in range(3)), "https://s.test/")

        G.crawl_site("https://s.test/", depth=2, respect_robots=False, delay=0.1, workers=3, fetch=fetch)
        gaps = [b - a for a, b in zip(starts, starts[1:], strict=False)]
        self.assertTrue(all(g >= 0.08 for g in gaps), gaps)


if __name__ == "__main__":
    unittest.main()
