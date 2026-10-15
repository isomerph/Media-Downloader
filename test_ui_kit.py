"""Tests for the design system: embedded icons, theme/stylesheet, and ui_kit components."""

import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QtMsgType, qInstallMessageHandler
from PySide6.QtWidgets import QApplication, QWidget

import icons
import theme
import ui_kit
from constants import THEMES


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])


class IconTests(unittest.TestCase):
    def test_every_icon_renders_a_non_empty_pixmap(self):
        for name in icons.ICON_NAMES:
            with self.subTest(icon=name):
                pm = icons.pixmap(name, "#112233", 18, 2)
                self.assertFalse(pm.isNull())
                image = pm.toImage()
                opaque = any(
                    image.pixelColor(x, y).alpha() > 0
                    for x in range(0, image.width(), 2) for y in range(0, image.height(), 2)
                )
                self.assertTrue(opaque, f"{name} rendered fully transparent")

    def test_icons_take_the_requested_colour(self):
        self.assertIn('stroke="#abcdef"', icons.svg_markup("download", "#abcdef"))

    def test_pixmaps_are_cached(self):
        self.assertIs(icons.pixmap("play", "#000000", 18, 2), icons.pixmap("play", "#000000", 18, 2))

    def test_icon_names_used_by_the_ui_exist(self):
        required = {
            "download", "list-checks", "history", "wrench", "settings", "play", "pause", "x", "rotate-ccw",
            "trash-2", "folder-open", "plus", "search", "ellipsis", "info", "circle-check", "triangle-alert",
            "circle-alert", "inbox", "shield-check", "sliders-horizontal",
        }
        self.assertLessEqual(required, set(icons.ICON_NAMES))


class ThemeTests(unittest.TestCase):
    def test_both_themes_build_without_unresolved_placeholders(self):
        for name in THEMES:
            with self.subTest(theme=name):
                css = theme.build_stylesheet(name)
                self.assertGreater(len(css), 5000)
                self.assertNotIn("{t[", css)
                self.assertNotIn("{a[", css)
                self.assertNotIn("{rs}", css)

    def test_generated_control_images_exist(self):
        for name in THEMES:
            css = theme.build_stylesheet(name)
            for asset in ("chevron-down", "chevron-up", "check-on", "check-off", "radio-on", "radio-off"):
                self.assertTrue((theme._ASSET_ROOT / name / f"{asset}.svg").exists(), asset)
            self.assertIn("check-on.svg", css)

    def test_assets_differ_between_themes(self):
        theme.build_stylesheet("light")
        theme.build_stylesheet("dark")
        light = (theme._ASSET_ROOT / "light" / "check-on.svg").read_text(encoding="utf-8")
        dark = (theme._ASSET_ROOT / "dark" / "check-on.svg").read_text(encoding="utf-8")
        self.assertNotEqual(light, dark)

    def test_existing_style_hooks_are_preserved(self):
        css = theme.build_stylesheet("light")
        for hook in ("#sidebar", "#downloadLinkList", "#settingsNavigation", "#logBox", "#undoBar",
                     'role="muted"', 'role="header"', 'role="title"', 'role="chip"', 'role="emptyIcon"',
                     'role="emptyTitle"', 'variant="accent"', 'variant="tonal"', 'variant="danger"',
                     'variant="text"'):
            self.assertIn(hook, css, hook)

    def test_stylesheet_parses_with_no_qt_warnings(self):
        messages = []
        previous = qInstallMessageHandler(lambda kind, ctx, msg: messages.append((kind, msg)))
        try:
            for name in THEMES:
                app.setStyleSheet(theme.build_stylesheet(name))
                host = QWidget()
                host.show()
                app.processEvents()
                host.close()
        finally:
            qInstallMessageHandler(previous)
        problems = [msg for kind, msg in messages if "stylesheet" in msg.lower() or "parse" in msg.lower()]
        self.assertEqual(problems, [])

    def test_mix_blends_colours(self):
        self.assertEqual(theme._mix("#FFFFFF", "#000000", 0.5), "#808080")
        self.assertEqual(theme._mix("#FF0000", "#0000FF", 1.0), "#FF0000")
        self.assertEqual(theme._mix("#FF0000", "#0000FF", 0.0), "#0000FF")

    def test_level_colors_cover_every_level_in_both_themes(self):
        for name in THEMES:
            colors = theme.level_colors(name)
            self.assertEqual(set(colors), {"info", "success", "warning", "error"})
            for background, accent, text in colors.values():
                for value in (background, accent, text):
                    self.assertRegex(value, r"^#[0-9A-Fa-f]{6}$")

    def test_status_colors_unchanged(self):
        self.assertEqual(set(theme.status_colors("light")), {"queued", "downloading", "done", "failed", "canceled", "paused"})


