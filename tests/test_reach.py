"""Phase 4: pairing phones with limited rights, optional network access, privacy text, local statistics."""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["MD_REDUCED_MOTION"] = "1"

from pathlib import Path

_HERE = Path(__file__).resolve().parent
for _p in (_HERE.parent / "src", _HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import _testkit

_testkit.install_quiet_qt_handler()

import json
import shutil
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QWidget

from core.net import pairing
from core.system import integration, privacy
from core.system.integration import ApiService
from test_integration import FakeBackend
from ui.toolkit import kit as theme
from ui.toolkit import kit as ui_kit

ROOT = _HERE.parent
app = None
TOKEN = "t" * 24


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet("light"))
    ui_kit.set_theme("light")


def headers(token=TOKEN, host="192.168.1.20:8765"):
    return {"host": host, "authorization": f"Bearer {token}"}


class PairingBookTests(unittest.TestCase):
    def test_tokens_expire_and_can_be_revoked(self):
        now = [1000.0]
        book = pairing.PairingBook(days=1, clock=lambda: now[0])
        token = book.create()
        self.assertTrue(book.valid(token))
        self.assertFalse(book.valid(token + "x"))
        self.assertFalse(book.valid(""))
        self.assertFalse(book.valid("short"))
        now[0] += 86400 + 1
        self.assertFalse(book.valid(token), "expired")
        a, b = book.create(), book.create()
        self.assertNotEqual(a, b)
        self.assertEqual(book.revoke_all(), 2)
        self.assertFalse(book.valid(a))

    def test_pairing_link_keeps_the_token_in_the_fragment(self):
        url = pairing.pairing_url("192.168.1.20", 8765, "abc")
        self.assertEqual(url, "http://192.168.1.20:8765/#t=abc")

    def test_lan_addresses_are_private_looking(self):
        for address in pairing.lan_addresses():
            self.assertFalse(address.startswith(("127.", "0.", "169.254.")))

    def test_qr_matrix_is_square_and_has_dark_modules(self):
        matrix = pairing.qr_matrix("http://192.168.1.20:8765/#t=abc")
        self.assertIsNotNone(matrix, "install segno (run uv sync)")
        self.assertEqual(len(matrix), len(matrix[0]))
        self.assertTrue(any(any(row) for row in matrix))
        self.assertFalse(any(matrix[0]), "quiet zone")


class DeviceScopeTests(unittest.TestCase):
    def setUp(self):
        self.backend = FakeBackend()
        self.book = pairing.PairingBook()
        self.service = ApiService(self.backend, TOKEN, allowed_hosts=["192.168.1.20"], pairing=self.book)
        self.device = self.book.create()

    def call(self, method, path, token, body=None):
        raw = json.dumps(body).encode() if body is not None else b""
        return self.service.handle(method, "/v1" + path, headers(token), raw)

    def test_a_phone_can_add_links_watch_and_pause(self):
        self.assertEqual(self.call("GET", "/status", self.device)[0], 200)
        self.assertEqual(self.call("GET", "/downloads", self.device)[0], 200)
        self.assertEqual(self.call("POST", "/downloads", self.device, {"urls": ["https://example.com/a.zip"]})[0], 200)
        self.assertEqual(self.call("POST", "/queue/pause", self.device)[0], 200)
        self.assertEqual(self.call("POST", "/queue/resume", self.device)[0], 200)

    def test_a_phone_cannot_do_anything_else(self):
        for method, path in (
            ("GET", "/history"),
            ("GET", "/queues"),
            ("PUT", "/queues"),
            ("GET", "/torrents"),
            ("POST", "/queue/cancel"),
            ("POST", "/queue/retry-failed"),
            ("DELETE", "/pair"),
            ("POST", "/pair"),
            ("DELETE", "/downloads/abc"),
            ("POST", "/downloads/abc/cancel"),
        ):
            status, payload = self.call(method, path, self.device, {})
            self.assertEqual(status, 403, (method, path, payload))

    def test_options_a_phone_sends_beyond_urls_are_dropped(self):
        seen = []
        self.backend.add_urls = lambda urls, folder, **kw: seen.append((urls, folder, kw)) or []
        self.call(
            "POST",
            "/downloads",
            self.device,
            {
                "urls": ["https://example.com/a"],
                "folder": "C:\\Windows",
                "headers": {"Cookie": "x"},
                "mirrors": ["https://evil.example/a"],
            },
        )
        self.assertTrue(seen)
        urls, folder, extras = seen[0]
        self.assertEqual(urls, ["https://example.com/a"])
        self.assertFalse(folder)
        self.assertFalse(extras.get("headers") or extras.get("mirrors"))

    def test_wrong_or_revoked_tokens_get_401(self):
        self.assertEqual(self.call("GET", "/status", "w" * 24)[0], 401)
        self.book.revoke_all()
        self.assertEqual(self.call("GET", "/status", self.device)[0], 401)

    def test_without_a_pairing_book_phones_are_refused(self):
        plain = ApiService(self.backend, TOKEN, allowed_hosts=["192.168.1.20"])
        self.assertEqual(plain.handle("GET", "/v1/status", headers(self.device))[0], 401)

    def test_a_host_that_is_not_allowed_is_refused_even_with_a_good_token(self):
        status, _ = self.service.handle("GET", "/v1/status", headers(self.device, host="evil.example:8765"))
        self.assertEqual(status, 403)

    def test_the_main_token_creates_and_revokes_pairings(self):
        status, payload = self.call("POST", "/pair", TOKEN)
        self.assertEqual(status, 200)
        self.assertTrue(self.book.valid(payload["token"]))
        status, payload = self.call("DELETE", "/pair", TOKEN)
        self.assertEqual((status, payload["revoked"] >= 1), (200, True))
        self.assertFalse(self.book.valid(self.device))

    def test_existing_behaviour_for_the_main_token_is_unchanged(self):
        self.assertEqual(self.call("GET", "/history", TOKEN)[0], 200)
        self.assertEqual(self.service.check_headers(headers(TOKEN)), "full")
        self.assertEqual(self.service.check_headers({"host": "127.0.0.1"}, needs_auth=False), "none")


