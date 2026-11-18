"""Local REST API + MCP bridge (Qt-free: a fake manager stands in for the app)."""
import _qt_test_setup
_qt_test_setup.install_quiet_qt_handler()   # quiet Qt messages; imports also put src/ and src/ui on sys.path
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from core.integration import ApiBackend, ApiServer, ApiService, load_or_create_token
from core import integration as mcp_server


class FakeManager:
    def __init__(self):
        self.queue_items = {"item1": {"status": "Queued", "title": "A", "url": "https://x.test/a", "secret": object()},
                            "item2": {"status": "Failed", "title": "B", "url": "https://x.test/b", "error": "boom"}}
        self.queue_paused = False
        self.calls = []

    def summary_counts(self): return {"active": 0, "queued": 1, "paused": 0, "done": 0, "failed": 1}
    def get_item(self, i): return self.queue_items.get(i)
    def pause_item(self, i): self.calls.append(("pause", i)); self.queue_items[i]["status"] = "Paused"
    def resume_item(self, i): self.calls.append(("resume", i))
    def cancel_item(self, i): self.calls.append(("cancel", i))
    def retry_item(self, i): self.calls.append(("retry", i))
    def remove_item(self, i): self.calls.append(("remove", i)); return self.queue_items.pop(i)
    def pause_all(self): self.calls.append("pause_all"); return 1
    def resume_all(self): return 2
    def cancel_all(self): return (3, 0)
    def retry_all_failed(self): return 1


class FakeBackend(ApiBackend):
    version = "9.9"

    def __init__(self):
        self.mgr = FakeManager()
        self.added = []

    def manager(self): return self.mgr

    def add_urls(self, urls, folder, sha256="", mirrors=None):
        self.added.append((urls, folder, sha256) if sha256 else (urls, folder))
        self.mirrors = mirrors
        ids = []
        for u in urls:
            iid = f"item{len(self.mgr.queue_items) + 1}"
            self.mgr.queue_items[iid] = {"status": "Queued", "title": u, "url": u}
            ids.append(iid)
        return ids

    def history(self, query, limit): return [{"title": f"hit {query}", "limit": limit}]


