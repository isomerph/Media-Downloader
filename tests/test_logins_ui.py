"""Site logins dialog, download Properties dialog and their entry points."""
import os
import sys
import tempfile
import shutil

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
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
import kit as theme
import kit as ui_kit
import kit as motion
from core import logins as L

app = None


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet("light"))
    ui_kit.set_theme("light")
    motion.reset_cache()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = self.tmp / "logins.json"
        patcher = patch.object(L, "LOGINS_PATH", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def keep(self, dialog):
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        return dialog


class SiteLoginsDialogTests(Base):
    def test_add_edit_and_remove(self):
        from logins import SiteLoginsDialog
        d = self.keep(SiteLoginsDialog(path=self.path))
        d.host_edit.setText("files.example.com"); d.user_edit.setText("bob"); d.password_edit.setText("s3cret")
        d.save_btn.click()
        self.assertEqual(d.table.rowCount(), 1)
        self.assertEqual(d.table.item(0, 2).text(), "•" * 8)              # the password is never shown in the list
        self.assertEqual(L.load_logins(self.path)[0]["password"], "s3cret")
        d.table.selectRow(0)
        self.assertEqual((d.host_edit.text(), d.user_edit.text(), d.password_edit.text()), ("files.example.com", "bob", "s3cret"))
        d.password_edit.setText("changed"); d.save_btn.click()
        self.assertEqual(d.table.rowCount(), 1)
        self.assertEqual(L.load_logins(self.path)[0]["password"], "changed")
        d.table.selectRow(0); d.remove_btn.click()
        self.assertEqual(d.table.rowCount(), 0)
        self.assertEqual(L.load_logins(self.path), [])

    def test_empty_entries_are_not_saved_and_names_exist(self):
        from logins import SiteLoginsDialog
        d = self.keep(SiteLoginsDialog(path=self.path))
        d.save_btn.click()
        self.assertEqual(L.load_logins(self.path), [])
        self.assertEqual(ui_kit.audit_accessibility(d), [])


class PropertiesDialogTests(Base):
    ITEM = {"url": "https://files.example.com/a/pack.zip",
            "options": {"_job_kind": "direct", "direct_headers": {"Referer": "https://old/", "X-Keep": "1"},
                        "direct_connections": 6, "ratelimit": 2048 * 1024}}

    def test_starts_with_the_item_values_and_returns_only_what_changed_in_form(self):
        from logins import DownloadPropertiesDialog
        d = self.keep(DownloadPropertiesDialog(self.ITEM))
        self.assertEqual(d.url_edit.text(), self.ITEM["url"])
        self.assertEqual(d.referer_edit.text(), "https://old/")
        self.assertEqual(d.limit_spin.value(), 2048)
        self.assertEqual(d.connections_spin.value(), 6)
        values = d.values()
        self.assertEqual(values["overrides"]["direct_headers"], {"Referer": "https://old/", "X-Keep": "1"})
        self.assertIsNone(values["login"])
        d.url_edit.setText("https://files.example.com/fresh/pack.zip?sig=2")
        d.referer_edit.setText("")
        d.agent_edit.setText("UA/1")
        d.limit_spin.setValue(0)
        d.connections_spin.setValue(2)
        d.user_edit.setText("bob"); d.password_edit.setText("pw")
        values = d.values()
        self.assertEqual(values["url"], "https://files.example.com/fresh/pack.zip?sig=2")
        self.assertEqual(values["overrides"], {"ratelimit": None, "direct_connections": 2,
                                               "direct_headers": {"X-Keep": "1", "User-Agent": "UA/1"}})
        self.assertEqual(values["login"], ("files.example.com", "bob", "pw"))

    def test_a_media_item_has_no_connection_setting(self):
        from logins import DownloadPropertiesDialog
        d = self.keep(DownloadPropertiesDialog({"url": "https://y/watch?v=1", "options": {}}))
        self.assertFalse(d.connections_spin.isEnabled())
        self.assertNotIn("direct_connections", d.values()["overrides"])
        self.assertEqual(ui_kit.audit_accessibility(d), [])

    def test_note_tells_whether_a_login_is_saved(self):
        from logins import DownloadPropertiesDialog
        L.set_login("files.example.com", "amy", "x")
        d = self.keep(DownloadPropertiesDialog(self.ITEM))
        self.assertIn("amy", d.login_note.text())
        d.url_edit.setText("https://nowhere.example.org/x")
        self.assertIn("nowhere.example.org", d.login_note.text())


class QueueEntryTests(Base):
    def _widget(self):
        from lists import QueueWidget
        from core.base import SynchronousScheduler
        from core.queue_manager import QueueManager
        import core.base as base
        patcher = patch.object(base, "HISTORY_PATH", self.tmp / "history.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(manager.shutdown, 200)
        manager.queue_settings = {"Later": {"paused": True}}
        starter = patch.object(manager, "_start_worker", lambda item_id: None)
        starter.start()
        self.addCleanup(starter.stop)
        widget = QueueWidget(manager, lambda: False)
        self.addCleanup(widget.deleteLater)
        return manager, widget

    def test_properties_is_in_the_menu_for_waiting_items_only(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QMenu
        manager, widget = self._widget()
        item_id = manager.enqueue("https://h.test/a.zip", {"_job_kind": "direct", "direct_folder": str(self.tmp)},
                                  "a.zip", str(self.tmp), queue="Later")
        seen = []

        class Spy(QMenu):
            def exec(self, *a):
                seen.append([x.text() for x in self.actions()])

        with patch("lists.QMenu", Spy):
            widget._show_item_menu(item_id, QPoint(0, 0))
            manager.queue_items[item_id]["status"] = "Downloading"
            widget._show_item_menu(item_id, QPoint(0, 0))
        self.assertEqual(seen[0][0], "Properties...")
        self.assertNotIn("Properties...", seen[1])

    def test_saving_properties_saves_the_login_and_replaces_the_item(self):
        manager, widget = self._widget()
        item_id = manager.enqueue("https://h.test/a.zip", {"_job_kind": "direct", "direct_folder": str(self.tmp)},
                                  "a.zip", str(self.tmp), queue="Later")
        values = {"url": "https://h.test/fresh/a.zip", "overrides": {"ratelimit": 1024 * 1024},
                  "login": ("h.test", "bob", "pw")}
        with patch("logins.DownloadPropertiesDialog.exec", return_value=1), \
                patch("logins.DownloadPropertiesDialog.values", return_value=values):
            widget._edit_properties(item_id)
        self.assertEqual(L.login_for("https://h.test/x"), ("bob", "pw"))
        self.assertIsNone(manager.get_item(item_id))
        (new,) = [i for i in manager.queue_items.values()]
        self.assertEqual(new["url"], "https://h.test/fresh/a.zip")
        self.assertEqual(new["options"]["ratelimit"], 1024 * 1024)
        self.assertNotIn("pw", str(new))

    def test_cancelled_dialog_changes_nothing(self):
        manager, widget = self._widget()
        item_id = manager.enqueue("https://h.test/a.zip", {"_job_kind": "direct", "direct_folder": str(self.tmp)},
                                  "a.zip", str(self.tmp), queue="Later")
        with patch("logins.DownloadPropertiesDialog.exec", return_value=0):
            widget._edit_properties(item_id)
        self.assertIsNotNone(manager.get_item(item_id))
        self.assertEqual(L.load_logins(self.path), [])


if __name__ == "__main__":
    unittest.main()
