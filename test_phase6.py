"""Phase 6 UI tests: first-run wizard, toast routing, and error banners."""

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication, QDialog

import ui_kit
from onboarding import FirstRunWizard, run_first_run_wizard


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])


class FirstRunWizardTests(unittest.TestCase):
    def test_wizard_has_three_pages(self):
        wizard = FirstRunWizard()
        self.assertEqual(wizard.pages.count(), 3)
        self.assertEqual(wizard.TOTAL_STEPS, 3)
        wizard.deleteLater()

    def test_next_disabled_until_terms_accepted(self):
        wizard = FirstRunWizard()
        self.assertFalse(wizard.next_btn.isEnabled())
        wizard.accept_check.setChecked(True)
        self.assertTrue(wizard.next_btn.isEnabled())
        wizard.deleteLater()

    def test_back_button_hidden_on_first_page(self):
        wizard = FirstRunWizard()
        self.assertFalse(wizard.back_btn.isVisible())
        wizard.pages.setCurrentIndex(1)
        self.assertTrue(wizard.back_btn.isVisible())
        wizard.deleteLater()

    def test_step_label_tracks_current_page(self):
        wizard = FirstRunWizard()
        self.assertIn("1", wizard.step_label.text())
        wizard.pages.setCurrentIndex(2)
        self.assertIn("3", wizard.step_label.text())
        wizard.deleteLater()

    def test_result_settings_video_best(self):
        wizard = FirstRunWizard()
        wizard.accept_check.setChecked(True)
        wizard.quality_combo.setCurrentIndex(0)  # video_best
        wizard.tray_check.setChecked(True)
        result = wizard.result_settings()
        self.assertEqual(result["media_type"], "video")
        self.assertEqual(result["preferred_quality"], "Best")
        self.assertTrue(result["minimize_to_tray"])
        wizard.deleteLater()

    def test_result_settings_video_1080(self):
        wizard = FirstRunWizard()
        wizard.quality_combo.setCurrentIndex(1)  # video_1080
        result = wizard.result_settings()
        self.assertEqual(result["media_type"], "video")
        self.assertEqual(result["preferred_quality"], "1080p")
        wizard.deleteLater()

    def test_result_settings_audio_only(self):
        wizard = FirstRunWizard()
        wizard.quality_combo.setCurrentIndex(2)  # audio
        result = wizard.result_settings()
        self.assertEqual(result["media_type"], "audio")
        self.assertEqual(result["audio_format"], "MP3")
        wizard.deleteLater()

    def test_result_settings_tray_off(self):
        wizard = FirstRunWizard()
        wizard.tray_check.setChecked(False)
        result = wizard.result_settings()
        self.assertFalse(result["minimize_to_tray"])
        wizard.deleteLater()

    def test_cancel_returns_none(self):
        # Simulate a user closing the wizard. run_first_run_wizard
        # returns None for anything other than Accepted.
        with patch.object(FirstRunWizard, "exec", return_value=QDialog.Rejected):
            self.assertIsNone(run_first_run_wizard())


class _QuietWindow:
    @classmethod
    def build(cls):
        patcher = patch("history_widget.save_history", return_value=True)
        patcher.start()
        cls._patcher = patcher

        import main

        class _Quiet(main.DownloaderWindow):
            def _startup_dependency_check(self): pass
            def _check_saved_queue_state(self): pass
            def _maybe_auto_check_ytdlp_update(self): pass
            def _maybe_auto_check_app_update(self): pass

        return _Quiet()


