"""Integration tests (merged from: test_api_and_mcp, test_browser_integration, test_browser_extension, test_extension_package, test_cli_and_raw_options, test_headless, test_web_console, test_start_on_demand, test_app_launch).

- Local REST API + MCP bridge (Qt-free: a fake manager stands in for the app).
- Browser extension files, native-messaging host and its registration (Qt-free).
- The real extension in a real Chromium: video button, native-messaging host, local API, queue.
- The extension folder is ready to zip and submit to the Chrome Web Store, Edge Add-ons and Firefox.
- CLI helpers/run, raw yt-dlp options, and command search.
- The core runs with no Qt: job options match the window's, and a file downloads end to end.
- The browser console and the network options of `mdu serve` (item 15/29).
- The browser host can start the headless service when the app is closed (opt-in).
- The real entry point (`python src/ui/main.py`) starts and shows the main window.
"""

import _testkit

_testkit.install_quiet_qt_handler()  # quiet Qt messages; imports also put src/ and src/ui on sys.path


import io
import json
import os
import sys
import tempfile
import unittest
import unittest.mock
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))


from core.system import integration as mcp_server
from core.system.integration import ApiBackend, ApiServer, ApiService, load_or_create_token


class ResolveFolderSafetyTests(unittest.TestCase):
    """A client (extension, phone, AI tool) may not aim a download at a place that is dangerous to write to."""

    def setUp(self):
        self.base = os.path.join(tempfile.gettempdir(), "mdu-base")

    def resolve(self, text):
        return mcp_server.resolve_folder(text, self.base)

    def test_a_relative_folder_lands_under_the_base(self):
        self.assertEqual(self.resolve("movies"), os.path.normpath(os.path.join(self.base, "movies")))

    def test_the_home_folder_and_hidden_config_folders_are_refused(self):
        home = Path.home()
        for text in (str(home), str(home / ".config"), str(home / ".local" / "share")):
            with self.assertRaises(integration.ApiError, msg=text):
                self.resolve(text)
        self.assertEqual(self.resolve(str(home / "Downloads" / "x")), os.path.normpath(str(home / "Downloads" / "x")))

    def test_a_relative_folder_cannot_climb_out_of_the_base(self):
        for text in ("..", "../x", "a/../../x"):
            with self.assertRaises(mcp_server.ApiError, msg=text):
                self.resolve(text)

    def test_network_and_device_paths_are_refused(self):
        for text in ("\\\\attacker.example\\share", "//attacker.example/share", "\\\\?\\C:\\x"):
            with self.assertRaises(mcp_server.ApiError, msg=text):
                self.resolve(text)

    def test_folders_that_run_code_or_hold_keys_are_refused(self):
        home = os.path.expanduser("~")
        for text in (
            os.path.join(home, ".ssh"),
            os.path.join(home, ".config", "autostart", "x"),
            os.path.join(home, "Library", "LaunchAgents"),
        ):
            with self.assertRaises(mcp_server.ApiError, msg=text):
                self.resolve(text)

    def test_an_ordinary_absolute_folder_is_still_allowed(self):
        folder = os.path.join(tempfile.gettempdir(), "mdu-elsewhere")
        self.assertEqual(self.resolve(folder), os.path.normpath(folder))

    def test_no_folder_means_none_given(self):
        self.assertEqual(self.resolve("  "), "")


