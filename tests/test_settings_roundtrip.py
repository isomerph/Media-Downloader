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

    def test_cookie_quick_pick_survives_apply(self):
        once, twice = self._roundtrip(cookie_source="Firefox")
        self.assertEqual((once["cookie_source"], twice["cookie_source"]), ("Firefox", "Firefox"))

    def test_audio_mode_and_format_survive(self):
        once, twice = self._roundtrip(media_type="audio", audio_format="MP3")
        self.assertEqual((once["media_type"], twice["media_type"]), ("audio", "audio"))
        self.assertEqual(twice["audio_format"], once["audio_format"])

    def test_what_to_download_survives(self):
        for scope in ("media", "subtitles", "thumbnail"):
            once, twice = self._roundtrip(download_scope=scope)
            self.assertEqual((once["download_scope"], twice["download_scope"]), (scope, scope))

    def test_every_quality_preset_and_a_stale_value_survive(self):
        from core.constants import VIDEO_QUALITY_PRESETS

        for quality in VIDEO_QUALITY_PRESETS:
            with self.subTest(quality=quality):
                once, twice = self._roundtrip(preferred_quality=quality)
                self.assertEqual(once["preferred_quality"], twice["preferred_quality"])
        # A saved value that no longer exists (an old preset name) must not break the next save.
        once, twice = self._roundtrip(preferred_quality="Gone preset")
        self.assertEqual(once["preferred_quality"], twice["preferred_quality"])
        self.assertTrue(twice["preferred_quality"])

    def test_every_preference_the_panel_saves_is_a_known_setting(self):
        from core.base import validate_settings

        saved = OptionsPanel().current_settings_dict()
        cleaned = validate_settings(dict(saved))
        for key in saved:
            self.assertIn(key, cleaned, f"{key} is saved by the panel but dropped by validate_settings")


class CookieProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_deleted_profile_sends_no_cookies_and_says_so(self):
        panel = OptionsPanel()
        panel.cookie_profile_combo.addItem("Gone", "ghost-id")
        panel.cookie_profile_combo.setCurrentIndex(panel.cookie_profile_combo.count() - 1)
        panel.cookie_source_combo.setCurrentText("Chrome")  # must NOT be used instead of the missing profile
        with self.assertLogs("ui.pages.options_values", level="WARNING"):
            self.assertEqual(panel.cookie_ydl_options(), {})


if __name__ == "__main__":
    unittest.main()
