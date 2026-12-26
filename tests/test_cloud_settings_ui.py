"""The cloud upload settings: moving files asks first, and the connection test does not freeze the page (R13)."""

import unittest
from types import SimpleNamespace
from unittest import mock

import shiboken6
from PySide6.QtWidgets import QApplication, QMessageBox

import _testkit  # noqa: F401
from ui.window import cloud_settings


class CloudSettingsUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make(self, mode="copy"):
        saved = []
        window = SimpleNamespace(
            settings={"cloud_upload_mode": mode, "cloud_remote": "gdrive:Media"},
            _save_settings_now=lambda: saved.append(dict(window.settings)),
            folder_edit=SimpleNamespace(text=lambda: ""),
        )
        with mock.patch.object(cloud_settings.rclone, "find_rclone", return_value=""):
            widget = cloud_settings.CloudUploadSettings(window)
        self.addCleanup(lambda: shiboken6.isValid(widget) and widget.deleteLater())
        return widget, window, saved

    def pick_move(self, widget):
        widget.mode_combo.setCurrentIndex(widget.mode_combo.findData("move"))

    def test_declining_the_move_warning_goes_back_to_copy_and_saves_nothing(self):
        widget, window, saved = self.make()
        with mock.patch.object(cloud_settings.QMessageBox, "question", return_value=QMessageBox.No) as ask:
            self.pick_move(widget)
        ask.assert_called_once()
        self.assertEqual(widget.mode_combo.currentData(), "copy")
        self.assertEqual(window.settings["cloud_upload_mode"], "copy")
        self.assertEqual(saved, [])

    def test_the_site_folders_box_shows_and_saves_the_setting(self):
        widget, window, saved = self.make()
        self.assertEqual(widget.sites_edit.toPlainText(), "")
        widget.sites_edit.setPlainText("example.com = Videos")
        self.assertEqual(window.settings["cloud_site_folders"], "example.com = Videos")
        self.assertTrue(saved)

    def test_accepting_it_saves_move(self):
        widget, window, saved = self.make()
        with mock.patch.object(cloud_settings.QMessageBox, "question", return_value=QMessageBox.Yes):
            self.pick_move(widget)
        self.assertEqual(window.settings["cloud_upload_mode"], "move")
        self.assertTrue(saved)

    def test_going_back_to_copy_does_not_ask(self):
        widget, window, _saved = self.make(mode="move")
        with mock.patch.object(cloud_settings.QMessageBox, "question") as ask:
            widget.mode_combo.setCurrentIndex(widget.mode_combo.findData("copy"))
        ask.assert_not_called()
        self.assertEqual(window.settings["cloud_upload_mode"], "copy")

    def test_loading_saved_settings_never_asks(self):
        widget, _window, _saved = self.make()
        with mock.patch.object(cloud_settings.QMessageBox, "question") as ask:
            widget.set_from_settings({"cloud_upload_mode": "move", "cloud_remote": "x:", "cloud_upload_enabled": True})
        ask.assert_not_called()

    def test_the_test_button_is_disabled_while_running_and_shows_the_result(self):
        widget, _window, _saved = self.make()
        captured = {}

        def fake_background(fn, on_done=None, on_error=None, **_kw):
            captured.update(fn=fn, on_done=on_done, on_error=on_error)

        with mock.patch.object(cloud_settings, "run_in_background", fake_background):
            widget.test()
        self.assertFalse(widget.test_btn.isEnabled())
        captured["on_done"]((True, "Reachable: gdrive"))
        self.assertTrue(widget.test_btn.isEnabled())
        self.assertIn("Reachable: gdrive", widget.status.text())

        with mock.patch.object(cloud_settings, "run_in_background", fake_background):
            widget.test()
        captured["on_error"]("rclone took too long")
        self.assertTrue(widget.test_btn.isEnabled())
        self.assertEqual(widget.status.text(), "rclone took too long")

    def test_a_result_arriving_after_the_page_is_gone_does_not_crash(self):
        widget, _window, _saved = self.make()
        captured = {}
        with mock.patch.object(cloud_settings, "run_in_background", lambda fn, **kw: captured.update(kw)):
            widget.test()
        shiboken6.delete(widget)
        captured["on_done"]((True, "late"))  # must not raise


if __name__ == "__main__":
    unittest.main()