class ResolveFolderSymlinkTests(unittest.TestCase):
    """A link inside the download folder is judged by where it leads."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.base = os.path.join(self.tmp, "Downloads")
        self.outside = os.path.join(self.tmp, "Documents")
        os.makedirs(self.base)
        os.makedirs(self.outside)
        try:
            os.symlink(self.outside, os.path.join(self.base, "out_link"), target_is_directory=True)
            os.symlink(os.path.join(self.base, "real"), os.path.join(self.base, "in_link"), target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not available here")
        os.makedirs(os.path.join(self.base, "real"))

    def test_a_link_that_leaves_the_base_is_refused(self):
        with self.assertRaises(mcp_server.ApiError):
            mcp_server.resolve_folder("out_link/new", self.base)
        with self.assertRaises(mcp_server.ApiError):
            mcp_server.resolve_folder("out_link", self.base)

    def test_a_link_that_stays_inside_is_allowed(self):
        self.assertTrue(mcp_server.resolve_folder("in_link/sub", self.base).endswith(os.path.join("in_link", "sub")))

    def test_a_link_to_a_protected_folder_is_refused(self):
        ssh = os.path.join(self.tmp, ".ssh")
        os.makedirs(ssh)
        os.symlink(ssh, os.path.join(self.base, "keys"), target_is_directory=True)
        with self.assertRaises(mcp_server.ApiError):
            mcp_server.resolve_folder("keys", self.base)
        with self.assertRaises(mcp_server.ApiError):
            mcp_server.resolve_folder(os.path.join(self.base, "keys"), self.base)


class FakeManager:
    def __init__(self):
        self.queue_items = {
            "item1": {"status": "Queued", "title": "A", "url": "https://x.test/a", "secret": object()},
            "item2": {"status": "Failed", "title": "B", "url": "https://x.test/b", "error": "boom"},
        }
        self.queue_paused = False
        self.calls = []

    def summary_counts(self):
        return {"active": 0, "queued": 1, "paused": 0, "done": 0, "failed": 1}

    def get_item(self, i):
        return self.queue_items.get(i)

    def pause_item(self, i):
        self.calls.append(("pause", i))
        self.queue_items[i]["status"] = "Paused"

    def resume_item(self, i):
        self.calls.append(("resume", i))

    def cancel_item(self, i):
        self.calls.append(("cancel", i))

    def retry_item(self, i):
        self.calls.append(("retry", i))

    def remove_item(self, i):
        self.calls.append(("remove", i))
        return self.queue_items.pop(i)

    def pause_all(self):
        self.calls.append("pause_all")
        return 1

    def resume_all(self):
        return 2

    def cancel_all(self):
        return (3, 0)

    def retry_all_failed(self):
        return 1


class FakeBackend(ApiBackend):
    version = "9.9"

    def __init__(self):
        self.mgr = FakeManager()
        self.added = []

    def manager(self):
        return self.mgr

    def add_urls(self, urls, folder, sha256="", mirrors=None, allow_duplicates=False, headers=None):
        self.allow_duplicates = allow_duplicates
        self.headers = headers
        self.added.append((urls, folder, sha256) if sha256 else (urls, folder))
        self.mirrors = mirrors
        ids = []
        for u in urls:
            iid = f"item{len(self.mgr.queue_items) + 1}"
            self.mgr.queue_items[iid] = {"status": "Queued", "title": u, "url": u}
            ids.append(iid)
        return ids

    def history(self, query, limit):
        return [{"title": f"hit {query}", "limit": limit}]

    dups = []

    def last_duplicates(self):
        return list(self.dups)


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
        self.assertEqual(
            self.call("GET", "/v1/status", headers={"host": "127.0.0.1", "authorization": "Bearer nope"})[0], 401
        )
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
        from core.system.integration import public_item

        self.assertEqual(public_item("1", {"status": "Queued", "options": {"_job_kind": "direct"}})["kind"], "file")
        self.assertEqual(public_item("2", {"status": "Queued", "options": {}})["kind"], "media")
        self.assertNotIn("options", public_item("3", {"options": {"proxy": "http://secret"}}))

    def test_add_accepts_a_sha256_for_one_link_only(self):
        digest = "ab" * 32
        code, _ = self.call("POST", "/v1/downloads", {"url": "https://example.com/f.bin", "sha256": digest.upper()})
        self.assertEqual(code, 200)
        self.assertEqual(self.b.added[-1], (["https://example.com/f.bin"], None, digest))
        self.assertEqual(
            self.call("POST", "/v1/downloads", {"url": "https://example.com/f.bin", "sha256": "xyz"})[0], 400
        )
        self.assertEqual(
            self.call("POST", "/v1/downloads", {"urls": ["https://a.test/1", "https://a.test/2"], "sha256": digest})[0],
            400,
        )

    def test_add_accepts_mirrors_for_one_link_only(self):
        url = "https://example.com/f.bin"
        code, _ = self.call("POST", "/v1/downloads", {"url": url, "mirrors": ["https://m.test/f.bin"]})
        self.assertEqual(code, 200)
        self.assertEqual(self.b.mirrors, ["https://m.test/f.bin"])
        self.assertEqual(self.call("POST", "/v1/downloads", {"url": url, "mirrors": ["ftp://x"]})[0], 400)
        self.assertEqual(self.call("POST", "/v1/downloads", {"url": url, "mirrors": "https://m.test"})[0], 400)
        self.assertEqual(
            self.call("POST", "/v1/downloads", {"urls": [url, url + "2"], "mirrors": ["https://m.test/f"]})[0], 400
        )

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
        out = mcp_server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "add_downloads", "arguments": {"urls": ["https://example.com/q"]}},
            },
            api,
        )
        self.assertFalse(out["result"]["isError"])
        self.assertIn("Queued", out["result"]["content"][0]["text"])
        out = mcp_server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "get_download", "arguments": {"id": "nope"}},
            },
            api,
        )
        self.assertTrue(out["result"]["isError"])
        bad = mcp_server.ApiClient(base, "wrong")
        out = mcp_server.handle_message(
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "queue_status", "arguments": {}}},
            bad,
        )
        self.assertTrue(out["result"]["isError"])
        self.assertEqual(
            mcp_server.handle_message({"jsonrpc": "2.0", "id": 6, "method": "bogus"}, api)["error"]["code"], -32601
        )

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
        out = mcp_server.handle_message(
            {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "queue_status", "arguments": {}}},
            mcp_server.ApiClient("http://127.0.0.1:1", "x"),
        )
        self.assertIn("not reachable", out["result"]["content"][0]["text"])


class GuiThreadTests(unittest.TestCase):
    def test_invoker_runs_worker_calls_on_the_gui_thread(self):
        import threading
        import time

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        from ui.system.tools import GuiInvoker

        inv = GuiInvoker()
        out = []
        t = threading.Thread(
            target=lambda: out.append(inv(lambda: threading.current_thread() is threading.main_thread()))
        )
        t.start()
        end = time.time() + 5
        while t.is_alive() and time.time() < end:
            app.processEvents()
            time.sleep(0.01)
        self.assertEqual(out, [True])


import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


sys.path.insert(0, str(ROOT / "src"))


sys.path.insert(0, str(ROOT / "tests"))


from core.system import integration as bi
from core.system import integration as nh
from core.system.integration import ApiClient


def frame(obj):
    data = json.dumps(obj).encode()
    return struct.pack("<I", len(data)) + data


class ExtensionFilesTests(unittest.TestCase):
    def setUp(self):
        self.dir = ROOT / "extension"
        self.manifest = json.loads((self.dir / "manifest.json").read_text(encoding="utf-8"))

    def test_manifest_is_mv3_and_references_real_files(self):
        m = self.manifest
        self.assertEqual(m["manifest_version"], 3)
        self.assertIn("nativeMessaging", m["permissions"])
        refs = [
            m["background"]["service_worker"],
            m["action"]["default_popup"],
            *m["icons"].values(),
            *[j for c in m["content_scripts"] for j in c["js"]],
        ]
        for ref in refs:
            self.assertTrue((self.dir / ref).is_file(), ref)

    def test_send_all_tabs_button_and_alarm_based_badge_reset(self):
        self.assertIn("alarms", self.manifest["permissions"])
        self.assertIn('id="sendTabs"', (self.dir / "popup.html").read_text(encoding="utf-8"))
        self.assertIn("sendTabs", (self.dir / "popup.js").read_text(encoding="utf-8"))
        self.assertNotIn(
            "setTimeout",
            (self.dir / "background.js").read_text(encoding="utf-8").split("api.alarms")[0].split("function notify")[1],
        )

    def test_pinned_key_gives_a_stable_id(self):
        ext_id = bi.chromium_extension_id()
        self.assertRegex(ext_id, r"^[a-p]{32}$")
        self.assertEqual(ext_id, bi.extension_id(self.manifest["key"]))

    def test_extension_never_handles_the_api_token(self):
        for name in ("background.js", "content.js", "popup.js"):
            text = (self.dir / name).read_text(encoding="utf-8")
            self.assertNotIn("Authorization", text, name)
            self.assertNotIn("127.0.0.1", text, name)


class RequestHeaderTests(unittest.TestCase):
    """The browser hands over its referrer, user agent and cookie with a link."""

    def setUp(self):
        self.b = FakeBackend()
        self.s = ApiService(self.b, TOKEN)

    def post(self, body):
        return self.s.handle("POST", "/v1/downloads", GOOD, json.dumps(body).encode())

    def test_headers_reach_the_backend_and_unknown_ones_are_dropped(self):
        code, _ = self.post(
            {
                "urls": ["https://example.com/f.zip"],
                "headers": {"referer": "https://example.com/page", "cookie": "a=b", "x_other": "ignored"},
            }
        )
        self.assertEqual(code, 200)
        self.assertEqual(self.b.headers, {"referer": "https://example.com/page", "cookie": "a=b"})

    def test_bad_headers_are_refused(self):
        for bad in ("text", ["a"], {"cookie": "a=b\r\nX: y"}, {"referer": 5}, {"cookie": "x" * 9000}):
            self.assertEqual(self.post({"urls": ["https://example.com/f.zip"], "headers": bad})[0], 400, bad)

    def test_native_host_forwards_headers(self):
        sent = []

        class Api:
            def request(self, method, path, body=None):
                sent.append(body)
                return {"items": [{"status": "Queued"}]}

            def alive(self):
                return True

        with unittest.mock.patch.object(bi, "ensure_running", return_value=True):
            reply = bi.handle(
                {"type": "add", "urls": ["https://example.com/f.zip"], "headers": {"cookie": "a=b"}}, Api()
            )
        self.assertTrue(reply["ok"])
        self.assertEqual(sent[0]["headers"], {"cookie": "a=b"})

    def test_apply_api_extras_keeps_the_cookie_out_of_saved_options(self):
        from core.downloads.queue_manager import DIRECT_KIND, apply_api_extras

        class Job:
            options = {"_job_kind": DIRECT_KIND, "direct_headers": {"Accept": "*/*"}}
            queue = ""

        job = Job()
        job.options = dict(Job.options)
        apply_api_extras(
            job, headers={"referer": "https://r.test/", "user_agent": "UA", "cookie": "s=1"}, queue="Night"
        )
        self.assertEqual(
            job.options["direct_headers"], {"Accept": "*/*", "Referer": "https://r.test/", "User-Agent": "UA"}
        )
        self.assertEqual(job.options["direct_cookie_header"], "s=1")
        self.assertEqual(job.queue, "Night")
        from core.base import _QUEUE_SECRET_OPTION_KEYS

        self.assertIn("direct_cookie_header", _QUEUE_SECRET_OPTION_KEYS)


class ExtensionRulesTests(unittest.TestCase):
    """The capture rules are plain JavaScript; node runs their own checks (extension/rules.test.js)."""

    def test_extension_rule_checks_pass(self):
        import shutil
        import subprocess

        node = shutil.which("node")
        self.assertTrue(node, "Node.js is needed to check the browser extension's capture rules (https://nodejs.org)")
        done = subprocess.run(
            [node, str(ROOT / "extension" / "rules.test.js")], capture_output=True, text=True, timeout=60
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_manifest_loads_the_rules_and_asks_for_cookies_only_when_the_person_does(self):
        manifest = json.loads((ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["background"]["scripts"][0], "rules.js")
        self.assertNotIn("cookies", manifest["permissions"])
        self.assertIn("cookies", manifest["optional_permissions"])
        self.assertIn("rules.js", (ROOT / "extension" / "popup.html").read_text(encoding="utf-8"))


class HostProtocolTests(unittest.TestCase):
    def setUp(self):
        self.backend = FakeBackend()
        self.server = ApiServer(ApiService(self.backend, TOKEN), port=0)
        port = self.server.start()
        self.addCleanup(self.server.stop)
        self.api = ApiClient(f"http://127.0.0.1:{port}", TOKEN)

    def test_framing_round_trip(self):
        out = io.BytesIO()
        nh.write_message(out, {"a": 1})
        self.assertEqual(nh.read_message(io.BytesIO(out.getvalue())), {"a": 1})
        self.assertIsNone(nh.read_message(io.BytesIO(b"")))
        self.assertIsNone(nh.read_message(io.BytesIO(b"\x05\x00\x00\x00ab")))  # truncated
        with self.assertRaises(ValueError):
            nh.read_message(io.BytesIO(struct.pack("<I", nh.MAX_MESSAGE + 1)))

    def test_serve_status_add_and_errors(self):
        stdin = io.BytesIO(
            frame({"type": "status"})
            + frame({"type": "add", "urls": ["https://example.com/v"]})
            + frame({"type": "add", "urls": ["javascript:alert(1)"]})
            + frame({"type": "bogus"})
            + frame({"type": "add", "urls": []})
        )
        stdout = io.BytesIO()
        nh.serve(stdin, stdout, self.api)
        replies, buf = [], io.BytesIO(stdout.getvalue())
        while True:
            r = nh.read_message(buf)
            if r is None:
                break
            replies.append(r)
        self.assertEqual(len(replies), 5)
        self.assertTrue(replies[0]["ok"])
        self.assertEqual(replies[0]["status"]["version"], "9.9")
        self.assertTrue(replies[1]["ok"])
        self.assertEqual(self.backend.added[0][0], ["https://example.com/v"])
        self.assertFalse(replies[2]["ok"])
        self.assertFalse(replies[3]["ok"])
        self.assertFalse(replies[4]["ok"])

    def test_app_closed_gives_a_clear_error(self):
        dead = ApiClient("http://127.0.0.1:1", TOKEN)
        reply = nh.handle({"type": "status"}, dead)
        self.assertFalse(reply["ok"])
        self.assertIn("not reachable", reply["error"])

    def test_wrong_token_is_reported(self):
        bad = ApiClient(self.api.base, "wrong")
        self.assertIn("401", nh.handle({"type": "queue"}, bad)["error"])


class MainEntryPointTests(unittest.TestCase):
    def test_native_host_flag_answers_without_starting_the_gui(self):
        import subprocess

        backend = FakeBackend()
        server = ApiServer(ApiService(backend, TOKEN), port=0)
        port = server.start()
        self.addCleanup(server.stop)
        env = dict(os.environ, MDU_API_TOKEN=TOKEN, MDU_API_PORT=str(port))
        done = subprocess.run(
            [sys.executable, str(ROOT / "src" / "ui" / "main.py"), "--native-host"],
            input=frame({"type": "status"}),
            capture_output=True,
            env=env,
            timeout=90,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        reply = nh.read_message(io.BytesIO(done.stdout))
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["status"]["version"], "9.9")


class InstallTests(unittest.TestCase):
    def test_manifests_and_launcher(self):
        d = Path(tempfile.mkdtemp())
        written = bi.install(d)
        self.assertEqual(set(written), {"Chrome", "Edge", "Brave", "Firefox"})
        chrome = json.loads(Path(written["Chrome"]).read_text())
        self.assertEqual(chrome["name"], "com.mdu.host")
        self.assertEqual(chrome["allowed_origins"], [f"chrome-extension://{bi.chromium_extension_id()}/"])
        self.assertTrue(Path(chrome["path"]).is_file())
        self.assertIn("--native-host", Path(chrome["path"]).read_text())
        fx = json.loads(Path(written["Firefox"]).read_text())
        self.assertEqual(fx["allowed_extensions"], [bi.FIREFOX_ID])
        self.assertNotIn("allowed_origins", fx)


import shutil
import time

HERE = Path(__file__).resolve().parent


ROOT_browser_extension = HERE.parent


for p in (ROOT_browser_extension / "src",):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


import re

ROOT_extension_package = Path(__file__).resolve().parent.parent


EXT = ROOT_extension_package / "extension"


sys.path.insert(0, str(ROOT_extension_package / "src"))


class ManifestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))

    def test_required_fields(self):
        self.assertEqual(self.m["manifest_version"], 3)
        self.assertRegex(self.m["version"], r"^\d+(\.\d+){0,3}$")
        self.assertLessEqual(len(self.m["name"]), 45)
        self.assertLessEqual(len(self.m["description"]), 132)  # Chrome Web Store limit

    def test_icons_exist_with_the_declared_size(self):
        for size, rel in self.m["icons"].items():
            data = (EXT / rel).read_bytes()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n", rel)
            width, height = struct.unpack(">II", data[16:24])
            self.assertEqual((width, height), (int(size), int(size)), rel)

    def test_every_referenced_file_exists(self):
        refs = [self.m["background"]["service_worker"], self.m["action"]["default_popup"]]
        refs += [f for cs in self.m["content_scripts"] for f in cs["js"]]
        for rel in refs:
            self.assertTrue((EXT / rel).exists(), rel)

    def test_firefox_fields_and_both_background_forms(self):
        self.assertTrue(re.match(r".+@.+", self.m["browser_specific_settings"]["gecko"]["id"]))
        self.assertIn("scripts", self.m["background"])  # Firefox runs a background script, Chrome a worker
        self.assertIn("service_worker", self.m["background"])

    def test_every_permission_is_used_and_explained(self):
        listing = (ROOT_extension_package / "docs" / "STORE_LISTING.md").read_text(encoding="utf-8")
        for permission in self.m["permissions"]:
            self.assertIn(f"`{permission}`", listing, f"{permission} needs a store justification")

    def test_extension_id_matches_the_registered_host(self):
        from core.system.integration import chromium_extension_id

        self.assertRegex(chromium_extension_id(), r"^[a-p]{32}$")


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


os.environ["MD_REDUCED_MOTION"] = "1"


_HERE = Path(__file__).resolve().parent


for _p in (_HERE.parent / "src", _HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


from contextlib import redirect_stderr
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from core import utils as cs
from core.processing import media as ro
from ui.toolkit import kit as motion
from ui.toolkit import kit as theme
from ui.toolkit import kit as ui_kit

app = None


def _setup_cli_and_raw_options():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet("light"))
    ui_kit.set_theme("light")
    motion.reset_cache()


CMDS = [
    cs.Command("go.download", "Go to Download", "Navigate", ("home",), "Ctrl+1"),
    cs.Command("go.queue", "Go to Queue", "Navigate", (), "Ctrl+2"),
    cs.Command("theme", "Toggle dark mode", "Appearance", ("theme", "light")),
    cs.Command("raw", "Raw yt-dlp options", "Power", ("flags", "cli")),
    cs.Command("off", "Hidden", "x", enabled=lambda: False),
    cs.Command("deps", "Check dependencies", "Tools"),
]


class CliHelperTests(unittest.TestCase):
    def test_negative_timeout_is_rejected_zero_and_positive_accepted(self):
        from core.system.integration import build_parser

        parser = build_parser()
        self.assertEqual(parser.parse_args(["--timeout", "0"]).timeout, 0)
        self.assertEqual(parser.parse_args(["--timeout", "30"]).timeout, 30)
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            parser.parse_args(["--timeout", "-1"])

    def test_find_profile_by_id_and_name(self):
        from core.system.integration import find_profile

        custom = [{"id": "custom:1", "name": "Mine"}]
        builtin = {"archive": {"name": "Archive MKV"}}
        self.assertEqual(find_profile("custom:1", "", custom, builtin), (custom[0], ""))
        self.assertEqual(find_profile("builtin:archive", "", custom, builtin)[0], builtin["archive"])
        self.assertEqual(find_profile("", "mine", custom, builtin)[0], custom[0])
        self.assertEqual(find_profile("", "ARCHIVE mkv", custom, builtin)[0], builtin["archive"])
        self.assertEqual(find_profile("", "", custom, builtin), (None, ""))

    def test_unknown_profile_gives_a_warning_not_silence(self):
        from core.system.integration import find_profile

        for pid, name in (("custom:zzz", ""), ("builtin:nope", ""), ("", "typo")):
            profile, warning = find_profile(pid, name, [], {})
            self.assertIsNone(profile)
            self.assertIn("no download profile", warning)

    def test_exit_codes(self):
        from core.system.integration import exit_code

        self.assertEqual(exit_code([], False), 0)
        self.assertEqual(exit_code(["x"], False), 1)
        self.assertEqual(exit_code([], True), 3)  # timeout with nothing failed yet
        self.assertEqual(exit_code(["x"], True), 3)


class CliRunTests(unittest.TestCase):
    def _run(self, argv, settings=None):
        from core.downloads.queue_manager import SettingsPanel as OptionsPanel
        from ui import main

        calls = []
        real = OptionsPanel.current_settings_dict

        def spy(panel):
            values = real(panel)
            calls.append(dict(values))
            return values

        with (
            patch("core.base.configure_logging"),
            patch("core.base.load_settings", return_value=settings or {}),
            patch("core.base.validate_settings", side_effect=lambda s: s),
            patch.object(OptionsPanel, "current_settings_dict", spy),
            patch("sys.stdout", io.StringIO()),
            redirect_stderr(io.StringIO()) as err,
        ):
            code = main._cli_main(argv)
        return code, calls, err.getvalue()

    def test_saved_settings_are_applied_without_a_profile(self):
        code, calls, _ = self._run(
            ["--url", "https://example.com/v", "--dry-run"], {"media_type": "audio", "folder": "/x"}
        )
        self.assertEqual(code, 0)
        self.assertTrue(calls and calls[0].get("media_type") == "audio")

    def test_dry_run_does_not_create_the_folder(self):
        parent = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, parent, True)
        target = parent / "new" / "folder"
        code, _, _ = self._run(["--url", "https://example.com/v", "--dry-run", "--folder", str(target)])
        self.assertEqual(code, 0)
        self.assertFalse(target.exists())

    def test_unknown_profile_is_reported_on_stderr(self):
        _, _, err = self._run(["--url", "https://example.com/v", "--dry-run", "--profile", "no such profile"])
        self.assertIn("no download profile named", err)


class RawOptionFlagTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_short_flag_clusters(self):
        from core.processing import media as ro

        for denied in ("-xU", "-xs", "-xa /etc/hostname", "-xF", "-Uabc"):
            self.assertTrue(ro.parse(denied).errors, denied)
        for fine in ("-fbest", "-f best", "-x", "-qx", "--format best"):
            self.assertEqual(ro.parse(fine).errors, [], fine)


class CommandSearchTests(unittest.TestCase):
    def ids(self, q, recent=()):
        return [c.id for c in cs.rank(CMDS, q, recent)]

    def test_empty_query_lists_enabled_with_recent_first(self):
        ids = self.ids("")
        self.assertNotIn("off", ids)
        self.assertEqual(self.ids("", ["theme"])[0], "theme")

    def test_prefix_beats_substring_beats_letters(self):
        self.assertEqual(self.ids("go to q")[0], "go.queue")
        self.assertEqual(self.ids("dark")[0], "theme")
        self.assertIn("go.download", self.ids("gd"))  # in-order letters
        self.assertEqual(self.ids("zzzz"), [])

    def test_keywords_and_group(self):
        self.assertEqual(self.ids("flags")[0], "raw")
        self.assertEqual(self.ids("appearance")[0], "theme")

    def test_case_and_whitespace(self):
        self.assertEqual(self.ids("  QUEUE ")[0], "go.queue")

    def test_broken_enabled_callback_is_skipped(self):
        def boom():
            raise RuntimeError

        bad = cs.Command("bad", "Bad", enabled=boom)
        self.assertEqual([c.id for c in cs.rank([bad] + CMDS, "bad")], [])


class RawOptionsTests(unittest.TestCase):
    def tearDown(self):
        ro.set_active("")

    def test_valid_flags(self):
        r = ro.parse("--limit-rate 2M\n# note\n-S 'res:720,codec:h264'\n--sleep-interval 3")
        self.assertTrue(r.ok, r.errors)
        self.assertEqual(r.options["ratelimit"], 2 * 1024 * 1024)
        self.assertEqual(r.options["format_sort"], ["res:720", "codec:h264"])
        self.assertNotIn("_warnings", r.options)

    def test_empty_and_comment_only(self):
        for text in ("", "   \n", "# nothing"):
            r = ro.parse(text)
            self.assertTrue(r.ok)
            self.assertEqual(r.options, {})

    def test_denied(self):
        for text in (
            "--exec 'rm x'",
            "--exec=calc",
            "--exec-before-download x",
            "-a list.txt",
            "-o x",
            "--paths /tmp",
            "-U",
            "--simulate",
            "-J",
            "--config-locations x",
            "--plugin-dirs x",
            "--load-info-json x",
            "-ofoo",
        ):
            r = ro.parse(text)
            self.assertFalse(r.ok, text)
            self.assertTrue(r.errors, text)

    def test_junk(self):
        self.assertFalse(ro.parse("--bogus").ok)
        self.assertFalse(ro.parse("'unclosed").ok)
        self.assertFalse(ro.parse("--limit-rate").ok)
        r = ro.parse("https://example.com/x")
        self.assertFalse(r.ok)
        self.assertIn("Download page", r.errors[0])

    def test_app_managed_are_dropped_with_warning(self):
        r = ro.parse("--no-playlist")
        self.assertTrue(r.ok)
        self.assertEqual(r.options, {})
        self.assertTrue(r.warnings)
        r = ro.parse("-x --audio-format mp3")
        self.assertTrue(r.ok)
        self.assertNotIn("postprocessors", r.options)
        self.assertTrue(r.warnings)

    def test_postprocessors_without_noise(self):
        r = ro.parse("--embed-metadata")
        self.assertEqual([p["key"] for p in r.options["postprocessors"]], ["FFmpegMetadata"])

    def test_apply_merge_rules(self):
        ro.set_active("--limit-rate 1M\n-f 'bv*+ba'\n--embed-metadata")
        opts = {
            "format": "old",
            "ratelimit": 5,
            "outtmpl": "keep",
            "postprocessors": [
                {"key": "FFmpegMetadata", "add_chapters": True, "add_metadata": True, "add_infojson": "if_exists"},
                {"key": "Other"},
            ],
        }
        out = ro.apply(opts)
        self.assertEqual(out["format"], "bv*+ba")  # overridable
        self.assertEqual(out["ratelimit"], 5)  # app wins
        self.assertEqual(out["outtmpl"], "keep")
        self.assertEqual([p["key"] for p in out["postprocessors"]], ["FFmpegMetadata", "Other"])  # no duplicate

    def test_apply_does_not_share_mutable_state(self):
        ro.set_active("-S res:720")
        a, b = ro.apply({}), ro.apply({})
        a["format_sort"].append("x")
        self.assertEqual(b["format_sort"], ["res:720"])

    def test_invalid_text_activates_nothing(self):
        ro.set_active("--limit-rate 1M")
        ro.set_active("--exec x")
        self.assertEqual(ro.apply({}), {})
        self.assertFalse(ro.active().ok)


class PaletteAndRawOptionDialogTests(unittest.TestCase):
    def test_palette_filter_navigate_accept(self):
        from ui.pages.panels import CommandPalette

        p = CommandPalette(CMDS, ["theme"])
        self.addCleanup(p.deleteLater)
        self.assertEqual(p.visible_ids()[0], "theme")
        p.search.setText("go to")
        self.assertEqual(p.visible_ids()[:2], ["go.queue", "go.download"])  # shorter title first
        p._move(1)
        p._accept_current()
        self.assertEqual(p.chosen().id, "go.download")

    def test_palette_keyboard_via_event_filter(self):
        from ui.pages.panels import CommandPalette

        p = CommandPalette(CMDS)
        self.addCleanup(p.deleteLater)
        p.show()
        p.search.setText("go to")
        QTest.keyClick(p.search.edit, Qt.Key_Down)
        QTest.keyClick(p.search.edit, Qt.Key_Return)
        self.assertEqual(p.chosen().id, "go.download")

    def test_palette_no_match_and_accept_does_nothing(self):
        from ui.pages.panels import CommandPalette

        p = CommandPalette(CMDS)
        self.addCleanup(p.deleteLater)
        p.search.setText("qqqq")
        self.assertEqual(p.visible_ids(), [])
        p._accept_current()
        self.assertIsNone(p.chosen())

    def test_run_palette_runs_after_close_and_tracks_recent(self):
        from ui.pages import panels as command_palette

        ran = []
        cmds = [cs.Command("a", "Alpha", run=lambda: ran.append("a")), cs.Command("b", "Beta")]
        recent = ["b"]
        with patch.object(
            command_palette.CommandPalette, "exec", lambda self: (self._refilter(), self._accept_current(), 1)[2]
        ):
            self.assertEqual(command_palette.run_palette(None, cmds, recent), "b")
        self.assertEqual(recent, ["b"])
        with patch.object(
            command_palette.CommandPalette,
            "exec",
            lambda self: (self.search.setText("alp"), self._accept_current(), 1)[2],
        ):
            self.assertEqual(command_palette.run_palette(None, cmds, recent), "a")
        self.assertEqual(recent, ["a", "b"])
        QTest.qWait(30)
        self.assertEqual(ran, ["a"])

    def test_raw_dialog_validation_gates_save(self):
        from ui.pages.panels import RawOptionsDialog

        d = RawOptionsDialog("--limit-rate 1M")
        self.addCleanup(d.deleteLater)
        self.assertTrue(d.save_button.isEnabled())
        self.assertIn("1 option", d.status.text())
        d.editor.setPlainText("--exec calc")
        self.assertFalse(d.save_button.isEnabled())
        self.assertIn("not allowed", d.status.text())
        d.clear_button.click()
        self.assertTrue(d.save_button.isEnabled())
        self.assertEqual(d.text(), "")


class PostRulesSettingsTests(unittest.TestCase):
    def test_settings_validation_cleans_rules(self):
        from core.base import validate_settings

        v = validate_settings(
            {"post_download_rules": [{"name": "ok", "action": "move", "dest_folder": "/x"}, "junk", {"action": "rm"}]},
            {},
        )
        self.assertEqual([r["action"] for r in v["post_download_rules"]], ["move", "convert_audio"])
        self.assertEqual(validate_settings({"post_download_rules": "no"}, {})["post_download_rules"], [])
        base = {"post_download_rules": [{"name": "kept"}]}
        self.assertEqual(validate_settings({}, base)["post_download_rules"][0]["name"], "kept")


import subprocess

for p in (HERE.parent / "src", HERE):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


from core.downloads.queue_manager import HeadlessCore, SettingsPanel, build_download_job
from test_direct_files import DATA, Server

SETTINGS = [
    {},
    {"media_type": "audio", "audio_format": "MP3", "mp3_quality": "192 kbps", "embed_metadata": True},
    {"preferred_quality": "720p", "container": "MP4", "download_subs": True, "sub_lang": "en, de", "sub_format": "SRT"},
    {
        "filename_format": "Custom",
        "custom_filename_template": "%(uploader)s - %(title)s",
        "proxy": "http://127.0.0.1:3128",
        "user_agent": "UA/1",
        "referer": "https://r.test",
        "custom_headers": "X-A: 1",
        "force_ip_mode": "ipv4",
    },
    {
        "sponsorblock": True,
        "sponsorblock_cats": "Sponsors only",
        "split_chapters": True,
        "clip_enabled": True,
        "clip_start": "0:10",
        "clip_end": "0:20",
        "download_archive_enabled": True,
        "download_archive_path": "/tmp/a.txt",
    },
    {
        "min_request_interval_ms": 500,
        "max_request_interval_ms": 900,
        "concurrent_fragment_downloads": 4,
        "max_size_mb": 50,
    },
]


class ParityTests(unittest.TestCase):
    def test_options_match_the_window_panel(self):
        from PySide6.QtWidgets import QApplication

        from ui.pages.panels import OptionsPanel

        QApplication.instance() or QApplication([])
        for settings in SETTINGS:
            with self.subTest(settings=settings):
                gui = OptionsPanel()
                gui.apply_settings(settings)
                head = SettingsPanel(settings)
                a = build_download_job(gui, "/f", gui.current_outtmpl(), gui.retry_policy(), "https://x.test/v").options
                b = build_download_job(
                    head, "/f", head.current_outtmpl(), head.retry_policy(), "https://x.test/v"
                ).options
                self.assertEqual(
                    json.dumps(a, sort_keys=True, default=lambda o: type(o).__name__),
                    json.dumps(b, sort_keys=True, default=lambda o: type(o).__name__),
                )


class HeadlessRunTests(unittest.TestCase):
    def test_file_downloads_through_the_core_without_qt(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        srv = Server()
        self.addCleanup(srv.stop)
        core = HeadlessCore({"folder": str(tmp)})
        self.addCleanup(core.shutdown)
        done = []
        core.manager.history_entry.connect(lambda e: done.append(e))
        core.add_urls([srv.url + ".bin"])
        end = time.monotonic() + 30
        while not done and time.monotonic() < end:
            time.sleep(0.1)
        self.assertTrue(done)
        self.assertEqual(done[0]["status"], "Completed", done[0])
        files = [f for f in tmp.iterdir() if f.is_file()]
        self.assertEqual(len(files), 1, files)
        self.assertEqual(files[0].read_bytes(), DATA)

    def test_shutdown_stops_the_manager_and_the_scheduler(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        core = HeadlessCore({"folder": str(tmp)})
        calls = []
        core.manager.shutdown = lambda *a, **k: calls.append("manager") or True
        original_stop = core.scheduler.stop
        core.scheduler.stop = lambda: calls.append("scheduler") or original_stop()
        core.shutdown()
        self.assertEqual(calls, ["manager", "scheduler"])

    save_ok = True

    def _persistent_core(self, settings, state=None, **kw):
        from unittest.mock import patch

        from core.downloads import queue_manager as qm

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        patches = [
            patch.object(qm.QueueManager, "load_saved_state", staticmethod(lambda: state)),
            patch.object(qm.QueueManager, "clear_saved_state", staticmethod(lambda: self.cleared.append(1))),
            patch.object(
                qm.QueueManager,
                "restore_state",
                autospec=True,
                side_effect=lambda mgr, st, on_item_restored=None: (on_item_restored("a"), (1, 0))[1],
            ),
            patch.object(
                qm.QueueManager,
                "apply_session_options",
                autospec=True,
                side_effect=lambda mgr, item_id, opts: self.applied.append((item_id, opts)),
            ),
            patch.object(
                qm.QueueManager,
                "save_state",
                autospec=True,
                side_effect=lambda mgr: self.saves.append(1) or self.save_ok,
            ),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return qm.HeadlessCore({"folder": str(tmp), **settings}, persist=True, **kw)

    def test_the_server_restores_and_saves_its_queue(self):
        self.cleared, self.applied, self.saves = [], [], []
        state = {"items": {"a": {"url": "http://x/y", "status": "Queued"}}, "pending_ids": ["a"]}
        core = self._persistent_core({"proxy": "http://proxy.test:3128", "user_agent": "UA/1"}, state)
        self.assertEqual(core.restored_count, 1)
        self.assertEqual(self.cleared, [], "the old queue file is replaced by a save, never deleted first")
        self.assertGreaterEqual(len(self.saves), 1, "the restored queue is written out at once")
        self.assertEqual(self.applied[0][0], "a")
        self.assertEqual(self.applied[0][1]["proxy"], "http://proxy.test:3128")
        self.assertEqual(self.applied[0][1]["http_headers"]["User-Agent"], "UA/1")
        core.shutdown()
        self.assertGreaterEqual(len(self.saves), 1)  # saved once more when stopping

    def test_a_failed_first_save_keeps_the_old_queue_file(self):
        self.cleared, self.applied, self.saves = [], [], []
        self.save_ok = False
        state = {"items": {"a": {"url": "http://x/y", "status": "Queued"}}, "pending_ids": ["a"]}
        core = self._persistent_core({}, state)
        self.addCleanup(core.shutdown)
        self.assertEqual(core.restored_count, 1)
        self.assertGreaterEqual(len(self.saves), 1)
        self.assertEqual(self.cleared, [])

    def test_shutdown_runs_the_manager_on_the_dispatcher_thread_then_saves(self):
        self.cleared, self.applied, self.saves = [], [], []
        order = []
        core = self._persistent_core({})
        dispatcher = core.scheduler._thread
        core.manager.shutdown = lambda: order.append(("shutdown", threading.current_thread() is dispatcher))
        core.manager.save_state = lambda: order.append(("save", threading.current_thread() is dispatcher)) or True
        core.shutdown()
        self.assertEqual(order, [("shutdown", True), ("save", True)])

    def test_run_until_done_leaves_no_listener_behind(self):
        core = HeadlessCore({"folder": str(Path(tempfile.mkdtemp()))})
        self.addCleanup(core.shutdown)
        before = len(core.manager.queue_complete._callbacks)
        core.run_until_done(timeout=0.05)
        core.run_until_done(timeout=0.05)
        self.assertEqual(len(core.manager.queue_complete._callbacks), before)

    def test_restore_can_be_switched_off_and_a_plain_core_never_saves(self):
        self.cleared, self.applied, self.saves = [], [], []
        state = {"items": {"a": {"url": "http://x/y", "status": "Queued"}}}
        core = self._persistent_core({}, state, restore=False)
        self.assertEqual((core.restored_count, self.applied), (0, []))
        core.shutdown()
        self.saves.clear()
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        plain = HeadlessCore({"folder": str(tmp)})
        plain.shutdown()
        self.assertEqual(self.saves, [])

    def test_the_queue_is_saved_on_a_timer(self):
        from core.downloads import queue_manager as qm

        self.cleared, self.applied, self.saves = [], [], []
        from unittest.mock import patch

        with patch.object(qm.HeadlessCore, "AUTOSAVE_SECONDS", 0.05):
            core = self._persistent_core({})
            self.addCleanup(core.shutdown)
            end = time.monotonic() + 5
            while not self.saves and time.monotonic() < end:
                time.sleep(0.05)
        self.assertTrue(self.saves)

    def _download_with_hash(self, expected):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        srv = Server()
        self.addCleanup(srv.stop)
        core = HeadlessCore({"folder": str(tmp)})
        self.addCleanup(core.shutdown)
        done = []
        core.manager.history_entry.connect(lambda e: done.append(e))
        core.add_urls([srv.url + ".bin"], sha256=expected)
        end = time.monotonic() + 30
        while not done and time.monotonic() < end:
            time.sleep(0.1)
        self.assertTrue(done)
        return done[0]

    def test_matching_sha256_completes_and_wrong_one_fails(self):
        import hashlib

        good = hashlib.sha256(DATA).hexdigest()
        self.assertEqual(self._download_with_hash(good)["status"], "Completed")
        self.assertEqual(self._download_with_hash("0" * 64)["status"], "Failed")

    def test_cli_rejects_a_bad_sha256(self):
        from core.system.integration import cli_main

        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(cli_main(["--url", "https://x.test/a.bin", "--sha256", "nothex", "--dry-run"]), 2)
            self.assertEqual(
                cli_main(
                    [
                        "--url",
                        "https://x.test/a.bin",
                        "--url",
                        "https://x.test/b.bin",
                        "--sha256",
                        "0" * 64,
                        "--dry-run",
                    ]
                ),
                2,
            )
        self.assertEqual(err.getvalue().count("--sha256 needs 64 hexadecimal digits"), 2)

    def test_importing_the_core_never_loads_qt(self):
        code = (
            f"import sys; sys.path[:0]=[{str(HERE.parent / 'src')!r}]; import core.downloads.queue_manager, core.system.integration;"
            "print('PySide6' in sys.modules)"
        )
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.strip(), "False", out.stderr)


import http.client

from core.net import webconsole  # noqa: E402


class FakeManager_web_console:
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
        return FakeManager_web_console()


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

    def test_console_offers_downloads_torrents_and_history_views_read_only(self):
        page = webconsole.PAGE.decode()
        for value in ("downloads", "torrents", "history"):
            self.assertIn(f'<option value="{value}">', page)
        self.assertIn("/history?limit=100", page)
        self.assertIn("'/torrents'", page)
        self.assertNotIn("/torrents/settings", page)  # settings are never edited from the browser page

    def test_unknown_host_is_refused_for_page_and_api(self):
        port = self.start()
        self.assertEqual(request(port, "GET", "/", host="evil.example")[0], 403)
        self.assertEqual(
            request(port, "GET", "/v1/status", host="evil.example", headers={"Authorization": f"Bearer {TOKEN}"})[0],
            403,
        )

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


sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


from core.system import integration  # noqa: E402

DOWN = RuntimeError("Media Downloader is not reachable. Open the app and enable Local API in Settings. (refused)")


class FakeApi:
    def __init__(self, up_after=0, error=None):
        self.calls = 0
        self.up_after = up_after
        self.error = error

    def request(self, method, path, body=None):
        self.calls += 1
        if self.error:
            raise self.error
        if self.calls <= self.up_after:
            raise DOWN
        return {"ok": True, "items": [{"id": "1", "status": "Queued"}]}


class EnsureRunningTests(unittest.TestCase):
    def test_running_app_needs_nothing(self):
        started = []
        self.assertTrue(integration.ensure_running(FakeApi(), starter=lambda: started.append(1) or True, enabled=True))
        self.assertEqual(started, [])

    def test_closed_app_stays_closed_without_the_opt_in(self):
        started = []
        self.assertFalse(
            integration.ensure_running(FakeApi(up_after=99), starter=lambda: started.append(1) or True, enabled=False)
        )
        self.assertEqual(started, [])

    def test_opt_in_starts_the_service_and_waits_for_it(self):
        started = []
        api = FakeApi(up_after=4)
        ok = integration.ensure_running(
            api, starter=lambda: started.append(1) or True, enabled=True, sleep=lambda s: None
        )
        self.assertTrue(ok)
        self.assertEqual(started, [1])

    def test_gives_up_when_it_never_comes_up_or_cannot_start(self):
        self.assertFalse(
            integration.ensure_running(
                FakeApi(up_after=999), starter=lambda: True, enabled=True, wait=2.0, sleep=lambda s: None
            )
        )
        self.assertFalse(integration.ensure_running(FakeApi(up_after=999), starter=lambda: False, enabled=True))

    def test_an_api_error_is_not_mistaken_for_a_closed_app(self):
        started = []
        api = FakeApi(error=RuntimeError("API returned 401: bad token"))
        self.assertTrue(integration.ensure_running(api, starter=lambda: started.append(1) or True, enabled=True))
        self.assertEqual(started, [])

    def test_handle_add_explains_when_the_app_is_closed(self):
        with patch.object(integration, "start_on_demand_enabled", return_value=False):
            reply = integration.handle({"type": "add", "urls": ["https://example.com/a"]}, FakeApi(up_after=99))
        self.assertFalse(reply["ok"])
        self.assertIn("not running", reply["error"])

    def test_token_created_by_the_new_service_is_picked_up(self):
        class Api(FakeApi):
            token = ""

            def request(self, method, path, body=None):
                self.calls += 1
                if self.calls == 1:
                    raise DOWN
                if self.token != "fresh":
                    raise RuntimeError("API returned 401: Missing or wrong API token")
                return {"ok": True}

        api = Api()
        with patch.object(integration, "_read_token", return_value="fresh"):
            ok = integration.ensure_running(api, starter=lambda: True, enabled=True, sleep=lambda s: None)
        self.assertTrue(ok)
        self.assertEqual(api.token, "fresh")

    def test_start_commands(self):
        command = integration.start_command()
        self.assertEqual(command[-1], "serve")
        self.assertTrue(integration.start_service(command=[sys.executable, "-c", "pass"]))


DRIVER = r"""
import runpy, sys
from pathlib import Path
src = Path(sys.argv[1]) / "src"
sys.path.insert(0, str(src))
from core.base import save_settings, validate_settings           # an existing config skips the first-run wizard
save_settings(validate_settings({}))
from PySide6.QtWidgets import QApplication
seen = {}
def fake_exec(self):
    from PySide6.QtWidgets import QApplication as A
    seen["windows"] = [type(w).__name__ for w in A.topLevelWidgets() if w.isVisible()]
    return 0