class ToastManagerWiringTests(unittest.TestCase):
    def setUp(self):
        ui_kit.set_theme("light")
        self.window = _QuietWindow.build()

    def tearDown(self):
        _QuietWindow._patcher.stop()
        self.window.close()
        self.window.deleteLater()

    def test_toast_manager_is_created(self):
        self.assertTrue(hasattr(self.window, "_toasts"))
        self.assertIsNotNone(self.window._toasts)

    def test_toast_method_creates_a_toast(self):
        before = len(self.window._toasts.toasts)
        self.window._toast("Hello world", "success")
        self.assertEqual(len(self.window._toasts.toasts), before + 1)

    def test_toast_falls_back_to_status_bar_when_manager_missing(self):
        # Simulate the pre-toast-manager state.
        del self.window._toasts
        self.window._toast("Fallback message")
        self.assertIn("Fallback", self.window.statusBar().currentMessage())

    def test_paste_link_empty_clipboard_produces_a_toast(self):
        from PySide6.QtWidgets import QApplication as _QApp
        _QApp.clipboard().setText("")
        before = len(self.window._toasts.toasts)
        self.window.paste_link_btn.click()
        self.assertGreater(len(self.window._toasts.toasts), before)


class ErrorBannerTests(unittest.TestCase):
    def setUp(self):
        ui_kit.set_theme("light")
        self.window = _QuietWindow.build()

    def tearDown(self):
        _QuietWindow._patcher.stop()
        self.window.close()
        self.window.deleteLater()

    def test_show_banner_adds_banner_and_registers_it(self):
        self.window._show_banner("test", "warning", "Something happened")
        self.assertIn("test", self.window._banners)
        self.assertEqual(self.window._banners["test"].level, "warning")

    def test_show_banner_with_same_id_updates_not_stacks(self):
        self.window._show_banner("test", "warning", "First message")
        self.window._show_banner("test", "error", "Updated message")
        self.assertEqual(len(self.window._banners), 1)
        self.assertEqual(self.window._banners["test"].level, "error")
        self.assertIn("Updated", self.window._banners["test"].text_label.text())

    def test_dismiss_banner_removes_it(self):
        self.window._show_banner("test", "info", "Hello")
        self.assertIn("test", self.window._banners)
        self.window._dismiss_banner("test")
        self.assertNotIn("test", self.window._banners)

    def test_dependency_missing_shows_banner(self):
        self.window._on_startup_dependencies_ready([
            {"name": "yt-dlp", "ok": True, "detail": "ok", "required": True},
            {"name": "ffmpeg", "ok": False, "detail": "not found", "required": True},
        ])
        self.assertIn("dependencies", self.window._banners)
        self.assertEqual(self.window._banners["dependencies"].level, "warning")
        self.assertIn("ffmpeg", self.window._banners["dependencies"].text_label.text())

    def test_dependencies_ok_dismisses_banner(self):
        self.window._show_banner("dependencies", "warning", "old")
        self.window._on_startup_dependencies_ready([
            {"name": "yt-dlp", "ok": True, "detail": "ok", "required": True},
            {"name": "ffmpeg", "ok": True, "detail": "ok", "required": True},
        ])
        self.assertNotIn("dependencies", self.window._banners)

    def test_network_error_on_check_shows_retry_banner(self):
        # Feed a fake network-failure through _on_tab_check_complete
        # without a real tab by pre-registering one that's gone.
        self.window._on_tab_check_complete(
            "https://example.test/v",
            {"valid": False, "error": "Connection reset by peer"},
        )
        self.assertIn("check_failed", self.window._banners)

    def test_non_network_error_does_not_show_banner(self):
        self.window._on_tab_check_complete(
            "https://example.test/v",
            {"valid": False, "error": "Unsupported URL"},
        )
        self.assertNotIn("check_failed", self.window._banners)

    def test_retry_failed_checks_clears_cache_and_banner(self):
        self.window._failed_check_urls.add("https://example.test/v")
        self.window._url_cache["https://example.test/v"] = (0, {"valid": False})
        self.window._show_banner("check_failed", "error", "old")
        self.window._retry_failed_checks()
        self.assertNotIn("https://example.test/v", self.window._url_cache)
        self.assertEqual(self.window._failed_check_urls, set())
        self.assertNotIn("check_failed", self.window._banners)


if __name__ == "__main__":
    unittest.main()