TOKEN = "t" * 32
GOOD = {"host": "127.0.0.1:8765", "authorization": f"Bearer {TOKEN}"}


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.b = FakeBackend()
        self.s = ApiService(self.b, TOKEN)

    def call(self, method, path, body=None, headers=None):
        return self.s.handle(method, path, headers or GOOD, json.dumps(body).encode() if body is not None else b"")

    def test_auth_required_but_not_for_health(self):
        self.assertEqual(self.call("GET", "/v1/status", headers={"host": "127.0.0.1"})[0], 401)
        self.assertEqual(self.call("GET", "/v1/status", headers={"host": "127.0.0.1", "authorization": "Bearer nope"})[0], 401)
        self.assertEqual(self.call("GET", "/v1/health", headers={"host": "localhost:1"})[0], 200)
        code, data = self.call("GET", "/v1/status")
        self.assertEqual((code, data["version"], data["counts"]["failed"]), (200, "9.9", 1))

    def test_rebinding_and_cross_origin_are_refused(self):
        self.assertEqual(self.call("GET", "/v1/status", headers={**GOOD, "host": "evil.example"})[0], 403)
        self.assertEqual(self.call("GET", "/v1/status", headers={**GOOD, "origin": "https://evil.example"})[0], 403)
        self.s.allowed_origins.add("chrome-extension://abc")
        self.assertEqual(self.call("GET", "/v1/status", headers={**GOOD, "origin": "chrome-extension://abc"})[0], 200)
        self.assertEqual(self.call("GET", "/v1/status", headers={**GOOD, "host": "[::1]:80"})[0], 200)

    def test_list_filter_and_only_plain_fields_are_exposed(self):
        _c, d = self.call("GET", "/v1/downloads")
        self.assertEqual(len(d["items"]), 2)
        self.assertNotIn("secret", d["items"][0])
        _c, d = self.call("GET", "/v1/downloads?status=failed")
        self.assertEqual([i["id"] for i in d["items"]], ["item2"])

    def test_add_validates_links(self):
        code, d = self.call("POST", "/v1/downloads", {"urls": ["https://example.com/v", "javascript:alert(1)"]})
        self.assertEqual(code, 200)
        self.assertEqual(d["items"][0]["status"], "Queued")
        self.assertEqual(d["items"][1]["status"], "Rejected")
        self.assertEqual(self.b.added[0][0], ["https://example.com/v"])
        self.assertEqual(self.call("POST", "/v1/downloads", {"urls": ["file:///etc/passwd"]})[0], 400)
        self.assertEqual(self.call("POST", "/v1/downloads", {"urls": []})[0], 400)
        self.assertEqual(self.call("POST", "/v1/downloads", {"urls": ["https://a.test"] * 201})[0], 400)
        self.assertEqual(self.s.handle("POST", "/v1/downloads", GOOD, b"not json")[0], 400)

    def test_public_item_says_whether_it_is_a_file_or_a_media_download(self):
        from core.integration import public_item
        self.assertEqual(public_item("1", {"status": "Queued", "options": {"_job_kind": "direct"}})["kind"], "file")
        self.assertEqual(public_item("2", {"status": "Queued", "options": {}})["kind"], "media")
        self.assertNotIn("options", public_item("3", {"options": {"proxy": "http://secret"}}))

    def test_add_accepts_a_sha256_for_one_link_only(self):
        digest = "ab" * 32
        code, _ = self.call("POST", "/v1/downloads", {"url": "https://example.com/f.bin", "sha256": digest.upper()})
        self.assertEqual(code, 200)
        self.assertEqual(self.b.added[-1], (["https://example.com/f.bin"], None, digest))
        self.assertEqual(self.call("POST", "/v1/downloads", {"url": "https://example.com/f.bin", "sha256": "xyz"})[0], 400)
        self.assertEqual(self.call("POST", "/v1/downloads", {"urls": ["https://a.test/1", "https://a.test/2"], "sha256": digest})[0], 400)

    def test_add_accepts_mirrors_for_one_link_only(self):
        url = "https://example.com/f.bin"
        code, _ = self.call("POST", "/v1/downloads", {"url": url, "mirrors": ["https://m.test/f.bin"]})
        self.assertEqual(code, 200)
        self.assertEqual(self.b.mirrors, ["https://m.test/f.bin"])
        self.assertEqual(self.call("POST", "/v1/downloads", {"url": url, "mirrors": ["ftp://x"]})[0], 400)
        self.assertEqual(self.call("POST", "/v1/downloads", {"url": url, "mirrors": "https://m.test"})[0], 400)
        self.assertEqual(self.call("POST", "/v1/downloads", {"urls": [url, url + "2"], "mirrors": ["https://m.test/f"]})[0], 400)

    def test_item_and_queue_actions(self):
        self.assertEqual(self.call("POST", "/v1/downloads/item1/pause")[1]["status"], "Paused")
        self.call("POST", "/v1/downloads/item2/retry")
        self.assertIn(("retry", "item2"), self.b.mgr.calls)
        self.assertEqual(self.call("DELETE", "/v1/downloads/item1")[1], {"removed": "item1"})
        self.assertEqual(self.call("GET", "/v1/downloads/item1")[0], 404)
        self.assertEqual(self.call("POST", "/v1/queue/pause")[1], {"affected": 1})
        self.assertEqual(self.call("POST", "/v1/queue/cancel")[1], {"affected": 3})
        self.assertEqual(self.call("POST", "/v1/nonsense")[0], 404)
        self.assertEqual(self.call("GET", "/other")[0], 404)

    def test_history(self):
        _c, d = self.call("GET", "/v1/history?q=cats&limit=5")
        self.assertEqual(d["entries"], [{"title": "hit cats", "limit": 5}])
        self.assertEqual(self.call("GET", "/v1/history?limit=x")[0], 400)

    def test_token_file_is_created_and_reused(self):
        p = os.path.join(tempfile.mkdtemp(), "sub", "tok")
        a = load_or_create_token(__import__("pathlib").Path(p))
        self.assertGreaterEqual(len(a), 32)
        self.assertEqual(load_or_create_token(__import__("pathlib").Path(p)), a)