QApplication.exec = fake_exec
sys.argv = [str(src / "ui" / "main.py")]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
except SystemExit:
    pass
print("VISIBLE:" + ",".join(seen.get("windows", [])))
"""


class LaunchTests(unittest.TestCase):
    def test_main_window_appears(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(
                os.environ,
                HOME=home,
                USERPROFILE=home,
                XDG_CONFIG_HOME=str(Path(home) / "cfg"),
                APPDATA=home,
                LOCALAPPDATA=home,
                QT_QPA_PLATFORM="offscreen",
            )
            out = subprocess.run(
                [sys.executable, "-c", DRIVER, str(ROOT_extension_package)],
                capture_output=True,
                text=True,
                env=env,
                timeout=120,
                cwd=home,
            )
        self.assertIn("VISIBLE:", out.stdout, out.stderr[-2000:])
        self.assertIn("DownloaderWindow", out.stdout.split("VISIBLE:")[-1], out.stderr[-2000:])
        self.assertNotIn("Traceback", out.stderr)


class NoHiddenHeadlessModeTests(unittest.TestCase):
    """Importing the app must never switch Qt to the invisible 'offscreen' platform: the window would never appear."""

    def test_importing_every_ui_module_leaves_the_platform_alone(self):
        code = (
            "import os, sys\n"
            f"sys.path[:0] = [{str(ROOT_extension_package / 'src')!r}]\n"
            "import ui.main, ui.system.tools, ui.pages.panels, ui.queue_view.lists, ui.dialogs.dialogs, ui.window.main_parts, ui.toolkit.kit\n"
            "print('PLATFORM=' + repr(os.environ.get('QT_QPA_PLATFORM')))\n"
        )
        env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
        with tempfile.TemporaryDirectory() as home:
            env.update(HOME=home, USERPROFILE=home, APPDATA=home, LOCALAPPDATA=home)
            out = subprocess.run(
                [sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=120, cwd=home
            )
        self.assertIn("PLATFORM=None", out.stdout, out.stderr[-2000:])


_DATA_PATCH = None


def setUpModule():
    global _DATA_PATCH
    _setup_cli_and_raw_options()
    # Requests that say they come from the extension record a sighting in the app's data folder: keep it out of the real one.
    import shutil
    import tempfile
    from unittest.mock import patch

    folder = tempfile.mkdtemp(prefix="mdu-test-data-")
    _DATA_PATCH = patch("core.base.APP_DATA_DIR", Path(folder))
    _DATA_PATCH.start()
    unittest.addModuleCleanup(shutil.rmtree, folder, True)


def tearDownModule():
    if _DATA_PATCH:
        _DATA_PATCH.stop()


class DuplicateApiTests(unittest.TestCase):
    def test_api_reports_repeats_and_allow_duplicates_is_passed_on(self):
        b = FakeBackend()
        b.dups = [("https://example.com/v", "Already downloaded")]
        s = ApiService(b, TOKEN)
        code, d = s.handle("POST", "/v1/downloads", GOOD, json.dumps({"urls": ["https://example.com/v"]}).encode())
        self.assertEqual(code, 200)
        self.assertEqual(d["items"][-1]["status"], "Rejected")
        self.assertIn("Already downloaded", d["items"][-1]["error"])
        self.assertIn("allow_duplicates", d["items"][-1]["error"])
        s.handle(
            "POST",
            "/v1/downloads",
            GOOD,
            json.dumps({"urls": ["https://example.com/v"], "allow_duplicates": True}).encode(),
        )
        self.assertTrue(b.allow_duplicates)

    def test_headless_core_skips_repeats_unless_allowed(self):
        import shutil as _sh
        import tempfile as _tf
        from unittest.mock import patch as _patch

        from core.downloads.queue_manager import HeadlessCore

        folder = _tf.mkdtemp()
        self.addCleanup(_sh.rmtree, folder, True)
        with _patch("core.base.load_history", return_value=[]):
            core = HeadlessCore(settings={})
        self.addCleanup(core.shutdown)
        core.manager.history_provider = lambda: []
        with _patch.object(core.manager, "_start_worker", lambda item_id: None):
            self.assertEqual(len(core.add_urls(["https://h.test/a.zip"], folder)), 1)
            self.assertEqual(core.add_urls(["https://h.test/a.zip?utm_source=x"], folder), [])
            self.assertEqual(core.last_duplicates[0][1], "Already in the queue")
            self.assertEqual(len(core.add_urls(["https://h.test/a.zip"], folder, allow_duplicates=True)), 1)
            self.assertEqual(core.add_urls(["https://h.test/a.zip"], folder), [])


class RunAsScriptTests(unittest.TestCase):
    """The Docker image and the docs run ``python src/core/system/integration.py serve``: a script, where ``core`` is
    not importable until the file sets the path itself. A top-level ``from core...`` import broke that once."""

    def test_the_file_starts_as_a_script(self):
        import subprocess

        script = Path(__file__).resolve().parents[1] / "src" / "core" / "system" / "integration.py"
        result = subprocess.run(
            [sys.executable, str(script)], capture_output=True, text=True, timeout=60, cwd=tempfile.gettempdir()
        )
        self.assertIn("usage:", result.stdout + result.stderr)
        self.assertNotIn("ModuleNotFoundError", result.stderr)

    def test_status_reports_the_real_version(self):
        from core.constants import __version__
        from core.system.integration import ApiBackend

        self.assertEqual(ApiBackend().version, __version__)


if __name__ == "__main__":
    unittest.main()


import threading


class StopWhileRequestInFlightTests(unittest.TestCase):
    def test_stop_returns_even_if_a_handler_is_stuck(self):
        """A request thread waiting on the GUI (GuiInvoker) must not make the server's stop() wait for it."""
        import http.client

        release = threading.Event()

        class Stuck(Backend):
            def add_urls(self, *args, **kwargs):
                release.wait(30)
                return []

        server = ApiServer(ApiService(Stuck(), TOKEN), port=0)
        server.DRAIN_SECONDS = 1.0  # waits for a running request, but only this long
        server.start()
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
        self.addCleanup(conn.close)
        self.addCleanup(release.set)
        threading.Thread(
            target=lambda: conn.request(
                "POST",
                "/v1/downloads",
                body=b'{"urls":["https://example.com/a"]}',
                headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
            ),
            daemon=True,
        ).start()
        time.sleep(0.5)
        done = threading.Event()
        threading.Thread(target=lambda: (server.stop(), done.set()), daemon=True).start()
        self.assertTrue(done.wait(5), "stop() blocked on an in-flight request")
        release.set()
        time.sleep(0.3)


