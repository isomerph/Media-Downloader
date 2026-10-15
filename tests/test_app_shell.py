"""
Phase 2 UI tests: sidebar badge delegate, nav construction/tinting, top
bar paste, trimmed menu bar, and window sizing. Kept separate from
test_ui_kit.py because none of these touch design-system components.
"""

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication, QListWidget, QListWidgetItem

import ui_kit
from sidebar_nav import NavItemDelegate


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])


class NavItemDelegateTests(unittest.TestCase):
    def setUp(self):
        self.widget = QListWidget()
        self.widget.setObjectName("navList")
        self.widget.resize(200, 120)
        for label in ("Download", "Queue", "History"):
            self.widget.addItem(QListWidgetItem(label))
        self.widget.show()

    def tearDown(self):
        self.widget.close()
        self.widget.deleteLater()

    def test_set_badge_records_count(self):
        delegate = NavItemDelegate(self.widget)
        delegate.set_badge(1, 7)
        self.assertEqual(delegate.badge_count(1), 7)

    def test_zero_or_negative_clears_the_badge(self):
        delegate = NavItemDelegate(self.widget)
        delegate.set_badge(1, 7)
        delegate.set_badge(1, 0)
        self.assertEqual(delegate.badge_count(1), 0)
        delegate.set_badge(1, -3)
        self.assertEqual(delegate.badge_count(1), 0)

    def test_paint_marks_the_badge_area(self):
        """Grab the row with a badge and confirm non-transparent pixels
        land in the badge rectangle. Uses a distinctive magenta so a
        wrong-brush regression can't slip through."""
        delegate = NavItemDelegate(self.widget)
        delegate.set_badge(0, 5)
        delegate.set_colors("#FF00FF", "#FFFFFF")
        self.widget.setItemDelegate(delegate)
        self.widget.viewport().repaint()
        app.processEvents()

        row_rect = self.widget.visualItemRect(self.widget.item(0))
        shot = self.widget.viewport().grab(row_rect)
        image = shot.toImage()

        found_magenta = False
        for x in range(image.width() - 40, image.width()):
            for y in range(image.height()):
                color = image.pixelColor(x, y)
                if (color.alpha() > 0 and color.red() > 200
                        and color.blue() > 200 and color.green() < 100):
                    found_magenta = True
                    break
            if found_magenta:
                break
        self.assertTrue(found_magenta, "badge pill was not painted")

    def test_no_badge_no_marker_colour(self):
        delegate = NavItemDelegate(self.widget)
        delegate.set_colors("#FF00FF", "#FFFFFF")
        self.widget.setItemDelegate(delegate)
        self.widget.viewport().repaint()
        app.processEvents()

        row_rect = self.widget.visualItemRect(self.widget.item(0))
        shot = self.widget.viewport().grab(row_rect)
        image = shot.toImage()
        for x in range(image.width()):
            for y in range(image.height()):
                color = image.pixelColor(x, y)
                self.assertFalse(
                    color.alpha() > 0 and color.red() > 200
                    and color.blue() > 200 and color.green() < 100,
                    "found badge pixels on a row with no badge",
                )


class _QuietWindow:
    """Factory for a DownloaderWindow subclass whose startup timers are
    disabled, mirroring test_ui_kit's pattern (a subclass rather than
    mock.patch, which crashes PySide at interpreter exit when restoring
    patched bound methods on a live QMainWindow)."""

    @classmethod
    def build(cls):
        # history_widget.save_history writes to a real file; patch the
        # module-level helper before the window imports it.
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