class SocketTests(unittest.TestCase):
    def test_real_server_round_trip_and_mcp_bridge(self):
        backend = FakeBackend()
        server = ApiServer(ApiService(backend, TOKEN), port=0)
        port = server.start()
        self.addCleanup(server.stop)
        base = f"http://127.0.0.1:{port}"

        def get(path, token=TOKEN):
            req = urllib.request.Request(base + path, headers={"Authorization": f"Bearer {token}"})
            with urllib.request.urlopen(req, timeout=5) as r:
                return json.loads(r.read())
        self.assertEqual(get("/v1/status")["version"], "9.9")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            get("/v1/status", "wrong")
        self.assertEqual(ctx.exception.code, 401)
        ctx.exception.close()

        api = mcp_server.ApiClient(base, TOKEN)
        init = mcp_server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, api)
        self.assertEqual(init["result"]["serverInfo"]["name"], "media-downloader-ultra")
        self.assertIsNone(mcp_server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}, api))
        tools = mcp_server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, api)["result"]["tools"]
        self.assertIn("add_downloads", {t["name"] for t in tools})
        out = mcp_server.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                         "params": {"name": "add_downloads", "arguments": {"urls": ["https://example.com/q"]}}}, api)
        self.assertFalse(out["result"]["isError"])
        self.assertIn("Queued", out["result"]["content"][0]["text"])
        out = mcp_server.handle_message({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                                         "params": {"name": "get_download", "arguments": {"id": "nope"}}}, api)
        self.assertTrue(out["result"]["isError"])
        bad = mcp_server.ApiClient(base, "wrong")
        out = mcp_server.handle_message({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                                         "params": {"name": "queue_status", "arguments": {}}}, bad)
        self.assertTrue(out["result"]["isError"])
        self.assertEqual(mcp_server.handle_message({"jsonrpc": "2.0", "id": 6, "method": "bogus"}, api)["error"]["code"], -32601)

    def test_stdio_loop_and_unreachable_app(self):
        stdin = io.StringIO('{"jsonrpc":"2.0","id":1,"method":"ping"}\nnot json\n')
        stdout = io.StringIO()
        os.environ["MDU_API_URL"] = "http://127.0.0.1:1"
        os.environ["MDU_API_TOKEN"] = "x"
        self.addCleanup(lambda: (os.environ.pop("MDU_API_URL", None), os.environ.pop("MDU_API_TOKEN", None)))
        mcp_server.mcp_main(stdin, stdout)
        lines = [json.loads(x) for x in stdout.getvalue().splitlines()]
        self.assertEqual(lines[0]["result"], {})
        self.assertEqual(lines[1]["error"]["code"], -32700)
        out = mcp_server.handle_message({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                         "params": {"name": "queue_status", "arguments": {}}}, mcp_server.ApiClient("http://127.0.0.1:1", "x"))
        self.assertIn("not reachable", out["result"]["content"][0]["text"])


class GuiThreadTests(unittest.TestCase):
    def test_invoker_runs_worker_calls_on_the_gui_thread(self):
        import threading
        import time
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        sys.path[:0] = [os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "ui")]
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        from tools import GuiInvoker
        inv = GuiInvoker()
        out = []
        t = threading.Thread(target=lambda: out.append(inv(lambda: threading.current_thread() is threading.main_thread())))
        t.start()
        end = time.time() + 5
        while t.is_alive() and time.time() < end:
            app.processEvents()
            time.sleep(0.01)
        self.assertEqual(out, [True])


if __name__ == "__main__":
    unittest.main()