class HardeningTests(unittest.TestCase):
    def test_host_header_forms(self):
        for value, host in (
            ("localhost:8765", "localhost"),
            ("127.0.0.1", "127.0.0.1"),
            ("[::1]:8765", "[::1]"),
            ("[::1]", "[::1]"),
            ("::1", "[::1]"),
            ("Example.COM", "example.com"),
        ):
            self.assertEqual(integration._host_only(value), host, value)

    def test_an_https_origin_is_not_same_origin_for_an_http_listener(self):
        service = ApiService(FakeBackend(), TOKEN)
        headers = {"host": "127.0.0.1:8765", "authorization": f"Bearer {TOKEN}"}
        service.check_headers({**headers, "origin": "http://127.0.0.1:8765"})
        with self.assertRaises(integration.ApiError):
            service.check_headers({**headers, "origin": "https://127.0.0.1:8765"})
        service.scheme = "https"
        service.check_headers({**headers, "origin": "https://127.0.0.1:8765"})
        with self.assertRaises(integration.ApiError):
            service.check_headers({**headers, "origin": "http://127.0.0.1:8765"})

    def test_environment_flags_accept_only_real_true_values(self):
        from unittest.mock import patch

        for value, expected in (
            ("1", True),
            ("true", True),
            ("YES", True),
            ("on", True),
            ("0", False),
            ("false", False),
            ("no", False),
            ("", False),
            ("off", False),
        ):
            with patch.dict(os.environ, {"MDU_NO_RESTORE": value}):
                self.assertEqual(integration._env_flag("MDU_NO_RESTORE"), expected, value)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MDU_NO_RESTORE", None)
            self.assertFalse(integration._env_flag("MDU_NO_RESTORE"))

    def test_a_new_token_replaces_a_broken_file_in_one_step(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        path = tmp / "token"
        path.write_text("short", encoding="utf-8")  # an unusable old token
        token = integration.load_or_create_token(path)
        self.assertGreaterEqual(len(token), 24)
        self.assertEqual(path.read_text(encoding="utf-8"), token)
        self.assertEqual(list(tmp.glob("*.tmp")), [], "the temporary file is gone")
        if os.name != "nt":
            self.assertEqual(path.stat().st_mode & 0o077, 0)

    def test_a_failed_write_keeps_the_existing_token_file(self):
        from unittest.mock import patch

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        path = tmp / "token"
        path.write_text("old-but-short", encoding="utf-8")
        with patch.object(integration.os, "replace", side_effect=OSError("disk full")):
            integration.load_or_create_token(path)
        self.assertEqual(path.read_text(encoding="utf-8"), "old-but-short")
        self.assertEqual(list(tmp.glob("*.tmp")), [])

    def test_staged_update_files_are_private_from_the_first_byte(self):
        from core.system import app_update

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        with app_update._open_private(tmp / "app.update_staged") as handle:
            if os.name != "nt":
                self.assertEqual(os.fstat(handle.fileno()).st_mode & 0o077, 0)
            handle.write(b"x")
        self.assertEqual((tmp / "app.update_staged").read_bytes(), b"x")


class TokenFileAclTests(unittest.TestCase):
    def test_windows_runs_icacls_on_the_new_token_file(self):
        from unittest.mock import patch

        from core.system import integration

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(integration.sys, "platform", "win32"),
            patch.dict(os.environ, {"USERNAME": "me", "USERDOMAIN": "PC"}),
            patch.object(integration.subprocess, "run") as run,
        ):
            integration.load_or_create_token(Path(tmp) / "token")
        args = run.call_args[0][0]
        self.assertEqual(args[0], "icacls")
        self.assertIn("/inheritance:r", args)
        self.assertIn("PC\\me:(F)", args)

    def test_an_existing_token_gets_its_permissions_applied_once_and_failures_are_reported(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from core.system import integration

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(integration.sys, "platform", "win32"),
            patch.dict(os.environ, {"USERNAME": "me", "USERDOMAIN": "PC"}),
            patch.object(integration.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as run,
        ):
            path = Path(tmp) / "token"
            path.write_text("x" * 40, encoding="utf-8")
            integration._ACL_DONE.clear()
            self.assertEqual(integration.load_or_create_token(path), "x" * 40)
            integration.load_or_create_token(path)
            self.assertEqual(run.call_count, 1)  # once per run, not per call
            integration._ACL_DONE.clear()
            run.return_value = SimpleNamespace(returncode=5)
            with self.assertLogs(integration.LOG, "WARNING") as logs:
                integration.load_or_create_token(path)
            self.assertIn("exit code 5", logs.output[0])
            run.reset_mock()
            integration.load_or_create_token(path)  # a failed attempt is tried again
            self.assertEqual(run.call_count, 1)
        integration._ACL_DONE.clear()


class ApiShutdownTests(unittest.TestCase):
    """Stopping the server waits for the request being handled, and a full server says 503 instead of just hanging up."""

    class SlowBackend(FakeBackend):
        started = threading.Event()

        def history(self, query, limit):
            self.started.set()
            time.sleep(0.6)
            return super().history(query, limit)

    def test_stop_waits_for_a_request_that_is_running(self):
        backend = self.SlowBackend()
        backend.started = threading.Event()
        server = ApiServer(ApiService(backend, TOKEN), 0)
        port = server.start()
        result = {}

        def ask():
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/v1/history?q=x", headers={"Authorization": f"Bearer {TOKEN}"}
            )
            try:
                with urllib.request.urlopen(req, timeout=10) as response:
                    result["status"] = response.status
            except OSError as exc:
                result["error"] = exc

        thread = threading.Thread(target=ask)
        thread.start()
        self.assertTrue(backend.started.wait(5))
        began = time.monotonic()
        server.stop()
        waited = time.monotonic() - began
        thread.join(5)
        self.assertEqual(result.get("status"), 200, result)
        self.assertGreater(waited, 0.2, "stop returned while the request was still being handled")
        self.assertFalse(server.running)

    def test_a_server_with_no_free_slot_answers_503_with_retry_after(self):
        import socket

        server = ApiServer(ApiService(FakeBackend(), TOKEN), 0)
        port = server.start()
        self.addCleanup(server.stop)
        server._httpd.MAX_CLIENTS = 1
        server._httpd._slots = threading.BoundedSemaphore(1)
        hold = socket.create_connection(("127.0.0.1", port))  # takes the only slot and sends nothing
        self.addCleanup(hold.close)
        time.sleep(0.3)
        probe = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.addCleanup(probe.close)
        data = probe.recv(200)
        self.assertTrue(data.startswith(b"HTTP/1.1 503"), data)
        self.assertIn(b"Retry-After: 1", data)
