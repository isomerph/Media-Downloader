"""The options tabs each hold their own controls, and the custom filename box follows the chosen format."""

import unittest

from PySide6.QtWidgets import QApplication

import _testkit  # noqa: F401
from ui.pages.panels import OptionsPanel

app = QApplication.instance() or QApplication([])


class OptionsTabsTests(unittest.TestCase):
    def setUp(self):
        self.panel = OptionsPanel()
        self.tabs = self.panel._collapsed_frame

    def tearDown(self):
        self.panel.deleteLater()

    def page(self, name):
        for i in range(self.tabs.count()):
            if self.tabs.tabText(i) == name:
                return self.tabs.widget(i)
        self.fail(name)

    def test_controls_live_on_their_own_tabs(self):
        p = self.panel
        expect = {
            "Format": p.container_combo,
            "Audio": p.audio_format_combo,
            "Subtitles": p.sub_lang_edit,
            "Metadata": p.download_thumb_check,
            "Files": p.filename_format_combo,
            "Authentication": p.cookie_profile_combo,
            "Extras": p.virus_scan_combo,
            "Processing": p.clip_enabled_check,
        }
        for name, widget in expect.items():
            self.assertTrue(self.page(name).isAncestorOf(widget), name)

    def test_custom_box_shows_the_preset_and_keeps_the_users_text(self):
        p = self.panel
        p.filename_format_combo.setCurrentText("Custom")
        p.custom_filename_edit.setText("CON")
        p.filename_format_combo.setCurrentText("Title")
        self.assertFalse(p.custom_filename_edit.isEnabled())
        self.assertEqual(p.custom_filename_edit.text(), "%(title)s.%(ext)s")
        self.assertEqual(p.custom_filename_template(), "CON")
        p.filename_format_combo.setCurrentText("Title + ID")
        p.filename_format_combo.setCurrentText("Custom")
        self.assertEqual(p.custom_filename_edit.text(), "CON")


if __name__ == "__main__":
    unittest.main()
