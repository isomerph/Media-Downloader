"""P09: choosing "Recommended" after a profile puts back the options and folder from before the profile."""

import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit

import _testkit  # noqa: F401
from ui.pages.options_panel import OptionsPanel
from ui.window.controllers.profiles import ProfilesController


def make_window():
    w = mock.MagicMock()
    w.options_panel = OptionsPanel()
    w.folder_edit = QLineEdit("/downloads/mine")
    w.media_type_combo = QComboBox()
    w.media_type_combo.addItem("Video", "video")
    w.media_type_combo.addItem("Audio", "audio")
    w.settings = {}
    w.video_tabs = {}
    w._pending_quality_preset = None
    w._pre_profile_state = None
    return w


class ProfileResetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_recommended_restores_what_a_profile_changed(self):
        w = make_window()
        ctl = ProfilesController(w)
        w._apply_download_profile = ctl._apply_download_profile
        before = w.options_panel.current_settings_dict()
        profile = {
            "id": "p1",
            "name": "P",
            "settings": dict(before, retry_exponential=True, max_retries=7),
            "destination": "/profile/folder",
            "quick_preset": "",
            "format": {},
        }
        with mock.patch("ui.window.controllers.profiles.load_download_profiles", return_value=[profile]):
            ctl._apply_download_profile("p1")
            self.assertEqual(w.folder_edit.text(), "/profile/folder")
            self.assertTrue(w.options_panel.current_settings_dict()["retry_exponential"])
            w.download_preset_combo.currentData.return_value = ""
            ctl._on_download_preset_changed(0)
        self.assertEqual(w.folder_edit.text(), "/downloads/mine")
        after = w.options_panel.current_settings_dict()
        self.assertFalse(after["retry_exponential"])
        self.assertEqual(after["max_retries"], before["max_retries"])
        self.assertIsNone(w._pre_profile_state)

    def test_switching_between_profiles_keeps_the_original_state(self):
        w = make_window()
        ctl = ProfilesController(w)
        before = w.options_panel.current_settings_dict()
        profiles = [
            {"id": "a", "name": "A", "settings": dict(before, max_retries=2), "destination": "/a", "quick_preset": "", "format": {}},
            {"id": "b", "name": "B", "settings": dict(before, max_retries=9), "destination": "/b", "quick_preset": "", "format": {}},
        ]  # fmt: skip
        with mock.patch("ui.window.controllers.profiles.load_download_profiles", return_value=profiles):
            ctl._apply_download_profile("a")
            ctl._apply_download_profile("b")
            w.download_preset_combo.currentData.return_value = ""
            ctl._on_download_preset_changed(0)
        self.assertEqual(w.options_panel.current_settings_dict()["max_retries"], before["max_retries"])
        self.assertEqual(w.folder_edit.text(), "/downloads/mine")

    def test_recommended_with_no_profile_changes_nothing(self):
        w = make_window()
        ctl = ProfilesController(w)
        before = w.options_panel.current_settings_dict()
        w.options_panel.retry_exponential_check.setChecked(True)
        w.download_preset_combo.currentData.return_value = ""
        ctl._on_download_preset_changed(0)
        self.assertTrue(w.options_panel.current_settings_dict()["retry_exponential"])
        self.assertNotEqual(before, w.options_panel.current_settings_dict())


if __name__ == "__main__":
    unittest.main()