class ThemeStateTests(unittest.TestCase):
    def tearDown(self):
        ui_kit.set_theme("light")

    def test_set_theme_emits_only_on_change(self):
        seen = []
        ui_kit.theme_changed().connect(seen.append)
        ui_kit.set_theme("light")  # already light
        ui_kit.set_theme("dark")
        ui_kit.set_theme("dark")
        ui_kit.set_theme("not-a-theme")
        ui_kit.theme_changed().disconnect(seen.append)
        self.assertEqual(seen, ["dark"])
        self.assertEqual(ui_kit.current_theme(), "dark")
        self.assertEqual(ui_kit.palette(), THEMES["dark"])

    def test_icon_buttons_retint_when_the_theme_changes(self):
        button = ui_kit.icon_button("play", "Resume")
        before = button.icon().cacheKey()
        ui_kit.set_theme("dark")
        self.assertNotEqual(button.icon().cacheKey(), before)

    def test_button_icon_follows_variant(self):
        accent = ui_kit.IconPushButton("Go", "download", "accent")
        plain = ui_kit.IconPushButton("Go", "download")
        self.assertNotEqual(accent.icon().cacheKey(), plain.icon().cacheKey())


class DestroyedWidgetTests(unittest.TestCase):
    def tearDown(self):
        ui_kit.set_theme("light")

    def test_theme_changes_after_widgets_are_deleted_do_not_raise(self):
        from PySide6.QtCore import QCoreApplication, QEvent
        import sys
        host = QWidget()
        widgets = [ui_kit.icon_button("play", "Play", parent_widget) for parent_widget in (None,)]
        widgets += [ui_kit.Banner("x", "info"), ui_kit.EmptyState("inbox", "Empty")]
        for widget in widgets:
            widget.setParent(host)
        errors = []
        previous_hook = sys.excepthook
        sys.excepthook = lambda *args: errors.append(args)
        try:
            host.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            ui_kit.set_theme("dark")
            app.processEvents()
        finally:
            sys.excepthook = previous_hook
        self.assertEqual(errors, [])


