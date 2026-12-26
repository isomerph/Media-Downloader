"""Site grabber projects through the Local API, the MCP tools and `--ctl`."""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _testkit  # noqa: F401
import core.base as base
from core.net import grabber as G
from core.net import grabber_projects as GP
from core.system import integration as mcp
from core.system.integration import ApiService
from test_integration import GOOD, TOKEN, FakeBackend


class GrabApiTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        patcher = patch.object(base, "HISTORY_PATH", self.dir / "h.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.service = ApiService(FakeBackend(), TOKEN)
        self.project = GP.create_project("Docs", "https://example.com/d/", {"workers": 2})
        GP.save_results(
            self.project.id,
            [
                G.GrabbedLink("https://example.com/d/a.zip", "a", "archive", ".zip"),
                G.GrabbedLink("https://example.com/d/b.mp4", "b", "video", ".mp4"),
            ],
        )

    def call(self, method, path, headers=None, body=b""):
        return self.service.handle(method, "/v1" + path, headers or GOOD, body)

    def test_list_and_get(self):
        status, body = self.call("GET", "/grab/projects")
        self.assertEqual(status, 200)
        self.assertEqual(body["projects"][0]["name"], "Docs")
        self.assertEqual(body["projects"][0]["settings"]["workers"], 2)
        status, body = self.call("GET", f"/grab/projects/{self.project.id}?kind=video")
        self.assertEqual((status, body["total"], [l["name"] for l in body["links"]]), (200, 2, ["b.mp4"]))

    def test_unknown_project_is_404(self):
        self.assertEqual(self.call("GET", "/grab/projects/999")[0], 404)
        self.assertEqual(self.call("POST", "/grab/projects/999/run", body=b"{}")[0], 404)

    def test_run_rescans_and_reports(self):
        found = [G.GrabbedLink("https://example.com/d/c.zip", "c", "archive", ".zip")]
        with patch.object(G, "crawl_site", return_value=(found, G.CrawlReport(pages_read=3))):
            status, body = self.call("POST", f"/grab/projects/{self.project.id}/run", body=b"{}")
        self.assertEqual(status, 200)
        self.assertEqual((body["found"], body["new"], body["gone"], body["pages_read"]), (1, 1, 2, 3))
        self.assertTrue(body["saved"])

    def test_unreadable_site_is_502(self):
        with patch.object(G, "crawl_site", side_effect=G.GrabError("boom")):
            status, body = self.call("POST", f"/grab/projects/{self.project.id}/run", body=b"{}")
        self.assertEqual(status, 502)
        self.assertIn("boom", body["error"])

    def test_needs_the_token_and_refuses_the_extension_client(self):
        self.assertEqual(self.call("GET", "/grab/projects", {"host": GOOD["host"]})[0], 401)
        ext = {**GOOD, "x-mdu-client": "extension"}
        self.assertEqual(self.call("GET", "/grab/projects", ext)[0], 403)
        self.assertEqual(self.call("POST", f"/grab/projects/{self.project.id}/run", ext, b"{}")[0], 403)

    def test_mcp_tools_call_the_routes(self):
        calls = []

        class Api:
            def request(self, method, path, body=None, timeout=None):
                calls.append((method, path))
                return {}

        mcp.call_tool(Api(), "list_grab_projects", {})
        mcp.call_tool(Api(), "get_grab_project", {"id": 4, "kind": "video", "limit": 5})
        mcp.call_tool(Api(), "run_grab_project", {"id": 4})
        self.assertEqual(
            calls,
            [
                ("GET", "/grab/projects"),
                ("GET", "/grab/projects/4?kind=video&limit=5"),
                ("POST", "/grab/projects/4/run"),
            ],
        )
        with self.assertRaises(RuntimeError):
            mcp.call_tool(Api(), "get_grab_project", {"id": "x"})
        names = {t["name"] for t in mcp.TOOLS}
        self.assertTrue({"list_grab_projects", "get_grab_project", "run_grab_project"} <= names)


class GrabAuthTests(unittest.TestCase):
    def test_401_becomes_auth_required_with_the_host(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Basic realm="x"')
                self.end_headers()

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        with self.assertRaises(G.GrabAuthRequired) as ctx:
            G.grab_page(f"http://127.0.0.1:{httpd.server_address[1]}/")
        self.assertEqual(ctx.exception.host, "127.0.0.1")


if __name__ == "__main__":
    unittest.main()
