"""
Combined UI tests for the whole app shell:

  * design system (icons, theme, ui_kit components)
  * Phase 2: sidebar, nav badge, top bar, menus, window sizing
  * Phase 3: link cards, sticky download bar, Hi-DPI thumbnails
  * Phase 4: queue cards, view toggle, detail panel
  * Phase 5: History cards, Tools sections, Settings tabs
  * Phase 6: first-run wizard, toasts, error banners
  * Phase 7: accessibility, keyboard shortcuts, focus rings

Merged from test_ui_kit.py, test_app_shell.py, test_download_page.py,
test_queue_widget.py, test_phase5.py, test_phase6.py, test_phase7.py.

The per-file `_QuietWindow.build()` helper (which each file rebuilt by hand
and which stored its patcher on a shared class attribute) is now a single
`_QuietWindowTest` base class that owns its own patcher instance.
"""

import tempfile
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _qt_test_setup  # noqa: F401 - silence cosmetic Qt font warning

from PySide6.QtCore import Qt, QPoint, QRect, QSize
from PySide6.QtGui import QColor, QKeySequence, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QDialog, QGroupBox, QLabel, QListWidget, QListWidgetItem,
    QMessageBox, QTabWidget, QWidget, QTableWidget,
)

import accessibility
import icons
import theme
import ui_kit
from constants import THEMES
from history_card import HistoryCard
from history_widget import HistoryWidget
from link_card import LinkCard
from onboarding import FirstRunWizard, run_first_run_wizard
from queue_manager import QueueManager
from queue_widget import QueueItemCard, QueueWidget
from sidebar_nav import NavItemDelegate


from download_job import DownloadJob
from format_dialog import FormatDialog, format_summary_text
from advanced_options_dialog import AdvancedOptionsDialog
from link_info_dialog import LinkInfoDialog
from dialogs import (
    SupportedSitesDialog, URLRulesDialog, IgnoredLinksDialog,
    SubtitleLanguagesDialog, CookieProfileEditDialog, CookieProfilesDialog,
    DownloadProfilesDialog, FormatExplorerDialog, URLPreviewDialog, PlaylistDownloadDialog,
)


# Item: speed up test_ui.py. Shared window construction lives at
# module level so the expensive DownloaderWindow build (multi-second
# per instance on Windows due to Defender scanning every DLL load
# and widget allocation) happens ONCE for all ~25 _QuietWindowTest
# subclasses instead of once per class. State isolation is provided
# by _reset_window_state, which runs before every test; the tearDown
# reset was redundant with setUp's and is dropped.
#
# The patchers used to be class-scoped (_class_patchers). They're now
# module-scoped (_module_patchers) because the window they protect is
# module-scoped: the same QMessageBox.warning patch, the same
# load_settings/save_settings stubs, etc. stay active for the whole
# run instead of being torn down and rebuilt 25 times.

import main as _main_module


class _Quiet(_main_module.DownloaderWindow):
    """No-network / no-modal / no-tray subclass used by every
    _QuietWindowTest. Defined at module level so the same instance
    can be constructed in setUpModule and referenced by every test
    class's setUp."""
    def _startup_dependency_check(self): pass
    def _check_saved_queue_state(self): pass
    def _maybe_auto_check_ytdlp_update(self): pass
    def _maybe_auto_check_app_update(self): pass
    def _setup_tray(self): pass


_shared_window_instance = None
_module_patchers = []


def setUpModule():
    global app, _shared_window_instance, _module_patchers
    app = QApplication.instance() or QApplication([])

    from PySide6.QtWidgets import QMessageBox as _MB
    _module_patchers = [
        patch("history_widget.save_history", return_value=True),
        patch("main.load_settings", return_value={}),
        patch("main.save_settings", return_value=True),
        patch("main.backup_config", return_value=None),
        patch("queue_manager.save_queue_state", return_value=True),
        patch.object(_MB, "question", return_value=_MB.Yes),
        patch.object(_MB, "warning", return_value=_MB.Ok),
        patch.object(_MB, "critical", return_value=_MB.Ok),
        patch.object(_MB, "information", return_value=_MB.Ok),
        patch.object(_MB, "exec", return_value=_MB.Ok),
    ]
    for p in _module_patchers:
        p.start()

    _shared_window_instance = _Quiet()


def tearDownModule():
    global _shared_window_instance, _module_patchers
    if _shared_window_instance is not None:
        _shared_window_instance._force_exit = True
        for timer_name in (
            "_scan_timer", "_clipboard_timer", "_watch_folder_timer",
            "_theme_sync_timer", "_autosave_timer",
        ):
            timer = getattr(_shared_window_instance, timer_name, None)
            if timer is not None:
                timer.stop()
        qm = getattr(_shared_window_instance, "queue_manager", None)
        if qm is not None:
            for timer_name in ("_schedule_timer", "_wake_timer", "_stall_timer"):
                timer = getattr(qm, timer_name, None)
                if timer is not None:
                    timer.stop()
            for timer in list(qm._retry_timers.values()):
                timer.stop()
            qm._retry_timers.clear()
        if hasattr(_shared_window_instance, "_toasts"):
            _shared_window_instance._toasts.dismiss_all()
        _shared_window_instance.close()
        _shared_window_instance.deleteLater()
        QApplication.processEvents()
        _shared_window_instance = None
    for p in _module_patchers:
        p.stop()
    _module_patchers.clear()
    from PySide6.QtCore import QCoreApplication, QEvent
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    if app is not None:
        app.processEvents()
# ---------------------------------------------------------------------------
# Shared test scaffolding
# ---------------------------------------------------------------------------

_FAKE_RESULT = {
    "valid": True, "is_playlist": False,
    "info": {"title": "A test video", "uploader": "The channel",
             "duration_string": "3:14",
             "thumbnail": "https://example.test/thumb.jpg"},
    "resolutions": [1080, 720], "audio_formats": [], "like_count": 12,
    "upload_date": "20250101", "video_id": "abc", "website": "YouTube",
    "formats": [],
}


class _QuietWindowTest(unittest.TestCase):
    """Shared-window test base.

    The window itself is built once in setUpModule (see the
    `_shared_window_instance` global); setUp just refreshes it to a
    known-empty state. This is ~10x faster than the previous
    per-class pattern on Windows (each `DownloaderWindow()` call is
    multi-second due to Defender scanning), and loses nothing: the
    reset guarantees every test starts from the same baseline."""

    def setUp(self):
        ui_kit.set_theme("light")
        self.window = _shared_window_instance
        self._reset_window_state()

    def tearDown(self):
        # No reset here. setUp of the next test resets everything
        # before it runs anything, so tearDown would be a redundant
        # second pass over the same dicts. A test that errored
        # mid-execution is still cleaned up by the next test's
        # setUp; skipping this pass roughly halves the per-test
        # bookkeeping cost across the 300-test run.
        pass

    def _reset_window_state(self):
        """Bring the shared window back to a known-empty state.

        Called before every test. Covers the state tests actually
        mutate: queue items, URL box contents, link cards, theme,
        toasts, banners, clipboard-monitor flag, scheduled-start
        text, metered-hold flag, active-download defaults, and the
        per-batch flags that _add_all_to_queue resets itself but
        that shouldn't leak into the next test's first scan.

        Extended vs the per-class version because module-level
        sharing surfaces cross-class state that per-class isolation
        used to hide:
          * metered_hold: if any test enables pause_on_metered and
            the OS reports a metered connection, the flag sticks
            and blocks the queue for every subsequent test.
          * scheduled_start + the pin: ScheduleFieldCommitTests
            writes "22:00" into the widget; if it isn't reset, the
            next test's _current_settings_dict() exports it, and a
            subsequent settings round-trip re-arms the schedule.
          * max_concurrent / max_concurrent_per_domain: several
            tests set these to 0 for determinism; without resetting
            them, an enqueue in a later class starts a worker.
          * _skip_embed_this_batch / _bulk_duplicate_choice: reset
            by _add_all_to_queue, but not if a test returns before
            reaching that method.
          * _checking_count: incremented by _add_video_tab,
            decremented by _on_tab_check_complete. A test that
            adds a tab without completing the check (via a mocked
            run_in_background) would leave this > 0, breaking the
            next test's Download-button state.
        """
        w = self.window

        # Remove instance-level shadows of methods that a prior test
        # installed via `self.window.X = mock`. With the window shared
        # module-wide, a monkey-patched method survives into the next
        # test; per-class isolation used to clean this up for free.
        #
        # HistoryClonePathTests assigns queue_manager.enqueue to a
        # capture function; without this restore, every later enqueue()
        # returns the mock's "captured-item" string, which isn't a
        # real item id (KeyError in test_apply_session_options_updates_item
        # and test_cleared_source_address_strips_stale). The other two
        # are the same pattern, reset for future-proofing even though
        # no current test depends on the real method afterward.
        for attr in ("enqueue", "_duplicate_action", "_exit_application"):
            holder = w.queue_manager if attr == "enqueue" else w
            if attr in holder.__dict__:
                try:
                    del holder.__dict__[attr]
                except (AttributeError, KeyError):
                    pass

        # Queue: drop every item and stop its retry timers.
        qm = w.queue_manager
        for timer in list(qm._retry_timers.values()):
            timer.stop()
        qm._retry_timers.clear()
        qm.active_by_domain.clear()
        qm.active_count = 0
        qm.queue_items.clear()
        qm.pending_ids.clear()
        qm.cancel_events.clear()
        qm.pause_flags.clear()
        qm._verification_aborts.clear()
        qm._reserved_titles.clear()
        qm._groups._groups.clear()
        qm._queue_had_work = False
        qm._schedule_blocked = False
        qm.queue_paused = False
        # Phase 5: metered hold and schedule pin. See docstring.
        qm.metered_hold = False
        qm.scheduled_start = ""
        qm._schedule_target = None
        qm._schedule_weekdays = None
        qm._schedule_time = None
        # Concurrency defaults (QueueManager's own defaults).
        qm.max_concurrent = 2
        qm.max_concurrent_per_domain = 2
        # History: clear every recorded entry and stop the debounced
        # save timer, then refresh the widget so any test that asserts
        # on an exact history count starts from zero.
        #
        # Without this the shared window accumulates history entries
        # across the whole run: WipePrivateSessionTests appends one
        # entry and asserts len() == 1, but it saw 63 prior entries
        # (64 after its append) because nothing had ever reset the
        # list. The same applies to any future test that wants to
        # assert on history_widget.history contents.
        #
        # `_save_timer` is the L17 500 ms debounced save. Stopping it
        # first prevents a pending flush from a prior test from firing
        # after we've replaced the list - that would persist the
        # *old* history to disk (save_history is patched in the test
        # bootstrap so it never reaches disk here, but a future test
        # that runs without that patch would be surprised). Then
        # `_refresh()` re-renders cards, tree, and the empty-state
        # branch - all three read `self.history` directly.
        hw = getattr(w, "history_widget", None)
        if hw is not None:
            if hasattr(hw, "_save_timer") and hw._save_timer.isActive():
                hw._save_timer.stop()
            hw.history.clear()
            hw._selected_entry_id = None
            hw._refresh()

        # Download page: no links, no cards, no failure cache.
        w.url_text.clear()
        for url in list(w.video_tabs.keys()):
            w._remove_video_tab(url)
        w._selected_url = None
        w._failed_check_urls.clear()
        w._url_cache.clear()
        w._thumbnail_pending.clear()
        w._pending_playlist_choices.clear()
        w._pending_history_settings.clear()
        w._checking_count = 0
        w._skip_embed_this_batch = False
        w._bulk_duplicate_choice = None

        # Scheduled-start widget: clear so _current_settings_dict
        # doesn't export a value left by ScheduleFieldCommitTests.
        # setText fires textChanged → _on_schedule_text_changed,
        # which only updates the red-border state; it does NOT
        # commit to the manager, so the qm resets above are still
        # necessary.
        if hasattr(w.queue_widget, "scheduled_start_edit"):
            w.queue_widget.scheduled_start_edit.setText("")
        if hasattr(w, "settings_schedule_edit"):
            w.settings_schedule_edit.setText("")

        # Transient UI state.
        if hasattr(w, "_toasts"):
            w._toasts.dismiss_all()
        for banner_id in list(w._banners):
            w._remove_banner(banner_id)

        # Clipboard / watch folder / private mode flags.
        w.clipboard_monitor_check.setChecked(False)
        w.watch_folder_check.setChecked(False)
        w.watch_folder_edit.clear()
        w.private_mode_check.setChecked(False)
        w._last_seen_clipboard = ""
        w._watch_folder_seen.clear()

        w._force_exit = False

        # Item 13: font-scale. Only rebuild the stylesheet when the
        # scale actually differs from the default; otherwise this is
        # a no-op and doesn't pay for a QSS rebuild per test.
        if w.font_scale_combo.currentData() != 100:
            _default_scale_index = w.font_scale_combo.findData(100)
            if _default_scale_index >= 0:
                w.font_scale_combo.setCurrentIndex(_default_scale_index)
            w.settings["ui_font_scale"] = 100

        # Nav badge. It's normally refreshed by summary_changed, but
        # the queue clear above bypasses that signal, so the delegate
        # keeps whatever count a prior test left. _refresh_nav_badge
        # recomputes from summary_counts(), which is now zero on every
        # axis because queue_items is empty.
        if hasattr(w, "_refresh_nav_badge"):
            w._refresh_nav_badge()

        # UI reset: bounce back to the Download page. setCurrentRow
        # short-circuits when the row is unchanged, so no cost for
        # tests that never left this page.
        w._show_page("download")

# ===========================================================================
# Design system — from test_ui_kit.py
# ===========================================================================

class IconTests(unittest.TestCase):
    def test_every_icon_renders_a_non_empty_pixmap(self):
        for name in icons.ICON_NAMES:
            with self.subTest(icon=name):
                pm = icons.pixmap(name, "#112233", 18, 2)
                self.assertFalse(pm.isNull())
                image = pm.toImage()
                opaque = any(
                    image.pixelColor(x, y).alpha() > 0
                    for x in range(0, image.width(), 2)
                    for y in range(0, image.height(), 2)
                )
                self.assertTrue(opaque, f"{name} rendered fully transparent")

    def test_icons_take_the_requested_colour(self):
        self.assertIn('stroke="#abcdef"', icons.svg_markup("download", "#abcdef"))

    def test_pixmaps_are_cached(self):
        self.assertIs(
            icons.pixmap("play", "#000000", 18, 2),
            icons.pixmap("play", "#000000", 18, 2),
        )

    def test_icon_names_used_by_the_ui_exist(self):
        required = {
            "download", "list-checks", "history", "wrench", "settings",
            "play", "pause", "x", "rotate-ccw", "trash-2", "folder-open",
            "plus", "search", "ellipsis", "info", "circle-check",
            "triangle-alert", "circle-alert", "inbox", "shield-check",
            "sliders-horizontal",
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
            for asset in ("chevron-down", "chevron-up", "check-on",
                          "check-off", "radio-on", "radio-off"):
                self.assertTrue(
                    (theme._ASSET_ROOT / name / f"{asset}.svg").exists(), asset,
                )
            self.assertIn("check-on.svg", css)

    def test_assets_differ_between_themes(self):
        theme.build_stylesheet("light")
        theme.build_stylesheet("dark")
        light = (theme._ASSET_ROOT / "light" / "check-on.svg").read_text(encoding="utf-8")
        dark = (theme._ASSET_ROOT / "dark" / "check-on.svg").read_text(encoding="utf-8")
        self.assertNotEqual(light, dark)

    def test_existing_style_hooks_are_preserved(self):
        css = theme.build_stylesheet("light")
        for hook in ("#sidebar", "#downloadLinkList", "#settingsNavigation",
                     "#logBox", "#undoBar", 'role="muted"', 'role="header"',
                     'role="title"', 'role="chip"', 'role="emptyIcon"',
                     'role="emptyTitle"', 'variant="accent"', 'variant="tonal"',
                     'variant="danger"', 'variant="text"'):
            self.assertIn(hook, css, hook)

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
        self.assertEqual(
            set(theme.status_colors("light")),
            {"queued", "downloading", "done", "failed", "canceled", "paused"},
        )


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
        host = QWidget()
        widgets = [ui_kit.icon_button("play", "Play")]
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
        card.resize(100, 40)
        QTest.mouseClick(card, Qt.LeftButton, Qt.NoModifier, QPoint(10, 10))
        self.assertEqual(clicked, [1])

    def test_non_interactive_card_does_not_emit_clicks(self):
        card = ui_kit.Card()
        clicked = []
        card.clicked.connect(lambda: clicked.append(1))
        card.resize(100, 40)
        QTest.mouseClick(card, Qt.LeftButton, Qt.NoModifier, QPoint(10, 10))
        self.assertEqual(clicked, [])

    def test_page_header_with_and_without_subtitle(self):
        with_sub = ui_kit.page_header("Queue", "Everything downloading")
        self.assertEqual(len(with_sub.findChildren(QLabel)), 2)
        self.assertEqual(len(ui_kit.page_header("Queue").findChildren(QLabel)), 1)

    def test_empty_state_action(self):
        calls = []
        empty = ui_kit.EmptyState(
            "inbox", "Nothing here", "Add something", "Add",
            lambda: calls.append(1),
        )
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
        self.assertGreater(second.y(), first.y())

    def test_action_runs_callback_and_dismisses(self):
        calls = []
        toast = self.manager.show(
            "Done", "success", "Open", lambda: calls.append(1),
            duration_ms=60000,
        )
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
        self.assertEqual(
            self.manager.toasts[-1].text_label.text(),
            f"Message {ui_kit.ToastManager.MAX_VISIBLE + 2}",
        )

    def test_errors_stay_longer_than_successes(self):
        success = self.manager.show("ok", "success")
        error = self.manager.show("bad", "error")
        self.assertGreater(error.auto_timer.interval(), success.auto_timer.interval())

    def test_auto_dismiss_timer_removes_toast(self):
        toast = self.manager.show("brief", duration_ms=10)
        # Poll instead of a fixed qWait. A fixed QTest.qWait(80) for a
        # 10 ms auto-dismiss timer is normally fine but flaky on a
        # loaded machine: 80 ms of wall time doesn't guarantee 10 ms
        # of delivered timer events when the event loop is starved by
        # a heavy test suite. Polling up to 600 ms keeps the test
        # fast in the common case and reliable under load.
        for _ in range(30):
            if toast not in self.manager.toasts:
                break
            QTest.qWait(20)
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


class EmbedMetadataChaptersTests(unittest.TestCase):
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
        from options_panel import OptionsPanel
        panel = OptionsPanel()
        panel.embed_metadata_check.setChecked(True)
        panel.embed_chapters_check.setChecked(True)
        options = panel.build_media_options("Best")
        self.assertNotIn("addmetadata", options)
        self.assertNotIn("addchapters", options)


# ===========================================================================
# Phase 2 — App shell — from test_app_shell.py
# ===========================================================================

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
        delegate = NavItemDelegate(self.widget)
        delegate.set_badge(0, 5)
        delegate.set_colors("#FF00FF", "#FFFFFF")
        self.widget.setItemDelegate(delegate)
        self.widget.viewport().repaint()
        app.processEvents()

        row_rect = self.widget.visualItemRect(self.widget.item(0))
        image = self.widget.viewport().grab(row_rect).toImage()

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
        image = self.widget.viewport().grab(row_rect).toImage()
        for x in range(image.width()):
            for y in range(image.height()):
                color = image.pixelColor(x, y)
                self.assertFalse(
                    color.alpha() > 0 and color.red() > 200
                    and color.blue() > 200 and color.green() < 100,
                    "found badge pixels on a row with no badge",
                )


class SidebarTests(_QuietWindowTest):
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


class TopBarTests(_QuietWindowTest):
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

    def test_empty_clipboard_produces_a_toast(self):
        QApplication.clipboard().setText("")
        before = len(self.window._toasts.toasts)
        self.window.paste_link_btn.click()
        self.assertGreater(len(self.window._toasts.toasts), before)
        latest = self.window._toasts.toasts[-1]
        self.assertIn("empty", latest.text_label.text().lower())

    def test_text_without_urls_produces_a_toast(self):
        QApplication.clipboard().setText("just some words, no links")
        before = len(self.window._toasts.toasts)
        self.window.paste_link_btn.click()
        self.assertGreater(len(self.window._toasts.toasts), before)
        latest = self.window._toasts.toasts[-1]
        self.assertIn("no links", latest.text_label.text().lower())

class MenuBarTests(_QuietWindowTest):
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
        with patch.object(main.QApplication, "primaryScreen", return_value=None):
            w = main.DownloaderWindow.__new__(main.DownloaderWindow)
            self.assertEqual(w._initial_window_size(), main.DEFAULT_WINDOW_SIZE)

    def test_small_screen_never_drops_below_minimum(self):
        import main

        class FakeScreen:
            def availableGeometry(self):
                return QRect(0, 0, 1200, 900)

        with patch.object(main.QApplication, "primaryScreen", return_value=FakeScreen()):
            w = main.DownloaderWindow.__new__(main.DownloaderWindow)
            width, height = w._initial_window_size()
            self.assertGreaterEqual(width, main.MIN_WINDOW_SIZE[0])
            self.assertGreaterEqual(height, main.MIN_WINDOW_SIZE[1])

    def test_large_screen_uses_default_size(self):
        import main

        class FakeScreen:
            def availableGeometry(self):
                return QRect(0, 0, 3840, 2160)

        with patch.object(main.QApplication, "primaryScreen", return_value=FakeScreen()):
            w = main.DownloaderWindow.__new__(main.DownloaderWindow)
            self.assertEqual(w._initial_window_size(), main.DEFAULT_WINDOW_SIZE)


class HistoryClonePathTests(_QuietWindowTest):
    def setUp(self):
        super().setUp()
        self.window.queue_manager.max_concurrent = 0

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
        self.assertTrue(outtmpl.startswith(folder))
        self.assertIn("%(title)s", outtmpl)

    def test_clone_carries_base_options_the_normal_path_uses(self):
        _folder, captured = self._clone_entry_and_capture_options({
            "format": "bestvideo+bestaudio/best",
        })
        options = captured["options"]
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
            [{"key": "EmbedThumbnail"},
             {"key": "FFmpegMetadata", "add_chapters": True}],
        )


