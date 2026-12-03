"""The bandwidth schedule dialog's Days column."""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "ui"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _testkit  # noqa: E402

_testkit.install_quiet_qt_handler()

from PySide6.QtWidgets import QApplication, QMessageBox, QTableWidgetItem  # noqa: E402

from dialogs_schedule import BandwidthScheduleDialog  # noqa: E402


class ScheduleDaysDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make(self, days):
        return BandwidthScheduleDialog([{"start": "09:00", "end": "17:00", "limit_kbps": 100, "days": days}], {})

    def test_days_are_shown_and_saved(self):
        dialog = self.make([0, 1, 2, 3, 4])
        self.assertEqual(dialog.table.item(0, 3).text(), "Mon-Fri")
        dialog._save()
        self.assertEqual(dialog.result_schedules()[0]["days"], [0, 1, 2, 3, 4])

    def test_empty_days_means_every_day(self):
        dialog = self.make([])
        dialog._save()
        self.assertEqual(dialog.result_schedules()[0]["days"], [])

    def test_bad_days_are_refused_with_a_message(self):
        dialog = self.make([])
        dialog.table.setItem(0, 3, QTableWidgetItem("funday"))
        with patch.object(QMessageBox, "exec", return_value=0) as shown:
            dialog._save()
        shown.assert_called_once()
        self.assertEqual(dialog.result_schedules()[0].get("days"), [])      # nothing was saved


if __name__ == "__main__":
    unittest.main()
