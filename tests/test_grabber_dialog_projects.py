"""The site grabber dialog's saved projects: save, restore without any network, delete."""

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _testkit  # noqa: E402

_testkit.install_quiet_qt_handler()

from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox  # noqa: E402

import core.base as base  # noqa: E402
from core.net import grabber as G  # noqa: E402
from core.net import grabber_projects as GP  # noqa: E402
from ui.dialogs.grabber import SiteGrabberDialog  # noqa: E402


class GrabberDialogProjectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        patcher = patch.object(base, "HISTORY_PATH", self.dir / "h.json")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_save_then_open_restores_address_settings_and_links(self):
        dialog = SiteGrabberDialog("https://example.com/files/")
        self.addCleanup(dialog.deleteLater)
        dialog.max_pages_spin.setValue(7)
        dialog.crawl_robots.setChecked(False)
        dialog._links = [G.GrabbedLink("https://example.com/files/a.zip", "a", "archive", ".zip")]
        with patch.object(QInputDialog, "getText", return_value=("My site", True)):
            dialog.save_project()
        self.assertEqual(dialog.project_combo.count(), 1)

        other = SiteGrabberDialog("")
        self.addCleanup(other.deleteLater)
        self.assertEqual(other.project_combo.count(), 1)
        other.open_project()
        self.assertEqual(other.url_edit.text(), "https://example.com/files/")
        self.assertEqual(other.max_pages_spin.value(), 7)
        self.assertFalse(other.crawl_robots.isChecked())
        self.assertEqual([link.name for link in other._links], ["a.zip"])

    def test_delete_asks_first_and_removes(self):
        project = GP.create_project("x", "https://example.com/")
        dialog = SiteGrabberDialog("")
        self.addCleanup(dialog.deleteLater)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            dialog.delete_project()
        self.assertEqual(len(GP.list_projects()), 1)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            dialog.delete_project()
        self.assertEqual(GP.list_projects(), [])
        self.assertEqual(dialog.project_combo.count(), 0)
        self.assertFalse(dialog.project_open_btn.isEnabled())
        self.assertIsNotNone(project)

    def test_workers_are_saved_and_restored(self):
        dialog = SiteGrabberDialog("https://example.com/")
        self.addCleanup(dialog.deleteLater)
        dialog.workers_spin.setValue(3)
        with patch.object(QInputDialog, "getText", return_value=("w", True)):
            dialog.save_project()
        self.assertEqual(GP.list_projects()[0].settings["workers"], 3)
        other = SiteGrabberDialog("")
        self.addCleanup(other.deleteLater)
        other.open_project()
        self.assertEqual(other.workers_spin.value(), 3)

    def test_rerun_opens_then_scans(self):
        GP.create_project("x", "https://example.com/")
        dialog = SiteGrabberDialog("")
        self.addCleanup(dialog.deleteLater)
        with patch.object(SiteGrabberDialog, "scan") as scan:
            dialog.rerun_project()
        scan.assert_called_once()
        self.assertEqual(dialog.url_edit.text(), "https://example.com/")

    def test_401_asks_once_saves_login_and_rescans_but_not_forever(self):
        dialog = SiteGrabberDialog("https://example.com/private/")
        self.addCleanup(dialog.deleteLater)
        answers = iter([("bob", True), ("pw", True)])
        with (
            patch.object(QInputDialog, "getText", side_effect=lambda *a, **k: next(answers)),
            patch("core.net.logins.set_login") as set_login,
            patch.object(SiteGrabberDialog, "scan") as scan,
        ):
            dialog._on_sign_in_needed("example.com")
            set_login.assert_called_once_with("example.com", "bob", "pw")
            scan.assert_called_once()
            dialog._on_sign_in_needed("example.com")  # refused again: no second prompt
            set_login.assert_called_once()
            scan.assert_called_once()

    def test_401_over_plain_http_never_prompts(self):
        dialog = SiteGrabberDialog("http://example.com/")
        self.addCleanup(dialog.deleteLater)
        with patch.object(QInputDialog, "getText") as ask:
            dialog._on_sign_in_needed("example.com")
        ask.assert_not_called()


if __name__ == "__main__":
    unittest.main()