class RealServerTests(unittest.TestCase):
    def test_a_phone_token_works_over_real_http_and_stays_limited(self):
        import urllib.error
        import urllib.request

        book = pairing.PairingBook()
        server = integration.ApiServer(ApiService(FakeBackend(), TOKEN, pairing=book), 0)
        port = server.start()
        self.addCleanup(server.stop)
        device = book.create()

        def call(method, path, body=None):
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/v1{path}",
                method=method,
                data=json.dumps(body).encode() if body is not None else None,
                headers={"Authorization": f"Bearer {device}", "Content-Type": "application/json"},
            )
            try:
                with urllib.request.urlopen(request, timeout=5) as response:
                    return response.status
            except urllib.error.HTTPError as exc:
                exc.close()
                return exc.code

        self.assertEqual(call("GET", "/status"), 200)
        self.assertEqual(call("POST", "/downloads", {"urls": ["https://example.com/x"]}), 200)
        self.assertEqual(call("GET", "/history"), 403)


class ConsolePageTests(unittest.TestCase):
    def test_page_reads_the_pairing_token_from_the_link_and_hides_it(self):
        from core.net.webconsole import _SCRIPT, CSP, PAGE, _hash

        self.assertIn("location.hash", _SCRIPT)
        self.assertIn("history.replaceState", _SCRIPT)
        self.assertIn(_hash(_SCRIPT), CSP, "the script hash must match or browsers block the page")
        self.assertIn(b"QR code", PAGE)

    def test_page_is_usable_on_a_phone(self):
        from core.net.webconsole import _STYLE, CSP, PAGE, _hash

        self.assertIn(b"width=device-width", PAGE)
        self.assertIn("@media (max-width:600px)", _STYLE)
        self.assertIn("min-height:44px", _STYLE)  # touch targets
        self.assertIn("font-size:16px", _STYLE)  # no zoom-on-focus on phones
        self.assertIn("prefers-color-scheme:dark", _STYLE)
        self.assertIn(_hash(_STYLE), CSP, "the style hash must match too")


