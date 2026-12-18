"""UI-3: the Add page shows what is running and links to Downloads."""

import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

import _testkit  # noqa: F401
from ui import main

app = QApplication.instance() or QApplication([])


class ActiveStripTests(unittest.TestCase):
    def test_strip_appears_with_activity_and_opens_downloads(self):
        w = main.DownloaderWindow()
        self.addCleanup(w.close)
        w._show_page("download")
        self.assertFalse(w.active_strip.isVisibleTo(w))
        counts = {"active": 2, "queued": 3, "paused": 0}
        with patch.object(w.queue_manager, "summary_counts", return_value=counts):
            w._refresh_nav_badge()
        self.assertTrue(w.active_strip.isVisibleTo(w))
        self.assertIn("2 downloading, 3 waiting", w.active_strip.text())
        w.active_strip.click()
        self.assertEqual(w.topbar_context_label.text(), "Downloads")
        with patch.object(w.queue_manager, "summary_counts", return_value={"active": 0, "queued": 0, "paused": 0}):
            w._refresh_nav_badge()
        self.assertFalse(w.active_strip.isVisibleTo(w))


if __name__ == "__main__":
    unittest.main()
