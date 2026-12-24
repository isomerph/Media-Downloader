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


if __name__ == "__main__":
    unittest.main()
