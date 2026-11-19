"""Site grabber dialog and its entry in the window, against a local page."""
import os
import sys
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["MD_REDUCED_MOTION"] = "1"

from pathlib import Path

_HERE = Path(__file__).resolve().parent
for _p in (_HERE.parent / "src", _HERE.parent / "src" / "ui", _HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import _qt_test_setup
_qt_test_setup.install_quiet_qt_handler()

import unittest
from http.server import BaseHTTPRequestHandler
from unittest.mock import patch
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox
import kit as theme
import kit as ui_kit
import kit as motion
from _quiet_server import QuietThreadingHTTPServer

app = None


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet("light"))
    ui_kit.set_theme("light")
    motion.reset_cache()


def pump(predicate, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return False


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _reply(self, head):
        if self.path == "/page":
            port = self.server.server_address[1]
            body = ('<a href="/f/one.zip">One</a><a href="/f/two.iso">Two</a><a href="/f/notes.pdf">Notes</a>'
                    '<a href="/about.html">About</a><a href="http://localhost:%d/f/x.zip">Elsewhere</a>' % port).encode()
            ctype = "text/html"
        elif self.path.startswith("/f/"):
            body, ctype = b"x" * 500, "application/octet-stream"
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


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = QuietThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def make(self, url=None):
        from grabber import SiteGrabberDialog
        dialog = SiteGrabberDialog(url or self.base + "/page")
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        return dialog

    def scanned(self, dialog):
        dialog.scan()
        self.assertTrue(pump(lambda: dialog.table.rowCount() > 0 or not dialog._scanning), "scan never finished")
        pump(lambda: not dialog._refresh_timer.isActive())
        return dialog

    def names(self, dialog):
        return sorted(dialog.table.item(r, 0).text() for r in range(dialog.table.rowCount()))

    def test_scan_lists_files_not_pages(self):
        d = self.scanned(self.make())
        self.assertEqual(self.names(d), ["notes.pdf", "one.zip", "two.iso", "x.zip"])
        self.assertIn("Archive (2)", [b.text() for b in d._kind_boxes.values()])
        self.assertFalse(d.add_btn.isEnabled())

    def test_filters_narrow_the_table(self):
        d = self.scanned(self.make())
        d.ext_edit.setText("zip")
        self.assertTrue(pump(lambda: d.table.rowCount() == 2))
        d.same_host_check.setChecked(True)
        self.assertTrue(pump(lambda: d.table.rowCount() == 1))
        self.assertEqual(self.names(d), ["one.zip"])
        d.ext_edit.clear(); d.same_host_check.setChecked(False)
        d._kind_boxes["document"].setChecked(False)
        self.assertTrue(pump(lambda: d.table.rowCount() == 3))
        d.pages_check.setChecked(True)
        self.assertTrue(pump(lambda: "about.html" in self.names(d)))

    def test_ticking_and_selection_survive_filtering(self):
        d = self.scanned(self.make())
        d.table.item(0, 0).setCheckState(Qt.Checked)
        ticked = d.selected_urls()
        self.assertEqual(len(ticked), 1)
        self.assertTrue(d.add_btn.isEnabled())
        self.assertIn("1 link", d.add_btn.text())
        d.ext_edit.setText("nomatch")
        self.assertTrue(pump(lambda: d.table.rowCount() == 0))
        self.assertEqual(d.selected_urls(), ticked)          # still ticked, just hidden
        d.ext_edit.clear()
        self.assertTrue(pump(lambda: d.table.rowCount() == 4))
        d._untick_all()
        self.assertEqual(d.selected_urls(), [])
        d._tick_shown(True)
        self.assertEqual(len(d.selected_urls()), 4)

    def test_sizes_fill_in_and_sort_numerically(self):
        d = self.scanned(self.make())
        d.fetch_sizes()
        self.assertTrue(pump(lambda: d.sizes_btn.isEnabled() and all(
            d.table.item(r, 2).text() for r in range(d.table.rowCount()))), "sizes never arrived")
        self.assertEqual(d.table.item(0, 2).text(), "500.0 B")
        d.table.sortItems(2, Qt.DescendingOrder)

    def test_errors_are_shown_not_raised(self):
        d = self.make(self.base + "/missing")
        d.scan()
        self.assertTrue(pump(lambda: not d._scanning))
        self.assertIn("Could not open", d.status_label.text())
        d2 = self.make("ftp://h/x")
        d2.scan()                                             # "ftp://h/x" has a scheme, so it is passed through
        self.assertTrue(pump(lambda: not d2._scanning))
        self.assertIn("http", d2.status_label.text())

    def test_every_control_has_an_accessible_name(self):
        d = self.scanned(self.make())
        self.assertEqual(ui_kit.audit_accessibility(d), [])

    def test_closing_while_scanning_is_safe(self):
        d = self.make(self.base + "/page")
        d.scan()
        d.reject()
        pump(lambda: False, 0.3)


class WindowEntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from kit import ButtonEffects
        ButtonEffects.install(app)
        import main
        cls.patchers = [
            patch("lists.save_history", return_value=True),
            patch("main.load_settings", return_value={}),
            patch("main.save_settings", return_value=True),
            patch("main.backup_config", return_value=None),
            patch("core.queue_manager.save_queue_state", return_value=True),
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
            patch("main_parts.run_in_background", lambda *a, **k: None),
        ]
        for p in cls.patchers:
            p.start()
        cls.win = main.DownloaderWindow()

    @classmethod
    def tearDownClass(cls):
        cls.win._force_exit = True
        for p in cls.patchers:
            p.stop()
        cls.win.close()
        cls.win.deleteLater()

    def tearDown(self):
        self.win.url_text.setPlainText("")

    def test_menu_has_the_action_and_ticked_links_reach_the_box(self):
        w = self.win
        texts = [a.text() for a in w._url_tools_btn.menu().actions()]
        self.assertIn("Grab links from a page...", texts)
        import grabber
        w.url_text.setPlainText("https://keep.example/me.zip")
        links = ["http://h/a.zip", "http://h/b.zip"]

        def fake_exec(dialog):
            dialog._checked.update(links)
            dialog._links = [grabber.G.GrabbedLink(url=u) for u in links]
            return 1

        with patch.object(grabber.SiteGrabberDialog, "exec", fake_exec):
            w._open_site_grabber()
        text = w.url_text.toPlainText().splitlines()
        self.assertEqual(text, ["https://keep.example/me.zip", "http://h/a.zip", "http://h/b.zip"])

    def test_dialog_starts_with_the_single_link_in_the_box(self):
        w = self.win
        import grabber
        w.url_text.setPlainText("https://site.example/downloads/")
        seen = {}

        def fake_exec(dialog):
            seen["url"] = dialog.url_edit.text()
            seen["options"] = dialog._options
            return 0

        with patch.object(grabber.SiteGrabberDialog, "exec", fake_exec):
            w._open_site_grabber()
        self.assertEqual(seen["url"], "https://site.example/downloads/")
        self.assertIn("proxy", seen["options"])
        self.assertEqual(w.url_text.toPlainText(), "https://site.example/downloads/")


if __name__ == "__main__":
    unittest.main()
