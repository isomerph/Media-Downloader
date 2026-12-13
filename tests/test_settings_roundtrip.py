"""Saved settings load back unchanged: the options panel loads back what it saved (audio mode included)."""

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _testkit  # noqa: E402

_testkit.install_quiet_qt_handler()

from PySide6.QtWidgets import QApplication  # noqa: E402

from ui.pages.panels import OptionsPanel  # noqa: E402


class RoundTripTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _roundtrip(self, **changes):
        first = OptionsPanel()
        settings = first.current_settings_dict()
        settings.update(changes)
        first.apply_settings(settings)
        second = OptionsPanel()
        second.apply_settings(first.current_settings_dict())
        return first.current_settings_dict(), second.current_settings_dict()

    def test_current_settings_are_stable_across_apply(self):
        once, twice = self._roundtrip()
        self.assertEqual(once, twice)

    def test_audio_mode_and_format_survive(self):
        once, twice = self._roundtrip(media_type="audio", audio_format="MP3")
        self.assertEqual((once["media_type"], twice["media_type"]), ("audio", "audio"))
        self.assertEqual(twice["audio_format"], once["audio_format"])


if __name__ == "__main__":
    unittest.main()