class PrivacyTests(unittest.TestCase):
    def test_every_extension_permission_is_explained_in_plain_words(self):
        rows = privacy.extension_permissions(ROOT / "extension" / "manifest.json")
        self.assertTrue(rows)
        for row in rows:
            self.assertTrue(row["words"], f"no plain-words text for {row['permission']}")
            self.assertGreater(len(row["words"]), 20)

    def test_the_extension_asks_for_no_broad_required_permission(self):
        manifest = json.loads((ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))
        self.assertNotIn("<all_urls>", manifest.get("permissions", []))
        self.assertNotIn("cookies", manifest.get("permissions", []))
        self.assertNotIn("webRequest", manifest.get("permissions", []))
        self.assertFalse(manifest.get("host_permissions"), "host access must stay optional")

    def test_summary_survives_bad_data(self):
        self.assertEqual(privacy.summarize(None)["total"], 0)
        s = privacy.summarize(
            {
                "total_downloads": 4,
                "successful": 3,
                "failed": 1,
                "total_bytes": 2048,
                "by_website": {"a.com": 3, "b.com": 1, "bad": "x"},
            }
        )
        self.assertEqual((s["success_rate"], s["top_sites"][0]), (75.0, ("a.com", 3)))
        self.assertEqual(privacy.human_bytes(2048), "2.0 KB")
        self.assertEqual(privacy.human_bytes(1_048_570), "1.0 MB")  # not "1024.0 KB"
        self.assertEqual(
            (privacy.human_bytes(0), privacy.human_bytes(-5), privacy.human_bytes(float("nan"))), ("0 B",) * 3
        )
        bad = privacy.summarize(
            {
                "total_downloads": "x",
                "successful": None,
                "failed": [1],
                "total_bytes": float("inf"),
                "by_website": {"a": True, "b": 2},
            }
        )
        self.assertEqual((bad["total"], bad["successful"], bad["bytes"], bad["top_sites"]), (0, 0, 0, [("b", 2)]))

    def test_the_privacy_text_mentions_torrent_peers_and_the_content_script_is_described(self):
        self.assertIn("trackers", privacy.PRIVACY_TEXT)
        self.assertIn("UPnP", privacy.PRIVACY_TEXT)
        rows = privacy.extension_permissions(ROOT / "extension" / "manifest.json")
        words = next(r["words"] for r in rows if r["permission"].startswith("content script"))
        self.assertIn("Download button", words)
        tmp = Path(self.id() + ".json")
        try:
            tmp.write_text("[]", encoding="utf-8")
            with self.assertRaises(ValueError):
                privacy.extension_permissions(tmp)
        finally:
            tmp.unlink(missing_ok=True)

    def test_safety_defaults_stay_on_for_every_download(self):
        from core.base import validate_settings

        d = validate_settings({})
        self.assertEqual(d["virus_scan"], "Risky files")
        self.assertGreaterEqual(d["min_free_space_mb"], 100)
        self.assertEqual(d["duplicate_action"], "Ask")
        self.assertIs(d["lan_enabled"], False, "network access is opt-in")
        self.assertIs(d["api_enabled"], False)

    def test_privacy_text_makes_no_promise_the_app_cannot_keep(self):
        text = privacy.PRIVACY_TEXT.lower()
        self.assertIn("no tracking", text)
        for src in (ROOT / "src" / "core").glob("*.py"):
            code = src.read_text(encoding="utf-8")
            for needle in ("google-analytics", "sentry_sdk", "mixpanel", "segment.io", "amplitude.com"):
                self.assertNotIn(needle, code, f"{src.name} mentions {needle}")


