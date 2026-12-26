"""The Diagnostics Center shows the engine counters and the hidden-error counts."""

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _testkit  # noqa: E402

_testkit.install_quiet_qt_handler()

from PySide6.QtWidgets import QApplication  # noqa: E402

from core.downloads.engine_metrics import engine_metrics  # noqa: E402
from core.system import suppressed  # noqa: E402
from ui.dialogs import dialogs_deps_sites as D  # noqa: E402


class EngineViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        engine_metrics.reset()
        suppressed.reset()
        self.addCleanup(engine_metrics.reset)
        self.addCleanup(suppressed.reset)

    def make(self):
        with patch.object(D, "run_in_background"):  # no real checks (they would touch the network)
            dialog = D.DependencyDialog("/tmp", startup=True)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_counters_and_hidden_errors_are_shown(self):
        engine_metrics.record("files.example.org", "downloads")
        engine_metrics.record("files.example.org", "rate_limited", 3)
        engine_metrics.note_connections("files.example.org", 8)
        suppressed.record("somewhere.test", ValueError("boom"))
        text = self.make().engine_text.toPlainText()
        self.assertIn("files.example.org", text)
        self.assertIn("rate_limited: 3", text)
        self.assertIn("peak_connections: 8", text)
        self.assertIn("somewhere.test", text)

    def test_empty_state_says_so_and_refresh_picks_up_new_numbers(self):
        dialog = self.make()
        self.assertIn("No engine metrics recorded", dialog.engine_text.toPlainText())
        engine_metrics.record("late.example.org", "retries")
        dialog.refresh_engine_text()
        self.assertIn("late.example.org", dialog.engine_text.toPlainText())


if __name__ == "__main__":
    unittest.main()
