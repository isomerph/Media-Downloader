"""The browser console and the network options of `mdu serve` (item 15/29)."""
import http.client
import json
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
for p in (HERE.parent / "src", HERE.parent / "src" / "ui", HERE):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from core.integration import ApiBackend, ApiServer, ApiService  # noqa: E402
from core import webconsole  # noqa: E402

TOKEN = "t" * 32


class FakeManager:
    queue_items = {"a1": {"status": "Downloading", "title": "<b>x</b>", "progress": 10}}
    queue_paused = False

    def pause_all(self):
        return 0

    def summary_counts(self):
        return {"Downloading": 1}

    def get_item(self, i):
        return self.queue_items.get(i)


class Backend(ApiBackend):
    def manager(self):
        return FakeManager()


def request(port, method, path, host=None, headers=None, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    h = {"Host": host or f"127.0.0.1:{port}", **(headers or {})}
    conn.request(method, path, body=body, headers=h)
    r = conn.getresponse()
    data = r.read()
    out = (r.status, dict(r.getheaders()), data)
    conn.close()
    return out


class ConsoleTests(unittest.TestCase):
    def start(self, **kw):
        server = ApiServer(ApiService(Backend(), TOKEN, **kw), 0)
        server.start()
        self.addCleanup(server.stop)
        return server.port

    def test_page_served_without_token_with_strict_headers(self):
        port = self.start()
        for path in ("/", "/console"):
            status, headers, body = request(port, "GET", path)
            self.assertEqual(status, 200)
            self.assertIn("text/html", headers["Content-Type"])
            self.assertIn(b"Media Downloader Ultra", body)
            self.assertEqual(headers["Content-Security-Policy"], webconsole.CSP)
            self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertNotIn(TOKEN.encode(), body)

    def test_csp_hashes_match_the_inline_blocks(self):
        page = webconsole.PAGE.decode()
        script = re.search(r"<script>(.*)</script>", page, re.S).group(1)
        style = re.search(r"<style>(.*)</style>", page, re.S).group(1)
        self.assertIn(webconsole._hash(script), webconsole.CSP)
        self.assertIn(webconsole._hash(style), webconsole.CSP)
        self.assertNotIn("unsafe-inline", webconsole.CSP)
        self.assertNotIn("innerHTML", page)

    def test_unknown_host_is_refused_for_page_and_api(self):
        port = self.start()
        self.assertEqual(request(port, "GET", "/", host="evil.example")[0], 403)
        self.assertEqual(request(port, "GET", "/v1/status", host="evil.example",
                                 headers={"Authorization": f"Bearer {TOKEN}"})[0], 403)

    def test_allowed_host_and_wildcard(self):
        port = self.start(allowed_hosts=["nas.lan"])
        self.assertEqual(request(port, "GET", "/", host="nas.lan:8765")[0], 200)
        self.assertEqual(request(port, "GET", "/", host="other.lan")[0], 403)
        port = self.start(allowed_hosts=["*"])
        self.assertEqual(request(port, "GET", "/", host="anything.example")[0], 200)

    def test_api_still_needs_the_token(self):
        port = self.start()
        self.assertEqual(request(port, "GET", "/v1/status")[0], 401)
        status, _, body = request(port, "GET", "/v1/downloads", headers={"Authorization": f"Bearer {TOKEN}"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["items"][0]["id"], "a1")

    def test_same_origin_browser_post_is_accepted_cross_origin_is_not(self):
        port = self.start()
        auth = {"Authorization": f"Bearer {TOKEN}"}
        same = request(port, "POST", "/v1/queue/pause", headers={**auth, "Origin": f"http://127.0.0.1:{port}"})
        self.assertNotEqual(same[0], 403)
        cross = request(port, "POST", "/v1/queue/pause", headers={**auth, "Origin": "http://evil.example"})
        self.assertEqual(cross[0], 403)

    def test_other_paths_stay_404(self):
        port = self.start()
        self.assertEqual(request(port, "GET", "/etc/passwd")[0], 404)


if __name__ == "__main__":
    unittest.main()