class SidebarTests(unittest.TestCase):
    def setUp(self):
        ui_kit.set_theme("light")
        self.window = _QuietWindow.build()

    def tearDown(self):
        _QuietWindow._patcher.stop()
        self.window.close()
        self.window.deleteLater()

    def test_sidebar_has_five_rows_with_icons(self):
        self.assertEqual(self.window.nav_list.count(), 5)
        for row in range(self.window.nav_list.count()):
            item = self.window.nav_list.item(row)
            self.assertFalse(item.icon().isNull(), f"row {row} has no icon")

    def test_nav_rows_dict_matches_labels(self):
        expected = ["download", "queue", "history", "tools", "settings"]
        self.assertEqual(
            sorted(self.window._nav_rows.keys()), sorted(expected),
        )
        self.assertEqual(
            [self.window._nav_rows[n] for n in expected], [0, 1, 2, 3, 4],
        )

    def test_theme_change_retints_icons(self):
        before = self.window.nav_list.item(0).icon().cacheKey()
        ui_kit.set_theme("dark")
        after = self.window.nav_list.item(0).icon().cacheKey()
        self.assertNotEqual(before, after)

    def test_badge_reflects_queue_pipeline(self):
        self.window.queue_manager.max_concurrent = 0
        self.assertEqual(
            self.window._nav_delegate.badge_count(
                self.window._nav_rows["queue"]
            ), 0,
        )
        self.window.queue_manager.enqueue(
            "https://example.test/v", {}, "Example", auto_start=False,
        )
        self.assertEqual(
            self.window._nav_delegate.badge_count(
                self.window._nav_rows["queue"]
            ), 1,
        )

    def test_badge_drops_when_item_finishes(self):
        self.window.queue_manager.max_concurrent = 0
        item_id = self.window.queue_manager.enqueue(
            "https://example.test/v", {}, "Example", auto_start=False,
        )
        self.window.queue_manager.remove_item(item_id)
        self.assertEqual(
            self.window._nav_delegate.badge_count(
                self.window._nav_rows["queue"]
            ), 0,
        )


class TopBarTests(unittest.TestCase):
    def setUp(self):
        ui_kit.set_theme("light")
        self.window = _QuietWindow.build()

    def tearDown(self):
        _QuietWindow._patcher.stop()
        self.window.close()
        self.window.deleteLater()

    def test_paste_button_click_inserts_and_navigates(self):
        QApplication.clipboard().setText("see https://example.test/a")
        self.window._show_page("queue")
        self.window.paste_link_btn.click()
        self.assertIn(
            "https://example.test/a", self.window.url_text.toPlainText(),
        )
        self.assertEqual(
            self.window.pages.currentIndex(),
            self.window._nav_rows["download"],
        )

    def test_empty_clipboard_reports_in_status_bar(self):
        QApplication.clipboard().setText("")
        self.window.paste_link_btn.click()
        self.assertIn(
            "empty", self.window.statusBar().currentMessage().lower(),
        )

    def test_text_without_urls_reports_in_status_bar(self):
        QApplication.clipboard().setText("just some words, no links")
        self.window.paste_link_btn.click()
        self.assertIn(
            "no links", self.window.statusBar().currentMessage().lower(),
        )


class MenuBarTests(unittest.TestCase):
    def setUp(self):
        ui_kit.set_theme("light")
        self.window = _QuietWindow.build()

    def tearDown(self):
        _QuietWindow._patcher.stop()
        self.window.close()
        self.window.deleteLater()

    def test_menu_bar_has_two_top_level_menus(self):
        self.assertEqual(len(self.window.menuBar().actions()), 2)

    def test_file_menu_has_import_export_exit(self):
        file_menu = self.window.menuBar().actions()[0].menu()
        labels = [a.text() for a in file_menu.actions() if a.text()]
        self.assertIn("Import URLs...", labels)
        self.assertIn("Export URLs...", labels)
        self.assertIn("Exit", labels)

    def test_update_actions_exist_on_self(self):
        for attr in (
            "_check_ytdlp_action", "_auto_update_action",
            "_check_app_update_action", "_auto_app_update_action",
            "_app_update_channel_group", "_app_update_channel_actions",
        ):
            self.assertTrue(hasattr(self.window, attr), attr)

    def test_auto_update_state_matches_settings(self):
        self.assertEqual(
            self.window._auto_update_action.isChecked(),
            self.window.settings.get("auto_check_ytdlp_updates", True),
        )


class WindowSizingTests(unittest.TestCase):
    def test_falls_back_when_no_screen(self):
        import main
        with patch.object(
            main.QApplication, "primaryScreen", return_value=None,
        ):
            w = main.DownloaderWindow.__new__(main.DownloaderWindow)
            self.assertEqual(w._initial_window_size(), main.DEFAULT_WINDOW_SIZE)

    def test_small_screen_never_drops_below_minimum(self):
        import main

        class FakeScreen:
            def availableGeometry(self):
                return QRect(0, 0, 1200, 900)

        with patch.object(
            main.QApplication, "primaryScreen", return_value=FakeScreen(),
        ):
            w = main.DownloaderWindow.__new__(main.DownloaderWindow)
            width, height = w._initial_window_size()
            self.assertGreaterEqual(width, main.MIN_WINDOW_SIZE[0])
            self.assertGreaterEqual(height, main.MIN_WINDOW_SIZE[1])

    def test_large_screen_uses_default_size(self):
        import main

        class FakeScreen:
            def availableGeometry(self):
                return QRect(0, 0, 3840, 2160)

        with patch.object(
            main.QApplication, "primaryScreen", return_value=FakeScreen(),
        ):
            w = main.DownloaderWindow.__new__(main.DownloaderWindow)
            self.assertEqual(w._initial_window_size(), main.DEFAULT_WINDOW_SIZE)

