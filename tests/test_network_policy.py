"""HostLimiter (shared per-server cap with 429 back-off) and NetworkPolicy."""
import sys
import unittest
from pathlib import Path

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

    def test_cap_never_below_one(self):
        lim = HostLimiter(default_cap=2)
        for _ in range(5):
            lim.penalize("h")
        self.assertEqual(lim.cap("h"), 1)


class NetworkPolicyTests(unittest.TestCase):
    def test_from_options(self):
        p = NetworkPolicy.from_options({"proxy": "http://127.0.0.1:8080", "direct_headers": {"X-A": "1"}, "ratelimit": 500})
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
        from core.queue_manager import SettingsPanel, build_direct_job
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
        from core.services import DownloadWorker
        seen = {}

        class FakeYDL:
            def __init__(self, options):
                pass

            def download(self, urls):
                seen["in_use"] = self.outer.limiter.in_use("media.example.com")
                behaviour()

        FakeYDL.outer = self
        worker = DownloadWorker("id1", "https://media.example.com/watch?v=1", {}, threading.Event(), lambda: False)
        with patch("core.services.yt_dlp.YoutubeDL", FakeYDL):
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


class LoggedInDirectDownloadTests(unittest.TestCase):
    """A file link downloads with the cookies the user picked, and never leaks them to another server."""

    def setUp(self):
        import tempfile
        import threading
        from http.server import BaseHTTPRequestHandler
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from _quiet_server import QuietThreadingHTTPServer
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

    def _run(self, path):
        import threading
        from core.services import DirectWorker
        url = f"http://127.0.0.1:{self.main.server_address[1]}{path}"
        out = self.tmp / "out"
        out.mkdir(exist_ok=True)
        events = []
        worker = DirectWorker("1", url, {"_job_kind": "direct", "direct_folder": str(out),
                                         "direct_cookies": {"cookiefile": str(self.cookies)}},
                              threading.Event(), lambda: False)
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
        from core.queue_manager import SettingsPanel, build_direct_job
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "profiles.json").write_text(json.dumps([
            {"id": "via-proxy", "name": "Via proxy", "settings": {"proxy": "http://proxy.local:3128"}}]))
        (tmp / "sites.json").write_text(json.dumps({"files.example.com": "via-proxy"}))
        with patch.object(base, "DOWNLOAD_PROFILES_PATH", tmp / "profiles.json"), \
                patch.object(base, "SITE_PROFILES_PATH", tmp / "sites.json"):
            hit = base.site_profile_for_url("https://files.example.com/a.zip")
            miss = base.site_profile_for_url("https://other.example.org/a.zip")
        self.assertIsNone(miss)
        self.assertEqual(hit["settings"]["proxy"], "http://proxy.local:3128")
        job = build_direct_job(SettingsPanel(hit["settings"]), str(tmp), None, "https://files.example.com/a.zip", "Direct")
        self.assertEqual(job.options["proxy"], "http://proxy.local:3128")


if __name__ == "__main__":
    unittest.main()