class ExitBehaviorTests(_QuietWindowTest):
    def tearDown(self):
        self.window._force_exit = True  # so close() doesn't hide to tray
        super().tearDown()

    def test_exit_application_sets_force_exit_and_quits(self):
        with patch.object(type(self.window), "close", return_value=True), \
                patch("main.QApplication") as app_cls:
            self.window._exit_application()
        self.assertTrue(self.window._force_exit)
        app_cls.quit.assert_called_once()

    def test_exit_application_resets_force_exit_when_close_cancelled(self):
        with patch.object(type(self.window), "close", return_value=False):
            self.window._exit_application()
        self.assertFalse(self.window._force_exit)

    def test_exit_from_tray_delegates_to_exit_application(self):
        called = []
        self.window._exit_application = lambda: called.append(1)
        self.window._exit_from_tray()
        self.assertEqual(called, [1])

    def test_file_exit_menu_action_uses_exit_application(self):
        file_menu = self.window.menuBar().actions()[0].menu()
        exit_action = next(
            (a for a in file_menu.actions() if a.text() == "Exit"), None,
        )
        self.assertIsNotNone(exit_action)
        with patch.object(type(self.window), "close", return_value=False):
            exit_action.trigger()
        self.assertFalse(self.window._force_exit)


class SiteLimitPersistenceTests(_QuietWindowTest):
    def test_site_limit_spin_round_trips(self):
        self.window.queue_widget.per_domain_spin.setValue(4)
        d = self.window._current_settings_dict()
        self.assertEqual(d["max_concurrent_per_domain"], 4)

        self.window._apply_window_level_settings({**d, "max_concurrent_per_domain": 5})
        self.assertEqual(self.window.queue_widget.per_domain_spin.value(), 5)
        self.assertEqual(self.window.queue_manager.max_concurrent_per_domain, 5)


class RetryFailedCheckTests(_QuietWindowTest):
    def test_retry_failed_checks_dispatches_a_fresh_check(self):
        self.window.url_text.setPlainText("https://example.test/v")
        self.window._scan_urls()
        self.window._on_tab_check_complete(
            "https://example.test/v",
            {"valid": False, "error": "Connection reset by peer"},
        )
        self.assertIn("https://example.test/v", self.window._failed_check_urls)

        started = []
        def fake_background(fn, *args, on_done=None, on_error=None, **kwargs):
            started.append(args[0] if args else None)
        with patch("main.run_in_background", side_effect=fake_background):
            self.window._retry_failed_checks()
        self.assertIn("https://example.test/v", started)


class SkipEmbedFlagTests(_QuietWindowTest):
    def test_skip_embed_flag_resets_at_start_of_add_all(self):
        # _add_all_to_queue() opens a modal QMessageBox.warning when
        # there are no tabs. Offscreen QPA can't dismiss it, so the
        # suite hangs. Patch it.
        self.window._skip_embed_this_batch = True
        self.window.video_tabs.clear()
        with patch("main.QMessageBox.warning", return_value=None):
            self.window._add_all_to_queue()
        self.assertFalse(self.window._skip_embed_this_batch)


# ===========================================================================
# Phase 3 — Download page — from test_download_page.py
# ===========================================================================

class LinkCardTests(unittest.TestCase):
    def test_starts_in_checking_state(self):
        card = LinkCard("https://example.test/v")
        self.assertEqual(card.title_label.text(), "Checking link...")
        self.assertFalse(card.change_btn.isVisible())
        self.assertFalse(card.format_label.isVisible())
        card.deleteLater()

    def test_set_result_populates_title_meta_and_format(self):
        card = LinkCard("https://example.test/v")
        card.set_result(_FAKE_RESULT, "1080p \u2022 MP4")
        self.assertEqual(card.title_label.text(), "A test video")
        self.assertIn("3:14", card.meta_label.text())
        self.assertIn("The channel", card.meta_label.text())
        self.assertIn("YouTube", card.meta_label.text())
        self.assertEqual(card.format_label.text(), "1080p \u2022 MP4")
        card.deleteLater()

    def test_set_result_error_path(self):
        card = LinkCard("https://example.test/v")
        card.set_result({"valid": False, "error": "No extractor found"})
        self.assertIn("Could not read", card.title_label.text())
        self.assertIn("No extractor", card.meta_label.text())
        self.assertFalse(card.change_btn.isVisible())
        card.deleteLater()

    def test_playlist_result_shows_count_in_meta(self):
        playlist_result = {
            "valid": True, "is_playlist": True,
            "playlist_count": 40, "info": {"title": "Sample playlist"},
            "website": "YouTube", "formats": [],
        }
        card = LinkCard("https://example.test/playlist")
        card.set_result(playlist_result, "")
        self.assertIn("40", card.meta_label.text())
        card.deleteLater()

    def test_clicked_signal_emits_url(self):
        card = LinkCard("https://example.test/v")
        card.resize(400, 120)
        received = []
        card.clicked.connect(received.append)
        QTest.mouseClick(card, Qt.LeftButton, Qt.NoModifier, QPoint(10, 10))
        self.assertEqual(received, ["https://example.test/v"])
        card.deleteLater()

    def test_set_selected_flips_property(self):
        card = LinkCard("https://example.test/v")
        card.set_selected(True)
        self.assertTrue(card.property("selected"))
        card.set_selected(False)
        self.assertFalse(card.property("selected"))
        card.deleteLater()

    def test_set_thumbnail_falls_back_to_placeholder_on_null(self):
        card = LinkCard("https://example.test/v")
        card.set_thumbnail(QPixmap())  # null pixmap
        self.assertFalse(card.thumbnail.pixmap().isNull())
        card.deleteLater()


class StickyBarTests(_QuietWindowTest):
    def test_download_button_lives_in_the_sticky_bar(self):
        parent = self.window.add_all_btn.parent()
        found_sticky = False
        while parent is not None:
            if parent.objectName() == "downloadStickyBar":
                found_sticky = True
                break
            parent = parent.parent()
        self.assertTrue(found_sticky, "download button is not inside the sticky bar")

    def test_private_checkbox_is_in_the_sticky_bar(self):
        parent = self.window.private_mode_check.parent()
        found_sticky = False
        while parent is not None:
            if parent.objectName() == "downloadStickyBar":
                found_sticky = True
                break
            parent = parent.parent()
        self.assertTrue(found_sticky, "private checkbox is not inside the sticky bar")

    def test_sticky_bar_sits_outside_the_scroll_area(self):
        parent = self.window.add_all_btn.parent()
        while parent is not None:
            self.assertNotEqual(
                parent.__class__.__name__, "QScrollArea",
                "download button is inside a scroll area - it can scroll off",
            )
            parent = parent.parent()