class ComponentTests(unittest.TestCase):
    def test_icon_button_has_tooltip_and_accessible_name(self):
        clicks = []
        button = ui_kit.icon_button("trash-2", "Delete file", lambda: clicks.append(1))
        self.assertEqual(button.toolTip(), "Delete file")
        self.assertEqual(button.accessibleName(), "Delete file")
        self.assertEqual(button.text(), "")
        button.click()
        self.assertEqual(clicks, [1])

    def test_card_selection_and_click(self):
        card = ui_kit.Card(interactive=True)
        clicked = []
        card.clicked.connect(lambda: clicked.append(1))
        self.assertFalse(card.property("selected"))
        card.set_selected(True)
        self.assertTrue(card.property("selected"))
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        card.resize(100, 40)
        QTest.mouseClick(card, Qt.LeftButton, Qt.NoModifier, QPoint(10, 10))
        self.assertEqual(clicked, [1])

    def test_non_interactive_card_does_not_emit_clicks(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        card = ui_kit.Card()
        clicked = []
        card.clicked.connect(lambda: clicked.append(1))
        card.resize(100, 40)
        QTest.mouseClick(card, Qt.LeftButton, Qt.NoModifier, QPoint(10, 10))
        self.assertEqual(clicked, [])

    def test_page_header_with_and_without_subtitle(self):
        from PySide6.QtWidgets import QLabel
        with_sub = ui_kit.page_header("Queue", "Everything downloading")
        self.assertEqual(len(with_sub.findChildren(QLabel)), 2)
        self.assertEqual(len(ui_kit.page_header("Queue").findChildren(QLabel)), 1)

    def test_empty_state_action(self):
        calls = []
        empty = ui_kit.EmptyState("inbox", "Nothing here", "Add something", "Add", lambda: calls.append(1))
        self.assertEqual(empty.title_label.text(), "Nothing here")
        self.assertTrue(empty.action_button is not None)
        empty.action_button.click()
        self.assertEqual(calls, [1])
        self.assertFalse(empty.icon_label.pixmap().isNull())

    def test_empty_state_without_action_or_hint(self):
        empty = ui_kit.EmptyState("inbox", "Nothing here")
        self.assertIsNone(empty.action_button)
        self.assertTrue(empty.hint_label.isHidden())

    def test_banner_action_dismiss_and_levels(self):
        banner = ui_kit.Banner("FFmpeg missing", "warning", "Fix it")
        host = QWidget()
        banner.setParent(host)
        host.show()
        actions = []
        banner.action_clicked.connect(lambda: actions.append(1))
        banner.action_button.click()
        self.assertEqual(actions, [1])
        self.assertEqual(banner.property("level"), "warning")
        banner.set_message("Now an error", "error")
        self.assertEqual(banner.property("level"), "error")
        self.assertEqual(banner.text_label.text(), "Now an error")
        banner.close_button.click()
        self.assertTrue(banner.isHidden())

    def test_unknown_level_falls_back_to_info(self):
        self.assertEqual(ui_kit.Banner("x", "bogus").level, "info")


class ToastTests(unittest.TestCase):
    def setUp(self):
        self.window = QWidget()
        self.window.resize(900, 600)
        self.window.show()
        self.manager = ui_kit.ToastManager(self.window)

    def tearDown(self):
        self.manager.dismiss_all()
        self.window.close()

    def test_toasts_stack_in_the_bottom_right_without_overlapping(self):
        first = self.manager.show("One", "success", duration_ms=60000)
        second = self.manager.show("Two", "info", duration_ms=60000)
        for toast in (first, second):
            self.assertLessEqual(toast.geometry().right(), self.window.width())
            self.assertLessEqual(toast.geometry().bottom(), self.window.height())
        self.assertFalse(first.geometry().intersects(second.geometry()))
        self.assertGreater(second.y(), first.y())  # newest sits in the corner, older ones stack above

    def test_action_runs_callback_and_dismisses(self):
        calls = []
        toast = self.manager.show("Done", "success", "Open", lambda: calls.append(1), duration_ms=60000)
        toast.action_button.click()
        self.assertEqual(calls, [1])
        self.assertNotIn(toast, self.manager.toasts)

    def test_close_button_dismisses(self):
        toast = self.manager.show("Hi", duration_ms=60000)
        toast.close_button.click()
        self.assertEqual(self.manager.toasts, [])

    def test_only_a_few_toasts_are_visible_at_once(self):
        for index in range(ui_kit.ToastManager.MAX_VISIBLE + 3):
            self.manager.show(f"Message {index}", duration_ms=60000)
        self.assertEqual(len(self.manager.toasts), ui_kit.ToastManager.MAX_VISIBLE)
        self.assertEqual(self.manager.toasts[-1].text_label.text(), f"Message {ui_kit.ToastManager.MAX_VISIBLE + 2}")

    def test_errors_stay_longer_than_successes(self):
        success = self.manager.show("ok", "success")
        error = self.manager.show("bad", "error")
        self.assertGreater(error.auto_timer.interval(), success.auto_timer.interval())

    def test_auto_dismiss_timer_removes_toast(self):
        toast = self.manager.show("brief", duration_ms=10)
        from PySide6.QtTest import QTest
        QTest.qWait(80)
        self.assertNotIn(toast, self.manager.toasts)

    def test_toasts_follow_window_resizes(self):
        toast = self.manager.show("Hello", duration_ms=60000)
        before = toast.x()
        self.window.resize(1200, 700)
        app.processEvents()
        self.assertGreater(toast.x(), before)

    def test_long_messages_wrap_instead_of_stretching(self):
        toast = self.manager.show("word " * 80, duration_ms=60000)
        self.assertLessEqual(toast.width(), ui_kit.ToastManager.TOAST_WIDTH)
        self.assertGreater(toast.height(), 60)


class MainWindowThemeIntegrationTests(unittest.TestCase):
    def test_window_theme_switch_updates_the_design_system(self):
        from unittest.mock import patch
        with patch("history_widget.save_history", return_value=True):
            import main

            class QuietWindow(main.DownloaderWindow):
                """Skips the startup timers that open modal dialogs / use the network.
                (A subclass rather than mock.patch: restoring patched methods on a
                QMainWindow subclass crashes PySide at interpreter exit.)"""
                def _startup_dependency_check(self): pass
                def _check_saved_queue_state(self): pass
                def _maybe_auto_check_ytdlp_update(self): pass
                def _maybe_auto_check_app_update(self): pass

            window = QuietWindow()
            window._apply_theme(True)
            self.assertEqual(ui_kit.current_theme(), "dark")
            window._apply_theme(False)
            self.assertEqual(ui_kit.current_theme(), "light")

class EmbedMetadataChaptersTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _pp(self, panel, key):
        for pp in panel.build_media_options("Best").get("postprocessors", []):
            if pp.get("key") == key:
                return pp
        return None

    def test_both_off_adds_no_metadata_postprocessor(self):
        from options_panel import OptionsPanel
        panel = OptionsPanel()
        panel.embed_metadata_check.setChecked(False)
        panel.embed_chapters_check.setChecked(False)
        self.assertIsNone(self._pp(panel, "FFmpegMetadata"))

    def test_metadata_only_does_not_embed_chapters(self):
        from options_panel import OptionsPanel
        panel = OptionsPanel()
        panel.embed_metadata_check.setChecked(True)
        panel.embed_chapters_check.setChecked(False)
        pp = self._pp(panel, "FFmpegMetadata")
        self.assertIsNotNone(pp)
        self.assertTrue(pp["add_metadata"])
        self.assertFalse(pp["add_chapters"])

    def test_chapters_only_does_not_embed_metadata(self):
        from options_panel import OptionsPanel
        panel = OptionsPanel()
        panel.embed_metadata_check.setChecked(False)
        panel.embed_chapters_check.setChecked(True)
        pp = self._pp(panel, "FFmpegMetadata")
        self.assertIsNotNone(pp, "chapters-only must still add the FFmpegMetadata PP")
        self.assertFalse(pp["add_metadata"])
        self.assertTrue(pp["add_chapters"])

    def test_both_on_produce_one_combined_postprocessor(self):
        from options_panel import OptionsPanel
        panel = OptionsPanel()
        panel.embed_metadata_check.setChecked(True)
        panel.embed_chapters_check.setChecked(True)
        pps = [p for p in panel.build_media_options("Best").get("postprocessors", [])
               if p.get("key") == "FFmpegMetadata"]
        self.assertEqual(len(pps), 1, "FFmpegMetadata must not be added twice")
        self.assertTrue(pps[0]["add_metadata"])
        self.assertTrue(pps[0]["add_chapters"])

    def test_no_legacy_cli_flag_keys_leak_into_options(self):
        """Regression: the old code set options['addmetadata'] and
        options['addchapters'], which are CLI flag names, not Python
        API keys. They were inert and had no business being written
        to the options dict (they ended up in queue-state / history
        JSON via _HISTORY_SAFE_OPTION_KEYS)."""
        from options_panel import OptionsPanel
        panel = OptionsPanel()
        panel.embed_metadata_check.setChecked(True)
        panel.embed_chapters_check.setChecked(True)
        options = panel.build_media_options("Best")
        self.assertNotIn("addmetadata", options)
        self.assertNotIn("addchapters", options)

class ScheduleFieldCommitTests(unittest.TestCase):
    """R8: the schedule field used to commit to QueueManager on every
    keystroke, recomputing the pinned target once per character and
    (with queued work waiting) firing the "Invalid Scheduled Time"
    notification once per partial value. It now commits on
    editingFinished only, filters invalid text out of the user-typing
    path, and shows a red border instead of touching the manager."""

    def setUp(self):
        from unittest.mock import patch
        self._patcher = patch("history_widget.save_history", return_value=True)
        self._patcher.start()
        import main

        class QuietWindow(main.DownloaderWindow):
            def _startup_dependency_check(self): pass
            def _check_saved_queue_state(self): pass
            def _maybe_auto_check_ytdlp_update(self): pass
            def _maybe_auto_check_app_update(self): pass

        self.window = QuietWindow()
        self.edit = self.window.queue_widget.scheduled_start_edit
        self.manager = self.window.queue_manager

    def tearDown(self):
        self._patcher.stop()
        self.window.close()
        self.window.deleteLater()

    def test_typing_does_not_commit_to_the_manager(self):
        """Intermediate values while typing "22:00" must not reach the
        manager. Before R8, each of "2", "22", "22:", "22:0" triggered
        set_scheduled_start - the fourth one from the end being a
        no-op, the first four being four separate churns of the pin
        and (with queued work) four separate notifications."""
        from unittest.mock import patch
        with patch.object(self.manager, "set_scheduled_start") as mock:
            for partial in ("2", "22", "22:", "22:0"):
                self.edit.setText(partial)
        mock.assert_not_called()

    def test_editing_finished_commits_a_valid_value(self):
        from unittest.mock import patch
        self.edit.setText("22:00")
        with patch.object(self.manager, "set_scheduled_start") as mock:
            self.edit.editingFinished.emit()
        mock.assert_called_once_with("22:00")

    def test_editing_finished_skips_invalid_text(self):
        from unittest.mock import patch
        self.edit.setText("22:")
        with patch.object(self.manager, "set_scheduled_start") as mock:
            self.edit.editingFinished.emit()
        mock.assert_not_called()

    def test_invalid_text_marks_the_field(self):
        """The red-border property is the only feedback the user gets
        for an invalid value - it must go up on bad text and come back
        down on valid text, without needing a focus change."""
        self.edit.setText("22:")
        self.assertTrue(self.edit.property("invalid"))
        self.edit.setText("22:00")
        self.assertFalse(self.edit.property("invalid"))

    def test_blank_text_is_valid_and_clears_the_border(self):
        """Clearing the field is the documented way to disable the
        schedule; a red border on an empty field would be wrong."""
        self.edit.setText("22:")
        self.assertTrue(self.edit.property("invalid"))
        self.edit.setText("")
        self.assertFalse(self.edit.property("invalid"))

    def test_load_scheduled_start_commits_even_invalid_values(self):
        """The settings-load path is the one place an invalid value is
        allowed to reach the manager, so its notification fires exactly
        once (see QueueWidget.load_scheduled_start's docstring)."""
        from unittest.mock import patch
        with patch.object(self.manager, "set_scheduled_start") as mock:
            self.window.queue_widget.load_scheduled_start("22:")
        mock.assert_called_once_with("22:")

    def test_mirror_edit_commit_reaches_manager(self):
        """Typing in the Settings-page mirror edit fires its own
        editingFinished (the queue edit's editingFinished never fires
        for a programmatic setText), and that's wired into the same
        commit_scheduled_start path."""
        from unittest.mock import patch
        mirror = self.window.settings_schedule_edit
        mirror.setText("23:30")
        # Sanity: textChanged alone did not commit.
        with patch.object(self.manager, "set_scheduled_start") as mock:
            mirror.editingFinished.emit()
        mock.assert_called_once_with("23:30")

if __name__ == "__main__":
    unittest.main()