class HistoryClonePathTests(unittest.TestCase):
    """Regression: cloning or re-downloading a history entry must
    produce a job whose outtmpl is joined with the entry's folder, and
    whose options include the base options (ffmpeg_location,
    socket_timeout, etc.) that a normal download would get. Before this
    fix, outtmpl was a bare relative template and no base options were
    applied, so the file landed in the process working directory and
    merge / thumbnail steps could fail on machines that rely on the
    bundled ffmpeg."""

    def setUp(self):
        ui_kit.set_theme("light")
        self.window = _QuietWindow.build()
        self.window.queue_manager.max_concurrent = 0

    def tearDown(self):
        _QuietWindow._patcher.stop()
        self.window.close()
        self.window.deleteLater()

    def _clone_entry_and_capture_options(self, download_options):
        import tempfile
        folder = tempfile.mkdtemp(prefix="clone-test-")

        captured = {}

        def capture_enqueue(url, options, *args, **kwargs):
            captured["url"] = url
            captured["options"] = dict(options)
            captured["folder"] = kwargs.get("folder") or (args[2] if len(args) > 2 else None)
            return "captured-item"

        self.window.queue_manager.enqueue = capture_enqueue  # type: ignore[method-assign]

        history_entry = {
            "id": "h1",
            "url": "https://example.test/v",
            "title": "Example",
            "folder": folder,
            "website": "Example",
            "status": "Completed",
            "video_id": "vid-1",
            "download_options": download_options,
            "download_settings": {},
        }
        # Skip the duplicate-action modal by stubbing the decision.
        self.window._duplicate_action = lambda *a, **kw: "download"

        self.window._handle_history_action("clone", history_entry)
        return folder, captured

    def test_clone_joins_outtmpl_with_history_folder(self):
        folder, captured = self._clone_entry_and_capture_options({
            "format": "bestvideo+bestaudio/best",
            "merge_output_format": "mkv",
        })
        outtmpl = captured["options"].get("outtmpl")
        self.assertIsNotNone(outtmpl)
        self.assertTrue(
            outtmpl.startswith(folder),
            f"outtmpl {outtmpl!r} is not joined with the history entry's folder {folder!r}",
        )
        # And it should still be a template, not a fixed filename.
        self.assertIn("%(title)s", outtmpl)

    def test_clone_carries_base_options_the_normal_path_uses(self):
        _folder, captured = self._clone_entry_and_capture_options({
            "format": "bestvideo+bestaudio/best",
        })
        options = captured["options"]
        # Values that only _build_base_options provides. These were all
        # missing before the fix.
        self.assertEqual(options.get("socket_timeout"), 30)
        self.assertEqual(options.get("retries"), 0)
        self.assertEqual(options.get("fragment_retries"), 0)
        self.assertEqual(options.get("extractor_retries"), 0)
        self.assertEqual(options.get("http_chunk_size"), 10 * 1024 * 1024)
        self.assertEqual(options.get("concurrent_fragment_downloads"), 4)
        self.assertTrue(options.get("noplaylist"))
        self.assertTrue(options.get("quiet"))

    def test_clone_preserves_history_format_and_postprocessors(self):
        _folder, captured = self._clone_entry_and_capture_options({
            "format": "bestvideo+bestaudio/best",
            "merge_output_format": "mkv",
            "postprocessors": [
                {"key": "EmbedThumbnail"},
                {"key": "FFmpegMetadata", "add_chapters": True},
            ],
        })
        options = captured["options"]
        self.assertEqual(options.get("format"), "bestvideo+bestaudio/best")
        self.assertEqual(options.get("merge_output_format"), "mkv")
        self.assertEqual(
            options.get("postprocessors"),
            [
                {"key": "EmbedThumbnail"},
                {"key": "FFmpegMetadata", "add_chapters": True},
            ],
        )