class DialogTests(unittest.TestCase):
    def test_pair_dialog_needs_network_access_then_shows_a_code(self):
        from ui.dialogs.reach_dialogs import PairDialog

        calls = []
        book = pairing.PairingBook()
        dialog = PairDialog(book, 8765, False, lambda on: calls.append(on) or "", None, addresses=["192.168.1.20"])
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.new_btn.isEnabled())
        dialog.lan_check.setChecked(True)
        self.assertEqual(calls, [True])
        self.assertTrue(dialog.new_btn.isEnabled())
        url = dialog.new_code()
        self.assertTrue(url.startswith("http://192.168.1.20:8765/#t="))
        self.assertEqual(book.count(), 1)
        self.assertTrue(dialog.qr.matrix)
        self.assertEqual(dialog.forget_all(), 1)
        self.assertEqual((book.count(), dialog.url), (0, ""))
        self.assertIsNone(dialog.qr.matrix)

    def test_pair_dialog_lists_devices_and_removes_one(self):
        from ui.dialogs.reach_dialogs import PairDialog

        book = pairing.PairingBook()
        dialog = PairDialog(book, 8765, True, lambda on: "", None, addresses=["10.0.0.5"])
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.device_list.count(), 0)
        self.assertFalse(dialog.remove_btn.isEnabled())
        dialog.new_code()
        dialog.readonly_check.setChecked(True)
        dialog.new_code()
        self.assertEqual(dialog.device_list.count(), 2)
        texts = [dialog.device_list.item(i).text() for i in range(2)]
        self.assertEqual(sum("view-only" in t for t in texts), 1)
        dialog.device_list.item(0).setSelected(True)
        self.assertTrue(dialog.remove_btn.isEnabled())
        self.assertEqual(dialog.forget_selected(), 1)
        self.assertEqual((book.count(), dialog.device_list.count()), (1, 1))
        self.assertEqual(dialog.forget_all(), 1)
        self.assertEqual(dialog.device_list.count(), 0)

    def test_pair_dialog_without_segno_shows_the_address_as_text(self):
        from ui.dialogs.reach_dialogs import PairDialog

        dialog = PairDialog(pairing.PairingBook(), 8765, True, lambda on: "", None, addresses=["10.0.0.5"])
        self.addCleanup(dialog.deleteLater)
        with patch.object(pairing, "qr_matrix", return_value=None):
            url = dialog.new_code()
        self.assertIn(url, dialog.url_label.text())
        self.assertIn("segno", dialog.url_label.text())

    def test_pair_dialog_reverts_the_switch_when_the_server_cannot_start(self):
        from ui.dialogs.reach_dialogs import PairDialog

        dialog = PairDialog(pairing.PairingBook(), 8765, False, lambda on: "port busy", None, addresses=["10.0.0.5"])
        self.addCleanup(dialog.deleteLater)
        dialog.lan_check.setChecked(True)
        self.assertFalse(dialog.lan_check.isChecked())
        self.assertIn("port busy", dialog.note.text())

    def test_pair_dialog_without_an_address_cannot_make_a_code(self):
        from ui.dialogs.reach_dialogs import PairDialog

        dialog = PairDialog(pairing.PairingBook(), 8765, True, lambda on: "", None, addresses=[])
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.new_btn.isEnabled())
        self.assertIn("No network address", dialog.note.text())

    def test_privacy_dialog_lists_permissions_and_statistics(self):
        from ui.dialogs.reach_dialogs import PrivacyDialog

        dialog = PrivacyDialog(
            ROOT / "extension" / "manifest.json",
            {"total_downloads": 2, "successful": 1, "failed": 1, "total_bytes": 1024 * 1024},
            Path(tempfile.gettempdir()),
        )
        self.addCleanup(dialog.deleteLater)
        text = dialog.text.toPlainText()
        for needle in ("nativeMessaging", "downloads", "never sent", "Success rate: 50.0%", "1.0 MB"):
            self.assertIn(needle, text)

    def test_new_widgets_have_accessible_names(self):
        from ui.dialogs.reach_dialogs import PairDialog, PrivacyDialog

        pair = PairDialog(pairing.PairingBook(), 8765, True, lambda on: "", None, addresses=["10.0.0.5"])
        priv = PrivacyDialog(ROOT / "extension" / "manifest.json", {}, Path(tempfile.gettempdir()))
        self.addCleanup(pair.deleteLater)
        self.addCleanup(priv.deleteLater)
        self.assertTrue(pair.qr.accessibleName())
        self.assertTrue(priv.text.accessibleName())
        for button in pair.findChildren(type(pair.new_btn)) + priv.findChildren(type(priv.folder_btn)):
            self.assertTrue(button.text().strip(), "every button needs a text a screen reader can read")


