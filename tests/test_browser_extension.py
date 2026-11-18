"""The real extension in a real Chromium: video button, native-messaging host, local API, queue.

Where Chromium looks for the native-messaging host differs by platform: the profile's NativeMessagingHosts folder
on Linux and macOS, the current user's registry (HKCU\\Software\\Chromium\\NativeMessagingHosts) on Windows. The test
registers the host the right way for the platform and removes the registry key afterwards.
Needs Playwright's Chromium (`python -m playwright install chromium`); without it the tests skip and say so.
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler
from _quiet_server import QuietThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for p in (ROOT / "src", ROOT / "src" / "ui"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

try:
    from playwright.sync_api import sync_playwright
except Exception:  # noqa: BLE001
    sync_playwright = None

from core import integration as integ

PAGE = b"<html><body><h1>t</h1><video width='640' height='360' controls></video></body></html>"


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/file.bin"):
            body = b"x" * 4096
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", 'attachment; filename="file.bin"')
        else:
            body = PAGE
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class FakeBackend(integ.ApiBackend):
    def __init__(self):
        self.added = []
        self.queue_items = {}
        self.queue_paused = False

    def summary_counts(self):
        return {"active": 0, "queued": len(self.queue_items), "paused": 0, "done": 0, "failed": 0}

    def get_item(self, item_id):
        return self.queue_items.get(item_id)

    def manager(self):
        return self                      # this fake is its own queue manager

    def add_urls(self, urls, folder):
        ids = []
        for url in urls:
            self.added.append(url)
            item_id = f"item{len(self.added)}"
            self.queue_items[item_id] = {"status": "Queued", "url": url, "title": url}
            ids.append(item_id)
        return ids


@unittest.skipUnless(sync_playwright, "needs Playwright: pip install playwright && python -m playwright install chromium")
class RealExtension(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.token = "t" * 32
        cls.backend = FakeBackend()
        cls.api = integ.ApiServer(integ.ApiService(cls.backend, cls.token), 0)
        port = cls.api.start()
        cls.web = QuietThreadingHTTPServer(("127.0.0.1", 0), Page)
        threading.Thread(target=cls.web.serve_forever, daemon=True).start()
        cls.page_url = f"http://127.0.0.1:{cls.web.server_address[1]}/watch"

        profile = cls.tmp / "profile"
        profile.mkdir()
        # The browser starts the host with this process's environment, so the host finds our test API.
        cls._saved_env = {k: os.environ.get(k) for k in ("MDU_API_URL", "MDU_API_TOKEN")}
        os.environ["MDU_API_URL"] = f"http://127.0.0.1:{port}"
        os.environ["MDU_API_TOKEN"] = cls.token
        launcher = integ.write_launcher(cls.tmp / "host")
        manifest = integ.host_manifest(launcher, True, integ.chromium_extension_id())
        cls._registry_key = None
        if sys.platform == "win32":
            import winreg
            manifest_path = cls.tmp / f"{integ.HOST_NAME}.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            cls._registry_key = "Software\\Chromium\\NativeMessagingHosts\\" + integ.HOST_NAME
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, cls._registry_key) as key:
                winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(manifest_path))
        else:
            hosts = profile / "NativeMessagingHosts"
            hosts.mkdir()
            (hosts / f"{integ.HOST_NAME}.json").write_text(json.dumps(manifest), encoding="utf-8")
        cls.pw = sync_playwright().start()
        try:
            cls.ctx = cls.pw.chromium.launch_persistent_context(
                str(profile), headless=False,
                args=["--headless=new", f"--disable-extensions-except={ROOT / 'extension'}",
                      f"--load-extension={ROOT / 'extension'}", "--no-sandbox"])
        except Exception as exc:  # noqa: BLE001
            cls.pw.stop()
            raise unittest.SkipTest(f"Chromium could not start ({exc}); install it with: python -m playwright install chromium")

    @classmethod
    def tearDownClass(cls):
        for fn in (lambda: cls.ctx.close(), lambda: cls.pw.stop(), cls.api.stop, cls.web.shutdown, cls.web.server_close):
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass
        if cls._registry_key:
            import winreg
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, cls._registry_key)
            except OSError:
                pass
        for name, value in cls._saved_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        shutil.rmtree(cls.tmp, True)

    def worker(self):
        end = time.monotonic() + 15
        while time.monotonic() < end:
            if self.ctx.service_workers:
                return self.ctx.service_workers[0]
            self.ctx.wait_for_event("serviceworker", timeout=2000)
        self.fail("extension service worker never started")

    def test_extension_id_matches_the_pinned_key(self):
        sw = self.worker()
        self.assertEqual(sw.url.split("/")[2], integ.chromium_extension_id())

    def test_status_goes_through_the_native_host_to_the_api(self):
        sw = self.worker()
        reply = sw.evaluate("() => new Promise(r => chrome.runtime.sendNativeMessage('com.mdu.host', {type:'status'}, x => r(x || {error: chrome.runtime.lastError && chrome.runtime.lastError.message})))")
        self.assertTrue(reply.get("ok"), reply)

    def test_video_button_queues_the_page(self):
        page = self.ctx.new_page()
        page.goto(self.page_url)
        button = page.locator("button[data-mdu-button]")
        button.wait_for(state="visible", timeout=10000)
        button.click()
        page.get_by_text("Sent").wait_for(timeout=10000)
        self.assertIn(self.page_url, self.backend.added)
        page.close()

    def test_download_takeover_is_off_by_default_and_works_when_on(self):
        sw = self.worker()
        file_url = self.page_url.rsplit("/", 1)[0] + "/file.bin"
        page = self.ctx.new_page()
        page.goto(self.page_url)
        page.evaluate("u => { const a = document.createElement('a'); a.href = u; a.id = 'dl'; a.textContent = 'get'; document.body.appendChild(a); }", file_url)
        with page.expect_download():
            page.click("#dl")
        self.assertNotIn(file_url, self.backend.added)          # off: the browser keeps the download
        sw.evaluate("() => chrome.storage.local.set({captureDownloads: true})")
        try:
            try:
                with page.expect_download(timeout=5000):
                    page.click("#dl")
            except Exception:  # noqa: BLE001 - the extension may cancel it before Playwright sees it
                pass
            end = time.monotonic() + 10
            while file_url not in self.backend.added and time.monotonic() < end:
                time.sleep(0.2)
            self.assertIn(file_url, self.backend.added)
        finally:
            sw.evaluate("() => chrome.storage.local.set({captureDownloads: false})")
            page.close()

    def test_a_wrong_token_is_reported_not_swallowed(self):
        sw = self.worker()
        old = self.api.service.token
        self.api.service.token = "x" * 32
        try:
            reply = sw.evaluate("() => new Promise(r => chrome.runtime.sendNativeMessage('com.mdu.host', {type:'add', urls:['https://a.test/b']}, x => r(x)))")
        finally:
            self.api.service.token = old
        self.assertFalse(reply.get("ok"))
        self.assertNotIn("https://a.test/b", self.backend.added)


if __name__ == "__main__":
    unittest.main()