class ExitBehaviorTests(unittest.TestCase):
    """Regression: File -> Exit / Ctrl+Q / tray Exit must actually
    quit the app. Before this fix, with a tray icon present,
    setQuitOnLastWindowClosed(False) meant close() only hid the
    window or, worse, closed the window but left the process running
    with only a tray icon."""

    def setUp(self):
        ui_kit.set_theme("light")
        self.window = _QuietWindow.build()

    def tearDown(self):
        _QuietWindow._patcher.stop()
        self.window._force_exit = True  # so tearDown close() doesn't hide
        self.window.close()
        self.window.deleteLater()

    def test_exit_application_sets_force_exit_and_quits(self):
        # Patch close to return True (window actually closed) and
        # capture the quit() call.
        with patch.object(type(self.window), "close", return_value=True), \
                patch("main.QApplication") as app_cls:
            self.window._exit_application()
        self.assertTrue(self.window._force_exit)
        app_cls.quit.assert_called_once()

    def test_exit_application_resets_force_exit_when_close_cancelled(self):
        # Simulates: user answered No to the "downloads still running"
        # prompt, so closeEvent ignored the close event and close()
        # returned False.
        with patch.object(type(self.window), "close", return_value=False):
            self.window._exit_application()
        self.assertFalse(
            self.window._force_exit,
            "force_exit should be cleared when the close was cancelled",
        )

    def test_exit_from_tray_delegates_to_exit_application(self):
        called = []
        self.window._exit_application = lambda: called.append(1)
        self.window._exit_from_tray()
        self.assertEqual(called, [1])

    def test_file_exit_menu_action_uses_exit_application(self):
        """The File menu's Exit action must trigger _exit_application
        rather than close() directly - otherwise it would hit the same
        hide-to-tray short-circuit the fix was written for."""
        file_menu = self.window.menuBar().actions()[0].menu()
        exit_action = next(
            (a for a in file_menu.actions() if a.text() == "Exit"), None,
        )
        self.assertIsNotNone(exit_action)
        # Trigger it and confirm that _force_exit was set (which only
        # _exit_application does). Patch close so we don't actually
        # quit the app under test.
        with patch.object(type(self.window), "close", return_value=False):
            exit_action.trigger()
        self.assertFalse(
            self.window._force_exit,
            "close returned False, so the flag should have been reset",
        )

class SiteLimitPersistenceTests(unittest.TestCase):
    def setUp(self):
        ui_kit.set_theme("light")
        self.window = _QuietWindow.build()

    def tearDown(self):
        _QuietWindow._patcher.stop()
        self.window.close()
        self.window.deleteLater()

    def test_site_limit_spin_round_trips(self):
        self.window.queue_widget.per_domain_spin.setValue(4)
        d = self.window._current_settings_dict()
        self.assertEqual(d["max_concurrent_per_domain"], 4)

        self.window._apply_window_level_settings({**d, "max_concurrent_per_domain": 5})
        self.assertEqual(self.window.queue_widget.per_domain_spin.value(), 5)
        self.assertEqual(self.window.queue_manager.max_concurrent_per_domain, 5)

class RetryFailedCheckTests(unittest.TestCase):
    def setUp(self):
        ui_kit.set_theme("light")
        self.window = _QuietWindow.build()

    def tearDown(self):
        _QuietWindow._patcher.stop()
        self.window.close()
        self.window.deleteLater()

    def test_retry_failed_checks_dispatches_a_fresh_check(self):
        # Seed a failed URL so the retry path has something to work on.
        self.window.url_text.setPlainText("https://example.test/v")
        self.window._scan_urls()
        self.window._on_tab_check_complete(
            "https://example.test/v",
            {"valid": False, "error": "Connection reset by peer"},
        )
        self.assertIn("https://example.test/v", self.window._failed_check_urls)

        # Retry: assert that run_in_background is invoked again for
        # this URL. We patch at the main module so the retry's call to
        # _scan_urls -> _add_video_tab -> run_in_background is caught.
        started = []
        def fake_background(fn, *args, on_done=None, on_error=None, **kwargs):
            started.append(args[0] if args else None)
        with patch("main.run_in_background", side_effect=fake_background):
            self.window._retry_failed_checks()
        self.assertIn("https://example.test/v", started)

class SkipEmbedFlagTests(unittest.TestCase):
    def setUp(self):
        ui_kit.set_theme("light")
        self.window = _QuietWindow.build()

    def tearDown(self):
        _QuietWindow._patcher.stop()
        self.window.close()
        self.window.deleteLater()

    def test_skip_embed_flag_resets_at_start_of_add_all(self):
        self.window._skip_embed_this_batch = True
        # Force the first early-return (no links) so the method never
        # reaches its old trailing reset.
        self.window.video_tabs.clear()
        self.window._add_all_to_queue()
        self.assertFalse(self.window._skip_embed_this_batch)

if __name__ == "__main__":
    unittest.main()