class ControllerTests(unittest.TestCase):
    def make(self, **settings):
        from ui.system.tools import ApiController

        class Window(QWidget):
            pass

        window = Window()
        window.settings = settings
        self.addCleanup(window.deleteLater)
        tmp = tempfile.mkdtemp()
        with patch("ui.system.qt_bridge.API_TOKEN_PATH", Path(tmp) / "token"):
            controller = ApiController(window)
        self.addCleanup(controller.stop)
        return controller

    def test_default_listens_on_this_computer_only(self):
        controller = self.make()
        self.assertEqual(controller.apply(True, 0), "")
        self.assertEqual(controller.server.host, "127.0.0.1")
        self.assertEqual(controller.server.service.pairing, controller.pairing)
        self.assertEqual(controller.server.service.allowed_hosts, set())

    def test_network_access_listens_on_all_interfaces_for_this_computers_names_only(self):
        controller = self.make(lan_enabled=True)
        with patch.object(pairing, "lan_addresses", return_value=["192.168.1.20"]):
            self.assertEqual(controller.apply(True, 0), "")
        self.assertEqual(controller.server.host, "0.0.0.0")
        self.assertIn("192.168.1.20", controller.server.service.allowed_hosts)
        self.assertNotIn("*", controller.server.service.allowed_hosts)

    def test_turning_network_access_off_rebinds_to_this_computer(self):
        controller = self.make(lan_enabled=True)
        with patch.object(pairing, "lan_addresses", return_value=["192.168.1.20"]):
            controller.apply(True, 0)
        controller.window.settings["lan_enabled"] = False
        controller.apply(True, 0)
        self.assertEqual(controller.server.host, "127.0.0.1")


class LanAddressPolicyTests(unittest.TestCase):
    def test_lan_means_private_loopback_link_local_and_shared_space(self):
        from core.system.integration import _lan_ip

        for host in (
            "192.168.1.20",
            "10.0.0.5",
            "172.16.3.4",
            "127.0.0.1",
            "169.254.1.1",
            "fd00::1",
            "100.64.0.1",
            "100.127.255.254",
        ):
            self.assertTrue(_lan_ip(host), host)
        for host in ("8.8.8.8", "100.63.255.255", "100.128.0.0", "example.com", "2001:4860:4860::8888", ""):
            self.assertFalse(_lan_ip(host), host)


if __name__ == "__main__":
    unittest.main()


try:
    import cryptography  # noqa: F401

    HAVE_CRYPTO = True
except ImportError:
    HAVE_CRYPTO = False


