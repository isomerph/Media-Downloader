"""D15: custom output templates cannot escape the folder or choose the extension."""

import unittest

import _testkit  # noqa: F401
from core.downloads.template_check import MAX_TEMPLATE_LENGTH, safe_custom_template

DEFAULT = "%(title)s.%(ext)s"


class TemplateTests(unittest.TestCase):
    def check(self, text, want):
        self.assertEqual(safe_custom_template(text, DEFAULT), want, text)

    def test_good_templates_pass_through(self):
        self.check("%(uploader)s - %(title)s.%(ext)s", "%(uploader)s - %(title)s.%(ext)s")
        self.check("%(uploader)s - %(title)s", "%(uploader)s - %(title)s.%(ext)s")
        self.check("%(id)s.", "%(id)s.%(ext)s")

    def test_empty_and_junk_give_the_default(self):
        for text in ("", "   ", "...", "..", "\x00\n"):
            self.check(text, DEFAULT)

    def test_traversal_and_separators_are_removed(self):
        for text in ("../../etc/%(title)s", "..\\..\\x\\%(title)s", "/abs/%(title)s", "a/../b"):
            out = safe_custom_template(text, DEFAULT)
            self.assertNotIn("..", out)
            self.assertNotIn("/", out)
            self.assertNotIn("\\", out)

    def test_drive_prefix_loses_its_colon(self):
        self.check("C:%(title)s", "C_%(title)s.%(ext)s")

    def test_the_extension_is_always_the_real_one(self):
        self.check("%(title)s.%(ext)s.exe", "%(title)s.%(ext)s.exe.%(ext)s")
        self.check("%(title)s.bat", "%(title)s.bat.%(ext)s")

    def test_length_is_capped_and_control_characters_removed(self):
        out = safe_custom_template("a" * 500 + "\x00\x07", DEFAULT)
        self.assertLessEqual(len(out), MAX_TEMPLATE_LENGTH + len(".%(ext)s"))
        self.assertTrue(out.endswith("%(ext)s"))
        self.assertNotIn("\x00", out)

    def test_panel_and_queue_manager_agree(self):
        from PySide6.QtWidgets import QApplication

        from core.downloads.queue_manager import QueueManager  # noqa: F401
        from ui.pages.options_panel import OptionsPanel

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        panel = OptionsPanel()
        panel.filename_format_combo.setCurrentText("Custom")
        panel.custom_filename_edit.setText("../x/%(title)s.bat")
        self.assertEqual(panel.current_outtmpl(), safe_custom_template("../x/%(title)s.bat", DEFAULT))
        panel.deleteLater()

    def test_windows_device_names_get_an_underscore(self):
        self.assertEqual(safe_custom_template("CON", DEFAULT), "_CON.%(ext)s")
        self.assertEqual(safe_custom_template("nul.txt", DEFAULT), "_nul.txt.%(ext)s")
        self.assertEqual(safe_custom_template("console", DEFAULT), "console.%(ext)s")


if __name__ == "__main__":
    unittest.main()
