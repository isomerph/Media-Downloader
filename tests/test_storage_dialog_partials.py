"""The storage cleanup dialog offers an age rule and moves stale partials to a _stale folder by default."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QMessageBox

import _testkit  # noqa: F401  (must be first)
from core.downloads.queue_manager import QueueManager
from ui.dialogs.dialogs_storage import StorageCleanupDialog

app = QApplication.instance() or QApplication([])


class StorageDialog(unittest.TestCase):
    def test_old_partial_is_moved_not_deleted(self):
        with tempfile.TemporaryDirectory() as d:
            old = Path(d) / "a.mp4.part"
            new = Path(d) / "b.mp4.part"
            old.write_text("x")
            new.write_text("x")
            past = time.time() - 40 * 86400
            os.utime(old, (past, past))
            dialog = StorageCleanupDialog(d, QueueManager())
            self.addCleanup(dialog.close)
            self.assertEqual(dialog.partial_action.currentData(), "stale")
            dialog.partial_age.setCurrentIndex(dialog.partial_age.findData(30))
            with (
                patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
                patch.object(QMessageBox, "information"),
            ):
                dialog._remove_partials()
            self.assertTrue((Path(d) / "_stale" / "a.mp4.part").exists())
            self.assertTrue(new.exists())
            self.assertFalse(old.exists())


if __name__ == "__main__":
    unittest.main()