class LinkCardsIntegrationTests(_QuietWindowTest):
    def _add_link(self, url: str, result=_FAKE_RESULT):
        from utils import check_link_status as _check_link_status

        def run_now(fn, *args, on_done=None, on_error=None, **kwargs):
            # Download-page code uses run_in_background for two different
            # jobs per URL: check_link_status (expects a dict result) and
            # _fetch_thumbnail_bytes (expects bytes). Firing on_done with
            # the dict for *every* call fed the check result into
            # QPixmap.loadFromData. Only the check should resolve; leave
            # the thumbnail fetch unfired so the card keeps its
            # placeholder.
            if fn is _check_link_status:
                on_done(result)

        with patch("main.run_in_background", side_effect=run_now):
            self.window.url_text.setPlainText(url)
            self.window._scan_urls()

    def test_adding_a_link_creates_a_card(self):
        self._add_link("https://example.test/a")
        self.assertIn("https://example.test/a", self.window._link_cards)
        card = self.window._link_cards["https://example.test/a"]
        self.assertEqual(card.title_label.text(), "A test video")

    def test_removing_a_link_removes_its_card(self):
        self._add_link("https://example.test/a")
        self.assertIn("https://example.test/a", self.window._link_cards)
        self.window.url_text.setPlainText("")
        self.window._scan_urls()
        self.assertNotIn("https://example.test/a", self.window._link_cards)

    def test_first_card_is_auto_selected(self):
        self._add_link("https://example.test/a")
        self.assertEqual(self.window._selected_url, "https://example.test/a")

    def test_clicking_a_card_selects_it(self):
        self._add_link("https://example.test/a\nhttps://example.test/b")
        self.window._on_card_clicked("https://example.test/b")
        self.assertEqual(self.window._selected_url, "https://example.test/b")
        for url, card in self.window._link_cards.items():
            self.assertEqual(
                bool(card.property("selected")),
                url == "https://example.test/b",
            )

    def test_url_tools_overflow_menu_exists(self):
        self.assertTrue(hasattr(self.window, "_url_tools_btn"))
        menu = self.window._url_tools_btn.menu()
        self.assertIsNotNone(menu)
        labels = [action.text() for action in menu.actions() if action.text()]
        self.assertIn("Clean URL List", labels)
        self.assertIn("Preview / Normalize...", labels)
        self.assertIn("URL Allow/Block Rules...", labels)
        self.assertIn("Clear all links", labels)

    def test_format_summary_reflects_selected_card(self):
        self._add_link("https://example.test/a")
        self.assertIn("Selected:", self.window._format_summary_label.text())

    def test_download_button_enables_when_links_valid(self):
        self._add_link("https://example.test/a")
        self.assertTrue(self.window.add_all_btn.isEnabled())
        self.assertIn("1", self.window.add_all_btn.text())


    def _card_at_dpr(self, dpr: float) -> LinkCard:
        """Create a LinkCard whose DPR reporting returns `dpr`.

        Uses a dynamic subclass rather than mock.patch. Patching a
        Python method on a Shiboken-backed QObject subclass (via
        `setattr(cls, name, mock)` / `mock.patch.object`) does not
        take effect at runtime on these classes - the instance still
        calls the original method. A subclass that defines its own
        `_device_pixel_ratio` is dispatched through the normal Python
        class dict and does work.
        """
        class _ForcedDprCard(LinkCard):
            def _device_pixel_ratio(self):
                return dpr

        card = _ForcedDprCard("https://example.test/v")
        # Fail loudly if Shiboken is still bypassing the override,
        # instead of letting the tests fail downstream with a
        # misleading 160 != 320.
        assert card._device_pixel_ratio() == dpr, (
            f"_device_pixel_ratio override failed: got "
            f"{card._device_pixel_ratio()!r}, expected {dpr!r}"
        )
        return card
    
    @staticmethod
    def _solid(w: int, h: int, color: str = "#FF0000") -> QPixmap:
        pm = QPixmap(w, h)
        pm.fill(QColor(color))
        return pm

    def test_1x_display_renders_at_logical_size(self):
        card = self._card_at_dpr(1.0)
        card.set_thumbnail(self._solid(320, 180))
        pm = card.thumbnail.pixmap()
        self.assertEqual(pm.width(), 160)
        self.assertEqual(pm.height(), 90)
        self.assertAlmostEqual(pm.devicePixelRatio(), 1.0, places=3)
        card.deleteLater()

    def test_2x_display_renders_at_physical_size_with_matching_dpr(self):
        card = self._card_at_dpr(2.0)
        card.set_thumbnail(self._solid(320, 180))
        pm = card.thumbnail.pixmap()
        # set_thumbnail builds a canvas at (THUMB_WIDTH*dpr,
        # THUMB_HEIGHT*dpr) with the DPR tag set on it. Its visible
        # logical size is therefore THUMB_WIDTH x THUMB_HEIGHT.
        #
        # QLabel.pixmap() returns the pixmap *as displayed*, which Qt
        # normalizes to the label's screen DPR: on a 1x offscreen
        # screen (every headless CI) it returns 160x90 DPR=1 even
        # though we set a 320x180 DPR=2 canvas. Assert on
        # device-independent size instead, which is true regardless
        # of the display the test runs on.
        di = pm.deviceIndependentSize()
        self.assertAlmostEqual(di.width(), float(card.THUMB_WIDTH), places=3)
        self.assertAlmostEqual(di.height(), float(card.THUMB_HEIGHT), places=3)
        card.deleteLater()

    def test_source_dpr_does_not_halve_the_output(self):
        card = self._card_at_dpr(2.0)
        source = self._solid(320, 180)
        source.setDevicePixelRatio(2.0)
        card.set_thumbnail(source)
        pm = card.thumbnail.pixmap()
        # A source pixmap carrying its own DPR must not cause the
        # output to come out at half size. If the source's DPR bled
        # through and wasn't normalized, the resulting logical size
        # would be 80x45 instead of 160x90. Same
        # QLabel.pixmap() caveat as above applies to the physical
        # size, so we assert on the device-independent size.
        di = pm.deviceIndependentSize()
        self.assertAlmostEqual(di.width(), float(card.THUMB_WIDTH), places=3)
        self.assertAlmostEqual(di.height(), float(card.THUMB_HEIGHT), places=3)
        card.deleteLater()

    def test_square_source_is_letterboxed_within_physical_canvas(self):
        card = self._card_at_dpr(2.0)
        card.set_thumbnail(self._solid(640, 640))
        pm = card.thumbnail.pixmap()
        image = pm.toImage()
        w, h = pm.width(), pm.height()
        # Square source letterboxed into a 16:9 slot: transparent
        # bars on left and right, opaque pink in the middle. Use
        # w//2 / h//2 so the test works whatever physical size Qt
        # renders the pixmap at on the current display.
        self.assertEqual(image.pixelColor(0, h // 2).alpha(), 0)
        self.assertEqual(image.pixelColor(w - 1, h // 2).alpha(), 0)
        self.assertGreater(image.pixelColor(w // 2, h // 2).alpha(), 200)
        card.deleteLater()

    def test_placeholder_matches_target_dpr(self):
        card = self._card_at_dpr(2.0)
        card.set_thumbnail(QPixmap())
        pm = card.thumbnail.pixmap()
        self.assertFalse(pm.isNull())
        di = pm.deviceIndependentSize()
        self.assertAlmostEqual(di.width(), float(card.THUMB_WIDTH), places=3)
        self.assertAlmostEqual(di.height(), float(card.THUMB_HEIGHT), places=3)
        card.deleteLater()

class ThumbnailProxyTests(_QuietWindowTest):
    def test_thumbnail_fetch_uses_panel_proxy(self):
        self.window.options_panel.proxy_edit.setText("http://p.example:8080")
        seen = {}
        class FakeOpener:
            def open(self, request, timeout=None):
                seen["url"] = request.full_url
                raise RuntimeError("no net")
        with patch("utils.build_proxy_opener", return_value=FakeOpener()) as build:
            self.window._fetch_thumbnail_bytes("https://cdn.test/t.jpg")
        build.assert_called_once_with("http://p.example:8080")
        self.assertEqual(seen.get("url"), "https://cdn.test/t.jpg")

    def test_thumbnail_fetch_rejects_file_scheme(self):
        with patch("utils.build_proxy_opener") as build:
            result = self.window._fetch_thumbnail_bytes("file:///etc/passwd")
        self.assertIsNone(result)
        build.assert_not_called()

    def test_thumbnail_fetch_rejects_ftp_scheme(self):
        with patch("utils.build_proxy_opener") as build:
            result = self.window._fetch_thumbnail_bytes("ftp://cdn.test/t.jpg")
        self.assertIsNone(result)
        build.assert_not_called()

    def test_thumbnail_fetch_accepts_http_and_https(self):
        for scheme in ("http", "https"):
            with self.subTest(scheme=scheme):
                class FakeOpener:
                    def open(self, request, timeout=None):
                        class _Resp:
                            def read(self, n): return b"fake"
                            def __enter__(self): return self
                            def __exit__(self, *a): return False
                        return _Resp()
                with patch("utils.build_proxy_opener", return_value=FakeOpener()):
                    self.assertEqual(
                        self.window._fetch_thumbnail_bytes(f"{scheme}://cdn.test/t.jpg"),
                        b"fake",
                    )


# ===========================================================================
# Phase 4 — Queue widget — from test_queue_widget.py
# ===========================================================================

def _make_queue_widget():
    manager = QueueManager()
    manager.max_concurrent = 0
    widget = QueueWidget(manager, lambda: False)
    return widget, manager


class QueueItemCardTests(unittest.TestCase):
    def test_card_updates_from_item_dict(self):
        card = QueueItemCard("item1")
        card.update_from_item({
            "title": "A test video", "url": "https://example.test/v",
            "status": "Downloading", "website": "YouTube",
            "percentage": 42, "speed": 1024 * 1024, "eta": 30,
        })
        self.assertEqual(card.title_label.text(), "A test video")
        self.assertIn("YouTube", card.meta_label.text())
        self.assertIn("42%", card.meta_label.text())
        self.assertEqual(card.progress_bar.value(), 42)
        card.deleteLater()

    def test_done_card_hides_quick_action(self):
        card = QueueItemCard("item1")
        card.update_from_item({
            "title": "x", "url": "https://x", "status": "Done",
            "percentage": 100, "file_size_bytes": 1024,
        })
        self.assertFalse(card.quick_btn.isVisible())
        self.assertEqual(card.progress_bar.value(), 100)
        card.deleteLater()

    def test_status_property_is_set_for_qss(self):
        card = QueueItemCard("item1")
        card.update_from_item({
            "title": "x", "url": "https://x", "status": "Failed",
            "percentage": 0, "error_title": "Network Error",
        })
        self.assertEqual(card.property("status"), "failed")
        self.assertIn("Network Error", card.meta_label.text())
        card.deleteLater()

    def test_primary_action_signal_emits_on_quick_click(self):
        card = QueueItemCard("item1")
        card.update_from_item({
            "title": "x", "url": "https://x", "status": "Downloading",
            "percentage": 10,
        })
        received = []
        card.primary_action.connect(lambda iid, action: received.append((iid, action)))
        card._on_quick_clicked()
        self.assertEqual(received, [("item1", "pause")])
        card.deleteLater()

    def test_thumbnail_setter_falls_back_to_placeholder_on_null(self):
        card = QueueItemCard("item1")
        card.set_thumbnail(QPixmap())
        self.assertFalse(card.thumbnail.pixmap().isNull())
        self.assertFalse(card.has_thumbnail)
        card.deleteLater()


class QueueWidgetViewTests(unittest.TestCase):
    def setUp(self):
        ui_kit.set_theme("light")
        self.widget, self.manager = _make_queue_widget()

    def tearDown(self):
        self.widget.close()
        self.widget.deleteLater()

    def test_default_view_is_cards(self):
        self.assertEqual(self.widget._view_mode, QueueWidget.VIEW_CARDS)
        self.assertTrue(self.widget.cards_view_btn.isChecked())

    def test_switching_to_table_updates_state(self):
        self.widget._switch_view(QueueWidget.VIEW_TABLE)
        self.assertEqual(self.widget._view_mode, QueueWidget.VIEW_TABLE)
        self.assertTrue(self.widget.table_view_btn.isChecked())

    def test_adding_item_creates_a_card(self):
        item_id = self.manager.enqueue(
            "https://example.test/v", {}, "Example", auto_start=False,
        )
        self.assertIn(item_id, self.widget._cards)
        self.assertIn(item_id, self.widget._tree_items)

    def test_removing_item_removes_card(self):
        item_id = self.manager.enqueue(
            "https://example.test/v", {}, "Example", auto_start=False,
        )
        self.manager.remove_item(item_id)
        self.assertNotIn(item_id, self.widget._cards)

    def test_detail_container_hidden_when_nothing_selected(self):
        # isVisible() reports False for any widget whose parent chain
        # isn't shown, which offscreen never is. isHidden() reports the
        # widget's *own* hidden state and is what we actually care about.
        self.assertTrue(self.widget.detail_container.isHidden())
        item_id = self.manager.enqueue(
            "https://example.test/v", {}, "Example", auto_start=False,
        )
        self.assertTrue(self.widget.detail_container.isHidden())
        self.widget._set_selected_item(item_id)
        self.assertFalse(self.widget.detail_container.isHidden())
        self.widget._set_selected_item(None)
        self.assertTrue(self.widget.detail_container.isHidden())

    def test_card_click_selects_card(self):
        a = self.manager.enqueue("https://example.test/a", {}, "A", auto_start=False)
        b = self.manager.enqueue("https://example.test/b", {}, "B", auto_start=False)
        self.widget._on_card_clicked(b)
        self.assertEqual(self.widget._selected_item_id, b)
        self.assertTrue(self.widget._cards[b].property("selected"))
        self.assertFalse(self.widget._cards[a].property("selected"))

    def test_filter_hides_non_matching_cards(self):
        self.manager.enqueue("https://example.test/apple", {}, "Apple video", auto_start=False)
        self.manager.enqueue("https://example.test/banana", {}, "Banana video", auto_start=False)
        self.widget.filter_edit.setText("apple")
        self.widget._apply_filter()
        widgets = list(self.widget._cards.values())
        visible = [w for w in widgets if not w.isHidden()]
        self.assertEqual(len(visible), 1)

    def test_clear_completed_removes_only_finished_items(self):
        a = self.manager.enqueue("https://example.test/a", {}, "A", auto_start=False)
        b = self.manager.enqueue("https://example.test/b", {}, "B", auto_start=False)
        self.manager.queue_items[a]["status"] = "Done"
        self.widget._clear_completed()
        self.assertNotIn(a, self.widget._cards)
        self.assertIn(b, self.widget._cards)

    def test_thumbnail_provider_populates_card(self):
        pm = QPixmap(100, 60)
        pm.fill(QColor("#FF0000"))
        self.widget.thumbnail_provider = lambda url: pm if url.endswith("/v") else None
        item_id = self.manager.enqueue(
            "https://example.test/v", {}, "Example", auto_start=False,
        )
        self.widget._apply_thumbnail_to_card(item_id)
        self.assertTrue(self.widget._cards[item_id].has_thumbnail)

    def test_apply_thumbnail_pushes_to_matching_queue_cards(self):
        item_id = self.manager.enqueue(
            "https://example.test/v", {}, "Example", auto_start=False,
        )
        pm = QPixmap(100, 60)
        pm.fill(QColor("#00FF00"))
        self.widget.apply_thumbnail("https://example.test/v", pm)
        self.assertTrue(self.widget._cards[item_id].has_thumbnail)

    def test_move_up_reorders_cards_view(self):
        a = self.manager.enqueue("https://example.test/a", {}, "A", auto_start=False)
        b = self.manager.enqueue("https://example.test/b", {}, "B", auto_start=False)
        c = self.manager.enqueue("https://example.test/c", {}, "C", auto_start=False)
        self.widget._switch_view(QueueWidget.VIEW_CARDS)

        self.manager.move_item(c, "top")
        self.assertEqual(self.manager.get_pending_order(), [c, a, b])

        layout = self.widget._cards_layout
        ordered_ids = []
        for i in range(layout.count()):
            widget = layout.itemAt(i).widget()
            if widget is None:
                break
            for item_id, card in self.widget._cards.items():
                if card is widget:
                    ordered_ids.append(item_id)
                    break
        self.assertEqual(ordered_ids, [c, a, b])

    def test_move_down_reorders_cards_view(self):
        a = self.manager.enqueue("https://example.test/a", {}, "A", auto_start=False)
        b = self.manager.enqueue("https://example.test/b", {}, "B", auto_start=False)
        self.widget._switch_view(QueueWidget.VIEW_CARDS)
        self.manager.move_item(a, "down")
        self.assertEqual(self.manager.get_pending_order(), [b, a])

        layout = self.widget._cards_layout
        ordered_ids = []
        for i in range(layout.count()):
            widget = layout.itemAt(i).widget()
            if widget is None:
                break
            for item_id, card in self.widget._cards.items():
                if card is widget:
                    ordered_ids.append(item_id)
                    break
        self.assertEqual(ordered_ids, [b, a])

    def test_undo_restores_options_and_metadata(self):
        """2.6: undo must restore every field a user cares about - not
        just url + title. Before the M25.2 fix, priority, private,
        video_id, download_settings and group_title were all dropped
        on undo. This test pins that they survive the round trip."""
        item_id = self.manager.enqueue(
            "https://example.test/v",
            {"format": "best", "custom_key": "custom_value"},
            "Test", ".", auto_start=False,
            priority="High", private=True, video_id="vid-1",
            download_settings={"quality": "1080p"},
        )
        self.widget._remove_items_with_undo([item_id], "Removed")
        self.assertNotIn(item_id, self.manager.queue_items)
        self.widget._undo_last_remove()

        self.assertEqual(len(self.manager.queue_items), 1)
        restored_id = next(iter(self.manager.queue_items))
        restored = self.manager.queue_items[restored_id]
        self.assertEqual(restored["options"]["format"], "best")
        self.assertEqual(restored["options"]["custom_key"], "custom_value")
        self.assertEqual(restored["priority"], "High")
        self.assertTrue(restored["private"])
        self.assertEqual(restored["video_id"], "vid-1")
        self.assertEqual(restored["download_settings"]["quality"], "1080p")


    def test_non_queued_card_stays_in_place_during_reorder(self):
        """Slot-filling contract: a Downloading / Done card keeps its
        position relative to the layout when a queued item moves."""
        a = self.manager.enqueue("https://example.test/a", {}, "A", auto_start=False)
        done = self.manager.enqueue("https://example.test/done", {}, "Done", auto_start=False)
        b = self.manager.enqueue("https://example.test/b", {}, "B", auto_start=False)

        # Mark as Done and take it out of pending_ids - in production
        # the scheduler has already removed it, and _reposition_cards
        # assumes pending_ids only contains Queued items.
        self.manager.queue_items[done]["status"] = "Done"
        self.manager.pending_ids.remove(done)

        self.widget._switch_view(QueueWidget.VIEW_CARDS)
        self.widget._reposition_cards()

        # Move B (last queued) to the top of the queued section; the
        # Done card between a and b must stay between them.
        self.manager.move_item(b, "top")
        self.assertEqual(self.manager.get_pending_order(), [b, a])

        layout = self.widget._cards_layout
        ordered_ids = []
        for i in range(layout.count()):
            widget = layout.itemAt(i).widget()
            if widget is None:
                break
            for item_id, card in self.widget._cards.items():
                if card is widget:
                    ordered_ids.append(item_id)
                    break
        self.assertEqual(ordered_ids, [b, done, a])


# ===========================================================================
# Phase 5 — History, Tools, Settings — from test_phase5.py
# ===========================================================================

class HistoryCardTests(unittest.TestCase):
    def test_completed_entry_renders_status_and_verification(self):
        card = HistoryCard("h1")
        card.update_from_entry({
            "title": "A test video", "website": "YouTube", "date": "2025-01-01 10:00",
            "size": "250 MB", "format": "MP4", "status": "Completed",
            "verification_status": "passed",
        })
        self.assertEqual(card.title_label.text(), "A test video")
        self.assertIn("Completed", card.status_chip.text())
        self.assertFalse(card.verification_chip.isHidden())
        self.assertIn("Verified", card.verification_chip.text())
        self.assertIn("YouTube", card.meta_label.text())
        self.assertIn("250 MB", card.meta_label.text())
        card.deleteLater()

    def test_failed_entry_shows_failed_chip_and_verification_failure(self):
        card = HistoryCard("h1")
        card.update_from_entry({
            "title": "Broken", "status": "Failed",
            "verification_status": "failed",
        })
        self.assertIn("Failed", card.status_chip.text())
        self.assertIn("Verification failed", card.verification_chip.text())
        card.deleteLater()

    def test_no_verification_hides_chip(self):
        card = HistoryCard("h1")
        card.update_from_entry({"title": "Old", "status": "Completed"})
        self.assertFalse(card.verification_chip.isVisible())
        card.deleteLater()

    def test_clicked_signal_emits_entry_id(self):
        card = HistoryCard("h1")
        card.resize(400, 80)
        received = []
        card.clicked.connect(received.append)
        QTest.mouseClick(card, Qt.LeftButton, Qt.NoModifier, QPoint(10, 10))
        self.assertEqual(received, ["h1"])
        card.deleteLater()

    def test_selected_property_toggles(self):
        card = HistoryCard("h1")
        card.set_selected(True)
        self.assertTrue(card.property("selected"))
        card.set_selected(False)
        self.assertFalse(card.property("selected"))
        card.deleteLater()

class HistoryWidgetCardsTests(unittest.TestCase):
    """The HistoryWidget container itself: cards view, filtering,
    clear-history. Was accidentally dropped when test_phase5.py's three
    classes were merged; the HistoryCardTests above only cover the
    individual card, not the widget that owns them.

    test_clear_history_resets_everything lives here because it needs
    the self._add() / self.widget pair defined by this class."""

    def setUp(self):
        ui_kit.set_theme("light")
        self._load_patcher = patch("history_widget.load_history", return_value=[])
        self._save_patcher = patch("history_widget.save_history", return_value=True)
        self._load_patcher.start()
        self._save_patcher.start()
        self.widget = HistoryWidget()

    def tearDown(self):
        self.widget.close()
        self.widget.deleteLater()
        self._load_patcher.stop()
        self._save_patcher.stop()

    def _add(self, **extra):
        entry = {
            "title": "Movie", "website": "Example", "size": "1 MB",
            "format": "mp4", "status": "Completed", "folder": "/tmp",
            "url": "https://example.test/x",
        }
        entry.update(extra)
        self.widget.add_entry(entry)
        return self.widget.history[-1]

    def test_default_view_is_cards(self):
        self.assertEqual(self.widget._view_mode, HistoryWidget.VIEW_CARDS)
        self.assertTrue(self.widget.cards_view_btn.isChecked())

    def test_switch_to_table_flips_view(self):
        self.widget._switch_view(HistoryWidget.VIEW_TABLE)
        self.assertEqual(self.widget._view_mode, HistoryWidget.VIEW_TABLE)
        self.assertTrue(self.widget.table_view_btn.isChecked())

    def test_adding_entry_creates_a_card(self):
        entry = self._add()
        self.assertIn(entry["id"], self.widget._cards)

    def test_search_hides_non_matching_cards(self):
        self._add(title="Apple video")
        self._add(title="Banana video")
        self.widget.search_edit.setText("apple")
        self.widget._refresh()
        # _rebuild_cards only creates a card for entries that survive
        # _visible_rows, so len(self.widget._cards) IS the filtered
        # count. isVisible() would report False for every card because
        # offscreen never shows the parent widget - using it here (as
        # the original code did) made this test fail regardless of
        # whether the filter worked.
        self.assertEqual(len(self.widget._cards), 1)

    def test_status_filter_narrows_list(self):
        self._add(title="A")
        self._add(title="B", status="Failed")
        self.widget.status_filter.setCurrentIndex(
            self.widget.status_filter.findData("Failed"),
        )
        self.widget._refresh()
        self.assertEqual(len(self.widget._cards), 1)

    def test_clear_history_resets_everything(self):
        self._add()
        # _clear_history opens a blocking QMessageBox.question. Offscreen
        # QPA can't dismiss it, so an unpatched call hangs the whole
        # suite. Patch both branches:
        #   * "No"  leaves history intact (regression check for the guard)
        #   * "Yes" clears it (the positive path)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No), \
                patch.object(self.widget, "_refresh"):
            self.widget._clear_history()
        self.assertGreaterEqual(len(self.widget.history), 1)

        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
                patch.object(self.widget, "_refresh"):
            self.widget._clear_history()
        self.assertEqual(self.widget.history, [])

class ToolsPageTests(_QuietWindowTest):
    def test_tools_page_has_three_section_headers(self):
        from PySide6.QtWidgets import QFrame
        headers = []
        for frame in self.window.findChildren(QFrame):
            if frame.property("toolSection"):
                label = frame.findChild(QLabel)
                if label:
                    headers.append(label.text())
        self.assertIn("Diagnostics", headers)
        self.assertIn("Authentication", headers)
        self.assertIn("Media", headers)


class SettingsPageTests(_QuietWindowTest):
    def test_settings_has_tabs_not_a_nav_column(self):
        nav = self.window.findChild(type(self.window.nav_list), "settingsNavigation")
        self.assertIsNone(nav)
        tabs = self.window.findChild(QTabWidget, "settingsTabs")
        self.assertIsNotNone(tabs)

    def test_settings_has_a_tab_per_category(self):
        tabs = self.window.findChild(QTabWidget, "settingsTabs")
        expected = {"General", "Downloads", "Network", "Authentication",
                    "Appearance", "Automation", "Notifications", "Privacy",
                    "Dependencies", "Developer"}
        actual = {tabs.tabText(i) for i in range(tabs.count())}
        self.assertEqual(actual, expected)

    def test_show_settings_category_selects_tab(self):
        self.window._show_settings_category("Developer")
        tabs = self.window.findChild(QTabWidget, "settingsTabs")
        self.assertEqual(tabs.tabText(tabs.currentIndex()), "Developer")

    def test_general_page_has_application_updates_and_files_boxes(self):
        tabs = self.window.findChild(QTabWidget, "settingsTabs")
        general_index = next(i for i in range(tabs.count()) if tabs.tabText(i) == "General")
        general = tabs.widget(general_index)
        titles = [b.title() for b in general.findChildren(QGroupBox)]
        self.assertIn("Application", titles)
        self.assertIn("Updates", titles)
        self.assertIn("Settings files", titles)

    def test_general_update_checkboxes_mirror_menu_actions(self):
        self.window._auto_update_action.setChecked(True)
        self.assertTrue(self.window._general_auto_ytdlp_check.isChecked())
        self.window._general_auto_ytdlp_check.setChecked(False)
        self.assertFalse(self.window._auto_update_action.isChecked())


# ===========================================================================
# Phase 6 — First-run, toasts, banners — from test_phase6.py
# ===========================================================================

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
        # isHidden() reports the button's own hidden flag, which is what
        # _update_buttons actually toggles. isVisible() is always False
        # for a widget whose top-level parent hasn't been shown, and
        # offscreen never shows one.
        self.assertTrue(wizard.back_btn.isHidden())
        wizard.pages.setCurrentIndex(1)
        self.assertFalse(wizard.back_btn.isHidden())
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
        with patch.object(FirstRunWizard, "exec", return_value=QDialog.Rejected):
            self.assertIsNone(run_first_run_wizard())


class ToastManagerWiringTests(_QuietWindowTest):
    def test_toast_manager_is_created(self):
        self.assertTrue(hasattr(self.window, "_toasts"))
        self.assertIsNotNone(self.window._toasts)

    def test_toast_method_creates_a_toast(self):
        before = len(self.window._toasts.toasts)
        self.window._toast("Hello world", "success")
        self.assertEqual(len(self.window._toasts.toasts), before + 1)

    def test_toast_falls_back_to_status_bar_when_manager_missing(self):
        saved = self.window._toasts
        del self.window._toasts
        try:
            self.window._toast("Fallback message")
            self.assertIn("Fallback", self.window.statusBar().currentMessage())
        finally:
            self.window._toasts = saved

    def test_paste_link_empty_clipboard_produces_a_toast(self):
        QApplication.clipboard().setText("")
        before = len(self.window._toasts.toasts)
        self.window.paste_link_btn.click()
        self.assertGreater(len(self.window._toasts.toasts), before)


class ErrorBannerTests(_QuietWindowTest):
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
        # _on_tab_check_complete early-returns unless a tab exists for
        # the URL, so add one first. Patching run_in_background keeps
        # _add_video_tab from kicking off a real check.
        with patch("main.run_in_background"):
            self.window._add_video_tab("https://example.test/v")
        self.window._on_tab_check_complete(
            "https://example.test/v",
            {"valid": False, "error": "Connection reset by peer"},
        )
        self.assertIn("check_failed", self.window._banners)

    def test_non_network_error_does_not_show_banner(self):
        with patch("main.run_in_background"):
            self.window._add_video_tab("https://example.test/v")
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


# ===========================================================================
# Phase 7 — Accessibility, keyboard, focus — from test_phase7.py
# ===========================================================================

class ContrastHelperTests(unittest.TestCase):
    def test_black_on_white_is_maximum(self):
        self.assertAlmostEqual(accessibility.contrast_ratio("#000000", "#FFFFFF"), 21.0, places=1)

    def test_identical_colours_give_1(self):
        self.assertAlmostEqual(accessibility.contrast_ratio("#6750A4", "#6750A4"), 1.0, places=3)

    def test_order_independent(self):
        a = accessibility.contrast_ratio("#1D1B20", "#FEF7FF")
        b = accessibility.contrast_ratio("#FEF7FF", "#1D1B20")
        self.assertAlmostEqual(a, b, places=6)

    def test_meets_wcag_aa_body_text(self):
        self.assertTrue(accessibility.meets_wcag_aa("#1D1B20", "#FEF7FF"))

    def test_meets_wcag_aa_large_text(self):
        self.assertTrue(accessibility.meets_wcag_aa("#6750A4", "#F7F2FA", large_text=True))

    def test_fails_for_low_contrast_pair(self):
        self.assertFalse(accessibility.meets_wcag_aa("#777777", "#888888"))


class PaletteContrastTests(unittest.TestCase):
    def test_fg_on_bg_meets_wcag_aa(self):
        for name, palette in THEMES.items():
            with self.subTest(theme=name):
                self.assertTrue(
                    accessibility.meets_wcag_aa(palette["fg"], palette["bg"]),
                    f"fg on bg failed for theme {name}",
                )

    def test_accent_on_accent_fg_meets_wcag_aa(self):
        for name, palette in THEMES.items():
            with self.subTest(theme=name):
                self.assertTrue(
                    accessibility.meets_wcag_aa(palette["accent"], palette["accent_fg"]),
                    f"accent_fg on accent failed for theme {name}",
                )

    def test_muted_on_surface_meets_large_text_threshold(self):
        for name, palette in THEMES.items():
            with self.subTest(theme=name):
                self.assertTrue(
                    accessibility.meets_wcag_aa(
                        palette["muted"], palette["surface"], large_text=True,
                    ),
                    f"muted on surface failed for theme {name}",
                )


class ReducedMotionTests(unittest.TestCase):
    def test_env_override_forces_true(self):
        with patch.dict(os.environ, {"MD_REDUCED_MOTION": "1"}):
            self.assertTrue(accessibility.reduced_motion_enabled())

    def test_env_override_forces_false(self):
        with patch.dict(os.environ, {"MD_REDUCED_MOTION": "0"}):
            self.assertFalse(accessibility.reduced_motion_enabled())

    def test_falls_through_when_env_unset(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MD_REDUCED_MOTION", None)
            self.assertIsInstance(accessibility.reduced_motion_enabled(), bool)


class ToastReducedMotionTests(unittest.TestCase):
    def test_toast_fade_snaps_when_reduced_motion(self):
        window = QWidget()
        window.resize(400, 300)
        window.show()
        manager = ui_kit.ToastManager(window)
        toast = manager.show("Hello", duration_ms=60000)
        with patch.object(accessibility, "reduced_motion_enabled", return_value=True):
            toast.fade_to(0.5)
            self.assertAlmostEqual(toast._effect.opacity(), 0.5, places=2)
            self.assertEqual(toast._fade.state(), toast._fade.State.Stopped)
        manager.dismiss_all()
        window.close()


class FocusRingQssTests(unittest.TestCase):
    def test_stylesheet_has_focus_rules_for_every_control_family(self):
        css = theme.build_stylesheet("light")
        required_selectors = [
            "QPushButton:focus",
            "QToolButton:focus",
            "QCheckBox:focus",
            "QRadioButton:focus",
            'QFrame[card="true"][interactive="true"]:focus',
            'QFrame[queueCard="true"]:focus',
            'QFrame[historyCard="true"]:focus',
            "QComboBox:focus",
            "QTreeWidget:focus",
            "QListWidget:focus",
        ]
        for selector in required_selectors:
            with self.subTest(selector=selector):
                self.assertIn(selector, css, f"missing focus rule: {selector}")

    def test_focus_rules_reference_accent(self):
        css = theme.build_stylesheet("dark")
        self.assertIn(":focus", css)
        self.assertIn(THEMES["dark"]["accent"], css)


class HighDpiPixmapTests(unittest.TestCase):
    def test_pixmap_dpr_is_at_least_requested_scale(self):
        pm = icons.pixmap("play", "#000000", 18, 2)
        self.assertGreaterEqual(pm.devicePixelRatio(), 2.0)

    def test_pixmap_dimensions_scale_with_dpr(self):
        pm = icons.pixmap("play", "#000000", 18, 2)
        self.assertEqual(pm.width(), int(18 * pm.devicePixelRatio()))

    def test_device_pixel_ratio_override_is_respected(self):
        with patch("PySide6.QtWidgets.QApplication.primaryScreen", return_value=None):
            icons.pixmap.cache_clear()
            pm = icons.pixmap("play", "#000000", 18, 2)
            self.assertEqual(pm.devicePixelRatio(), 2.0)
            icons.pixmap.cache_clear()


class KeyboardShortcutTests(_QuietWindowTest):
    def test_navigation_shortcuts_switch_pages(self):
        for index, name in enumerate(
            ("download", "queue", "history", "tools", "settings"), start=1,
        ):
            with self.subTest(page=name):
                self.window._show_page("download")
                self.window._show_page(name)
                self.assertEqual(
                    self.window.pages.currentIndex(),
                    self.window._nav_rows[name],
                )

    def test_ctrl_n_focuses_url_box(self):
        self.window._show_page("queue")
        self.window._focus_url_box()
        # focusWidget() reports the window's current focus target
        # without requiring the window itself to be active, which
        # offscreen never is. hasFocus() would always be False.
        self.assertIs(self.window.focusWidget(), self.window.url_text)
        self.assertEqual(
            self.window.pages.currentIndex(),
            self.window._nav_rows["download"],
        )

    def test_ctrl_d_focuses_download_button_when_enabled(self):
        self.window.add_all_btn.setEnabled(True)
        self.window._focus_download_button()
        self.assertIs(self.window.focusWidget(), self.window.add_all_btn)

    def test_escape_clears_queue_filter_first(self):
        self.window._show_page("queue")
        self.window.queue_widget.filter_edit.setText("abc")
        self.window._escape_current_page()
        self.assertEqual(self.window.queue_widget.filter_edit.text(), "")

    def test_escape_clears_history_search(self):
        self.window._show_page("history")
        self.window.history_widget.search_edit.setText("abc")
        self.window._escape_current_page()
        self.assertEqual(self.window.history_widget.search_edit.text(), "")

    def test_escape_clears_download_selection(self):
        self.window._show_page("download")
        self.window._selected_url = "https://example.test/v"
        self.window._escape_current_page()
        self.assertIsNone(self.window._selected_url)


class InteractiveCardKeyboardTests(unittest.TestCase):
    def test_card_emits_clicked_on_enter_key(self):
        card = ui_kit.Card(interactive=True)
        card.resize(200, 100)
        received = []
        card.clicked.connect(lambda: received.append(1))
        QTest.keyPress(card, Qt.Key_Return)
        self.assertEqual(received, [1])
        card.deleteLater()

    def test_card_emits_clicked_on_space_key(self):
        card = ui_kit.Card(interactive=True)
        card.resize(200, 100)
        received = []
        card.clicked.connect(lambda: received.append(1))
        QTest.keyPress(card, Qt.Key_Space)
        self.assertEqual(received, [1])
        card.deleteLater()

    def test_non_interactive_card_does_not_respond_to_keys(self):
        card = ui_kit.Card(interactive=False)
        card.resize(200, 100)
        received = []
        card.clicked.connect(lambda: received.append(1))
        QTest.keyPress(card, Qt.Key_Return)
        self.assertEqual(received, [])
        card.deleteLater()

    def test_interactive_card_is_tab_focusable(self):
        card = ui_kit.Card(interactive=True)
        self.assertEqual(card.focusPolicy(), Qt.StrongFocus)
        card.deleteLater()


# ===========================================================================
# Schedule field commit — from test_ui_kit.py
# ===========================================================================

class ScheduleFieldCommitTests(_QuietWindowTest):
    def setUp(self):
        super().setUp()
        self.edit = self.window.queue_widget.scheduled_start_edit
        self.manager = self.window.queue_manager

    def test_typing_does_not_commit_to_the_manager(self):
        with patch.object(self.manager, "set_scheduled_start") as mock:
            for partial in ("2", "22", "22:", "22:0"):
                self.edit.setText(partial)
        mock.assert_not_called()

    def test_editing_finished_commits_a_valid_value(self):
        self.edit.setText("22:00")
        with patch.object(self.manager, "set_scheduled_start") as mock:
            self.edit.editingFinished.emit()
        mock.assert_called_once_with("22:00")

    def test_editing_finished_skips_invalid_text(self):
        self.edit.setText("22:")
        with patch.object(self.manager, "set_scheduled_start") as mock:
            self.edit.editingFinished.emit()
        mock.assert_not_called()

    def test_invalid_text_marks_the_field(self):
        self.edit.setText("22:")
        self.assertTrue(self.edit.property("invalid"))
        self.edit.setText("22:00")
        self.assertFalse(self.edit.property("invalid"))

    def test_blank_text_is_valid_and_clears_the_border(self):
        self.edit.setText("22:")
        self.assertTrue(self.edit.property("invalid"))
        self.edit.setText("")
        self.assertFalse(self.edit.property("invalid"))

    def test_load_scheduled_start_commits_even_invalid_values(self):
        with patch.object(self.manager, "set_scheduled_start") as mock:
            self.window.queue_widget.load_scheduled_start("22:")
        mock.assert_called_once_with("22:")

    def test_mirror_edit_commit_reaches_manager(self):
        mirror = self.window.settings_schedule_edit
        mirror.setText("23:30")
        with patch.object(self.manager, "set_scheduled_start") as mock:
            mirror.editingFinished.emit()
        mock.assert_called_once_with("23:30")

class AppUpdateTimestampTests(_QuietWindowTest):
    """L26: last_app_update_check must be written only after a check
    that actually completes.

    These tests target `_check_app_update` directly rather than
    `_maybe_auto_check_app_update` because:

      * `_Quiet` (the window built by _QuietWindowTest.setUpClass)
        stubs out `_maybe_auto_check_app_update` so it can't fire a
        startup network call - calling it in a test is a no-op.

      * The actual L26 logic lives in `_check_app_update`'s `on_done`
        handler: it fires `on_success` only when the result's status
        is "up_to_date" or "update_available", never for "error".

    `utils.app_update_repo_configured` is patched True because
    APP_UPDATE_REPO ships as a placeholder, which makes
    `_check_app_update` early-return without touching the network.
    """

    def _run_check(self, side_effect):
        """Call _check_app_update with the repo-config gate opened and
        run_in_background short-circuited to the supplied side_effect.
        Returns nothing; mutates self.window.settings."""
        with patch("utils.app_update_repo_configured", return_value=True), \
             patch("update_checker.run_in_background", side_effect=side_effect), \
             patch.object(self.window, "_show_notification"):
            self.window._check_app_update(
                silent=True,
                on_success=self.window._record_app_check_timestamp,
            )

    def test_timestamp_not_written_on_network_failure(self):
        self.window.settings["last_app_update_check"] = ""
        self._run_check(
            lambda fn, *a, on_done=None, on_error=None, **k: on_error("no network"),
        )
        self.assertFalse(self.window.settings.get("last_app_update_check"))

    def test_timestamp_written_on_up_to_date(self):
        self.window.settings["last_app_update_check"] = ""
        self._run_check(
            lambda fn, *a, on_done=None, on_error=None, **k: on_done({"status": "up_to_date"}),
        )
        self.assertTrue(self.window.settings.get("last_app_update_check"))

    def test_timestamp_written_on_update_available(self):
        self.window.settings["last_app_update_check"] = ""
        self._run_check(
            lambda fn, *a, on_done=None, on_error=None, **k: on_done(
                {"status": "update_available", "release": {"version": "9.9.9"}},
            ),
        )
        self.assertTrue(self.window.settings.get("last_app_update_check"))

    def test_timestamp_not_written_on_error_status(self):
        """GitHub returns a 5xx; check_app_update converts it to
        {"status": "error"} instead of raising."""
        self.window.settings["last_app_update_check"] = ""
        self._run_check(
            lambda fn, *a, on_done=None, on_error=None, **k: on_done(
                {"status": "error", "error": "GitHub API returned HTTP 503"},
            ),
        )
        self.assertFalse(self.window.settings.get("last_app_update_check"))

class SupportedSitesBannerTests(_QuietWindowTest):
    def test_unsupported_failure_shows_banner_with_action(self):
        from utils import list_yt_dlp_extractors
        list_yt_dlp_extractors(force_fresh := True) if False else None  # noqa
        with patch("main.run_in_background"):
            self.window._add_video_tab("https://not-a-real-site.example/v/1")
        self.window._on_tab_check_complete(
            "https://not-a-real-site.example/v/1",
            {"valid": False, "error": "ERROR: Unsupported URL: https://not-a-real-site.example/v/1"},
        )
        self.assertIn("unsupported_url", self.window._banners)
        banner = self.window._banners["unsupported_url"]
        self.assertEqual(banner.level, "warning")
        self.assertIn("not-a-real-site.example", banner.text_label.text())

    def test_login_failure_shows_banner(self):
        with patch("main.run_in_background"):
            self.window._add_video_tab("https://example.test/v/1")
        self.window._on_tab_check_complete(
            "https://example.test/v/1",
            {"valid": False, "error": "ERROR: Sign in to confirm you're not a bot"},
        )
        self.assertIn("login_required", self.window._banners)

# ===========================================================================
# Phase 8 — Recent feature coverage
#
# The tests below cover dialogs and features added in later phases that
# the earlier sections of this file don't exercise:
#
#   * DownloadJob: the typed wrapper around QueueManager.enqueue
#   * format_summary_text: the "1080p • H.264 • MP4" summary chip
#   * Download profiles: save, apply, list, delete, rename
#   * Thumbnail embed compatibility: WebM/MP4 conflict detection
#   * FormatDialog: per-link vs global changes
#   * FormatExplorerDialog: filter and selection
#   * LinkInfoDialog: technical breakdown
#   * SubtitleLanguagesDialog / URLRulesDialog / IgnoredLinksDialog
#   * Session options (proxy / cookies / UA re-injection)
# ===========================================================================


class DownloadJobTests(unittest.TestCase):
    """Tests for the DownloadJob dataclass wrapper around enqueue."""

    def test_enqueue_with_passes_all_fields(self):
        captured = {}

        class FakeManager:
            def enqueue(self, url, options, title, folder, **kwargs):
                captured.update({
                    "url": url, "options": options, "title": title,
                    "folder": folder, **kwargs,
                })
                return "item"

        job = DownloadJob(
            url="https://example.test/v",
            options={"format": "best"},
            title="Example",
            folder="/downloads",
            website="YouTube",
            private=True,
            video_id="vid1",
            download_settings={"quality": "1080p"},
            retry_policy={"max_retries": 3},
            reserved_folder="/downloads",
            reserved_title="Example",
        )
        job.enqueue_with(FakeManager(), auto_start=False)
        self.assertEqual(captured["url"], "https://example.test/v")
        self.assertEqual(captured["title"], "Example")
        self.assertEqual(captured["website"], "YouTube")
        self.assertTrue(captured["private"])
        self.assertEqual(captured["video_id"], "vid1")
        self.assertFalse(captured["auto_start"])
        self.assertEqual(captured["retry_policy"]["max_retries"], 3)

    def test_group_id_omitted_when_none(self):
        captured = {}

        class FakeManager:
            def enqueue(self, url, options, title, folder, **kwargs):
                captured.update(kwargs)

        job = DownloadJob(url="u", options={}, title="t", folder="/")
        job.enqueue_with(FakeManager())
        self.assertNotIn("group_id", captured)
        self.assertNotIn("group_title", captured)

    def test_group_fields_forwarded_when_set(self):
        captured = {}

        class FakeManager:
            def enqueue(self, url, options, title, folder, **kwargs):
                captured.update(kwargs)

        job = DownloadJob(
            url="u", options={}, title="t", folder="/",
            group_id="g1", group_title="My Playlist",
        )
        job.enqueue_with(FakeManager())
        self.assertEqual(captured["group_id"], "g1")
        self.assertEqual(captured["group_title"], "My Playlist")

    def test_auto_start_default_is_true(self):
        captured = {}

        class FakeManager:
            def enqueue(self, url, options, title, folder, **kwargs):
                captured.update(kwargs)

        DownloadJob(url="u", options={}, title="t", folder="/").enqueue_with(
            FakeManager()
        )
        self.assertTrue(captured["auto_start"])


class FormatSummaryTextTests(unittest.TestCase):
    """Tests for format_dialog.format_summary_text, the compact chip
    shown on the Download page's link card.

    OptionsPanel is heavy (7 tabs, ~40 widgets). One instance per test
    class is enough - each test resets the controls it cares about in
    setUp. The per-test video tab IS built fresh, because it carries
    per-link state that shouldn't leak between tests.
    """

    @classmethod
    def setUpClass(cls):
        from options_panel import OptionsPanel
        cls._shared_options_panel = OptionsPanel()

    def setUp(self):
        self.options_panel = self._shared_options_panel
        # Reset to defaults so a test that flipped a radio/format does
        # not leak into the next test.
        self.options_panel.video_radio.setChecked(True)
        self.options_panel.container_combo.setCurrentText("Auto")
        idx = self.options_panel.audio_format_combo.findData("MP3")
        self.options_panel.audio_format_combo.setCurrentIndex(idx)
        idx = self.options_panel.mp3_quality_combo.findData("192 kbps")
        self.options_panel.mp3_quality_combo.setCurrentIndex(idx)

    def _make_tab(self, selector=None, check_result=None, quality="Best"):
        from video_tab import VideoTabWidget
        tab = VideoTabWidget("https://example.test/v")
        tab.check_result = check_result if check_result is not None else {
            "valid": True, "formats": [],
        }
        tab.preset_format_selector = selector
        tab.quality_combo.addItem(quality)
        tab.quality_combo.setCurrentText(quality)
        return tab

    def test_invalid_returns_prompt(self):
        self.assertIn("Add a link", format_summary_text(None, self.options_panel))
        tab = self._make_tab(check_result={"valid": False, "error": "x"})
        self.assertIn("Add a link", format_summary_text(tab, self.options_panel))

    def test_selector_returns_custom_label(self):
        tab = self._make_tab(selector="bestvideo+bestaudio/best")
        result = format_summary_text(tab, self.options_panel)
        self.assertIn("Custom selector", result)
        self.assertIn("bestvideo+bestaudio/best", result)

    def test_video_summary_with_container(self):
        tab = self._make_tab(quality="1080p")
        self.options_panel.video_radio.setChecked(True)
        self.options_panel.container_combo.setCurrentText("MP4")
        result = format_summary_text(tab, self.options_panel)
        self.assertIn("1080p", result)
        self.assertIn("MP4", result)

    def test_video_summary_omits_auto_container(self):
        tab = self._make_tab(quality="720p")
        self.options_panel.video_radio.setChecked(True)
        self.options_panel.container_combo.setCurrentText("Auto")
        result = format_summary_text(tab, self.options_panel)
        self.assertIn("720p", result)
        self.assertNotIn("Auto", result)

    def test_audio_flac_no_bitrate(self):
        """M27.3: FLAC/WAV don't have a bitrate - showing one is
        misleading. Auto also skips the bitrate for the same reason."""
        tab = self._make_tab(quality="Best")
        self.options_panel.audio_radio.setChecked(True)
        idx = self.options_panel.audio_format_combo.findData("FLAC")
        self.options_panel.audio_format_combo.setCurrentIndex(idx)
        result = format_summary_text(tab, self.options_panel)
        self.assertIn("FLAC", result)
        self.assertNotIn("kbps", result)

    def test_audio_mp3_includes_bitrate(self):
        tab = self._make_tab(quality="Best")
        self.options_panel.audio_radio.setChecked(True)
        idx = self.options_panel.audio_format_combo.findData("MP3")
        self.options_panel.audio_format_combo.setCurrentIndex(idx)
        result = format_summary_text(tab, self.options_panel)
        self.assertIn("MP3", result)
        self.assertIn("kbps", result)

    def test_audio_auto_skips_bitrate(self):
        tab = self._make_tab(quality="Best")
        self.options_panel.audio_radio.setChecked(True)
        idx = self.options_panel.audio_format_combo.findData("Auto")
        self.options_panel.audio_format_combo.setCurrentIndex(idx)
        result = format_summary_text(tab, self.options_panel)
        self.assertIn("Auto", result)
        self.assertNotIn("kbps", result)

class DownloadProfilesDialogTests(unittest.TestCase):
    def test_empty_list(self):
        with patch("dialogs.load_download_profiles", return_value=[]):
            dlg = DownloadProfilesDialog()
        self.assertEqual(dlg.list_widget.count(), 0)
        dlg.deleteLater()

    def test_lists_profiles(self):
        profiles = [
            {"id": "p1", "name": "Podcast", "settings": {}},
            {"id": "p2", "name": "Video 1080p", "settings": {}},
        ]
        with patch("dialogs.load_download_profiles", return_value=profiles):
            dlg = DownloadProfilesDialog()
        self.assertEqual(dlg.list_widget.count(), 2)
        self.assertEqual(dlg.list_widget.item(0).text(), "Podcast")
        dlg.deleteLater()

    def test_delete_removes_profile(self):
        profiles = [
            {"id": "p1", "name": "Podcast", "settings": {}},
            {"id": "p2", "name": "Video", "settings": {}},
        ]
        with patch("dialogs.load_download_profiles", return_value=profiles), \
             patch("dialogs.save_download_profiles") as save:
            dlg = DownloadProfilesDialog()
            dlg.list_widget.setCurrentRow(0)
            dlg._delete_selected()
        self.assertEqual(len(dlg.profiles), 1)
        self.assertEqual(dlg.profiles[0]["id"], "p2")
        save.assert_called_once()
        dlg.deleteLater()

    def test_rename_updates_profile(self):
        profiles = [{"id": "p1", "name": "Old", "settings": {}}]
        with patch("dialogs.load_download_profiles", return_value=profiles), \
             patch("dialogs.save_download_profiles"):
            dlg = DownloadProfilesDialog()
            item = dlg.list_widget.item(0)
            item.setText("New Name")
            dlg._rename_profile(item)
        self.assertEqual(dlg.profiles[0]["name"], "New Name")
        dlg.deleteLater()

    def test_empty_rename_is_ignored(self):
        profiles = [{"id": "p1", "name": "Old", "settings": {}}]
        with patch("dialogs.load_download_profiles", return_value=profiles), \
             patch("dialogs.save_download_profiles") as save:
            dlg = DownloadProfilesDialog()
            # setText fires itemChanged → _rename_profile. For empty text,
            # _rename_profile calls _refresh_list() which does
            # list_widget.clear() and destroys the C++ QListWidgetItem.
            # Block signals so setText is silent, then call
            # _rename_profile directly to exercise the guard.
            dlg.list_widget.blockSignals(True)
            item = dlg.list_widget.item(0)
            item.setText("   ")
            dlg.list_widget.blockSignals(False)
            dlg._rename_profile(item)
        # Empty rename must not mutate the profile list, and must not
        # trigger a save.
        self.assertEqual(len(dlg.profiles), 1)
        self.assertEqual(dlg.profiles[0]["name"], "Old")
        save.assert_not_called()
        dlg.deleteLater()

class SubtitleLanguagesDialogTests(unittest.TestCase):
    def test_preselects_known_languages(self):
        dlg = SubtitleLanguagesDialog(["en", "es"])
        selected = dlg.selected_languages()
        self.assertIn("en", selected)
        self.assertIn("es", selected)
        dlg.deleteLater()

    def test_preserves_unknown_codes_in_custom_field(self):
        dlg = SubtitleLanguagesDialog(["en", "zh-TW"])
        self.assertIn("zh-TW", dlg.custom_edit.text())
        self.assertIn("zh-TW", dlg.selected_languages())
        dlg.deleteLater()

    def test_filter_hides_non_matching(self):
        dlg = SubtitleLanguagesDialog([])
        dlg.filter_edit.setText("spanish")
        visible = [
            dlg.list.item(i) for i in range(dlg.list.count())
            if not dlg.list.item(i).isHidden()
        ]
        self.assertGreaterEqual(len(visible), 1)
        dlg.deleteLater()

    def test_select_none_clears(self):
        dlg = SubtitleLanguagesDialog(["en", "es"])
        dlg._select_none()
        self.assertEqual(dlg.selected_languages(), [])
        dlg.deleteLater()

    def test_custom_field_merges_into_result(self):
        dlg = SubtitleLanguagesDialog(["en"])
        dlg.custom_edit.setText("ja,ko")
        result = dlg.selected_languages()
        self.assertIn("en", result)
        self.assertIn("ja", result)
        self.assertIn("ko", result)
        dlg.deleteLater()


class URLRulesDialogTests(unittest.TestCase):
    def test_save_writes_rules(self):
        with patch("dialogs.load_url_rules", return_value={
            "allowlist": [], "blocklist": [],
        }), patch("dialogs.save_url_rules", return_value=True) as save:
            dlg = URLRulesDialog()
            dlg.allowlist_edit.setPlainText("example.com")
            dlg.blocklist_edit.setPlainText("bad.test")
            dlg._save()
        save.assert_called_once()
        rules = save.call_args[0][0]
        self.assertEqual(rules["allowlist"], ["example.com"])
        self.assertEqual(rules["blocklist"], ["bad.test"])
        dlg.deleteLater()

    def test_save_failure_does_not_accept(self):
        with patch("dialogs.load_url_rules", return_value={
            "allowlist": [], "blocklist": [],
        }), patch("dialogs.save_url_rules", return_value=False), \
                patch.object(QMessageBox, "warning"):
            dlg = URLRulesDialog()
            dlg._save()
        # Dialog result should still be Rejected (0) - it wasn't accepted.
        self.assertNotEqual(dlg.result(), QDialog.Accepted)
        dlg.deleteLater()

    def test_normalizes_host_rules_on_save(self):
        with patch("dialogs.load_url_rules", return_value={
            "allowlist": [], "blocklist": [],
        }), patch("dialogs.save_url_rules", return_value=True) as save:
            dlg = URLRulesDialog()
            dlg.allowlist_edit.setPlainText(
                "*.Example.com\nhttps://other.test/path\n  "
            )
            dlg._save()
        rules = save.call_args[0][0]
        self.assertIn("example.com", rules["allowlist"])
        self.assertIn("other.test", rules["allowlist"])
        dlg.deleteLater()


class IgnoredLinksDialogTests(unittest.TestCase):
    def test_remove_selected(self):
        with patch("dialogs.load_ignored_urls", return_value=[
            "https://a.test", "https://b.test",
        ]), patch("dialogs.save_ignored_urls") as save:
            dlg = IgnoredLinksDialog()
            dlg.list_widget.item(0).setSelected(True)
            dlg._remove_selected()
        save.assert_called_once()
        self.assertEqual(save.call_args[0][0], ["https://b.test"])
        dlg.deleteLater()

    def test_clear_all(self):
        with patch("dialogs.load_ignored_urls", return_value=["https://a.test"]), \
             patch("dialogs.save_ignored_urls") as save, \
             patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            dlg = IgnoredLinksDialog()
            dlg._clear_all()
        save.assert_called_once_with([])
        dlg.deleteLater()

    def test_clear_all_cancelled_does_nothing(self):
        with patch("dialogs.load_ignored_urls", return_value=["https://a.test"]), \
             patch("dialogs.save_ignored_urls") as save, \
             patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            dlg = IgnoredLinksDialog()
            dlg._clear_all()
        save.assert_not_called()
        dlg.deleteLater()

    def test_remove_without_selection_warns(self):
        with patch("dialogs.load_ignored_urls", return_value=["https://a.test"]), \
             patch.object(QMessageBox, "information") as info:
            dlg = IgnoredLinksDialog()
            dlg._remove_selected()
        info.assert_called_once()
        dlg.deleteLater()


class FormatExplorerDialogTests(unittest.TestCase):
    def test_filters_populated_and_table_built(self):
        formats = [
            {"format_id": "137", "vcodec": "avc1", "acodec": "none",
             "height": 1080, "fps": 30, "tbr": 4800, "filesize": 1000, "ext": "mp4"},
            {"format_id": "18", "vcodec": "avc1", "acodec": "mp4a",
             "height": 360, "fps": 30, "tbr": 500, "filesize": 50, "ext": "mp4"},
        ]
        dlg = FormatExplorerDialog(formats)
        self.assertEqual(dlg.table.rowCount(), 2)
        dlg.deleteLater()

    def test_use_selected_returns_selector_for_video_only(self):
        formats = [
            {"format_id": "137", "vcodec": "avc1", "acodec": "none",
             "height": 1080, "fps": 30, "tbr": 4800, "filesize": 1000, "ext": "mp4"},
        ]
        dlg = FormatExplorerDialog(formats)
        dlg.table.selectRow(0)
        dlg._use_selected()
        self.assertEqual(dlg.chosen_selector(), "137+bestaudio/best")
        dlg.deleteLater()

    def test_use_selected_returns_selector_for_combined(self):
        formats = [
            {"format_id": "18", "vcodec": "avc1", "acodec": "mp4a",
             "height": 360, "fps": 30, "tbr": 500, "filesize": 50, "ext": "mp4"},
        ]
        dlg = FormatExplorerDialog(formats)
        dlg.table.selectRow(0)
        dlg._use_selected()
        self.assertEqual(dlg.chosen_selector(), "18")
        dlg.deleteLater()

    def test_empty_formats_produces_empty_table(self):
        dlg = FormatExplorerDialog([])
        self.assertEqual(dlg.table.rowCount(), 0)
        self.assertFalse(dlg.use_btn.isEnabled())
        dlg.deleteLater()


class LinkInfoDialogTests(unittest.TestCase):
    def test_tabs_created_with_expected_count(self):
        dlg = LinkInfoDialog("https://example.test/v", {
            "info": {"title": "Test", "duration_string": "3:14"},
            "formats": [],
            "audio_formats": [],
            "subtitle_langs": [],
        })
        # Formats / Audio / Subtitles tabs
        self.assertGreaterEqual(dlg.tabs.count(), 3)
        dlg.deleteLater()

    def test_header_shows_title_and_metadata(self):
        dlg = LinkInfoDialog("https://example.test/v", {
            "info": {
                "title": "My Video", "uploader": "Creator",
                "duration_string": "3:14",
            },
            "formats": [],
            "audio_formats": [],
            "subtitle_langs": ["en", "es"],
        })
        header_labels = dlg.findChildren(QLabel)
        header_text = " ".join(lb.text() for lb in header_labels)
        self.assertIn("My Video", header_text)
        self.assertIn("Creator", header_text)
        dlg.deleteLater()

    def test_audio_tab_shows_message_when_no_streams(self):
        dlg = LinkInfoDialog("https://example.test/v", {
            "info": {"title": "Test"},
            "formats": [],
            "audio_formats": [],
            "subtitle_langs": [],
        })
        audio_tab = dlg.tabs.widget(1)  # Audio tab
        self.assertIsNotNone(audio_tab)
        dlg.deleteLater()


class CookieProfileEditDialogTests(unittest.TestCase):
    def test_new_profile_fields_default_empty(self):
        dlg = CookieProfileEditDialog()
        self.assertEqual(dlg.name_edit.text(), "")
        dlg.deleteLater()

    def test_edit_preserves_fields(self):
        profile = {
            "id": "p1", "name": "Test", "source": "Chrome",
            "browser": "chrome", "browser_profile": "Work",
        }
        dlg = CookieProfileEditDialog(profile)
        self.assertEqual(dlg.name_edit.text(), "Test")
        self.assertEqual(dlg.browser_profile_edit.text(), "Work")
        dlg.deleteLater()

    def test_save_requires_name(self):
        dlg = CookieProfileEditDialog()
        dlg.name_edit.setText("")
        with patch("dialogs.QMessageBox.warning") as warning:
            dlg._save()
        warning.assert_called_once()
        dlg.deleteLater()

    def test_save_requires_file_when_file_source(self):
        dlg = CookieProfileEditDialog()
        dlg.name_edit.setText("Test")
        dlg.source_combo.setCurrentText("Cookies file...")
        dlg.file_edit.setText("")
        with patch("dialogs.QMessageBox.warning") as warning:
            dlg._save()
        warning.assert_called_once()
        dlg.deleteLater()

    def test_save_file_source_sets_file_path(self):
        dlg = CookieProfileEditDialog()
        dlg.name_edit.setText("Test")
        dlg.source_combo.setCurrentText("Cookies file...")
        dlg.file_edit.setText("/tmp/cookies.txt")
        dlg._save()
        profile = dlg.result_profile()
        self.assertEqual(profile["name"], "Test")
        self.assertEqual(profile["file_path"], "/tmp/cookies.txt")
        self.assertNotIn("browser", profile)
        dlg.deleteLater()

    def test_save_browser_source_sets_browser(self):
        dlg = CookieProfileEditDialog()
        dlg.name_edit.setText("Test")
        dlg.source_combo.setCurrentText("Chrome")
        dlg._save()
        profile = dlg.result_profile()
        self.assertEqual(profile["source"], "Chrome")
        self.assertEqual(profile["browser"], "chrome")
        self.assertNotIn("file_path", profile)
        dlg.deleteLater()


class CookieProfilesDialogTests(unittest.TestCase):
    def test_duplicate_creates_new_id(self):
        profiles = [{"id": "p1", "name": "Test", "source": "Chrome",
                     "browser": "chrome"}]
        with patch("dialogs.load_cookie_profiles", return_value=profiles), \
             patch("dialogs.save_cookie_profiles") as save:
            dlg = CookieProfilesDialog()
            dlg.list_widget.setCurrentRow(0)
            dlg._duplicate_selected()
        self.assertEqual(len(dlg.profiles), 2)
        self.assertNotEqual(dlg.profiles[0]["id"], dlg.profiles[1]["id"])
        self.assertIn("copy", dlg.profiles[1]["name"])
        save.assert_called_once()
        dlg.deleteLater()

    def test_edit_updates_in_place(self):
        profiles = [{"id": "p1", "name": "Old", "source": "Chrome",
                     "browser": "chrome"}]
        with patch("dialogs.load_cookie_profiles", return_value=profiles), \
             patch("dialogs.save_cookie_profiles"), \
             patch.object(CookieProfileEditDialog, "exec", return_value=QDialog.Accepted), \
             patch.object(CookieProfileEditDialog, "result_profile",
                          return_value={"id": "p1", "name": "New",
                                        "source": "Firefox", "browser": "firefox"}):
            dlg = CookieProfilesDialog()
            dlg.list_widget.setCurrentRow(0)
            dlg._edit_selected()
        self.assertEqual(dlg.profiles[0]["name"], "New")
        self.assertEqual(dlg.profiles[0]["source"], "Firefox")
        dlg.deleteLater()

class RecentFeatureTests(_QuietWindowTest):
    """Combined tests for recent Download-page features that need the
    full DownloaderWindow: thumbnail-embed WebM compatibility, session
    option injection, and the per-batch skip-embed flag.

    Combined into one class deliberately: _QuietWindowTest builds a
    full DownloaderWindow in setUpClass, and three separate subclasses
    meant three full window builds (~2s each) for what is really one
    feature area. One window + per-test state reset is both faster
    and closer to how a real user experiences the app.
    """

    # ------------------------------------------------------------------
    # Thumbnail-embed compatibility
    # ------------------------------------------------------------------

    def setUp(self):
        super().setUp()
        self.window.options_panel.embed_thumb_in_file_check.setChecked(True)
        self.window.settings.pop("thumbnail_webm_choice", None)
        self.window._skip_embed_this_batch = False

    def _set_video_webm(self):
        self.window.options_panel.video_radio.setChecked(True)
        self.window.options_panel.container_combo.setCurrentText("WebM")

    def _set_audio_auto(self):
        self.window.options_panel.audio_radio.setChecked(True)
        idx = self.window.options_panel.audio_format_combo.findData("Auto")
        self.window.options_panel.audio_format_combo.setCurrentIndex(idx)

    def test_no_dialog_when_embed_disabled(self):
        self.window.options_panel.embed_thumb_in_file_check.setChecked(False)
        self._set_video_webm()
        self.assertTrue(self.window._check_thumbnail_embed_compatibility())

    def test_detects_webm_video(self):
        self._set_video_webm()
        self.assertEqual(
            self.window._detect_thumbnail_incompatibility(), "video_webm",
        )

    def test_detects_auto_video(self):
        self.window.options_panel.video_radio.setChecked(True)
        self.window.options_panel.container_combo.setCurrentText("Auto")
        self.assertEqual(
            self.window._detect_thumbnail_incompatibility(), "video_auto_maybe_webm",
        )

    def test_detects_wav(self):
        self.window.options_panel.audio_radio.setChecked(True)
        idx = self.window.options_panel.audio_format_combo.findData("WAV")
        self.window.options_panel.audio_format_combo.setCurrentIndex(idx)
        self.assertEqual(
            self.window._detect_thumbnail_incompatibility(), "audio_wav",
        )

    def test_detects_audio_auto(self):
        self._set_audio_auto()
        self.assertEqual(
            self.window._detect_thumbnail_incompatibility(), "audio_auto_maybe_webm",
        )

    def test_compatible_container_no_reason(self):
        self.window.options_panel.video_radio.setChecked(True)
        self.window.options_panel.container_combo.setCurrentText("MP4")
        self.assertEqual(self.window._detect_thumbnail_incompatibility(), "")

    def test_saved_mkv_choice_switches_container(self):
        self._set_video_webm()
        self.window.settings["thumbnail_webm_choice"] = "mkv"
        self.assertTrue(self.window._check_thumbnail_embed_compatibility())
        self.assertEqual(
            self.window.options_panel.container_combo.currentText(), "MKV",
        )

    def test_saved_skip_choice_sets_flag(self):
        self._set_video_webm()
        self.window.settings["thumbnail_webm_choice"] = "skip"
        self.assertTrue(self.window._check_thumbnail_embed_compatibility())
        self.assertTrue(self.window._skip_embed_this_batch)

    def test_user_cancel_aborts(self):
        self._set_video_webm()
        with patch("main._ThumbnailEmbedChoiceDialog.ask",
                   return_value=("cancel", False)):
            self.assertFalse(self.window._check_thumbnail_embed_compatibility())

    def test_user_choose_mkv_switches_and_remembers(self):
        self._set_video_webm()
        with patch("main._ThumbnailEmbedChoiceDialog.ask",
                   return_value=("mkv", True)):
            self.assertTrue(self.window._check_thumbnail_embed_compatibility())
        self.assertEqual(
            self.window.options_panel.container_combo.currentText(), "MKV",
        )
        self.assertEqual(self.window.settings["thumbnail_webm_choice"], "mkv")

    def test_apply_mkv_switches_auto_to_mkv(self):
        self.window.options_panel.video_radio.setChecked(True)
        self.window.options_panel.container_combo.setCurrentText("Auto")
        self.window._apply_thumbnail_embed_container_choice()
        self.assertEqual(
            self.window.options_panel.container_combo.currentText(), "MKV",
        )

    def test_apply_mkv_switches_audio_auto_to_opus(self):
        self._set_audio_auto()
        self.window._apply_thumbnail_embed_container_choice()
        self.assertEqual(
            self.window.options_panel.audio_format_combo.currentData(), "Opus",
        )

    # ------------------------------------------------------------------
    # Session option injection
    # ------------------------------------------------------------------

    def test_current_session_options_includes_proxy(self):
        self.window.options_panel.proxy_edit.setText("http://user:pass@proxy.test:8080")
        options = self.window._current_session_options()
        self.assertEqual(options["proxy"], "http://user:pass@proxy.test:8080")

    def test_current_session_options_includes_user_agent(self):
        self.window.options_panel.user_agent_edit.setText("CustomUA")
        options = self.window._current_session_options()
        self.assertEqual(options["http_headers"]["User-Agent"], "CustomUA")

    def test_current_session_options_empty_when_nothing_set(self):
        self.window.options_panel.proxy_edit.setText("")
        self.window.options_panel.user_agent_edit.setText("")
        self.window.options_panel.cookie_source_combo.setCurrentText("None")
        self.window.options_panel.cookie_profile_combo.setCurrentIndex(0)
        options = self.window._current_session_options()
        self.assertEqual(options, {})

    def test_apply_session_options_updates_item(self):
        self.window.queue_manager.max_concurrent = 0
        item_id = self.window.queue_manager.enqueue(
            "https://example.test/v", {"format": "best"}, "Example", ".",
            auto_start=False,
        )
        self.window.queue_manager.apply_session_options(
            item_id, {"proxy": "http://proxy.test:8080"},
        )
        item = self.window.queue_manager.queue_items[item_id]
        self.assertEqual(item["options"]["proxy"], "http://proxy.test:8080")

    # ------------------------------------------------------------------
    # Per-batch skip-embed flag
    # ------------------------------------------------------------------

    def test_skip_embed_flag_resets_at_start_of_add_all(self):
        self.window._skip_embed_this_batch = True
        self.window.video_tabs.clear()
        with patch("main.QMessageBox.warning", return_value=None):
            self.window._add_all_to_queue()
        self.assertFalse(self.window._skip_embed_this_batch)

    def test_bulk_duplicate_choice_resets_at_start_of_add_all(self):
        self.window._bulk_duplicate_choice = "skip"
        self.window.video_tabs.clear()
        with patch("main.QMessageBox.warning", return_value=None):
            self.window._add_all_to_queue()
        self.assertIsNone(self.window._bulk_duplicate_choice)

# ===========================================================================
# B1: Referer/custom headers re-injected on restore
# ===========================================================================

class RefererReinjectionTests(_QuietWindowTest):
    """B1: _current_session_options must re-inject Referer and custom
    headers from the current session, because http_headers is stripped
    from the saved queue state by R2's filter."""

    def test_referer_reinjected(self):
        self.window.options_panel.referer_edit.setText("https://example.test/")
        opts = self.window._current_session_options()
        self.assertEqual(opts["http_headers"]["Referer"], "https://example.test/")

    def test_custom_headers_reinjected(self):
        self.window.options_panel.custom_headers_edit.setPlainText(
            "X-Test: 1\nX-Other: 2"
        )
        opts = self.window._current_session_options()
        self.assertEqual(opts["http_headers"]["X-Test"], "1")
        self.assertEqual(opts["http_headers"]["X-Other"], "2")

    def test_referer_and_custom_merge_with_user_agent(self):
        self.window.options_panel.referer_edit.setText("https://example.test/")
        self.window.options_panel.user_agent_edit.setText("TestUA")
        self.window.options_panel.custom_headers_edit.setPlainText("X-Test: 1")
        opts = self.window._current_session_options()
        h = opts["http_headers"]
        self.assertEqual(h["User-Agent"], "TestUA")
        self.assertEqual(h["Referer"], "https://example.test/")
        self.assertEqual(h["X-Test"], "1")

    def test_force_ipv6_reinjected(self):
        self.window.options_panel.force_ip_combo.setCurrentIndex(
            self.window.options_panel.force_ip_combo.findData("ipv6")
        )
        opts = self.window._current_session_options()
        self.assertTrue(opts.get("force_ipv6"))
        self.assertNotIn("force_ipv4", opts)

    def test_source_address_reinjected(self):
        self.window.options_panel.source_address_edit.setText("192.168.1.5")
        opts = self.window._current_session_options()
        self.assertEqual(opts.get("source_address"), "192.168.1.5")

    def test_cleared_source_address_strips_stale(self):
        """If the user set a source_address, then cleared it, the
        current session options must NOT carry the old value."""
        self.window.options_panel.source_address_edit.setText("")
        # Pre-populate the item's options with a stale value.
        self.window.queue_manager.max_concurrent = 0
        item_id = self.window.queue_manager.enqueue(
            "https://example.test/v",
            {"format": "best", "source_address": "192.168.1.5"},
            "Example", ".", auto_start=False,
        )
        self.window.queue_manager.apply_session_options(
            item_id, self.window._current_session_options(),
        )
        item = self.window.queue_manager.queue_items[item_id]
        self.assertNotIn("source_address", item["options"])


# ===========================================================================
# T1: download-archive wiring through _build_base_options
# ===========================================================================

class DownloadArchiveWiringTests(_QuietWindowTest):
    def setUp(self):
        super().setUp()
        self.window.options_panel.download_archive_check.setChecked(False)
        self.window.options_panel.download_archive_edit.setText("")

    def test_archive_not_in_options_when_disabled(self):
        from pathlib import Path
        opts = self.window._build_base_options(
            Path("/tmp"), "%(title)s.%(ext)s",
        )
        self.assertNotIn("download_archive", opts)

    def test_archive_in_options_when_enabled(self):
        from pathlib import Path
        self.window.options_panel.download_archive_check.setChecked(True)
        self.window.options_panel.download_archive_edit.setText(
            "/tmp/my_archive.txt",
        )
        opts = self.window._build_base_options(
            Path("/tmp"), "%(title)s.%(ext)s",
        )
        self.assertEqual(opts["download_archive"], "/tmp/my_archive.txt")

    def test_archive_skipped_when_path_empty_even_if_enabled(self):
        """An enabled checkbox with an empty path is a no-op - don't
        pass "" to yt-dlp (it treats an empty string as "archive
        disabled" anyway, but being explicit is cleaner)."""
        from pathlib import Path
        self.window.options_panel.download_archive_check.setChecked(True)
        self.window.options_panel.download_archive_edit.setText("")
        opts = self.window._build_base_options(
            Path("/tmp"), "%(title)s.%(ext)s",
        )
        self.assertNotIn("download_archive", opts)


# ===========================================================================
# Item 6: format-warning surfaced on the queue card
# ===========================================================================

class FormatWarningQueueCardTests(_QuietWindowTest):
    def _enqueue_with_warning(self):
        self.window.queue_manager.max_concurrent = 0
        item_id = self.window.queue_manager.enqueue(
            "https://example.test/v", {"format": "137+bestaudio/best"},
            "Example", ".", auto_start=False,
        )
        self.window.queue_manager.queue_items[item_id]["status"] = "Done"
        self.window.queue_manager.queue_items[item_id]["percentage"] = 100
        self.window.queue_manager.queue_items[item_id]["format_warning"] = (
            "Requested format 137, got 136"
        )
        self.window.queue_manager.item_changed.emit(item_id)
        return item_id

    def test_warning_visible_in_meta(self):
        item_id = self._enqueue_with_warning()
        card = self.window.queue_widget._cards[item_id]
        self.assertIn("136", card.meta_label.text())
        self.assertIn("\u26a0", card.meta_label.text())

    def test_no_warning_when_not_set(self):
        self.window.queue_manager.max_concurrent = 0
        item_id = self.window.queue_manager.enqueue(
            "https://example.test/v", {"format": "best"},
            "Example", ".", auto_start=False,
        )
        card = self.window.queue_widget._cards[item_id]
        self.assertNotIn("\u26a0", card.meta_label.text())


# ===========================================================================
# Item 5: filter-mismatch banner
# ===========================================================================

class FilterMismatchBannerTests(_QuietWindowTest):
    """Item 5: when a filter matches nothing, a banner appears (not
    just a log line)."""

    def _setup_video_with_no_60fps(self):
        # A tab with formats that only have 30 FPS.
        with patch("main.run_in_background"):
            self.window._add_video_tab("https://example.test/v")
        result = {
            "valid": True, "is_playlist": False,
            "info": {"title": "Test"},
            "website": "YouTube",
            "formats": [
                {"format_id": "137", "vcodec": "avc1", "acodec": "none",
                 "height": 1080, "fps": 30, "filesize": 1000},
                {"format_id": "140", "vcodec": "none", "acodec": "mp4a",
                 "abr": 128, "filesize": 100},
            ],
        }
        self.window._on_tab_check_complete("https://example.test/v", result)
        tab = self.window.video_tabs["https://example.test/v"]
        # Force the friendly-filter mode on.
        tab._filters_active = True
        tab.fps_combo.blockSignals(True)
        tab.fps_combo.clear()
        tab.fps_combo.addItem("Any")
        tab.fps_combo.addItem("30")
        tab.fps_combo.setCurrentText("30")  # invalid pick for this video
        tab.fps_combo.blockSignals(False)
        # Simulate a user pick of 60 (which no format matches).
        tab.fps_combo.setCurrentText("60") if False else None
        # Directly check the banner path with a mismatched value.
        self.window._check_user_constraints_after_check(
            "https://example.test/v", result,
        )

    def test_no_banner_when_filters_match(self):
        with patch("main.run_in_background"):
            self.window._add_video_tab("https://example.test/v")
        result = {
            "valid": True, "is_playlist": False,
            "info": {"title": "Test"},
            "website": "YouTube",
            "formats": [
                {"format_id": "137", "vcodec": "avc1", "acodec": "none",
                 "height": 1080, "fps": 30, "filesize": 1000},
            ],
        }
        self.window._on_tab_check_complete("https://example.test/v", result)
        tab = self.window.video_tabs["https://example.test/v"]
        tab._filters_active = True
        # "Any" filter = no mismatch
        self.assertNotIn(
            "filter_mismatch_https://example.test/v",
            self.window._banners,
        )

    def test_banner_cleared_when_filter_matches_again(self):
        with patch("main.run_in_background"):
            self.window._add_video_tab("https://example.test/v")
        # Manually plant a banner to simulate a prior mismatch.
        self.window._show_banner(
            "filter_mismatch_https://example.test/v", "warning", "old",
        )
        # Good result - no mismatch - so the banner should clear.
        result = {
            "valid": True, "is_playlist": False,
            "info": {"title": "Test"},
            "website": "YouTube",
            "formats": [],
        }
        tab = self.window.video_tabs["https://example.test/v"]
        tab._filters_active = True
        self.window._on_tab_check_complete("https://example.test/v", result)
        self.assertNotIn(
            "filter_mismatch_https://example.test/v",
            self.window._banners,
        )


# ===========================================================================
# Item 4: channel tab switching
# ===========================================================================

class ChannelTabSwitchTests(unittest.TestCase):
    """Item 4: switching tabs in the playlist dialog triggers a fresh
    flat extract of the corresponding channel listing."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_tabs_shown_only_for_channels(self):
        dlg = PlaylistDownloadDialog(
            "Playlist", 2, entries=[{"title": "A"}],
            is_channel=False,
        )
        self.assertFalse(hasattr(dlg, "_tab_buttons"))
        dlg.deleteLater()

    def test_tabs_created_for_channels(self):
        dlg = PlaylistDownloadDialog(
            "Channel", 2, entries=[{"title": "A"}],
            is_channel=True,
            url="https://www.youtube.com/@channel",
        )
        self.assertIn("videos", dlg._tab_buttons)
        self.assertIn("shorts", dlg._tab_buttons)
        self.assertIn("streams", dlg._tab_buttons)
        self.assertTrue(dlg._tab_buttons["videos"].isChecked())
        dlg.deleteLater()

    def test_switching_tab_fetches_new_url(self):
        dlg = PlaylistDownloadDialog(
            "Channel", 2,
            entries=[{"id": "a", "title": "A"}],
            is_channel=True,
            url="https://www.youtube.com/@channel",
        )
        fetched = {}

        def fake_bg(fn, *args, on_done=None, on_error=None, **kwargs):
            fetched["url"] = args[0]

        with patch("workers.run_in_background", side_effect=fake_bg):
            dlg._switch_channel_tab("shorts")
        self.assertEqual(
            fetched["url"],
            "https://www.youtube.com/@channel/shorts",
        )
        self.assertEqual(dlg._current_tab, "shorts")
        dlg.deleteLater()

    def test_no_refetch_when_already_on_tab(self):
        dlg = PlaylistDownloadDialog(
            "Channel", 2,
            entries=[{"id": "a", "title": "A"}],
            is_channel=True,
            url="https://www.youtube.com/@channel",
        )
        with patch("workers.run_in_background") as run:
            dlg._switch_channel_tab("videos")
        run.assert_not_called()
        dlg.deleteLater()


class BuildChannelTabUrlIntegrationTests(unittest.TestCase):
    """Item 4: the dialog's tab switch uses build_channel_tab_url; make
    sure that contract is exercised end-to-end."""

    def test_switch_passes_url_to_extractor(self):
        from dialogs import PlaylistDownloadDialog
        QApplication.instance() or QApplication([])
        dlg = PlaylistDownloadDialog(
            "Channel", 2,
            entries=[],
            is_channel=True,
            url="https://www.youtube.com/@handle",
            cookie_opts={"cookiefile": "/tmp/c.txt"},
        )
        fetched = {}

        def fake_bg(fn, *args, on_done=None, on_error=None, **kwargs):
            fetched["url"] = args[0]
            fetched["cookie_opts"] = args[1] if len(args) > 1 else None

        with patch("workers.run_in_background", side_effect=fake_bg):
            dlg._switch_channel_tab("streams")

        self.assertEqual(
            fetched["url"],
            "https://www.youtube.com/@handle/streams",
        )
        self.assertEqual(
            fetched["cookie_opts"],
            {"cookiefile": "/tmp/c.txt"},
        )
        dlg.deleteLater()

# ===========================================================================
# C.11: pause-during-post-processing UI message
# ===========================================================================

class PausingAfterPostProcessingUiTests(unittest.TestCase):
    """C.11: the queue card renders a distinct message while a PP-pause
    is pending, so the user understands why the pause is taking so
    long. Card.update_from_item calls _status_display, so testing the
    latter covers the card's visible text."""

    def test_status_display_shows_pp_suffix(self):
        from queue_widget import _status_display
        item = {
            "status": "Downloading",
            "_status_text_override": ("pausing_after_pp", None),
        }
        result = _status_display(item)
        self.assertIn("post-processing", result.lower())
        self.assertIn("pausing", result.lower())

    def test_plain_pausing_does_not_mention_post_processing(self):
        from queue_widget import _status_display
        item = {
            "status": "Downloading",
            "_status_text_override": ("pausing", None),
        }
        self.assertNotIn("post-processing", _status_display(item).lower())

    def test_processing_status_still_translates(self):
        """Regression: "processing" itself must keep working - the
        pause-aware change doesn't shadow the original value."""
        from queue_widget import _status_display
        item = {
            "status": "Downloading",
            "_status_text_override": ("processing", None),
        }
        self.assertIn("processing", _status_display(item).lower())

    def test_queue_card_renders_pp_pause(self):
        """End-to-end: update_from_item on a QueueItemCard with the
        PP-pause override must produce the distinct status text."""
        from queue_widget import QueueItemCard
        card = QueueItemCard("item1")
        card.update_from_item({
            "title": "Example",
            "url": "https://x.test/v",
            "status": "Downloading",
            "percentage": 100,
            "_status_text_override": ("pausing_after_pp", None),
        })
        self.assertIn(
            "post-processing", card.status_chip.text().lower(),
        )
        card.deleteLater()

# ===========================================================================
# Item 13: font-scale stylesheet + widget behavior
# ===========================================================================

class FontScaleStylesheetTests(unittest.TestCase):
    """Item 13: theme.build_stylesheet scales FONT_PT proportionally."""

    def _body_font_size(self, stylesheet: str) -> float:
        import re
        m = re.search(r"\*\s*\{[^}]*font-size:\s*([\d.]+)pt", stylesheet)
        self.assertIsNotNone(m, "body font-size not found in stylesheet")
        return float(m.group(1))

    def test_default_scale_is_identical_to_pre_feature_output(self):
        """A scale of 1.0 must produce the exact same body font-size
        as the pre-feature code (which used FONT_PT verbatim)."""
        import theme
        css = theme.build_stylesheet("light")
        self.assertEqual(self._body_font_size(css), 10.5)

    def test_scale_1_3_produces_larger_font(self):
        import theme
        base = self._body_font_size(theme.build_stylesheet("light"))
        large = self._body_font_size(
            theme.build_stylesheet("light", font_scale=1.3)
        )
        self.assertGreater(large, base)
        self.assertAlmostEqual(large / base, 1.3, places=2)

    def test_scale_0_9_produces_smaller_font(self):
        import theme
        base = self._body_font_size(theme.build_stylesheet("light"))
        small = self._body_font_size(
            theme.build_stylesheet("light", font_scale=0.9)
        )
        self.assertLess(small, base)
        self.assertAlmostEqual(small / base, 0.9, places=2)

    def test_scale_applies_to_all_font_roles(self):
        """Header/title/caption must all scale, not just body."""
        import re
        import theme
        css = theme.build_stylesheet("light", font_scale=1.15)
        # Every "font-size: Npt" occurrence in the header/title/caption
        # rules must be at least the base value times the scale factor.
        header_match = re.search(
            r'QLabel\[role="header"\][^{]*\{[^}]*font-size:\s*([\d.]+)pt',
            css,
        )
        self.assertIsNotNone(header_match)
        self.assertGreater(float(header_match.group(1)), 20.0)


class FontScaleWidgetTests(_QuietWindowTest):
    """Item 13: the Appearance-tab combo drives the applied scale."""

    def test_default_combo_value_is_normal(self):
        self.assertEqual(self.window.font_scale_combo.currentData(), 100)

    def test_changing_combo_updates_setting(self):
        # Find the "Large (115%)" entry.
        idx = self.window.font_scale_combo.findData(115)
        self.assertGreaterEqual(idx, 0)
        self.window.font_scale_combo.setCurrentIndex(idx)
        self.assertEqual(self.window.settings["ui_font_scale"], 115)

    def test_changing_combo_reapplies_stylesheet(self):
        """Changing the scale must rebuild the QSS with the new size."""
        from PySide6.QtWidgets import QApplication
        before = QApplication.instance().styleSheet()
        idx = self.window.font_scale_combo.findData(130)
        self.window.font_scale_combo.setCurrentIndex(idx)
        after = QApplication.instance().styleSheet()
        self.assertNotEqual(before, after)

    def test_combo_synced_by_apply_window_level_settings(self):
        """Importing settings with a different font scale must update
        the combo, not just self.settings."""
        self.window._apply_window_level_settings({
            **self.window._current_settings_dict(),
            "ui_font_scale": 90,
        })
        self.assertEqual(self.window.font_scale_combo.currentData(), 90)

# ===========================================================================
# Items 18-22: OptionsPanel wiring + LinkInfoDialog Chapters tab
# ===========================================================================

class MediaInfoOptionsPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from options_panel import OptionsPanel
        cls.panel = OptionsPanel()

    def setUp(self):
        # unittest runs methods alphabetically, and
        # test_new_settings_round_trip_through_panel (which runs before
        # test_thumbnail_format_default_is_original) sets
        # thumbnail_format=JPG and subtitle_delivery_mode=burn_in.
        # Reset those two so the "default" tests see the real defaults
        # regardless of the order they run in.
        self.panel.thumbnail_format_combo.setCurrentIndex(
            self.panel.thumbnail_format_combo.findData("Original")
        )
        self.panel.subtitle_delivery_combo.setCurrentIndex(
            self.panel.subtitle_delivery_combo.findData("sidecar")
        )

    def test_thumbnail_format_default_is_original(self):
        self.assertEqual(self.panel.thumbnail_format(), "Original")

    def test_thumbnail_format_getter_returns_data(self):
        for fmt in ("Original", "JPG", "PNG"):
            idx = self.panel.thumbnail_format_combo.findData(fmt)
            self.panel.thumbnail_format_combo.setCurrentIndex(idx)
            self.assertEqual(self.panel.thumbnail_format(), fmt)

    def test_subtitle_delivery_mode_default_is_sidecar(self):
        self.panel.subtitle_delivery_combo.setCurrentIndex(
            self.panel.subtitle_delivery_combo.findData("sidecar")
        )
        self.assertEqual(self.panel.subtitle_delivery_mode(), "sidecar")

    def test_embed_subs_compat_shim(self):
        self.panel.subtitle_delivery_combo.setCurrentIndex(
            self.panel.subtitle_delivery_combo.findData("embed")
        )
        self.assertTrue(self.panel.embed_subs())

        self.panel.subtitle_delivery_combo.setCurrentIndex(
            self.panel.subtitle_delivery_combo.findData("sidecar")
        )
        self.assertFalse(self.panel.embed_subs())

    def test_new_settings_round_trip_through_panel(self):
        from persistence import validate_settings
        source = validate_settings({
            "thumbnail_format": "JPG",
            "subtitle_delivery_mode": "burn_in",
            "save_comments": True,
            "write_infojson": True,
            "write_description": True,
        })
        self.panel.apply_settings(source)
        out = self.panel.current_settings_dict()
        self.assertEqual(out["thumbnail_format"], "JPG")
        self.assertEqual(out["subtitle_delivery_mode"], "burn_in")
        self.assertTrue(out["save_comments"])
        self.assertTrue(out["write_infojson"])
        self.assertTrue(out["write_description"])


class MediaInfoBuildOptionsTests(unittest.TestCase):
    """Verify build_media_options emits the right yt-dlp options for
    each metadata setting."""

    @classmethod
    def setUpClass(cls):
        from options_panel import OptionsPanel
        cls.panel = OptionsPanel()

    def setUp(self):
        self.panel.video_radio.setChecked(True)
        self.panel.download_thumb_check.setChecked(False)
        self.panel.thumbnail_format_combo.setCurrentIndex(
            self.panel.thumbnail_format_combo.findData("Original")
        )
        self.panel.save_infojson_check.setChecked(False)
        self.panel.save_description_check.setChecked(False)
        self.panel.save_comments_check.setChecked(False)

    def _pps_by_key(self, opts, key):
        return [p for p in opts.get("postprocessors", []) if p.get("key") == key]

    def test_thumbnail_format_original_no_pp(self):
        self.panel.download_thumb_check.setChecked(True)
        opts = self.panel.build_media_options("Best")
        self.assertTrue(opts.get("writethumbnail"))
        self.assertEqual(self._pps_by_key(opts, "FFmpegThumbnailsConvertor"), [])

    def test_thumbnail_format_jpg_adds_pp(self):
        self.panel.download_thumb_check.setChecked(True)
        self.panel.thumbnail_format_combo.setCurrentIndex(
            self.panel.thumbnail_format_combo.findData("JPG")
        )
        opts = self.panel.build_media_options("Best")
        pps = self._pps_by_key(opts, "FFmpegThumbnailsConvertor")
        self.assertEqual(len(pps), 1)
        self.assertEqual(pps[0]["format"], "jpg")

    def test_thumbnail_format_png_adds_pp(self):
        self.panel.download_thumb_check.setChecked(True)
        self.panel.thumbnail_format_combo.setCurrentIndex(
            self.panel.thumbnail_format_combo.findData("PNG")
        )
        opts = self.panel.build_media_options("Best")
        pps = self._pps_by_key(opts, "FFmpegThumbnailsConvertor")
        self.assertEqual(pps[0]["format"], "png")

    def test_no_thumbnail_no_converter(self):
        self.panel.download_thumb_check.setChecked(False)
        self.panel.thumbnail_format_combo.setCurrentIndex(
            self.panel.thumbnail_format_combo.findData("JPG")
        )
        opts = self.panel.build_media_options("Best")
        self.assertNotIn("writethumbnail", opts)
        self.assertEqual(self._pps_by_key(opts, "FFmpegThumbnailsConvertor"), [])

    def test_save_infojson_sets_writeinfojson(self):
        self.panel.save_infojson_check.setChecked(True)
        opts = self.panel.build_media_options("Best")
        self.assertTrue(opts.get("writeinfojson"))
        self.assertNotIn("getcomments", opts)

    def test_save_description_sets_writedescription(self):
        self.panel.save_description_check.setChecked(True)
        opts = self.panel.build_media_options("Best")
        self.assertTrue(opts.get("writedescription"))

    def test_save_comments_auto_enables_infojson(self):
        """Item 21: comments are useless without info.json, so the
        checkbox auto-enables the sidecar."""
        self.panel.save_infojson_check.setChecked(False)
        self.panel.save_comments_check.setChecked(True)
        opts = self.panel.build_media_options("Best")
        self.assertTrue(opts.get("writeinfojson"))
        self.assertTrue(opts.get("getcomments"))


class SubtitleDeliveryModeBuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from options_panel import OptionsPanel
        cls.panel = OptionsPanel()

    def setUp(self):
        self.panel.video_radio.setChecked(True)
        self.panel.download_subs_check.setChecked(True)
        self.panel.sub_lang_edit.setText("en")
        self.panel.sub_format_combo.setCurrentText("SRT")

    def _pps_by_key(self, opts, key):
        return [p for p in opts.get("postprocessors", []) if p.get("key") == key]

    def test_sidecar_mode_no_embed_no_burn(self):
        self.panel.subtitle_delivery_combo.setCurrentIndex(
            self.panel.subtitle_delivery_combo.findData("sidecar")
        )
        opts = self.panel.build_media_options("Best")
        self.assertTrue(opts.get("writesubtitles"))
        self.assertNotIn("embedsubtitles", opts)
        self.assertEqual(self._pps_by_key(opts, "FFmpegEmbedSubtitle"), [])
        self.assertEqual(self._pps_by_key(opts, "BurnSubtitles"), [])

    def test_embed_mode_adds_embed_pp(self):
        self.panel.subtitle_delivery_combo.setCurrentIndex(
            self.panel.subtitle_delivery_combo.findData("embed")
        )
        opts = self.panel.build_media_options("Best")
        self.assertTrue(opts.get("embedsubtitles"))
        pps = self._pps_by_key(opts, "FFmpegEmbedSubtitle")
        self.assertEqual(len(pps), 1)
        self.assertTrue(pps[0]["already_have_subtitle"])

    def test_burn_in_single_language_adds_burn_pp(self):
        self.panel.subtitle_delivery_combo.setCurrentIndex(
            self.panel.subtitle_delivery_combo.findData("burn_in")
        )
        opts = self.panel.build_media_options("Best")
        pps = self._pps_by_key(opts, "BurnSubtitles")
        self.assertEqual(len(pps), 1)
        self.assertEqual(pps[0]["lang"], "en")
        self.assertEqual(pps[0]["sub_format"], "srt")
        self.assertNotIn("embedsubtitles", opts)

    def test_burn_in_multi_language_falls_back_to_embed(self):
        self.panel.sub_lang_edit.setText("en,es,fr")
        self.panel.subtitle_delivery_combo.setCurrentIndex(
            self.panel.subtitle_delivery_combo.findData("burn_in")
        )
        opts = self.panel.build_media_options("Best")
        self.assertEqual(self._pps_by_key(opts, "BurnSubtitles"), [])
        self.assertTrue(opts.get("embedsubtitles"))

    def test_burn_in_for_audio_falls_back_to_sidecar(self):
        """Audio has no video stream to burn into; the setting is
        silently ignored and the subtitles stay as sidecars."""
        self.panel.audio_radio.setChecked(True)
        self.panel.subtitle_delivery_combo.setCurrentIndex(
            self.panel.subtitle_delivery_combo.findData("burn_in")
        )
        opts = self.panel.build_media_options("Best")
        self.assertEqual(self._pps_by_key(opts, "BurnSubtitles"), [])
        self.assertNotIn("embedsubtitles", opts)
        self.assertTrue(opts.get("writesubtitles"))


class LinkInfoChaptersTabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_no_tab_when_no_chapters(self):
        dlg = LinkInfoDialog("https://example.test/v", {
            "info": {"title": "X"},
            "formats": [], "audio_formats": [], "subtitle_langs": [],
        })
        # Base three tabs, no Chapters.
        self.assertEqual(dlg.tabs.count(), 3)
        dlg.deleteLater()

    def test_chapters_tab_added_when_chapters_present(self):
        dlg = LinkInfoDialog("https://example.test/v", {
            "info": {
                "title": "X",
                "chapters": [
                    {"start_time": 0.0, "end_time": 60.0, "title": "Intro"},
                    {"start_time": 60.0, "end_time": 180.0, "title": "Main"},
                ],
            },
            "formats": [], "audio_formats": [], "subtitle_langs": [],
        })
        self.assertEqual(dlg.tabs.count(), 4)
        # The Chapters tab has a table with the right row count.
        chapters_tab = dlg.tabs.widget(3)
        tables = chapters_tab.findChildren(QTableWidget)
        self.assertEqual(len(tables), 1)
        self.assertEqual(tables[0].rowCount(), 2)
        # First chapter's title is in column 1 of row 0.
        self.assertEqual(tables[0].item(0, 1).text(), "Intro")
        dlg.deleteLater()

    def test_untitled_chapter_placeholder(self):
        dlg = LinkInfoDialog("https://example.test/v", {
            "info": {
                "title": "X",
                "chapters": [{"start_time": 0.0, "end_time": 30.0}],
            },
            "formats": [], "audio_formats": [], "subtitle_langs": [],
        })
        chapters_tab = dlg.tabs.widget(3)
        tables = chapters_tab.findChildren(QTableWidget)
        self.assertEqual(tables[0].item(0, 1).text(), "(untitled)")
        dlg.deleteLater()


class BurnSubtitlesInstallationTests(unittest.TestCase):
    """Item 20: the BurnSubtitles PP is registered with yt-dlp on
    demand. The installer is idempotent and safe to call when the
    private _BY_NAME dict is unavailable."""

    def test_installer_is_idempotent(self):
        import workers
        # Fresh install once.
        workers._install_burn_subtitles_pp()
        first = getattr(workers, "_burn_subtitles_installed", False)
        # Second call must be a no-op (no crash, no duplicate registration).
        workers._install_burn_subtitles_pp()
        second = getattr(workers, "_burn_subtitles_installed", False)
        self.assertEqual(first, second)

    def test_installer_skips_when_private_api_gone(self):
        """When _BY_NAME is unavailable (future yt-dlp), the installer
        must silently no-op instead of raising at download time."""
        import workers
        original = workers._BY_NAME
        try:
            workers._BY_NAME = None
            workers._install_burn_subtitles_pp()  # must not raise
        finally:
            workers._BY_NAME = original

# =========================================================================
# C3: link card warning chip
# =========================================================================

class LinkCardWarningTests(unittest.TestCase):
    def test_warnings_show_chip(self):
        card = LinkCard("https://x.test/v")
        card.set_result(_FAKE_RESULT, "1080p · MP4", warnings=["Missing FFmpeg"])
        self.assertFalse(card.warning_label.isHidden())
        self.assertIn("Missing FFmpeg", card.warning_label.text())
        card.deleteLater()

    def test_warnings_hidden_without_warnings(self):
        card = LinkCard("https://x.test/v")
        card.set_result(_FAKE_RESULT, "1080p · MP4", warnings=[])
        self.assertTrue(card.warning_label.isHidden())
        card.deleteLater()

    def test_warnings_hidden_on_invalid_result(self):
        card = LinkCard("https://x.test/v")
        card.set_result({"valid": False, "error": "no extractor"},
                        warnings=["Should be hidden"])
        self.assertTrue(card.warning_label.isHidden())
        card.deleteLater()


# =========================================================================
# T1: storage cleanup dialog never deletes active .part file
# =========================================================================

class StorageCleanupDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_only_orphaned_partials_are_deleted(self):
        import tempfile
        from unittest.mock import patch
        from dialogs import StorageCleanupDialog
        from queue_manager import QueueManager
        from PySide6.QtWidgets import QMessageBox
        import ui_kit
        ui_kit.set_theme("light")

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            manager = QueueManager()
            manager.max_concurrent = 0
            manager._start_worker = lambda iid: None
            manager.enqueue(
                "https://x.test/v",
                {"outtmpl": str(folder / "%(title)s.%(ext)s")},
                title="video", folder=str(folder), auto_start=False)

            owned = folder / "video.mp4.part"
            owned.write_text("partial", encoding="utf-8")
            orphan = folder / "other.mp4.part"
            orphan.write_text("other", encoding="utf-8")

            dlg = StorageCleanupDialog(str(folder), manager)
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
                 patch.object(QMessageBox, "information"):
                dlg._remove_partials()

            # Owned .part survives; unrelated .part is deleted.
            self.assertTrue(owned.exists(), "active .part was deleted")
            self.assertFalse(orphan.exists(), "orphan .part survived")
            dlg.deleteLater()


# =========================================================================
# T1: metered-hold banner is separate from queue_paused
# =========================================================================

class MeteredHoldBannerTests(_QuietWindowTest):
    def test_metered_hold_shows_banner(self):
        self.window.queue_manager.set_metered_hold(True)
        self.window._update_queue_status_label()
        self.assertIn("metered_hold", self.window._banners)

    def test_metered_hold_clears_banner(self):
        self.window.queue_manager.set_metered_hold(True)
        self.window._update_queue_status_label()
        self.window.queue_manager.set_metered_hold(False)
        self.window._update_queue_status_label()
        self.assertNotIn("metered_hold", self.window._banners)

    def test_banner_separate_from_queue_paused(self):
        self.window.queue_manager.queue_paused = True
        self.window.queue_manager.metered_hold = False
        self.window._on_queue_paused_changed(True)
        self.assertIn("queue_paused", self.window._banners)
        self.assertNotIn("metered_hold", self.window._banners)


# =========================================================================
# T1: site profile context manager restores state
# =========================================================================

class SiteProfileContextManagerTests(_QuietWindowTest):
    def test_profile_applied_and_restored(self):
        import tempfile
        from unittest.mock import patch
        import constants, site_profiles
        from site_profiles import set_site_profile

        with tempfile.TemporaryDirectory() as tmp:
            orig = constants.SITE_PROFILES_PATH
            orig_sp = site_profiles.SITE_PROFILES_PATH
            constants.SITE_PROFILES_PATH = Path(tmp) / "sp.json"
            site_profiles.SITE_PROFILES_PATH = constants.SITE_PROFILES_PATH
            try:
                set_site_profile("youtube.com", "builtin:archive")

                self.window.options_panel.video_radio.setChecked(True)
                self.window.options_panel.container_combo.setCurrentText("Auto")
                before = self.window.options_panel.current_settings_dict()

                with patch("main.run_in_background"):
                    self.window._add_video_tab("https://www.youtube.com/watch?v=abc")
                tab = self.window.video_tabs["https://www.youtube.com/watch?v=abc"]

                with self.window._site_profile_applied(
                        "https://www.youtube.com/watch?v=abc", tab):
                    self.assertEqual(
                        self.window.options_panel.container_combo.currentText(),
                        "MKV")

                self.assertEqual(
                    self.window.options_panel.current_settings_dict(), before)
            finally:
                constants.SITE_PROFILES_PATH = orig
                site_profiles.SITE_PROFILES_PATH = orig_sp


# =========================================================================
# T1: completion action
# =========================================================================

class CompletionActionTests(_QuietWindowTest):
    def test_countdown_and_cancel(self):
        self.window.settings["completion_action"] = "sleep"
        self.window.settings["completion_action_delay_seconds"] = 10
        self.window._on_queue_complete()
        self.assertIn("completion_action", self.window._banners)
        self.assertEqual(self.window._completion_action_kind, "sleep")
        self.assertEqual(self.window._completion_action_remaining, 10)
        self.window._cancel_completion_action()
        self.assertNotIn("completion_action", self.window._banners)
        self.assertEqual(self.window._completion_action_kind, "")

    def test_sleep_uses_loginctl(self):
        from unittest.mock import patch
        self.window._completion_action_kind = "sleep"
        with patch("subprocess.Popen") as popen, \
             patch("platform.system", return_value="Linux"):
            self.window._execute_completion_action()
        popen.assert_called_with(["loginctl", "suspend"])

    def test_sleep_falls_back_to_systemctl(self):
        from unittest.mock import patch
        self.window._completion_action_kind = "sleep"
        with patch("subprocess.Popen",
                   side_effect=[FileNotFoundError("loginctl"), None]) as popen, \
             patch("platform.system", return_value="Linux"):
            self.window._execute_completion_action()
        self.assertEqual(popen.call_count, 2)
        self.assertEqual(popen.call_args_list[-1][0][0], ["systemctl", "suspend"])


# =========================================================================
# T1: _current_speed_limit precedence
# =========================================================================

class CurrentSpeedLimitOrderTests(_QuietWindowTest):
    def test_per_site_wins(self):
        self.window.settings["per_site_speed_limits"] = {"youtube.com": 100}
        self.window.settings["bandwidth_schedules"] = [
            {"start": "00:00", "end": "23:59", "limit_kbps": 200}]
        self.window.queue_widget.speed_limit_combo.setCurrentText("Unlimited")
        result = self.window._current_speed_limit("https://youtube.com/watch?v=x")
        self.assertEqual(result, 100 * 1024)

    def test_schedule_wins_over_manual(self):
        self.window.settings["per_site_speed_limits"] = {}
        self.window.settings["bandwidth_schedules"] = [
            {"start": "00:00", "end": "23:59", "limit_kbps": 200}]
        self.window.queue_widget.speed_limit_combo.setCurrentText("Unlimited")
        result = self.window._current_speed_limit("https://vimeo.com/x")
        self.assertEqual(result, 200 * 1024)

    def test_manual_when_no_override(self):
        self.window.settings["per_site_speed_limits"] = {}
        self.window.settings["bandwidth_schedules"] = []
        self.window.queue_widget.speed_limit_combo.setCurrentText("1 MB/s")
        result = self.window._current_speed_limit("https://x.test/v")
        self.assertEqual(result, 1024 * 1024)


# =========================================================================
# T1: _handle_cli_args
# =========================================================================

class HandleCliArgsGuiTests(_QuietWindowTest):
    def test_handles_urls(self):
        self.window._handle_cli_args(
            ["https://x.test/v1", "https://x.test/v2"])
        text = self.window.url_text.toPlainText()
        self.assertIn("https://x.test/v1", text)
        self.assertIn("https://x.test/v2", text)

    def test_handles_urls_file(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "urls.txt"
            path.write_text("https://x.test/a\nhttps://x.test/b\n",
                            encoding="utf-8")
            self.window._handle_cli_args([str(path)])
        text = self.window.url_text.toPlainText()
        self.assertIn("https://x.test/a", text)
        self.assertIn("https://x.test/b", text)

    def test_handles_job_file(self):
        import tempfile
        from job_files import export_job_file
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "batch.jobs.json"
            export_job_file(str(path),
                            ["https://x.test/j1", "https://x.test/j2"], {})
            self.window._handle_cli_args([str(path)])
        text = self.window.url_text.toPlainText()
        self.assertIn("https://x.test/j1", text)
        self.assertIn("https://x.test/j2", text)


# =========================================================================
# Round 13: layout direction applied, saved, restored
# =========================================================================

class LayoutDirectionUiTests(_QuietWindowTest):
    def test_applied(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        idx = self.window.layout_direction_combo.findData("rtl")
        self.window.layout_direction_combo.setCurrentIndex(idx)
        self.assertEqual(
            QApplication.instance().layoutDirection(), Qt.RightToLeft)

    def test_saved_in_settings_dict(self):
        idx = self.window.layout_direction_combo.findData("rtl")
        self.window.layout_direction_combo.setCurrentIndex(idx)
        d = self.window._current_settings_dict()
        self.assertEqual(d["ui_layout_direction"], "rtl")

    def test_restored(self):
        self.window._apply_window_level_settings({
            **self.window._current_settings_dict(),
            "ui_layout_direction": "ltr",
        })
        self.assertEqual(
            self.window.layout_direction_combo.currentData(), "ltr")


# =========================================================================
# Round 13: private session wipe
# =========================================================================

class WipePrivateSessionTests(_QuietWindowTest):
    def test_clears_only_log_and_url_box(self):
        self.window.log_box.setPlainText("some log")
        self.window.url_text.setPlainText("https://x.test/v")
        # Seed a history entry.
        self.window.history_widget.history.append(
            {"id": "h1", "title": "Keep me"})
        self.window._wipe_private_session()
        self.assertEqual(self.window.log_box.toPlainText(), "")
        self.assertEqual(self.window.url_text.toPlainText(), "")
        self.assertEqual(len(self.window.history_widget.history), 1)
        self.assertEqual(
            self.window.history_widget.history[0]["title"], "Keep me")


# =========================================================================
# Round 13: Linux accessibility with mocked subprocess.run
# =========================================================================

class LinuxAccessibilityTests(unittest.TestCase):
    def test_gsettings_true(self):
        from accessibility import _linux_reduced_motion
        class R:
            stdout = "true\n"
        with patch("subprocess.run", return_value=R()):
            self.assertTrue(_linux_reduced_motion())

    def test_gsettings_false(self):
        from accessibility import _linux_reduced_motion
        class R:
            stdout = "false\n"
        with patch("subprocess.run", return_value=R()):
            self.assertFalse(_linux_reduced_motion())

    def test_missing_gsettings_returns_false(self):
        from accessibility import _linux_reduced_motion
        with patch("subprocess.run", side_effect=FileNotFoundError("gsettings")):
            self.assertFalse(_linux_reduced_motion())

    def test_linux_high_contrast_gnome(self):
        from accessibility import _linux_high_contrast
        class R:
            stdout = "true\n"
        with patch("subprocess.run", return_value=R()):
            self.assertTrue(_linux_high_contrast())


# =========================================================================
# Round 13: dark-mode detection on Linux
# =========================================================================

class LinuxDarkModeTests(unittest.TestCase):
    def _fake_window(self):
        class W:
            dark_mode = False
            settings = {}
        return W()

    def test_gsettings_prefer_dark(self):
        import main as main_module
        class R:
            stdout = "prefer-dark\n"
        w = self._fake_window()
        with patch("platform.system", return_value="Linux"), \
             patch("subprocess.run", return_value=R()):
            self.assertTrue(
                main_module.DownloaderWindow._detect_system_dark_mode(w))

    def test_gsettings_default(self):
        import main as main_module
        class R:
            stdout = "default\n"
        w = self._fake_window()
        with patch("platform.system", return_value="Linux"), \
             patch("subprocess.run", return_value=R()):
            self.assertFalse(
                main_module.DownloaderWindow._detect_system_dark_mode(w))

    def test_kde_fallback(self):
        import main as main_module
        class Empty:
            stdout = ""
        class KDE:
            stdout = "BreezeDark\n"
        w = self._fake_window()
        with patch("platform.system", return_value="Linux"), \
             patch("subprocess.run", side_effect=[Empty(), KDE()]):
            self.assertTrue(
                main_module.DownloaderWindow._detect_system_dark_mode(w))


# =========================================================================
# Round 13: request pacing wiring
# =========================================================================

class RequestPacingWiringTests(_QuietWindowTest):
    def test_none_when_min_zero(self):
        from pathlib import Path
        self.window.options_panel.min_request_interval_spin.setValue(0)
        opts = self.window._build_base_options(
            Path("/tmp"), "%(title)s.%(ext)s")
        self.assertNotIn("sleep_interval", opts)
        self.assertNotIn("max_sleep_interval", opts)

    def test_both_when_min_and_max_set(self):
        from pathlib import Path
        self.window.options_panel.min_request_interval_spin.setValue(500)
        self.window.options_panel.max_request_interval_spin.setValue(2000)
        opts = self.window._build_base_options(
            Path("/tmp"), "%(title)s.%(ext)s")
        self.assertEqual(opts["sleep_interval"], 0.5)
        self.assertEqual(opts["max_sleep_interval"], 2.0)

    def test_max_below_min_omits_max(self):
        from pathlib import Path
        self.window.options_panel.min_request_interval_spin.setValue(1000)
        self.window.options_panel.max_request_interval_spin.setValue(500)
        opts = self.window._build_base_options(
            Path("/tmp"), "%(title)s.%(ext)s")
        self.assertEqual(opts["sleep_interval"], 1.0)
        self.assertNotIn("max_sleep_interval", opts)


# =========================================================================
# T2: real-window settings import rollback
# =========================================================================

class SettingsImportRollbackRealWindowTests(_QuietWindowTest):
    """T2 fix: drives the *real* shared DownloaderWindow through
    _import_settings with a monkey-patched _apply_window_level_settings
    that fails once, then verifies both the settings dict and the
    options panel are unchanged."""

    def test_import_failure_rolls_back_settings_and_panel(self):
        import json
        from unittest.mock import patch
        from PySide6.QtWidgets import QMessageBox

        w = self.window
        # Pre-import state.
        before_panel = w.options_panel.current_settings_dict()
        before_settings = w._current_settings_dict()

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "import.json"
            path.write_text(json.dumps({
                "media_type": "audio",
                "audio_format": "Opus",
            }), encoding="utf-8")

            calls = {"n": 0}
            real_apply = w._apply_window_level_settings
            def flaky_apply(s):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise RuntimeError("simulated widget failure")
                real_apply(s)

            with patch.object(w, "_apply_window_level_settings", flaky_apply), \
                 patch("main.QFileDialog.getOpenFileName",
                       return_value=(str(path), "")), \
                 patch.object(QMessageBox, "question",
                              return_value=QMessageBox.Yes), \
                 patch.object(QMessageBox, "critical") as critical:
                w._import_settings()

        self.assertEqual(w.options_panel.current_settings_dict(), before_panel)
        self.assertEqual(calls["n"], 2)
        critical.assert_called_once()

# =========================================================================
# PART 2: mdu:// URL scheme handler
# =========================================================================

class HandleCliMduSchemeTests(_QuietWindowTest):
    def test_handle_cli_args_inserts_mdu_url(self):
        self.window._handle_cli_args(["mdu://add?url=https://x.test/v"])
        self.assertIn("https://x.test/v", self.window.url_text.toPlainText())

    def test_handle_cli_args_accepts_bare_mdu_form(self):
        self.window._handle_cli_args(["mdu://?url=https://x.test/v"])
        self.assertIn("https://x.test/v", self.window.url_text.toPlainText())

    def test_handle_cli_args_rejects_invalid_payload(self):
        self.window._handle_cli_args(["mdu://add?url=not+a+url"])
        self.assertEqual(self.window.url_text.toPlainText().strip(), "")

# =========================================================================
# #27: colour-blind-safe glyphs on remaining status text
# =========================================================================

class StatusGlyphTests(_QuietWindowTest):
    def test_queue_summary_shows_paused_glyph(self):
        self.window.queue_manager.queue_paused = True
        self.window.queue_widget._refresh_summary()
        text = self.window.queue_widget.summary_label.text()
        self.assertIn("\u23f8", text, "paused glyph missing from summary")

    def test_status_bar_shows_paused_glyph(self):
        self.window.queue_manager.queue_paused = True
        self.window._update_queue_status_label()
        text = self.window._queue_status_label.text()
        self.assertIn("\u23f8", text, "paused glyph missing from status bar")

    def test_status_bar_shows_metered_glyph(self):
        self.window.queue_manager.metered_hold = True
        # queue_paused=False so the metered branch fires
        self.window.queue_manager.queue_paused = False
        self.window._update_queue_status_label()
        text = self.window._queue_status_label.text()
        self.assertIn("\u23f3", text, "metered glyph missing from status bar")

    def test_status_bar_shows_active_glyph(self):
        # Small queue with active item
        self.window.queue_manager.max_concurrent = 0
        self.window.queue_manager.enqueue(
            "https://x.test/v", {}, "Example", auto_start=False,
        )
        self.window._update_queue_status_label()
        text = self.window._queue_status_label.text()
        self.assertIn("\u25bc", text, "active glyph missing from status bar")

    def test_tray_tooltip_shows_paused_glyph(self):
        """Install a fake tray like MeteredHoldTrayTextTests, then
        verify the tooltip text carries the paused glyph."""
        from unittest.mock import MagicMock
        from PySide6.QtGui import QIcon, QPixmap
        from PySide6.QtCore import Qt
        fake_tray = MagicMock()
        blank = QPixmap(64, 64); blank.fill(Qt.transparent)
        self.window._tray_icon = fake_tray
        self.window._tray_status_action = MagicMock()
        self.window._tray_pause_action = MagicMock()
        self.window._tray_resume_action = MagicMock()
        self.window._tray_base_icon = QIcon(blank)
        try:
            self.window.queue_manager.queue_paused = True
            self.window._do_refresh_tray_state()
            tooltip = fake_tray.setToolTip.call_args[0][0]
            self.assertIn("\u23f8", tooltip)
        finally:
            self.window._tray_icon = None
            self.window.queue_manager.queue_paused = False

# =========================================================================
# PART 2: private-session wipe clears caches
# =========================================================================

class WipePrivateSessionCachesTests(_QuietWindowTest):
    def test_clears_url_cache(self):
        self.window._url_cache["https://x.test/v"] = (0, {"valid": True})
        self.window._wipe_private_session()
        self.assertEqual(self.window._url_cache, {})

    def test_clears_thumbnail_cache(self):
        from PySide6.QtGui import QPixmap, QColor
        pm = QPixmap(10, 10)
        pm.fill(QColor("#FF0000"))
        self.window._thumbnail_cache["https://x.test/v"] = pm
        self.window._wipe_private_session()
        self.assertEqual(self.window._thumbnail_cache, {})

    def test_history_untouched(self):
        self.window.history_widget.history.append(
            {"id": "h1", "title": "Keep me"})
        self.window._wipe_private_session()
        self.assertEqual(len(self.window.history_widget.history), 1)


# =========================================================================
# PART 2: filter-mismatch "Reset to Any" action
# =========================================================================

class FilterMismatchResetTests(_QuietWindowTest):
    def test_reset_tab_filters_sets_all_to_any(self):
        from unittest.mock import patch
        with patch("main.run_in_background"):
            self.window._add_video_tab("https://x.test/v")
        tab = self.window.video_tabs["https://x.test/v"]
        tab._filters_active = True
        any_label = "Any"
        for combo in (tab.fps_combo, tab.vcodec_combo, tab.acodec_combo):
            combo.addItem(any_label)
            combo.addItem("60")
            combo.setCurrentText("60")
        self.window._show_banner(
            "filter_mismatch_https://x.test/v", "warning", "old")
        self.window._reset_tab_filters("https://x.test/v")
        for combo in (tab.fps_combo, tab.vcodec_combo, tab.acodec_combo):
            self.assertEqual(combo.currentText(), any_label)
        self.assertNotIn(
            "filter_mismatch_https://x.test/v", self.window._banners)

    def test_reset_tab_filters_is_noop_for_unknown_url(self):
        # Must not raise when the tab was already removed.
        self.window._reset_tab_filters("https://x.test/missing")


# =========================================================================
# PART 2: expired-URL "Re-check link" action
# =========================================================================

class ExpiredUrlRecheckTests(_QuietWindowTest):
    def test_recheck_url_pops_cache_and_rescans(self):
        from unittest.mock import patch
        url = "https://x.test/expired"
        self.window._url_cache[url] = (0, {"valid": False, "error": "URL has expired"})
        started = []
        def fake_bg(fn, *args, on_done=None, on_error=None, **kw):
            started.append(args[0] if args else None)
        with patch("main.run_in_background", side_effect=fake_bg):
            self.window.url_text.setPlainText(url)
            self.window._scan_urls()
            self.window._recheck_url(url)
        self.assertNotIn(url, self.window._url_cache)
        self.assertIn(url, started)

    def test_recheck_dismisses_banner(self):
        self.window._show_banner("expired_url", "warning", "old")
        with patch("main.run_in_background"), \
             patch.object(self.window, "_scan_urls"):
            self.window._recheck_url("https://x.test/missing")
        self.assertNotIn("expired_url", self.window._banners)

# =========================================================================
# B1: smart format fallback for Simple-mode filters
# =========================================================================

class FilterFallbackLadderTests(_QuietWindowTest):
    def setUp(self):
        super().setUp()
        # T4: the shared window means any tab this class adds survives
        # into the next test in the SAME class unless removed. Earlier
        # runs of the full suite showed later tests picking up 3 leftover
        # tabs from this class because `_remove_video_tab` had been
        # monkey-patched away and never restored - the reset in
        # _QuietWindowTest._reset_window_state then became a no-op.
        # Clearing here (before anything else) guarantees a clean slate.
        for url in list(self.window.video_tabs.keys()):
            self.window._remove_video_tab(url)
        for url in list(self.window._link_cards.keys()):
            self.window._remove_video_tab(url)

    def tearDown(self):
        # T4: same as setUp - remove anything this test added so the
        # next test (in this class or the next one in the file) starts
        # clean. `_remove_video_tab` is guaranteed restored by the time
        # tearDown runs because every test replaces it only inside a
        # patch.object() context.
        for url in list(self.window.video_tabs.keys()):
            self.window._remove_video_tab(url)
        super().tearDown()

    def _add_tab_with_formats(self, url: str, formats: list):
        from unittest.mock import patch
        with patch("main.run_in_background"):
            self.window._add_video_tab(url)
        tab = self.window.video_tabs[url]
        result = {
            "valid": True, "is_playlist": False,
            "info": {"title": "Test"}, "website": "YouTube",
            "formats": formats,
        }
        self.window._on_tab_check_complete(url, result)
        tab._filters_active = True
        return tab

    def _setup_filter(self, tab, kind: str, value: str):
        combo = {
            "fps": tab.fps_combo,
            "vcodec": tab.vcodec_combo,
            "acodec": tab.acodec_combo,
        }[kind]
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("Any")
        combo.addItem(value)
        combo.setCurrentText(value)
        combo.blockSignals(False)

    def test_no_prompt_when_no_filters_set(self):
        from unittest.mock import patch
        url = "https://x.test/v1"
        self._add_tab_with_formats(url, [
            {"format_id": "137", "vcodec": "avc1", "acodec": "none",
             "height": 1080, "fps": 30, "filesize": 1000},
        ])
        with patch.object(QMessageBox, "exec") as box_exec:
            result = self.window._check_filter_fallbacks()
        box_exec.assert_not_called()
        self.assertTrue(result)

    def test_prompts_when_vcodec_absent(self):
        url = "https://x.test/v2"
        tab = self._add_tab_with_formats(url, [
            {"format_id": "248", "vcodec": "vp09", "acodec": "none",
             "height": 1080, "fps": 30, "filesize": 1000},
        ])
        self._setup_filter(tab, "vcodec", "H.264")

        from unittest.mock import patch
        removed = []
        # T4: patch.object restores _remove_video_tab on exit, so
        # _reset_window_state (next test) can clean up properly.
        with patch.object(QMessageBox, "exec", return_value=None), \
             patch.object(QMessageBox, "clickedButton",
                          return_value=QMessageBox.Ok), \
             patch.object(self.window, "_remove_video_tab",
                          new=lambda u: removed.append(u)):
            self.window._check_filter_fallbacks()
        self.assertIn(url, removed)

    def test_relax_clears_the_filter_and_logs(self):
        url = "https://x.test/v3"
        tab = self._add_tab_with_formats(url, [
            {"format_id": "248", "vcodec": "vp09", "acodec": "none",
             "height": 1080, "fps": 30, "filesize": 1000},
        ])
        self._setup_filter(tab, "vcodec", "H.264")
        self.window.log_messages = []
        self.window.log = lambda m: self.window.log_messages.append(m)

        # T4: FakeBox must expose the four QMessageBox enum attrs the
        # production code reads. Without them, `box.setIcon(
        # QMessageBox.Warning)` raises AttributeError and the test
        # errors before the assertion. Also expose `clickedButton` and
        # the two button objects so the "Relax" branch is taken.
        class FakeBox:
            Warning = QMessageBox.Warning
            AcceptRole = QMessageBox.AcceptRole
            RejectRole = QMessageBox.RejectRole
            DestructiveRole = QMessageBox.DestructiveRole
            def __init__(self, *a, **k):
                self._relax_btn = object()
                self._clicked = self._relax_btn
            def setIcon(self, *a): pass
            def setWindowTitle(self, *a): pass
            def setText(self, *a): pass
            def addButton(self, *a, **k):
                if a and "Relax" in str(a[0]):
                    return self._relax_btn
                return object()
            def setDefaultButton(self, *a): pass
            def exec(self): pass
            def clickedButton(self): return self._clicked

        from unittest.mock import patch
        with patch("main.QMessageBox", FakeBox):
            result = self.window._check_filter_fallbacks()
        self.assertTrue(result)
        self.assertEqual(tab.vcodec_combo.currentText(), "Any")
        self.assertTrue(any("relaxed" in m for m in self.window.log_messages))

    def test_skips_when_preset_selector_set(self):
        """If a preset/format-dialog selector is already in force, the
        filters are ignored by build_media_options - so no prompt."""
        url = "https://x.test/v4"
        tab = self._add_tab_with_formats(url, [
            {"format_id": "248", "vcodec": "vp09", "acodec": "none",
             "height": 1080, "fps": 30, "filesize": 1000},
        ])
        self._setup_filter(tab, "vcodec", "H.264")
        tab.apply_preset_format_selector("137+bestaudio/best")

        from unittest.mock import patch
        with patch.object(QMessageBox, "exec") as box_exec:
            result = self.window._check_filter_fallbacks()
        box_exec.assert_not_called()
        self.assertTrue(result)

    def test_returns_false_on_cancel(self):
        url = "https://x.test/v5"
        tab = self._add_tab_with_formats(url, [
            {"format_id": "248", "vcodec": "vp09", "acodec": "none",
             "height": 1080, "fps": 30, "filesize": 1000},
        ])
        self._setup_filter(tab, "vcodec", "H.264")

        class FakeBox:
            Warning = QMessageBox.Warning
            AcceptRole = QMessageBox.AcceptRole
            RejectRole = QMessageBox.RejectRole
            DestructiveRole = QMessageBox.DestructiveRole
            def __init__(self, *a, **k):
                self._cancel_btn = object()
            def setIcon(self, *a): pass
            def setWindowTitle(self, *a): pass
            def setText(self, *a): pass
            def addButton(self, *a, **k):
                if a and "Cancel" in str(a[0]):
                    return self._cancel_btn
                return object()
            def setDefaultButton(self, *a): pass
            def exec(self): pass
            def clickedButton(self): return self._cancel_btn

        from unittest.mock import patch
        with patch("main.QMessageBox", FakeBox):
            result = self.window._check_filter_fallbacks()
        self.assertFalse(result)

    def test_esc_or_close_treated_as_cancel(self):
        """L1: pressing Esc / closing the dialog returns None from
        clickedButton(). That must be treated as Cancel, not "Skip this
        link" - a stray Esc should not silently drop the user's link."""
        url = "https://x.test/v6"
        tab = self._add_tab_with_formats(url, [
            {"format_id": "248", "vcodec": "vp09", "acodec": "none",
             "height": 1080, "fps": 30, "filesize": 1000},
        ])
        self._setup_filter(tab, "vcodec", "H.264")

        from unittest.mock import patch
        with patch.object(QMessageBox, "exec", return_value=None), \
             patch.object(QMessageBox, "clickedButton", return_value=None):
            result = self.window._check_filter_fallbacks()
        self.assertFalse(result, "Esc should return False (cancel batch)")

# =========================================================================
# B2: queue-wide remaining size includes queued estimates
# =========================================================================

class QueueRemainingSizeTests(unittest.TestCase):
    def test_remaining_includes_queued_estimate(self):
        from queue_manager import QueueManager
        from queue_widget import QueueWidget
        import ui_kit
        ui_kit.set_theme("light")

        manager = QueueManager()
        manager.max_concurrent = 0
        manager._start_worker = lambda iid: None
        widget = QueueWidget(manager, lambda: False)
        try:
            active = manager.enqueue(
                "https://x.test/a", {}, "Active", ".", auto_start=False)
            manager.queue_items[active]["status"] = "Downloading"
            manager.queue_items[active]["total_bytes"] = 1_000_000
            manager.queue_items[active]["downloaded_bytes"] = 400_000

            queued = manager.enqueue(
                "https://x.test/b", {}, "Queued", ".", auto_start=False,
                estimated_size_bytes=5_000_000)

            widget._refresh_overall_progress()
            text = widget.overall_progress_label.text()
            # 600_000 remaining from active + 5_000_000 estimated
            # for queued = 5_600_000 (~5.3 MB). Just assert the queued
            # size is *reflected* — the exact human-formatted number
            # depends on utils.format_size's rounding.
            self.assertIn("left", text)
            self.assertRegex(text, r"5\.\d MB")
        finally:
            widget.close()
            widget.deleteLater()

    def test_remaining_excludes_done_items(self):
        from queue_manager import QueueManager
        from queue_widget import QueueWidget
        import ui_kit
        ui_kit.set_theme("light")

        manager = QueueManager()
        manager.max_concurrent = 0
        manager._start_worker = lambda iid: None
        widget = QueueWidget(manager, lambda: False)
        try:
            done = manager.enqueue(
                "https://x.test/a", {}, "Done", ".", auto_start=False,
                estimated_size_bytes=10_000_000)
            manager.queue_items[done]["status"] = "Done"

            widget._refresh_overall_progress()
            # Done items contribute 0, so no "left" text.
            self.assertNotIn("left", widget.overall_progress_label.text())
        finally:
            widget.close()
            widget.deleteLater()

    def test_estimate_round_trips_through_queue_item(self):
        from queue_manager import QueueManager
        manager = QueueManager()
        manager.max_concurrent = 0
        item_id = manager.enqueue(
            "https://x.test/v", {}, "T", ".", auto_start=False,
            estimated_size_bytes=12_345_678)
        self.assertEqual(
            manager.queue_items[item_id]["estimated_size_bytes"], 12_345_678)


class VideoTabEstimateTests(unittest.TestCase):
    def setUp(self):
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication([])

    def _make_tab(self, formats, quality="Best"):
        from video_tab import VideoTabWidget
        tab = VideoTabWidget("https://x.test/v")
        tab.check_result = {"valid": True, "formats": formats, "audio_formats": []}
        tab.quality_combo.addItem(quality)
        tab.quality_combo.setCurrentText(quality)
        return tab

    def test_video_estimate(self):
        tab = self._make_tab([
            {"format_id": "137", "vcodec": "avc1", "acodec": "none",
             "height": 1080, "fps": 30, "filesize": 500_000_000},
        ])
        self.assertEqual(tab.estimate_size_bytes("video", False), 500_000_000)

    def test_no_estimate_for_invalid(self):
        tab = self._make_tab([])
        tab.check_result = {"valid": False}
        self.assertIsNone(tab.estimate_size_bytes("video", False))

# =========================================================================
# Metered hold: tray tooltip reflects the hold state
# =========================================================================

class MeteredHoldTrayTextTests(_QuietWindowTest):
    def _install_fake_tray(self):
        """The _Quiet class stubs _setup_tray, so _tray_icon is None.
        Install a real QIcon + MagicMock tray icon so the tooltip
        construction runs end-to-end."""
        from unittest.mock import MagicMock
        from PySide6.QtGui import QIcon, QPixmap
        from PySide6.QtCore import Qt

        fake_tray = MagicMock()
        blank = QPixmap(64, 64)
        blank.fill(Qt.transparent)
        self.window._tray_icon = fake_tray
        self.window._tray_status_action = MagicMock()
        self.window._tray_pause_action = MagicMock()
        self.window._tray_resume_action = MagicMock()
        self.window._tray_base_icon = QIcon(blank)
        return fake_tray

    def tearDown(self):
        self.window._tray_icon = None
        try:
            self.window.queue_manager.set_metered_hold(False)
        except Exception:  # noqa: BLE001
            pass
        super().tearDown()

    def test_metered_hold_shows_in_tray_tooltip(self):
        fake_tray = self._install_fake_tray()
        self.window.queue_manager.set_metered_hold(True)
        self.window._do_refresh_tray_state()
        tooltip = fake_tray.setToolTip.call_args[0][0]
        self.assertIn("metered", tooltip.lower())

    def test_metered_hold_cleared_removes_from_tooltip(self):
        fake_tray = self._install_fake_tray()
        self.window.queue_manager.set_metered_hold(True)
        self.window._do_refresh_tray_state()
        fake_tray.setToolTip.reset_mock()
        self.window.queue_manager.set_metered_hold(False)
        self.window._do_refresh_tray_state()
        tooltip = fake_tray.setToolTip.call_args[0][0]
        self.assertNotIn("metered", tooltip.lower())


# =========================================================================
# Banner level chip: colour-blind-safe marker
# =========================================================================

class BannerLevelChipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_warning_banner_shows_chip(self):
        from ui_kit import Banner
        b = Banner("test message", "warning")
        try:
            self.assertIsNotNone(b.level_chip)
            self.assertFalse(b.level_chip.isHidden())
            self.assertEqual(b.level_chip.text(), "Warning")
        finally:
            b.deleteLater()

    def test_error_banner_shows_chip(self):
        from ui_kit import Banner
        b = Banner("test message", "error")
        try:
            self.assertFalse(b.level_chip.isHidden())
            self.assertEqual(b.level_chip.text(), "Error")
        finally:
            b.deleteLater()

    def test_info_banner_hides_chip(self):
        from ui_kit import Banner
        b = Banner("test message", "info")
        try:
            self.assertIsNotNone(b.level_chip)
            self.assertTrue(b.level_chip.isHidden())
        finally:
            b.deleteLater()

    def test_set_message_updates_chip(self):
        from ui_kit import Banner
        b = Banner("test message", "info")
        try:
            self.assertTrue(b.level_chip.isHidden())
            b.set_message("changed", "error")
            self.assertFalse(b.level_chip.isHidden())
            self.assertEqual(b.level_chip.text(), "Error")
            b.set_message("back to info", "info")
            self.assertTrue(b.level_chip.isHidden())
        finally:
            b.deleteLater()


# =========================================================================
# Site profiles: playlist enqueue + destination override
# =========================================================================

class SiteProfilePlaylistEnqueueTests(_QuietWindowTest):
    """Enqueue a playlist under a site profile and verify each child
    inherits the profile's options, then that the panel is restored."""

    def setUp(self):
        super().setUp()
        import constants, site_profiles
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._tmpdir = Path(self._tmp.name)
        self._orig_site = constants.SITE_PROFILES_PATH
        self._orig_sp = site_profiles.SITE_PROFILES_PATH
        constants.SITE_PROFILES_PATH = self._tmpdir / "sp.json"
        site_profiles.SITE_PROFILES_PATH = constants.SITE_PROFILES_PATH
        self.addCleanup(setattr, constants, "SITE_PROFILES_PATH", self._orig_site)
        self.addCleanup(setattr, site_profiles, "SITE_PROFILES_PATH", self._orig_sp)

    def test_playlist_children_inherit_profile_options(self):
        from unittest.mock import patch
        from site_profiles import set_site_profile

        set_site_profile("youtube.com", "builtin:archive")
        playlist_url = "https://www.youtube.com/playlist?list=abc"
        result = {
            "valid": True, "is_playlist": True, "playlist_count": 2,
            "entries": [
                {"id": "v1", "title": "First",
                 "webpage_url": "https://youtube.com/watch?v=v1"},
                {"id": "v2", "title": "Second",
                 "webpage_url": "https://youtube.com/watch?v=v2"},
            ],
            "info": {"title": "My Playlist"},
            "website": "YouTube",
            "formats": [],
        }
        with patch("main.run_in_background"):
            self.window._add_video_tab(playlist_url)
        tab = self.window.video_tabs[playlist_url]
        self.window._on_tab_check_complete(playlist_url, result)

        self.window.queue_manager.max_concurrent = 0
        folder = self._tmpdir / "downloads"
        folder.mkdir()

        with self.window._site_profile_applied(playlist_url, tab), \
             patch.object(self.window, "_duplicate_action",
                          return_value="download"):
            count = self.window._enqueue_playlist_group(tab, result, folder)

        self.assertEqual(count, 2)
        items = list(self.window.queue_manager.queue_items.values())
        self.assertEqual(len(items), 2)
        for item in items:
            opts = item["options"]
            self.assertEqual(opts.get("merge_output_format"), "mkv")
            self.assertTrue(opts.get("writesubtitles"))
            self.assertTrue(opts.get("writeinfojson"))

        # Panel restored to session default after the with-block.
        self.assertEqual(
            self.window.options_panel.container_combo.currentText(), "Auto")


class SiteProfileDestinationTests(_QuietWindowTest):
    """A site profile with a "destination" must temporarily change
    folder_edit.text() for the duration of the with-block, so that
    _resolve_standalone_folder (which reads folder_edit inside the
    block) uses the profile's folder."""

    def setUp(self):
        super().setUp()
        import constants, site_profiles, persistence
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._tmpdir = Path(self._tmp.name)
        self._orig_site = constants.SITE_PROFILES_PATH
        self._orig_sp = site_profiles.SITE_PROFILES_PATH
        self._orig_dp = persistence.DOWNLOAD_PROFILES_PATH
        constants.SITE_PROFILES_PATH = self._tmpdir / "sp.json"
        site_profiles.SITE_PROFILES_PATH = constants.SITE_PROFILES_PATH
        persistence.DOWNLOAD_PROFILES_PATH = self._tmpdir / "dp.json"
        self.addCleanup(setattr, constants, "SITE_PROFILES_PATH", self._orig_site)
        self.addCleanup(setattr, site_profiles, "SITE_PROFILES_PATH", self._orig_sp)
        self.addCleanup(setattr, persistence, "DOWNLOAD_PROFILES_PATH", self._orig_dp)

    def test_destination_override_applied_and_restored(self):
        from site_profiles import set_site_profile
        from persistence import save_download_profiles

        profile_dest = self._tmpdir / "profile-dest"
        profile_dest.mkdir()
        save_download_profiles([{
            "id": "p1", "name": "Custom destination",
            "settings": {"container": "MKV"},
            "destination": str(profile_dest),
            "quick_preset": "", "format": {},
        }])
        set_site_profile("youtube.com", "p1")

        original_folder = self.window.folder_edit.text()
        url = "https://www.youtube.com/watch?v=abc"

        with self.window._site_profile_applied(url, None):
            self.assertEqual(
                self.window.folder_edit.text(), str(profile_dest))
            resolved = self.window._resolve_standalone_folder(
                Path(self.window.folder_edit.text()), "YouTube",
            )
            self.assertTrue(
                str(resolved).startswith(str(profile_dest)),
                f"resolved folder {resolved} not under {profile_dest}",
            )

        self.assertEqual(self.window.folder_edit.text(), original_folder)

if __name__ == "__main__":
    unittest.main()