@unittest.skipUnless(HAVE_CRYPTO, "needs the cryptography package")
class HttpsServerTests(unittest.TestCase):
    def setUp(self):
        import tempfile

        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cert, self.key = self.tmp / "c.pem", self.tmp / "k.pem"
        pairing.make_self_signed_certificate(self.cert, self.key, ["localhost", "127.0.0.1", "192.168.1.20"])

    def test_the_certificate_has_a_fingerprint_and_the_key_is_private(self):
        fp = pairing.certificate_fingerprint(self.cert)
        self.assertRegex(fp, r"^([0-9A-F]{2}:){31}[0-9A-F]{2}$")
        if os.name != "nt":
            self.assertEqual(self.key.stat().st_mode & 0o077, 0)

    def test_the_api_answers_over_tls_and_refuses_plain_http(self):
        import ssl
        import urllib.error
        import urllib.request

        book = pairing.PairingBook()
        server = integration.ApiServer(
            ApiService(FakeBackend(), TOKEN, pairing=book), 0, tls=(str(self.cert), str(self.key))
        )
        port = server.start()
        self.addCleanup(server.stop)
        context = ssl.create_default_context(cafile=str(self.cert))  # pinned: only this certificate is trusted
        request = urllib.request.Request(
            f"https://127.0.0.1:{port}/v1/history", headers={"Authorization": f"Bearer {TOKEN}"}
        )
        with urllib.request.urlopen(request, timeout=5, context=context) as response:
            self.assertEqual(response.status, 200)
        with self.assertRaises((urllib.error.URLError, ConnectionError, OSError)):
            urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/history", timeout=5).close()
        with self.assertRaises(urllib.error.URLError) as untrusted:  # an unknown certificate is not trusted
            urllib.request.urlopen(request, timeout=5, context=ssl.create_default_context()).close()
        self.assertIsInstance(untrusted.exception.reason, ssl.SSLError)

    def test_a_new_lan_address_renews_the_certificate_and_a_covering_one_is_kept(self):
        before = pairing.certificate_fingerprint(self.cert)
        names = ["localhost", "127.0.0.1", "192.168.1.20"]
        self.assertFalse(pairing.ensure_self_signed_certificate(self.cert, self.key, names))
        self.assertEqual(pairing.certificate_fingerprint(self.cert), before)
        self.assertTrue(pairing.ensure_self_signed_certificate(self.cert, self.key, names + ["192.168.1.77"]))
        self.assertNotEqual(pairing.certificate_fingerprint(self.cert), before)
        self.assertIn("192.168.1.77", pairing.certificate_names(self.cert))
        self.assertFalse(pairing.ensure_self_signed_certificate(self.cert, self.key, names + ["192.168.1.77"]))

    def test_a_missing_or_nearly_expired_certificate_is_made_again(self):
        names = ["localhost", "127.0.0.1"]
        gone = self.tmp / "none.pem"
        self.assertTrue(pairing.ensure_self_signed_certificate(gone, self.tmp / "none-key.pem", names))
        self.assertTrue(pairing.ensure_self_signed_certificate(self.cert, self.key, names, renew_days=10_000))

    def test_switching_https_on_or_off_restarts_the_running_server(self):
        import socket

        from ui.system.tools import ApiController

        class Window(QWidget):
            pass

        window = Window()
        window.settings = {"lan_enabled": True}
        self.addCleanup(window.deleteLater)
        with patch("ui.system.qt_bridge.API_TOKEN_PATH", self.tmp / "token"):
            controller = ApiController(window)
        self.addCleanup(controller.stop)
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        with (
            patch.object(pairing, "lan_addresses", return_value=["192.168.1.20"]),
            patch.object(ApiController, "tls_files", staticmethod(lambda: (str(self.cert), str(self.key)))),
        ):
            self.assertEqual(controller.apply(True, port), "")
            first = controller.server
            self.assertFalse(controller.secure)
            window.settings["lan_https"] = True
            self.assertEqual(controller.apply(True, port), "")
            self.assertIsNot(controller.server, first, "HTTPS was turned on but the old HTTP server kept running")
            self.assertTrue(controller.secure)
            second = controller.server
            self.assertEqual(controller.apply(True, port), "")
            self.assertIs(controller.server, second, "nothing changed, so the server is kept")
            window.settings["lan_https"] = False
            self.assertEqual(controller.apply(True, port), "")
            self.assertIsNot(controller.server, second)
            self.assertFalse(controller.secure)

    def test_a_bad_certificate_stops_the_server_from_starting(self):
        import ssl

        bad = self.tmp / "bad.pem"
        bad.write_text("not a certificate")
        server = integration.ApiServer(ApiService(FakeBackend(), TOKEN), 0, tls=(str(bad), str(self.key)))
        with self.assertRaises((ssl.SSLError, OSError)):
            server.start()
        self.assertFalse(server.running)

    def test_pairing_url_scheme(self):
        self.assertTrue(pairing.pairing_url("h", 1, "t", secure=True).startswith("https://"))
        self.assertTrue(pairing.pairing_url("h", 1, "t").startswith("http://"))


class PairDialogHttpsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_the_https_switch_changes_the_pairing_link_and_reverts_on_error(self):
        from ui.dialogs.reach_dialogs import PairDialog

        calls = []
        dialog = PairDialog(
            pairing.PairingBook(),
            8765,
            True,
            lambda on: "",
            None,
            addresses=["10.0.0.5"],
            https_on=False,
            set_https=lambda on: calls.append(on) or "",
            fingerprint=lambda: "AB:CD",
        )
        self.assertTrue(dialog.new_code().startswith("http://"))
        dialog.https_check.setChecked(True)
        self.assertEqual(calls, [True])
        self.assertTrue(dialog.new_code().startswith("https://"))
        self.assertIn("AB:CD", dialog.note.text())
        failing = PairDialog(
            pairing.PairingBook(),
            8765,
            True,
            lambda on: "",
            None,
            addresses=["10.0.0.5"],
            set_https=lambda on: "no certificate",
        )
        failing.https_check.setChecked(True)
        self.assertFalse(failing.https_check.isChecked())
        self.assertIn("no certificate", failing.note.text())

    def test_without_the_callback_the_switch_is_hidden(self):
        from ui.dialogs.reach_dialogs import PairDialog

        dialog = PairDialog(pairing.PairingBook(), 8765, True, lambda on: "", None, addresses=["10.0.0.5"])
        self.assertTrue(dialog.https_check.isHidden())
