"""
Main window: sidebar-navigated app shell (Download / Queue / History /
Settings pages), wiring the options panel, per-URL tabs with live
quality/size info and debounced background link-checking, the queue
manager, history, menu bar, and settings import/export.
"""
import os
import sys

# Bootstrap: ensure BOTH this file's directory (`src/ui/`) and its
# parent (`src/`) are on sys.path before any project-local import.
#
# Why both: main.py mixes three import styles that each need a
# different sys.path root -
#   * `import theme` / `from options_panel import ...`  -> needs src/ui/
#   * `from core.utils import ...` / `from core import *` -> needs src/
#   * `from tools import ...` -> needs src/ui/
#
# When this file is run as `python src/ui/main.py`, Python puts
# `src/ui/` on sys.path[0] but NOT `src/`, so `import core` fails with
# ModuleNotFoundError. Prepending `src/` fixes that. Conversely, running
# as `python -m ui.main` from `src/` puts `src/` on sys.path but NOT
# `src/ui/`, so `import theme` would fail; prepending `src/ui/` fixes
# that case too. Being explicit about both makes the entry point
# launch-mode-agnostic.
#
# Idempotent: the `if ... not in sys.path` guard means importing this
# module twice (e.g. as `__main__` and then as `ui.main`) doesn't
# duplicate the entries.
_HERE = os.path.dirname(os.path.abspath(__file__))
_SRC = os.path.dirname(_HERE)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

if "--native-host" in sys.argv[1:]:
    # Started by the browser extension: speak native messaging on stdin/stdout. Done before the heavy
    # imports below so the browser gets an answer quickly, and no Qt is loaded.
    from core.integration import native_host_main as _native_host_main
    sys.exit(_native_host_main())

if "--serve" in sys.argv[1:]:
    # Started by the native host when the app is closed: the headless service (API + queue), no window, no Qt.
    from core.integration import serve_main as _serve_main
    sys.exit(_serve_main([a for a in sys.argv[1:] if a != "--serve"]))

import time
from pathlib import Path
from typing import Dict, Optional
import datetime
from panels import SimpleFormatPicker, make_level_switch
from panels import run_palette
from tools import AppearanceManager
from core import media as raw_options
# If any CLI flag is present, force offscreen Qt *before* PySide6 is
# imported. Do not raise this check into a function: the platform
# plugin is chosen on the first Qt import, and changing QT_QPA_PLATFORM
# afterwards has no effect.
if __name__ == "__main__" and sys.argv[1:2] and sys.argv[1].startswith("--") and any(a in sys.argv[1:] for a in ("--cli", "--url", "--urls-file", "--dry-run", "--db-check", "--db-rebuild")):
    # Only when the command line STARTS with a flag. A link or file handed over by Windows ("%1") comes first, so a
    # quote inside it that splits into extra arguments can never switch the app into headless mode.
    # Command-line runs never touch Qt: the core works on its own, so exit before PySide6 is imported.
    from core.integration import cli_main
    sys.exit(cli_main([a for a in sys.argv[1:] if a]))

from PySide6.QtCore import QByteArray, Qt, QTimer, QSize, QRect, QLockFile
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QScrollArea,
    QLabel,
    QPushButton,
    QTextEdit,
    QLineEdit,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QTabWidget,
    QMessageBox,
    QCheckBox,
    QComboBox,
    QMenu,
    QListWidget,
    QListWidgetItem,
    QSystemTrayIcon,
    QStyle,
    QFrame,
    QToolButton,
    QDialog,
    QSpinBox,
)
from PySide6.QtGui import (
    QAction, QIcon, QPainter, QColor, QPixmap, QFont,
    QShortcut, QKeySequence,
)

from core.base import repair_lazy_imports
repair_lazy_imports()

from core.base import (
    APP_NAME,
    __version__,
    APP_ICON_PATH,
    LOG_PATH,
    PLAYLIST_DRY_RUN_THRESHOLD,
    QUALITY_PRESETS,
    APP_UPDATE_CHANNELS,
    SPEED_LIMIT_OPTIONS,
    MIN_CONCURRENT_DOWNLOADS,
    MAX_CONCURRENT_DOWNLOADS_CAP,
    RETRY_POLICY_KEYS,
)
from core.base import (
    load_settings,
    save_settings,
    logger,
    backup_config,
    load_ignored_urls,
    save_ignored_urls,
    load_url_rules,
    settings_diff,
)
import kit as ui_kit
import kit as icons
from kit import NavRailDelegate, NavRailList
from kit import FadeStack, install_menu_style
from lists import LinkCard
from core.utils import (
    normalize_url,
    format_size,
    free_disk_bytes,
    space_shortfall,
    run_dependency_checks,
    parse_custom_headers,
)
from tools import run_in_background
from core.base import (
    check_subscription, is_due, load_subscriptions, merge_user_edits, save_subscriptions,
)
from panels import OptionsPanel
from panels import VideoTabWidget
from core.queue_manager import QueueManager
from lists import QueueWidget
from lists import HistoryWidget
from dialogs import AdvancedOptionsDialog
from dialogs import (
    DependencyDialog,
    show_about_dialog,
    show_shortcuts_dialog,
    summarize_dependency_results,
    IgnoredLinksDialog,
    URLPreviewDialog,
    URLRulesDialog,
)
from kit import UrlDropTextEdit, _extract_urls_from_mime
from core.base import tr
from main_parts import DownloaderWindowParts, _NAV_ITEMS, _extract_mdu_scheme_url

_MAX_URL_FILE_BYTES = 8 * 1024 * 1024  # most text an imported links file is allowed to contribute
from core.queue_manager import DownloadJob

try:
    from plyer import notification as plyer_notification
    TOAST_AVAILABLE = True
except ImportError:
    TOAST_AVAILABLE = False


def _find_app_icon_path() -> Optional[Path]:
    """Return the app's icon file, or None if it's missing.

    Tries the exact canonical path (constants.APP_ICON_PATH), then
    falls back to a case-insensitive scan of the assets/ directory,
    so a file named `ICON.ICO` (uppercase extension on a case-
    sensitive Linux filesystem) is found when the intended name is
    `ICON.ico`. Any other `.ico` in the assets folder is also
    accepted, so the user doesn't have to rename their file.

    Returns None when no icon is present - the caller skips
    `setWindowIcon`, which is safe: Qt falls back to its default and
    the app runs unchanged.
    """
    candidate = APP_ICON_PATH
    try:
        if candidate.is_file():
            return candidate
    except OSError:
        return None
    assets_dir = candidate.parent
    try:
        if not assets_dir.is_dir():
            return None
        for entry in assets_dir.iterdir():
            if entry.is_file() and entry.suffix.lower() == ".ico":
                return entry
    except OSError:
        return None
    return None


def _muted(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setProperty("role", "muted")
    lbl.setWordWrap(True)
    return lbl



# Phase 2: window sizing. 1280x820 matches the approved screenshot
# target; 1024x680 is the smaller approved size and the hard minimum.
DEFAULT_WINDOW_SIZE = (1280, 820)
MIN_WINDOW_SIZE = (1024, 680)




def _clone_safe_options(raw: dict) -> dict:
    """Options from a history entry that may be safely replayed. A history file can be imported from elsewhere, so
    only the keys history itself writes are kept, and no post-processor may run a program."""
    from core.base import _HISTORY_SAFE_OPTION_KEYS
    options = {k: v for k, v in raw.items() if k in _HISTORY_SAFE_OPTION_KEYS}
    steps = options.get("postprocessors")
    if steps is not None:
        options["postprocessors"] = [
            step for step in steps if isinstance(step, dict)
            and not str(step.get("key", "")).lower().startswith("exec")
            and "exec_cmd" not in step and "exec_cmd" not in (step.get("args") or {})
        ] if isinstance(steps, list) else []
    return options


class DownloaderWindow(QMainWindow, DownloaderWindowParts):
    def paintEvent(self, event) -> None:  # noqa: N802
        """With a window material the window is translucent and its children are transparent, so nothing
        cleared the pixels of whatever was drawn before (doubled menu text, old pages showing through).
        Clearing the dirty area first leaves the backdrop and fresh children only."""
        if self.testAttribute(Qt.WA_TranslucentBackground):
            painter = QPainter(self)
            painter.setCompositionMode(QPainter.CompositionMode_Source)
            painter.fillRect(event.rect(), Qt.transparent)
            painter.end()
        super().paintEvent(event)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.resize(*self._initial_window_size())
        self.setMinimumSize(*MIN_WINDOW_SIZE)
        self.setAcceptDrops(True)
        # Every child dialog inherits this icon through Qt's default,
        # but setting it on the main window makes the assignment
        # explicit and works even when DownloaderWindow is created
        # outside main() (tests, ui_screenshot.py).
        _window_icon_path = _find_app_icon_path()
        if _window_icon_path is not None:
            self.setWindowIcon(QIcon(str(_window_icon_path)))
        self.settings = load_settings()
        self.dark_mode: bool = self.settings.get("dark_mode", False)
        self.theme_mode: str = self.settings.get("theme_mode", "manual")
        self.appearance = AppearanceManager(self)
        self.appearance.install()

        # PART 2: capture the crash flag *before* main.py marks the new
        # session active, so the "previous session ended unexpectedly"
        # dialog can fire once. The scheduled call below delays the
        # dialog until the window has actually painted.
        from core.base import session_crashed_last_time
        self._previous_crash_timestamp = session_crashed_last_time()

        # Tool-card icon labels, tracked so they can be re-tinted when
        # the theme flips. Populated lazily by _build_tool_card.
        self._tool_card_icons: list = []

        self._url_cache: Dict[str, tuple] = {}
        self._scan_timer = QTimer(self)
        self._scan_timer.setSingleShot(True)
        self._scan_timer.timeout.connect(self._scan_urls)

        self.video_tabs: Dict[str, VideoTabWidget] = {}
        # Phase 3: per-URL card widgets, keyed by URL. The tab is the
        # state holder (check_result, format selection); the card is
        # the visible summary.
        self._link_cards: Dict[str, LinkCard] = {}
        self._selected_url: Optional[str] = None
        # Thumbnail caches. "pending" prevents a double-fetch on the
        # same URL if the user re-checks a link quickly; the completed
        # QPixmaps live in "_cache" so a re-created card can re-render
        # immediately without another network round trip.
        self._thumbnail_cache: Dict[str, QPixmap] = {}
        self._thumbnail_epoch = 0
        self._thumbnail_pending: set = set()

        self._pending_playlist_choices: Dict[str, dict] = {}
        self._pending_history_settings: Dict[str, dict] = {}
        # Set by _check_thumbnail_embed_compatibility when the user
        # picks "skip embed this batch". Cleared at the end of
        # _add_all_to_queue. See that method for the full flow.
        self._skip_embed_this_batch: bool = False
        # L22: sticky "skip all" / "download all anyway" choice for the
        # current Add-to-Queue operation. Reset at the start of
        # _add_all_to_queue so a single-batch decision doesn't leak into
        # the next one.
        self._bulk_duplicate_choice: Optional[str] = None
        self._checking_count = 0
        self._pending_quality_preset: Optional[str] = None

        self._aria2c_missing_warned = False

        self._last_seen_clipboard = ""
        self._clipboard_timer = QTimer(self)
        self._clipboard_timer.timeout.connect(self._poll_clipboard)

        self._watch_folder_seen: Dict[str, float] = {}
        self._watch_folder_timer = QTimer(self)
        self._watch_folder_timer.timeout.connect(self._poll_watch_folder)

        self._ignored_urls: set = set(load_ignored_urls())
        self._url_rules = load_url_rules()

        self._theme_sync_timer = QTimer(self)
        self._theme_sync_timer.timeout.connect(self._sync_theme_with_system)

        # Subscriptions: channels/playlists watched for new uploads. One is
        # checked at a time; the first check runs shortly after startup.
        self.subscriptions = load_subscriptions()
        self._sub_check_running = False
        self._sub_auto_queue = None          # (subscription id, deadline) while waiting on link checks
        self._sub_timer = QTimer(self)
        self._sub_timer.setInterval(10 * 60 * 1000)
        self._sub_timer.timeout.connect(self._check_due_subscriptions)
        self._sub_timer.start()
        QTimer.singleShot(45_000, self._check_due_subscriptions)
        # Fill in length / type for older history so the library filters work.
        QTimer.singleShot(20_000, lambda: self.history_widget.scan_library_facts())

        # L18: coalesce tray-state rebuilds. During a burst of
        # completions, item_changed/summary_changed fire dozens of
        # times per second; each rebuild re-lists the whole queue and
        # regenerates the badge pixmap. A single-shot 200ms timer
        # collapses the storm into one rebuild at the end.
        self._tray_refresh_timer = QTimer(self)
        self._tray_refresh_timer.setSingleShot(True)
        self._tray_refresh_timer.setInterval(200)
        self._tray_refresh_timer.timeout.connect(self._do_refresh_tray_state)

        from tools import QueueManagerAdapter, init_scheduler
        self._qt_scheduler = init_scheduler(self)
        self._core_queue_manager = QueueManager(scheduler=self._qt_scheduler)
        self.queue_manager = QueueManagerAdapter(self._core_queue_manager, self)
        # Set on the core manager: the adapter only forwards reads, so a provider assigned to it never reached the queue.
        self._core_queue_manager.verification_rules_provider = self._verification_rules
        self._core_queue_manager.scan_rules_provider = self._scan_rules
        from core.base import load_history as _load_history
        self._core_queue_manager.history_provider = _load_history
        self._core_queue_manager.guard_settings_provider = self._guard_settings
        self._core_queue_manager.duplicate_skipped.connect(self._on_duplicate_skipped)
        from core import torrent as _torrent
        _torrent.hub().scan_rules_provider = self._scan_rules
        self.queue_manager.set_post_download_command_provider(
            lambda: self.settings.get("post_download_command", "")
        )
        self.queue_manager.log.connect(self.log)
        self.queue_manager.notify.connect(self._show_notification)
        # Surface the "whole queue is held" state everywhere it matters:
        # a persistent banner on the Download page so a fresh user
        # understands why their new link isn't starting, the status-bar
        # text, and the tray tooltip / Resume-All enablement. See
        # _on_queue_paused_changed for what each of those does.
        self.queue_manager.queue_paused_changed.connect(self._on_queue_paused_changed)
        # Item 44: low-disk warnings get an actionable toast / banner
        # (see _on_storage_warning) in addition to the generic notify
        # the manager already emits.
        self.queue_manager.storage_warning.connect(self._on_storage_warning)
        # Phase 6: toasts + banners. The toast manager is created here
        # so it exists before any notification can fire; banners are
        # created on demand once _build_download_page has made the host.
        self._toasts = ui_kit.ToastManager(self)
        self._banners: Dict[str, ui_kit.Banner] = {}
        self._failed_check_urls: set = set()
        self._tray_icon = None
        self._tray_status_action = None
        self._force_exit = False

        self.options_panel = OptionsPanel()
        self.options_panel.retry_policy_changed.connect(self.queue_manager.set_retry_policy)
        self.options_panel.quality_options_changed.connect(self._refresh_all_quality_options)
        self.options_panel.apply_preferred_quality_requested.connect(self._apply_preferred_quality_to_all)
        self.options_panel.quality_preset_applied.connect(self._apply_quality_preset_to_all)

        # Item 43: metered-connection detection state. Initialized to
        # None here (rather than alongside _setup_metered_detection
        # later in __init__) so the Settings → Automation page built
        # by _build_ui below can query it while constructing the
        # "Pause on metered" checkbox. The checkbox is created
        # disabled; _setup_metered_detection re-enables it if the
        # platform backend turns out to support the Metered feature.
        self._qnetinfo = None
        # Phase 2: update actions must be built before _build_menu, since
        # _build_update_menu now just adds the pre-built QAction objects.
        self._build_update_actions()
        self._build_menu()
        self._build_ui()
        # Phase 7: window-level shortcuts. Installed after _build_ui
        # because some handlers reference widgets that only exist once
        # the pages are built (add_all_btn, url_text, queue_widget, etc).
        self._install_shortcuts()
        self.queue_manager.history_entry.connect(self.history_widget.add_entry)
        if hasattr(self, "torrents_page"):
            self.torrents_page.history_entry.connect(self._add_torrent_history)
            self.torrents_page.show_in_history.connect(self._show_torrent_in_history)
        self.queue_manager.file_relocated.connect(self.history_widget.relocate_file)
        self.queue_manager.set_post_download_rules_provider(
            lambda: self.settings.get("post_download_rules", [])
        )
        self._setup_tray()
        self.options_panel.apply_settings(self.settings)
        self.queue_manager.set_retry_policy(self.options_panel.retry_policy())
        selected_profile_id = self.settings.get("download_profile_id", "")
        if selected_profile_id:
            self._apply_download_profile(selected_profile_id)
        self.media_type_combo.setCurrentIndex(self.media_type_combo.findData(self.options_panel.media_type()))
        self.queue_widget.concurrency_spin.setValue(
            self.settings.get("max_concurrent_downloads", 2)
        )

        # ------------------------------------------------------------------
        # H15: restore the speed limit + per-site cap.
        # ------------------------------------------------------------------
        if hasattr(self.queue_widget, "speed_limit_combo"):
            self.queue_widget.speed_limit_combo.setCurrentText(
                self.settings.get("speed_limit", SPEED_LIMIT_OPTIONS[0])
            )
        if hasattr(self.queue_widget, "custom_speed_edit"):
            self.queue_widget.custom_speed_edit.setText(
                self.settings.get("custom_speed", "")
            )
        # Give QueueManager a live view of the speed limit so
        # _start_worker can read it at start-time rather than relying
        # on whatever value was current when the item was enqueued.
        # Bound method, not a lambda: the QueueWidget lives as long as
        # the window, and a bound-method reference is what
        # _speed_limit_provider expects.
        self.queue_manager.set_speed_limit_provider(self._current_speed_limit)
        # Phase 5 item 8: separate handler for queue-complete so it can
        # start the countdown / execute the configured action without
        # contending with notify.
        self.queue_manager.queue_complete.connect(self._on_queue_complete)
        # Phase 7 item 11: route webhook events to a background POST.
        self.queue_manager.webhook_event.connect(self._on_webhook_event)
        # Phase 5 item 8: timer for the completion-action countdown.
        # Single-shot per second, restarted on each tick while active.
        self._completion_action_timer = QTimer(self)
        self._completion_action_timer.setInterval(1000)
        self._completion_action_timer.timeout.connect(self._tick_completion_action)
        self._completion_action_remaining = 0
        self._completion_action_kind = ""
        # Item 8: give QueueManager a live view of the user's stall
        # timeout. Read on every stall-check tick, so a change takes
        # effect within 30 s without needing a restart.
        self.queue_manager.set_stall_timeout_provider(
            self.options_panel.stall_timeout_seconds
        )
        # #17: per-site request-delay provider, mirroring the
        # speed-limit provider wired a few lines above. Returns
        # (min_ms, max_ms) for the URL when a per-site override
        # exists in settings.
        self.queue_manager.set_request_delay_provider(
            self._current_per_site_request_delay
        )
        per_domain_cap = int(self.settings.get("max_concurrent_per_domain", 2) or 2)
        self.queue_widget.per_domain_spin.setValue(per_domain_cap)
        self.queue_manager.set_max_concurrent_per_domain(per_domain_cap)
        # load_scheduled_start commits the value to the manager
        # unconditionally (unlike the edit's own editingFinished, which
        # filters invalid text) so a malformed persisted value fires
        # the manager's one-time "invalid schedule" notification. The
        # restore_schedule_target call then overrides the pin with the
        # persisted one - see QueueWidget.load_scheduled_start and
        # QueueManager.restore_schedule_target for why both are needed.
        self.queue_widget.load_scheduled_start(self.settings.get("scheduled_start", ""))
        self.queue_manager.restore_schedule_target(self.settings.get("scheduled_start_at", ""))
        self.queue_manager.load_queue_settings()
        self.queue_widget.notify_on_complete_check.setChecked(self.settings.get("notify_on_complete", True))
        self.queue_widget.notify_all_done_check.setChecked(self.settings.get("notify_only_when_all_done", False))

        self.clipboard_monitor_check.setChecked(self.settings.get("clipboard_monitor", False))
        self.private_mode_check.setChecked(self.settings.get("private_mode", False))
        # PART 2: keep the top-bar chip + wipe button in sync with the
        # private-mode checkbox.
        if hasattr(self, "_private_session_chip"):
            self.private_mode_check.toggled.connect(
                self._private_session_chip.setVisible,
            )
            self.private_mode_check.toggled.connect(
                self._wipe_session_btn.setVisible,
            )
            self._private_session_chip.setVisible(self.private_mode_check.isChecked())
            self._wipe_session_btn.setVisible(self.private_mode_check.isChecked())
        self.watch_folder_edit.setText(self.settings.get("watch_folder_path", ""))
        self.watch_folder_check.setChecked(self.settings.get("watch_folder_enabled", False))
        # Item 43: metered-connection detection. `_qnetinfo` was
        # initialized to None earlier in __init__ (before _build_ui,
        # which constructs the Settings → Automation checkbox).
        # _setup_metered_detection populates it (and enables the
        # checkbox) when the platform backend supports Metered, or
        # leaves both at their "unsupported" state otherwise.
        #
        # Do NOT reassign `self._qnetinfo = None` here — that would
        # clobber whatever _setup_metered_detection just detected and
        # leave the checkbox permanently disabled.
        self._setup_metered_detection()
        if hasattr(self, "pause_on_metered_check"):
            self.pause_on_metered_check.blockSignals(True)
            self.pause_on_metered_check.setChecked(
                self.settings.get("pause_on_metered", False)
            )
            self.pause_on_metered_check.blockSignals(False)
        # Items 51, 52: new settings live on widgets created during
        # _build_ui, which has already run by this point.
        if hasattr(self, "categorize_enabled_check"):
            self.categorize_enabled_check.setChecked(
                self.settings.get("categorize_enabled", False),
            )
            from core.base import DEFAULT_CATEGORY_FOLDERS
            for cat_key, edit in self._category_folder_edits.items():
                edit.setText(
                    self.settings.get(
                        f"category_folder_{cat_key}",
                        DEFAULT_CATEGORY_FOLDERS.get(cat_key, cat_key.capitalize()),
                    ),
                )
        if hasattr(self, "_aux_subfolder_checks"):
            for aux_key, check in self._aux_subfolder_checks.items():
                check.setChecked(
                    self.settings.get(f"aux_subfolder_{aux_key}", False),
                )

        self.follow_system_check.setChecked(self.theme_mode == "system")
        self._apply_theme(self.dark_mode)
        if self.theme_mode == "system":
            self._sync_theme_with_system()

        self._auto_update_check_enabled = self.settings.get("auto_check_ytdlp_updates", True)

        self._autosave_timer = QTimer(self)
        self._autosave_timer.timeout.connect(self._auto_save)
        self._autosave_timer.start(30000)

        self._restore_window_state()
        QTimer.singleShot(150, self._startup_dependency_check)
        QTimer.singleShot(300, self._check_saved_queue_state)
        QTimer.singleShot(2000, self._maybe_auto_check_ytdlp_update)
        QTimer.singleShot(2500, self._maybe_auto_check_app_update)
        # PART 2: crash recovery report. Runs last so the queue-restore
        # prompt (fired by _check_saved_queue_state at 300ms) has already
        # had a chance to show. Deferred to allow any dialog above to
        # stack properly.
        if self._previous_crash_timestamp is not None:
            QTimer.singleShot(400, self._show_crash_recovery_report)

    # ------------------------------------------------------------------
    # Keyboard paths (Phase 7)
    # ------------------------------------------------------------------

    def _install_shortcuts(self) -> None:
        """Window-level shortcuts for the app's primary actions, so a
        user can reach everything without a mouse. Registered on the
        window (not on the menus) so they work regardless of which
        child widget has focus."""
        QShortcut(QKeySequence("Ctrl+N"), self, self._focus_url_box)
        QShortcut(QKeySequence("Ctrl+D"), self, self._focus_download_button)
        QShortcut(QKeySequence("Ctrl+F"), self, self._focus_page_filter)
        QShortcut(QKeySequence("Ctrl+K"), self, self._open_command_palette)
        QShortcut(QKeySequence("F1"), self, lambda: show_shortcuts_dialog(self))
        QShortcut(QKeySequence("Escape"), self, self._escape_current_page)

        for index, (name, _icon, _label) in enumerate(_NAV_ITEMS, start=1):
            QShortcut(
                QKeySequence(f"Ctrl+{index}"), self,
                lambda n=name: self._show_page(n),
            )

    def _focus_url_box(self) -> None:
        self._show_page("download")
        self.url_text.setFocus()

    def _focus_download_button(self) -> None:
        self._show_page("download")
        if self.add_all_btn.isEnabled():
            self.add_all_btn.setFocus()

    def _focus_page_filter(self) -> None:
        current = self.pages.currentIndex()
        if current == self._nav_rows["queue"]:
            self.queue_widget.filter_edit.setFocus()
            self.queue_widget.filter_edit.selectAll()
        elif current == self._nav_rows["history"]:
            self.history_widget.search_edit.setFocus()
            self.history_widget.search_edit.selectAll()

    def _escape_current_page(self) -> None:
        """Progressive 'back out': each press undoes one level of the
        current page's state (filter -> selection -> nothing)."""
        current = self.pages.currentIndex()
        if current == self._nav_rows["queue"]:
            if self.queue_widget.filter_edit.text():
                self.queue_widget.filter_edit.clear()
                return
        if current == self._nav_rows["history"]:
            if self.history_widget.search_edit.text():
                self.history_widget.search_edit.clear()
                return
        if current == self._nav_rows["download"]:
            if self._selected_url is not None:
                self._selected_url = None
                self._on_selection_changed()
                return
    # ------------------------------------------------------------------
    # Window memory and drop-anywhere
    # ------------------------------------------------------------------

    def _current_page_name(self) -> str:
        row = self.nav_list.currentRow() if hasattr(self, "nav_list") else -1
        for name, index in getattr(self, "_nav_rows", {}).items():
            if index == row:
                return name
        return "download"

    def _restore_window_state(self) -> None:
        """Re-apply the saved size/position and last page. Qt's
        restoreGeometry moves a window that was on a now-missing monitor
        back onto a visible screen; anything malformed is ignored."""
        try:
            text = self.settings.get("window_geometry") or ""
            if text:
                data = QByteArray.fromBase64(text.encode("ascii"))
                if self.restoreGeometry(data):
                    self.resize(
                        max(self.width(), MIN_WINDOW_SIZE[0]),
                        max(self.height(), MIN_WINDOW_SIZE[1]),
                    )
            page = self.settings.get("last_page")
            if page in self._nav_rows:
                self._show_page(page)
        except Exception as error:  # noqa: BLE001
            logger.warning(f"Could not restore window state: {error}")

    def dragEnterEvent(self, event) -> None:
        mime = event.mimeData()
        if mime.hasUrls() or mime.hasText():
            event.acceptProposedAction()
            self.statusBar().showMessage(tr("Drop to add links", "MainWindow"))
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        mime = event.mimeData()
        if mime.hasUrls() or mime.hasText():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dragLeaveEvent(self, event) -> None:
        self.statusBar().clearMessage()
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        """Links, text or .txt files dropped anywhere on the window go
        into the URL box and the Download page opens."""
        self.statusBar().clearMessage()
        urls = _extract_urls_from_mime(event.mimeData())
        if not urls:
            self._toast(tr("No links found in what you dropped.", "MainWindow"), "warning")
            event.acceptProposedAction()
            return
        event.acceptProposedAction()
        added = self.url_text.add_urls(urls)
        self._show_page("download")
        if added:
            self._toast(tr("Added {n} link(s).", "MainWindow").format(n=added))
        else:
            self._toast(tr("Those links are already in the box.", "MainWindow"))

    # ------------------------------------------------------------------
    # Window sizing
    # ------------------------------------------------------------------

    def _initial_window_size(self) -> tuple:
        """Largest sensible default that still fits the current screen."""
        screen = QApplication.primaryScreen()
        if screen is None:
            return DEFAULT_WINDOW_SIZE
        available = screen.availableGeometry()
        width = min(DEFAULT_WINDOW_SIZE[0], int(available.width() * 0.9))
        height = min(DEFAULT_WINDOW_SIZE[1], int(available.height() * 0.9))
        return max(width, MIN_WINDOW_SIZE[0]), max(height, MIN_WINDOW_SIZE[1])

    # ------------------------------------------------------------------
    # Menu bar
    # ------------------------------------------------------------------

    def _build_menu(self) -> None:
        """Phase 2: trimmed from 5 menus / ~25 items to 2 menus / 6 items."""
        menubar = self.menuBar()

        file_menu = menubar.addMenu(tr("&File", "MenuBar"))
        file_menu.addAction(QAction(
            tr("Import URLs...", "MenuBar"), self,
            shortcut="Ctrl+O", triggered=self._import_urls,
        ))
        file_menu.addAction(QAction(
            tr("Export URLs...", "MenuBar"), self,
            shortcut="Ctrl+S", triggered=self._export_urls,
        ))
        file_menu.addAction(QAction(
            tr("Make this my default download manager...", "MenuBar"), self,
            triggered=self._open_default_setup,
        ))
        file_menu.addAction(QAction(
            tr("Send from phone...", "MenuBar"), self,
            triggered=self._open_pairing,
        ))
        file_menu.addAction(QAction(
            tr("Hotkey to add the copied link...", "MenuBar"), self,
            triggered=self._configure_hotkey,
        ))
        file_menu.addAction(QAction(
            tr("Privacy and statistics...", "MenuBar"), self,
            triggered=self._open_privacy,
        ))
        file_menu.addSeparator()
        # Item 48: job-file export/import. Distinct from "Export URLs"
        # because it carries the full options snapshot for
        # reproducibility, and from "Export Settings" (in Settings) -
        # a job file is the *inputs* to a batch, not the app config.
        file_menu.addAction(QAction(
            tr("Export job file...", "MenuBar"), self,
            triggered=self._export_job_file,
        ))
        file_menu.addAction(QAction(
            tr("Import job file...", "MenuBar"), self,
            triggered=self._import_job_file,
        ))
        file_menu.addSeparator()
        file_menu.addAction(QAction(
            tr("Site profiles...", "MenuBar"), self,
            triggered=self._open_site_profiles_dialog,
        ))
        file_menu.addAction(QAction(
            tr("Site rules...", "MenuBar"), self,
            triggered=self._open_site_rules_dialog,
        ))
        file_menu.addSeparator()
        # Phase 7 item 13: comprehensive export/import. Distinct from
        # "Export URLs" (URLs only) and "Export job file" (URLs +
        # per-download options) - this is the full user state, including
        # profiles, rules, and site defaults, with secrets stripped.
        file_menu.addAction(QAction(
            tr("Export everything...", "MenuBar"), self,
            triggered=self._export_everything,
        ))
        file_menu.addAction(QAction(
            tr("Import everything...", "MenuBar"), self,
            triggered=self._import_everything,
        ))
        file_menu.addSeparator()
        file_menu.addAction(QAction(
            tr("Clean Up Partial Files...", "MenuBar"), self,
            triggered=self._cleanup_orphaned_partials,
        ))
        # PART 2: redacted diagnostic bundle for bug reports.
        file_menu.addAction(QAction(
            tr("Export diagnostic bundle...", "MenuBar"), self,
            triggered=self._export_diagnostic_bundle,
        ))

        file_menu.addAction(QAction(
            tr("Audio Processing...", "MenuBar"), self,
            triggered=self._open_audio_processing,
        ))

        file_menu.addAction(QAction(
            tr("Video Processing...", "MenuBar"), self,
            triggered=self._open_video_processing,
        ))

        file_menu.addSeparator()
        file_menu.addAction(QAction(
            tr("Exit", "MenuBar"), self,
            shortcut="Ctrl+Q", triggered=self._exit_application,
        ))

        help_menu = menubar.addMenu(tr("&Help", "MenuBar"))
        help_menu.addAction(QAction(
            tr("Keyboard Shortcuts", "MenuBar"), self,
            triggered=lambda: show_shortcuts_dialog(self),
        ))
        help_menu.addSeparator()
        help_menu.addAction(QAction(
            tr("About", "MenuBar"), self,
            triggered=lambda: show_about_dialog(self),
        ))
        self._build_update_menu(help_menu)

        QShortcut(QKeySequence("F5"), self, self._manual_dependency_check)

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_sidebar())

        content_column = QWidget()
        content_layout = QVBoxLayout(content_column)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        content_layout.addWidget(self._build_top_bar())

        self.pages = FadeStack()
        content_layout.addWidget(self.pages, 1)
        root.addWidget(content_column, 1)

        page_builders = {
            "download": self._build_download_page,
            "queue":    self._build_queue_page,
            "torrents": self._build_torrents_page,
            "history":  self._build_history_page,
            "tools":    self._build_tools_page,
            "settings": self._build_settings_page,
        }
        for name, _icon_name, _label in _NAV_ITEMS:
            self.pages.addWidget(page_builders[name]())

        self.nav_list.currentRowChanged.connect(self.pages.setCurrentIndex)
        self._show_page("download")

        self._build_status_bar()

    def _build_sidebar(self) -> QWidget:
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(200)
        v = QVBoxLayout(sidebar)
        v.setContentsMargins(10, 16, 10, 12)
        v.setSpacing(4)

        brand = QLabel(APP_NAME)
        brand.setProperty("role", "title")
        brand.setWordWrap(True)
        v.addWidget(brand)
        v.addSpacing(10)

        self.nav_list = NavRailList()
        self.nav_list.setObjectName("navList")
        self.nav_list.setFrameShape(QListWidget.NoFrame)
        self.nav_list.setIconSize(QSize(18, 18))

        self._nav_delegate = NavRailDelegate(self.nav_list)
        self.nav_list.setItemDelegate(self._nav_delegate)

        self._nav_rows = {}
        for row, (name, icon_name, label) in enumerate(_NAV_ITEMS):
            item = QListWidgetItem(tr(label, "MainWindow"))
            item.setData(Qt.UserRole, name)
            item.setData(Qt.UserRole + 1, icon_name)
            self.nav_list.addItem(item)
            self._nav_rows[name] = row

        v.addWidget(self.nav_list, 1)

        self._refresh_nav_icons()
        ui_kit.theme_changed().connect(self._refresh_nav_icons)
        ui_kit.theme_changed().connect(self._refresh_tool_card_icons)
        return sidebar

    def _add_torrent_history(self, entry: dict) -> None:
        """A finished torrent goes to History once (same name and folder is not added twice)."""
        for old in self.history_widget.history:
            if old.get("format") == "Torrent" and old.get("title") == entry.get("title") and old.get("folder") == entry.get("folder"):
                return
        self.history_widget.add_entry(entry)

    def _show_torrent_in_history(self, name: str) -> None:
        self._show_page("history")
        self.history_widget.search_edit.setText(name)

    def _show_page(self, name: str) -> None:
        row = self._nav_rows.get(name)
        if row is not None:
            self.nav_list.setCurrentRow(row)

    def _refresh_nav_icons(self, *_args) -> None:
        palette = ui_kit.palette()
        for row in range(self.nav_list.count()):
            item = self.nav_list.item(row)
            icon_name = item.data(Qt.UserRole + 1)
            icon = QIcon()
            icon.addPixmap(
                icons.pixmap(icon_name, palette["muted"], 18, 2),
                QIcon.Normal, QIcon.Off,
            )
            icon.addPixmap(
                icons.pixmap(icon_name, palette["on_container"], 18, 2, filled=True),
                QIcon.Selected, QIcon.Off,
            )
            item.setIcon(icon)
        self._nav_delegate.set_colors(palette["accent"], palette["accent_fg"])
        self.nav_list.viewport().update()

    def _refresh_tool_card_icons(self, *_args) -> None:
        """Re-tint the Tools page card-header icons for the current theme."""
        if not self._tool_card_icons:
            return
        palette = ui_kit.palette()
        for label, icon_name in self._tool_card_icons:
            label.setPixmap(icons.pixmap(icon_name, palette["accent"], 22, 2))

    def _refresh_nav_badge(self) -> None:
        counts = self.queue_manager.summary_counts()
        badge = counts["active"] + counts["queued"]
        self._nav_delegate.set_badge(self._nav_rows["queue"], badge)
        torrents = self._torrent_activity()
        self._nav_delegate.set_badge(self._nav_rows["torrents"], torrents["active"] + torrents["queued"])
        self.nav_list.viewport().update()

    def _build_top_bar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("topBar")
        bar.setFixedHeight(max(48, self.fontMetrics().height() + 22))

        layout = QHBoxLayout(bar)
        layout.setContentsMargins(16, 6, 16, 6)
        layout.setSpacing(8)

        self.topbar_context_label = QLabel("")
        self.topbar_context_label.setProperty("role", "subtitle")
        layout.addWidget(self.topbar_context_label)

        # PART 2: private-session indicator. Visible only when the
        # download page's "Private download" checkbox is on. Provides
        # a one-click "wipe this session" action that clears the
        # developer log box and empties the URL box — the two
        # session-scoped stores that can carry private titles/paths.
        self._private_session_chip = QLabel(
            tr("\U0001f512 Private session", "MainWindow"),
        )
        self._private_session_chip.setProperty("role", "chip")
        self._private_session_chip.setToolTip(tr(
            "New downloads will save to a hidden folder and skip history / stats.",
            "MainWindow",
        ))
        self._private_session_chip.setVisible(False)
        layout.addWidget(self._private_session_chip)

        self._wipe_session_btn = QPushButton(
            tr("Wipe this session", "MainWindow"),
        )
        self._wipe_session_btn.setProperty("variant", "text")
        self._wipe_session_btn.setToolTip(tr(
            "Clear the URL box and the developer log for this session. "
            "History and settings are not touched.",
            "MainWindow",
        ))
        self._wipe_session_btn.clicked.connect(self._wipe_private_session)
        self._wipe_session_btn.setVisible(False)
        layout.addWidget(self._wipe_session_btn)

        layout.addStretch(1)

        self.paste_link_btn = ui_kit.IconPushButton(
            tr("Paste link", "MainWindow"), "clipboard-paste", "tonal",
        )
        self.paste_link_btn.setToolTip(
            tr("Paste the first link from your clipboard", "MainWindow"),
        )
        # Item 6: an icon+label button whose meaning depends on
        # "clipboard" context. The visible label is "Paste link",
        # which a screen reader would read literally; the accessible
        # name spells out that it reads from the system clipboard so
        # a blind user knows where the data comes from.
        self.paste_link_btn.setAccessibleName(
            tr("Paste link from clipboard", "MainWindow"),
        )
        self.paste_link_btn.clicked.connect(self._paste_link_from_clipboard)
        layout.addWidget(self.paste_link_btn)

        return bar

    def _paste_link_from_clipboard(self) -> None:
        try:
            text = QApplication.clipboard().text()
        except Exception:  # noqa: BLE001
            text = ""
        if not text.strip():
            self._toast(tr("Clipboard is empty.", "MainWindow"), "info")
            return
        candidates = self._extract_url_candidates(text)
        accepted = [url for url in candidates if self._url_allowed(url)]
        if not accepted:
            self._toast(tr("No links found in the clipboard.", "MainWindow"), "info")
            return
        for url in accepted:
            self._insert_url_line(url)
        self._show_page("download")
        self.url_text.setFocus()
        self._toast(
            tr("Pasted {count} link(s) from the clipboard.", "MainWindow")
                .format(count=len(accepted)),
            "success",
        )

    def _page_header(self, text: str) -> QLabel:
        header = QLabel(text)
        header.setProperty("role", "header")
        return header

    # ------------------------------------------------------------------
    # Download page (Phase 3)
    # ------------------------------------------------------------------

    def _build_download_page(self) -> QWidget:
        """Download page: scroll area with the flow content, plus a
        sticky bar pinned to the bottom holding the primary action so
        it never scrolls off screen."""
        page = QWidget()
        page.setObjectName("pageRoot")
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)

        inner = QWidget()
        inner.setObjectName("pageRoot")
        scroll.setWidget(inner)

        layout = QVBoxLayout(inner)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        layout.addWidget(self._page_header(tr("Download", "MainWindow")))

        # Phase 6: dynamic banner host. Missing-tool, network-failure,
        # and folder problems appear here, above the URL box, where the
        # user sees them without a modal stealing focus. Widget is kept
        # empty until a banner is added, so it takes no vertical space
        # in the common case.
        self._banner_host_widget = QWidget()
        self._banner_host = QVBoxLayout(self._banner_host_widget)
        self._banner_host.setContentsMargins(0, 0, 0, 0)
        self._banner_host.setSpacing(6)
        layout.addWidget(self._banner_host_widget)

        layout.addWidget(self._build_url_box())

        choice_row = QHBoxLayout()
        self._download_as_label = QLabel(tr("Download as", "MainWindow"))
        choice_row.addWidget(self._download_as_label)
        self.media_type_combo = QComboBox()
        self.media_type_combo.addItem(tr("Video", "MainWindow"), "video")
        self.media_type_combo.addItem(tr("Audio only", "MainWindow"), "audio")
        self.media_type_combo.currentIndexChanged.connect(self._on_media_type_choice_changed)
        self.media_type_combo.setAccessibleName(
            tr("Download as", "MainWindow"),
        )
        choice_row.addWidget(self.media_type_combo)

        choice_row.addSpacing(12)
        self._profile_label = QLabel(tr("Profile", "MainWindow"))
        choice_row.addWidget(self._profile_label)
        self.download_preset_combo = QComboBox()
        self.download_preset_combo.addItem(tr("Recommended", "MainWindow"), "")
        for preset in QUALITY_PRESETS:
            self.download_preset_combo.addItem(preset, preset)
        self._refresh_download_profile_combo()
        self.download_preset_combo.currentIndexChanged.connect(self._on_download_preset_changed)
        self.download_preset_combo.setAccessibleName(
            tr("Download profile", "MainWindow"),
        )
        choice_row.addWidget(self.download_preset_combo, 1)
        save_profile_btn = QPushButton(tr("Save profile...", "MainWindow"))
        save_profile_btn.setProperty("variant", "text")
        save_profile_btn.clicked.connect(self._save_download_profile)
        choice_row.addWidget(save_profile_btn)
        manage_profiles_btn = QPushButton(tr("Manage", "MainWindow"))
        manage_profiles_btn.setProperty("variant", "text")
        manage_profiles_btn.clicked.connect(self._manage_download_profiles)
        choice_row.addWidget(manage_profiles_btn)
        # Item 50: set the currently-selected profile as the default for
        # the selected link's host. Visible only when one card is
        # selected (see _on_selection_changed) so it's not a dead
        # control in the empty state.
        self.set_site_default_btn = QPushButton(tr("Default for site", "MainWindow"))
        self.set_site_default_btn.setProperty("variant", "text")
        self.set_site_default_btn.setToolTip(tr(
            "Save the current profile as the default for this link's host. "
            "It's applied automatically when queuing other links from that site.",
            "MainWindow",
        ))
        self.set_site_default_btn.clicked.connect(self._set_site_default_for_selected)
        self.set_site_default_btn.setVisible(False)
        choice_row.addWidget(self.set_site_default_btn)
        choice_row.addStretch(1)
        self.level_switch = make_level_switch(self.settings.get("ui_level"))
        self.level_switch.valueChanged.connect(self._on_ui_level_changed)
        choice_row.addWidget(self.level_switch)
        layout.addLayout(choice_row)

        # ---- Phase 3: link cards -----------------------------------
        self._link_cards_frame = QFrame()
        self._link_cards_frame.setObjectName("linkCardsFrame")
        self._link_cards_frame.setFrameShape(QFrame.NoFrame)
        self._link_cards_frame.setVisible(False)
        self._link_cards_layout = QVBoxLayout(self._link_cards_frame)
        self._link_cards_layout.setContentsMargins(0, 0, 0, 0)
        self._link_cards_layout.setSpacing(8)
        layout.addWidget(self._link_cards_frame)

        # ---- Phase 3: shared format controls -----------------------
        format_row = QHBoxLayout()
        self._format_summary_label = _muted(tr("Add a link to choose its format", "MainWindow"))
        format_row.addWidget(self._format_summary_label, 1)
        self.apply_to_all_btn = QPushButton(tr("Apply to all", "MainWindow"))
        self.apply_to_all_btn.setProperty("variant", "text")
        self.apply_to_all_btn.setVisible(False)
        self.apply_to_all_btn.clicked.connect(self._apply_selected_format_to_all)
        format_row.addWidget(self.apply_to_all_btn)
        advanced_options_btn = QPushButton(tr("Advanced options...", "MainWindow"))
        advanced_options_btn.setProperty("variant", "text")
        advanced_options_btn.clicked.connect(self._open_advanced_options)
        format_row.addWidget(advanced_options_btn)
        self.simple_picker = SimpleFormatPicker()
        self.simple_picker.qualityChanged.connect(self._on_simple_quality)
        self.simple_picker.containerChanged.connect(self._on_simple_container)
        layout.addWidget(self.simple_picker)
        layout.addLayout(format_row)
        self._advanced_only_widgets = [
            self._profile_label, self.download_preset_combo, save_profile_btn,
            manage_profiles_btn, advanced_options_btn, self._format_summary_label,
        ]
        self._simple_syncing = False
        self._file_mode = False
        # Everything that only makes sense for video and audio; hidden while every link is a plain file.
        self._media_only_widgets = [
            self._download_as_label, self.media_type_combo, self._profile_label, self.download_preset_combo,
            save_profile_btn, manage_profiles_btn, self.set_site_default_btn, self.simple_picker,
            self.apply_to_all_btn, advanced_options_btn,
        ]
        self._apply_ui_level(self.settings.get("ui_level"))
        self._recent_commands = []
        raw_options.set_active(self.settings.get("raw_ydl_options", ""))
        layout.addWidget(self._build_folder_box())
        layout.addStretch(1)

        page_layout.addWidget(scroll, 1)

        # ---- Phase 3: sticky download bar ---------------------------
        sticky = QFrame()
        sticky.setObjectName("downloadStickyBar")
        sticky_layout = QHBoxLayout(sticky)
        sticky_layout.setContentsMargins(18, 10, 18, 10)
        sticky_layout.setSpacing(10)

        self.private_mode_check = QCheckBox(tr("Private download", "MainWindow"))
        self.private_mode_check.setToolTip(
            tr(
                "Saves to a hidden folder and excludes this download from history and statistics.",
                "MainWindow",
            )
        )
        sticky_layout.addWidget(self.private_mode_check)

        self._sticky_summary = QLabel("")
        self._sticky_summary.setProperty("role", "muted")
        sticky_layout.addWidget(self._sticky_summary)

        sticky_layout.addStretch(1)

        self.add_all_btn = ui_kit.IconPushButton(
            tr("Download", "MainWindow"), "download", "accent",
        )
        self.add_all_btn.setEnabled(False)
        self.add_all_btn.clicked.connect(self._add_all_to_queue)
        sticky_layout.addWidget(self.add_all_btn)

        page_layout.addWidget(sticky)

        return page

    def _build_url_box(self) -> QGroupBox:
        box = QGroupBox(tr("Add links", "MainWindow"))
        box.setObjectName("addBox")
        v = QVBoxLayout(box)

        self.url_text = UrlDropTextEdit()
        self.url_text.setFixedHeight(90)
        self.url_text.setPlaceholderText(tr("Paste one or more links, one per line. For a file link you can add its SHA-256 after it to verify the download.", "MainWindow"))
        self.url_text.textChanged.connect(self._schedule_scan)
        self.url_text.setContextMenuPolicy(Qt.CustomContextMenu)
        self.url_text.customContextMenuRequested.connect(self._show_url_context_menu)
        v.addWidget(self.url_text)

        # Phase 3: the three competing buttons (Clean / Preview / Rules)
        # collapse into one labelled overflow menu.
        tools_row = QHBoxLayout()
        self._url_tools_btn = QToolButton()
        self._url_tools_btn.setText(tr("URL tools", "MainWindow"))
        self._url_tools_btn.setPopupMode(QToolButton.InstantPopup)
        tools_menu = QMenu(self._url_tools_btn)
        tools_menu.addAction(tr("Clean URL List", "MainWindow"), self._clean_url_list)
        tools_menu.addAction(tr("Preview / Normalize...", "MainWindow"), self._preview_urls)
        tools_menu.addAction(tr("URL Allow/Block Rules...", "MainWindow"), self._manage_url_rules)
        tools_menu.addSeparator()
        # Phase 5 item 11: build a yt-dlp search expression. The result
        # is a ytsearchN: pseudo-URL that goes into the box like any
        # other link; yt-dlp expands it to a playlist of results.
        tools_menu.addAction(
            tr("Search sites...", "MainWindow"),
            self._open_search_sites_dialog,
        )
        tools_menu.addAction(
            tr("Grab links from a page...", "MainWindow"),
            self._open_site_grabber,
        )
        tools_menu.addSeparator()
        tools_menu.addAction(tr("Clear all links", "MainWindow"), self._clear_urls)
        self._url_tools_btn.setMenu(tools_menu)
        tools_row.addWidget(self._url_tools_btn)
        tools_row.addStretch(1)
        v.addLayout(tools_row)

        v.addWidget(_muted(
            "Paste one or more links, one per line - each is checked automatically. "
            "Drag-and-drop is enabled."
        ))

        self._url_status_label = _muted("")
        v.addWidget(self._url_status_label)
        self._torrent_links_btn = QPushButton("")
        self._torrent_links_btn.setVisible(False)
        self._torrent_links_btn.clicked.connect(self._send_torrent_links)
        v.addWidget(self._torrent_links_btn, 0, Qt.AlignLeft)

        return box

    def _build_folder_box(self) -> QGroupBox:
        box = QGroupBox(tr("Save location", "MainWindow"))
        row = QHBoxLayout(box)

        self.folder_edit = QLineEdit(self.settings.get("folder", str(Path.home() / "Downloads")))
        row.addWidget(self.folder_edit, 1)

        browse_btn = ui_kit.IconPushButton(
            tr("Browse...", "MainWindow"), "folder-open", None,
        )
        browse_btn.clicked.connect(self._browse_folder)
        row.addWidget(browse_btn)

        return box

    def _build_queue_page(self) -> QWidget:
        self.queue_widget = QueueWidget(self.queue_manager, lambda: self.dark_mode)
        self.queue_widget.open_folder_requested.connect(self._open_save_folder)
        self.queue_widget.fix_action_requested.connect(self._on_fix_action)
        # Item 47: report export from the Queue page's More menu.
        self.queue_widget.report_export_requested.connect(
            self._export_queue_report,
        )
        # Phase 4: let queue cards reuse the same thumbnail cache the
        # Download page populates - a video whose card has a thumbnail on
        # the Download page gets the same image in the queue.
        self.queue_widget.thumbnail_provider = self._thumbnail_for_url
        return self.queue_widget

    def _thumbnail_for_url(self, url: str):
        """Thumbnail lookup for QueueWidget. Returns a QPixmap or None;
        None just means the queue card keeps its placeholder."""
        return self._thumbnail_cache.get(url)

    def _build_torrents_page(self) -> QWidget:
        from core import torrent as torrent_core
        from torrents import TorrentsPage
        self.torrents_page = TorrentsPage(torrent_core.hub(), lambda: self.folder_edit.text().strip())
        self.torrents_page.message.connect(lambda text: self.statusBar().showMessage(text, 5000))
        self.torrents_page.torrent_finished.connect(
            lambda name: self._toast(tr("Torrent finished: {name}", "MainWindow").format(name=name), "success"))
        if torrent_core.available() and torrent_core.has_saved_torrents():
            QTimer.singleShot(0, self.torrents_page.engine)          # carry on with last session's torrents
        return self.torrents_page

    def _build_history_page(self) -> QWidget:
        self.history_widget = HistoryWidget()
        self.history_widget.redownload_requested.connect(self._redownload_from_history)
        self.history_widget.history_action_requested.connect(self._handle_history_action)
        self.history_widget.history_cleared.connect(self._offer_history_undo)
        return self.history_widget

    def _build_tools_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)

        page = QWidget()
        scroll.setWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(16)

        layout.addWidget(self._page_header(tr("Tools", "MainWindow")))
        layout.addWidget(_muted(tr(
            "Utilities for diagnosing problems and managing authentication - not "
            "things you need for a normal download.", "MainWindow",
        )))

        # Phase 5: grouped into three sections so a first-time user can
        # see at a glance what belongs to what, instead of eight equal
        # cards in two ambiguous rows.
        layout.addWidget(self._build_tool_section(
            tr("Diagnostics", "MainWindow"),
            [
                ("stethoscope", tr("Diagnostics Center", "MainWindow"),
                 tr("Test network access, proxy, cookies, and download dependencies.", "MainWindow"),
                 self._manual_dependency_check),
                ("chart-column", tr("Statistics", "MainWindow"),
                 tr("Download counts, totals, and recent activity.", "MainWindow"),
                 self._show_stats),
                ("globe", tr("Supported Sites", "MainWindow"),
                 tr(
                     "Browse every site yt-dlp can download from, searchable by "
                     "name, hostname, or description.", "MainWindow",
                 ),
                 self._open_supported_sites),
            ],
        ))

        auth_items = [
            ("cookie", tr("Cookie Profiles", "MainWindow"),
             tr("Manage saved cookie profiles for sites that need a login.", "MainWindow"),
             self._open_cookie_profiles_dialog),
        ]
        from dialogs import webengine_available
        if webengine_available():
            auth_items.append(
                ("key-round", tr("Log In & Save Cookies", "MainWindow"),
                 tr("Log into a site inside the app and save the session as a cookie profile.", "MainWindow"),
                 self._open_login_browser),
            )
        layout.addWidget(self._build_tool_section(tr("Authentication", "MainWindow"), auth_items))

        layout.addWidget(self._build_tool_section(
            tr("Media", "MainWindow"),
            [
                ("scan-search", tr("Media Inspector", "MainWindow"),
                 tr("Explore media streams, metadata, chapters, color details, and export a report.", "MainWindow"),
                 self._open_media_inspector),
                ("tags", tr("Metadata Editor", "MainWindow"),
                 tr("Edit and preview tags, batch-edit safe copies, and reuse metadata templates.", "MainWindow"),
                 self._open_metadata_editor),
                ("file-json", tr("FFprobe", "MainWindow"),
                 tr("View complete technical probe output as JSON.", "MainWindow"),
                 self._open_ffprobe),
                ("files", tr("Duplicate File Finder", "MainWindow"),
                 tr("Find repeated filenames and byte-identical files by SHA-256; nothing is deleted.", "MainWindow"),
                 self._open_duplicate_file_finder),
                # Item 12: orphaned-partial sweep.
                ("trash-2", tr("Clean Up Partial Files", "MainWindow"),
                 tr(
                     "Find and delete .part/.ytdl/.aria2 files not owned by "
                     "any current queue item.",
                     "MainWindow",
                 ),
                 self._cleanup_orphaned_partials),
                # P1 (items 23-30): audio post-processing.
                ("sliders-horizontal", tr("Audio Processing", "MainWindow"),
                 tr(
                     "Apply channel, sample-rate, volume, fades, silence "
                     "trim, loudness normalisation, and ReplayGain tags "
                     "to audio files.",
                     "MainWindow",
                 ),
                 self._open_audio_processing),
                # P2 (items 32-41): video post-processing.
                ("film", tr("Video Processing", "MainWindow"),
                 tr(
                     "Resize, re-encode, crop, rotate, deinterlace, "
                     "tone-map HDR, split by time/size, or interpolate "
                     "frame rate on video files.",
                     "MainWindow",
                 ),
                 self._open_video_processing),
            ],
        ))

        layout.addStretch(1)
        self._refresh_tool_card_icons()
        return scroll

    def _build_tool_section(self, title: str, items: list) -> QWidget:
        """A titled section containing one or more tool cards.

        Phase 5: cards used to be laid out as one flat grid with no
        grouping - reading order was inferred, and Diagnostics /
        Authentication / Media were mixed together. A section header
        makes the grouping explicit and is what the plan calls for."""
        section = QFrame()
        section.setProperty("toolSection", True)
        section.setFrameShape(QFrame.NoFrame)
        section_layout = QVBoxLayout(section)
        section_layout.setContentsMargins(0, 0, 0, 0)
        section_layout.setSpacing(10)

        header = QLabel(title)
        header.setProperty("role", "title")
        section_layout.addWidget(header)

        cards_row = ui_kit.FlowLayout(h_spacing=12, v_spacing=12)     # wraps, so a long row never forces a horizontal scrollbar
        for icon_name, translated_title, translated_description, callback in items:
            cards_row.addWidget(self._build_tool_card(
                icon_name, translated_title, translated_description, callback,
            ))
        section_layout.addLayout(cards_row)
        return section

    def _build_tool_card(self, icon_name: str, title: str, description: str, on_click) -> QGroupBox:
        box = QGroupBox()
        box.setObjectName("toolCard")       # no title, so no title gap above the content
        v = QVBoxLayout(box)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        icon_label = QLabel()
        icon_label.setFixedSize(24, 24)
        icon_label.setAlignment(Qt.AlignCenter)
        icon_label.setPixmap(icons.pixmap(icon_name, ui_kit.palette()["accent"], 22, 2))
        header.addWidget(icon_label, 0, Qt.AlignVCenter)
        title_label = QLabel(title)
        title_label.setProperty("role", "title")
        header.addWidget(title_label, 1)
        v.addLayout(header)

        v.addWidget(_muted(description))
        btn = QPushButton(tr("Open", "MainWindow"))
        btn.clicked.connect(on_click)
        v.addWidget(btn, 0, Qt.AlignLeft)

        self._tool_card_icons.append((icon_label, icon_name))
        return box

    def _open_cookie_profiles_dialog(self) -> None:
        from dialogs import CookieProfilesDialog
        CookieProfilesDialog(parent=self).exec()

    def _open_url_in_browser(self, url: str) -> None:
        """Open `url` in the OS default browser.

        Used by the DRM banner's action: yt-dlp can't decrypt DRM-
        protected content, but a browser can at least render the page
        so the user can search for an alternative source or verify
        what's actually on offer. Best-effort - any exception from
        `webbrowser.open` (no default handler configured, sandboxed
        environment, etc.) is swallowed so the user isn't blocked by
        a secondary failure while trying to work around the first.
        """
        import webbrowser
        try:
            webbrowser.open(url)
        except Exception:  # noqa: BLE001
            pass        

    def _on_card_fix(self, url: str, action_id: str) -> None:
        """One-click fix chosen on a link card whose check failed."""
        if action_id == "open_url":
            self._open_url_in_browser(url)
        else:
            self._on_fix_action(action_id, "")

    def _on_fix_action(self, action_id: str, item_id: str) -> None:
        """One-click fix chosen on a failed queue item."""
        item = self.queue_manager.get_item(item_id) or {}
        if action_id == "login":
            from dialogs import webengine_available
            if webengine_available():
                self._open_login_browser()
            else:
                self._open_cookie_profiles_dialog()
        elif action_id == "update_ytdlp":
            self._check_ytdlp_update(silent=False)
        elif action_id == "diagnostics":
            self._manual_dependency_check()
        elif action_id == "open_folder":
            from core.utils import open_folder
            target = item.get("folder") or self.folder_edit.text()
            if target and os.path.isdir(target):
                open_folder(target)
            else:
                self._open_save_folder()
        elif action_id == "open_url" and item.get("url"):
            self._open_url_in_browser(item["url"])

    def _open_login_browser(self) -> None:
        from dialogs import LoginBrowserDialog
        LoginBrowserDialog(parent=self).exec()

    def _open_media_inspector(self) -> None:
        from tools import MediaInspectorDialog
        MediaInspectorDialog(parent=self).exec()

    def _open_metadata_editor(self) -> None:
        from tools import MetadataEditorDialog
        MetadataEditorDialog(parent=self).exec()

    def _open_ffprobe(self) -> None:
        from tools import FFprobeDialog
        FFprobeDialog(parent=self).exec()

    def _open_duplicate_file_finder(self) -> None:
        from tools import DuplicateFilesDialog
        DuplicateFilesDialog(parent=self).exec()

    def _open_audio_processing(self) -> None:
        """P1 (items 23-30): open the audio-processing dialog."""
        from tools import AudioProcessingDialog
        AudioProcessingDialog(
            parent=self, default_folder=self.folder_edit.text(),
        ).exec()

    def _open_video_processing(self) -> None:
        """P2 (items 32-41): open the video-processing dialog."""
        from tools import VideoProcessingDialog
        VideoProcessingDialog(
            parent=self, default_folder=self.folder_edit.text(),
        ).exec()

    def _export_diagnostic_bundle(self) -> None:
        """PART 2: package logs + redacted settings + versions for a bug
        report. The user sees exactly what will be included before the
        file is written.
        """
        from core.services import create_bundle, describe_bundle_contents
        preview = describe_bundle_contents(
            self._current_settings_dict(), self.queue_manager.queue_items,
        )
        reply = QMessageBox.question(
            self, tr("Export diagnostic bundle", "MainWindow"),
            preview + "\n\n" + tr("Write the bundle now?", "MainWindow"),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
        )
        if reply != QMessageBox.Yes:
            return
        default_name = (
            f"mdu-diagnostics-"
            f"{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}.zip"
        )
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Save diagnostic bundle", "MainWindow"),
            default_name, "Zip archives (*.zip)",
        )
        if not path:
            return
        ok, message = create_bundle(
            path, self._current_settings_dict(),
            self.queue_manager.queue_items,
        )
        if not ok:
            QMessageBox.critical(
                self, tr("Export diagnostic bundle", "MainWindow"), message,
            )
            return
        self._toast(
            tr("Diagnostic bundle saved to {path}.", "MainWindow").format(
                path=Path(path).name,
            ),
            "success",
        )

    def _cleanup_orphaned_partials(self) -> None:
        """Item 12: scan the current download folder for .part / .ytdl /
        .aria2 files not owned by any queue item, present the list, and
        delete on confirmation.

        Reuses the same ownership-detection logic as
        _clear_partial_download_files via
        QueueManager.find_orphaned_partials. Safe by construction: an
        item whose template can't be anchored (no %(title)s and no
        file_path) contributes nothing to the owned set, so a partial
        that might belong to it is never flagged as orphaned."""
        folder = self.folder_edit.text().strip()
        if not folder:
            QMessageBox.warning(
                self,
                tr("Clean Up Partial Files", "MainWindow"),
                tr("Set a download folder first.", "MainWindow"),
            )
            return
        from pathlib import Path as _Path
        if not _Path(folder).is_dir():
            QMessageBox.warning(
                self,
                tr("Clean Up Partial Files", "MainWindow"),
                tr("The download folder doesn't exist:\n{folder}", "MainWindow")
                    .format(folder=folder),
            )
            return

        orphans = self.queue_manager.find_orphaned_partials(folder)
        if not orphans:
            QMessageBox.information(
                self,
                tr("Clean Up Partial Files", "MainWindow"),
                tr("No orphaned partial files were found in:\n{folder}", "MainWindow")
                    .format(folder=folder),
            )
            return

        # Truncate the list for readability but show the full count.
        preview_lines = [f"  \u2022 {p}" for p in orphans[:20]]
        if len(orphans) > 20:
            preview_lines.append(
                tr("  \u2026 and {count} more", "MainWindow")
                    .format(count=len(orphans) - 20)
            )
        message = tr(
            "Found {count} orphaned partial file(s) in:\n{folder}\n\n"
            "{preview}\n\n"
            "These files don't belong to any item currently in the queue. "
            "Deleting them frees space but means a future download of the "
            "same video will start from scratch instead of resuming.",
            "MainWindow",
        ).format(
            count=len(orphans), folder=folder, preview="\n".join(preview_lines),
        )
        reply = QMessageBox.question(
            self,
            tr("Delete Orphaned Partial Files", "MainWindow"),
            message,
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        deleted, errors = self.queue_manager.delete_orphaned_partials(orphans)
        self.log(
            f"Orphaned partial cleanup: deleted {deleted} of "
            f"{len(orphans)} file(s)"
            + (f" ({len(errors)} error(s))" if errors else "")
        )
        if errors:
            QMessageBox.warning(
                self,
                tr("Clean Up Partial Files", "MainWindow"),
                tr(
                    "Deleted {deleted} of {total} file(s). "
                    "{error_count} could not be removed:\n\n{first_error}",
                    "MainWindow",
                ).format(
                    deleted=deleted, total=len(orphans),
                    error_count=len(errors), first_error=errors[0],
                ),
            )
        else:
            QMessageBox.information(
                self,
                tr("Clean Up Partial Files", "MainWindow"),
                tr("Deleted {count} orphaned partial file(s).", "MainWindow")
                    .format(count=deleted),
            )

    def _build_settings_page(self) -> QWidget:
        """Phase 5: the middle nav column is gone. Categories are tabs at
        the top of the page, so Settings no longer forms a three-column
        layout (main sidebar + settings nav + settings content)."""
        root = QWidget()
        root.setObjectName("pageRoot")
        outer = QVBoxLayout(root)
        outer.setContentsMargins(18, 18, 18, 18)
        outer.setSpacing(12)

        outer.addWidget(self._page_header(tr("Settings", "MainWindow")))

        self.settings_search_edit = QLineEdit()
        self.settings_search_edit.setClearButtonEnabled(True)
        self.settings_search_edit.setPlaceholderText(
            tr("Search settings (proxy, subtitles, notifications...)", "MainWindow")
        )
        self.settings_search_edit.setAccessibleName(tr("Search settings", "MainWindow"))
        self.settings_search_edit.textChanged.connect(self._on_settings_search)
        self.settings_search_edit.returnPressed.connect(self._next_settings_search_hit)
        outer.addWidget(self.settings_search_edit)

        self.settings_tabs = QTabWidget()
        self.settings_tabs.setObjectName("settingsTabs")
        self.settings_tabs.setDocumentMode(True)
        # L13a: key the row-lookup dict by the stable English ID, not
        # the translated display string. _show_settings_category is
        # called with a fixed English name ("Developer", from
        # _show_developer_log and the AdvancedOptions dialog's
        # "Open diagnostics" button); if the tab label were
        # tr("Developer") and the dict keyed by that, a loaded
        # translator would change the key and the lookup would silently
        # return None. Keying by ID and translating only for display
        # keeps lookups working regardless of active language.
        categories = (
            ("General", self._build_general_settings),
            ("Downloads", self._build_download_settings),
            ("Network", self._build_network_settings),
            ("Authentication", self._build_authentication_settings),
            ("Appearance", self._build_appearance_settings),
            ("Automation", self._build_automation_settings),
            ("Notifications", self._build_notifications_settings),
            ("Privacy", self._build_privacy_settings),
            ("Dependencies", self._build_dependencies_settings),
            ("Developer", self._build_developer_settings),
        )
        self._settings_category_rows = {}
        for stable_id, builder in categories:
            self._settings_category_rows[stable_id] = self.settings_tabs.count()
            self.settings_tabs.addTab(
                builder(), tr(stable_id, "SettingsNavigation"),
            )

        outer.addWidget(self.settings_tabs, 1)
        return root

    # -- Settings search ------------------------------------------------

    def _settings_tab_texts(self) -> dict:
        """Lower-cased searchable text of every settings tab: labels,
        checkbox and button captions, group titles, placeholders and
        tooltips. Built once, on first use."""
        cached = getattr(self, "_settings_text_cache", None)
        if cached is not None:
            return cached
        texts = {}
        for stable_id, row in self._settings_category_rows.items():
            page = self.settings_tabs.widget(row)
            parts = [stable_id, tr(stable_id, "SettingsNavigation")]
            for w in page.findChildren(QWidget):
                for getter in ("text", "title", "placeholderText"):
                    fn = getattr(w, getter, None)
                    if callable(fn):
                        try:
                            value = fn()
                        except Exception:  # noqa: BLE001
                            continue
                        if isinstance(value, str) and value:
                            parts.append(value)
                if w.toolTip():
                    parts.append(w.toolTip())
            texts[stable_id] = " ".join(parts).lower()
        self._settings_text_cache = texts
        return texts

    def _settings_search_matches(self, query: str) -> list:
        query = (query or "").strip().lower()
        if not query:
            return []
        texts = self._settings_tab_texts()
        words = query.split()
        return [
            stable_id for stable_id, _ in sorted(
                self._settings_category_rows.items(), key=lambda kv: kv[1],
            )
            if all(word in texts.get(stable_id, "") for word in words)
        ]

    def _on_settings_search(self, text: str) -> None:
        hits = self._settings_search_matches(text)
        self._settings_search_hits = hits
        bar = self.settings_tabs.tabBar()
        for stable_id, row in self._settings_category_rows.items():
            label = tr(stable_id, "SettingsNavigation")
            bar.setTabText(row, ("\u2022 " + label) if stable_id in hits else label)
        if hits:
            current_id = next(
                (sid for sid, row in self._settings_category_rows.items()
                 if row == self.settings_tabs.currentIndex()), None,
            )
            if current_id not in hits:
                self._show_settings_category(hits[0])
        elif text.strip():
            self.statusBar().showMessage(tr("No settings match that search.", "MainWindow"), 3000)

    def _focus_settings_search(self) -> None:
        self._show_page("settings")
        self.settings_search_edit.setFocus()
        self.settings_search_edit.selectAll()

    # ---- subscriptions -------------------------------------------------
    def _save_subscriptions(self) -> None:
        if not save_subscriptions(self.subscriptions):
            logger.warning("Could not save subscriptions")

    def _find_subscription(self, sub_id: str):
        return next((s for s in self.subscriptions if s["id"] == sub_id), None)

    def _open_library_view(self) -> None:
        self._show_page("history")
        self.history_widget._switch_view(self.history_widget.VIEW_GRID)

    def _open_subscriptions(self, default_url: str = "") -> None:
        from dialogs import SubscriptionsDialog
        if not default_url:
            clip = QApplication.clipboard().text().strip() if QApplication.clipboard() else ""
            default_url = clip if clip.startswith(("http://", "https://")) and "\n" not in clip else ""
        dialog = SubscriptionsDialog(self.subscriptions, self, default_url=default_url)
        dialog.check_now_requested.connect(lambda sid: self._check_subscription(sid, manual=True))
        dialog.review_requested.connect(self._review_subscription)
        if dialog.exec():
            self.subscriptions = merge_user_edits(self.subscriptions, dialog.subscriptions())
            self._save_subscriptions()
            QTimer.singleShot(1000, self._check_due_subscriptions)

    def _check_due_subscriptions(self) -> None:
        if self._sub_check_running:
            return
        now = time.time()
        for sub in self.subscriptions:
            if is_due(sub, now):
                self._check_subscription(sub["id"])
                return

    def _check_subscription(self, sub_id: str, manual: bool = False) -> None:
        sub = self._find_subscription(sub_id)
        if sub is None or self._sub_check_running:
            return
        self._sub_check_running = True
        try:
            cookie_opts = self.options_panel.cookie_ydl_options()
        except Exception:  # noqa: BLE001
            cookie_opts = None
        run_in_background(
            check_subscription, dict(sub), cookie_opts,
            on_done=lambda result, sid=sub_id: self._on_subscription_checked(sid, result, manual),
            on_error=lambda err, sid=sub_id: self._on_subscription_checked(sid, None, manual),
        )

    def _on_subscription_checked(self, sub_id: str, result, manual: bool = False) -> None:
        self._sub_check_running = False
        live = self._find_subscription(sub_id)
        if live is None or not result:
            QTimer.singleShot(1000, self._check_due_subscriptions)
            return
        updated, added = result
        for key in ("seen", "pending", "initialized", "last_checked", "last_error", "found_total"):
            live[key] = updated.get(key, live.get(key))
        self._save_subscriptions()
        if added:
            if live["mode"] == "queue" and self._start_subscription_queue(live):
                pass
            else:
                self._toast(
                    tr("{n} new video(s) from {name}", "MainWindow").format(n=len(live["pending"]), name=live["name"]),
                    "info", tr("Review", "MainWindow"),
                    lambda sid=sub_id: self._review_subscription(sid), 15000)
        elif manual:
            if live["last_error"]:
                self._toast(tr("Couldn't check {name}: {error}", "MainWindow").format(
                    name=live["name"], error=live["last_error"]), "warning")
            else:
                self._toast(tr("No new videos from {name}.", "MainWindow").format(name=live["name"]))
        QTimer.singleShot(1000, self._check_due_subscriptions)

    def _review_subscription(self, sub_id: str) -> None:
        """Put the waiting videos in the link box so they can be looked over."""
        sub = self._find_subscription(sub_id)
        if sub is None or not sub["pending"]:
            return
        urls = [p["url"] for p in sub["pending"]]
        self.url_text.add_urls(urls)
        sub["pending"] = []
        self._save_subscriptions()
        self._show_page("download")

    def _start_subscription_queue(self, sub: dict) -> bool:
        """Automatic mode: only when the link box is idle, so it never
        mixes with something the user is working on. False means the caller
        should fall back to telling the user."""
        if (self.url_text.toPlainText().strip() or self._checking_count > 0
                or self.video_tabs or self._sub_auto_queue):
            return False
        urls = [p["url"] for p in sub["pending"]]
        if not urls or not self.url_text.add_urls(urls):
            return False
        self._sub_auto_queue = (sub["id"], time.time() + 180)
        return True

    def _maybe_auto_queue_subscription(self) -> None:
        pending = self._sub_auto_queue
        if not pending:
            return
        sub_id, deadline = pending
        if time.time() > deadline:
            self._sub_auto_queue = None
            return
        if self._checking_count > 0 or not self.video_tabs:
            return
        self._sub_auto_queue = None
        sub = self._find_subscription(sub_id)
        if sub is not None:
            count = len(sub["pending"])
            sub["pending"] = []
            self._save_subscriptions()
            self._toast(tr("Adding {n} new video(s) from {name}", "MainWindow").format(n=count, name=sub["name"]))
        self._add_all_to_queue()

    def _save_settings_now(self) -> None:
        """Write settings immediately (they are otherwise saved on exit), so
        a rule or command you just set isn't lost if the app crashes."""
        try:
            save_settings(self._current_settings_dict())
        except Exception as error:  # noqa: BLE001
            logger.warning(f"Could not save settings: {error}")

    def _refresh_rules_summary(self) -> None:
        rules = self.settings.get("post_download_rules") or []
        active = sum(1 for r in rules if isinstance(r, dict) and r.get("enabled", True))
        self.post_rules_label.setText(
            tr("{active} of {total} rule(s) on", "MainWindow").format(active=active, total=len(rules))
            if rules else tr("No rules yet", "MainWindow")
        )

    def _open_post_rules(self) -> None:
        from dialogs import PostRulesDialog
        dialog = PostRulesDialog(self.settings.get("post_download_rules") or [], self)
        if dialog.exec():
            self.settings["post_download_rules"] = dialog.rules()
            self._refresh_rules_summary()
            self._save_settings_now()

    def _on_post_command_edited(self) -> None:
        text = self.post_download_command_edit.text().strip()
        if text != (self.settings.get("post_download_command") or ""):
            self.settings["post_download_command"] = text
            self._save_settings_now()

    def _next_settings_search_hit(self) -> None:
        hits = getattr(self, "_settings_search_hits", [])
        if not hits:
            return
        rows = [self._settings_category_rows[h] for h in hits]
        current = self.settings_tabs.currentIndex()
        later = [r for r in rows if r > current]
        self.settings_tabs.setCurrentIndex(later[0] if later else rows[0])

    def _show_settings_category(self, name: str) -> None:
        """Select a settings tab by its translated category name. Kept
        because _show_developer_log and the AdvancedOptions dialog's
        "Open diagnostics and logs" button both call it."""
        row = self._settings_category_rows.get(name)
        if row is not None and hasattr(self, "settings_tabs"):
            self.settings_tabs.setCurrentIndex(row)

    def _settings_page(self, title: str) -> tuple:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        page = QWidget()
        page.setObjectName("pageRoot")
        scroll.setWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        layout.addWidget(self._page_header(title))
        return scroll, layout

    def _build_general_settings(self) -> QWidget:
        """Phase 5: the General page used to be a single "Settings files"
        box with three buttons and nothing else. It now also carries the
        app info (About / Shortcuts) and every update-related control -
        which used to only be reachable from the Help menu."""
        scroll, layout = self._settings_page(tr("General", "SettingsNavigation"))

        # -- Application ------------------------------------------------
        app_box = QGroupBox(tr("Application", "MainWindow"))
        app_content = QVBoxLayout(app_box)
        app_content.addWidget(QLabel(f"{APP_NAME} {__version__}"))
        app_content.addWidget(_muted(tr(
            "A yt-dlp-powered downloader for video and audio.", "MainWindow",
        )))
        app_row = QHBoxLayout()
        about_btn = QPushButton(tr("About...", "MainWindow"))
        about_btn.clicked.connect(lambda: show_about_dialog(self))
        app_row.addWidget(about_btn)
        shortcuts_btn = QPushButton(tr("Keyboard shortcuts...", "MainWindow"))
        shortcuts_btn.clicked.connect(lambda: show_shortcuts_dialog(self))
        app_row.addWidget(shortcuts_btn)
        app_row.addStretch(1)
        app_content.addLayout(app_row)
        layout.addWidget(app_box)

        # -- Updates ----------------------------------------------------
        update_box = QGroupBox(tr("Updates", "MainWindow"))
        update_content = QVBoxLayout(update_box)

        # Two-way binding with the QActions that drive the Help menu, so
        # toggling either control updates the other.
        self._general_auto_ytdlp_check = QCheckBox(
            tr("Auto-check for yt-dlp updates daily", "MainWindow"),
        )
        self._general_auto_ytdlp_check.setChecked(self._auto_update_action.isChecked())
        self._general_auto_ytdlp_check.toggled.connect(self._auto_update_action.setChecked)
        self._auto_update_action.toggled.connect(self._general_auto_ytdlp_check.setChecked)
        update_content.addWidget(self._general_auto_ytdlp_check)

        self._general_auto_app_check = QCheckBox(
            tr("Auto-check for app updates daily", "MainWindow"),
        )
        self._general_auto_app_check.setChecked(self._auto_app_update_action.isChecked())
        self._general_auto_app_check.toggled.connect(self._auto_app_update_action.setChecked)
        self._auto_app_update_action.toggled.connect(self._general_auto_app_check.setChecked)
        update_content.addWidget(self._general_auto_app_check)

        channel_row = QHBoxLayout()
        channel_row.addWidget(QLabel(tr("Update channel:", "MainWindow")))
        self._general_channel_combo = QComboBox()
        for channel in APP_UPDATE_CHANNELS:
            self._general_channel_combo.addItem(channel)
        self._general_channel_combo.setCurrentText(
            self.settings.get("app_update_channel", "Stable")
        )
        self._general_channel_combo.currentTextChanged.connect(self._on_app_update_channel_changed)
        channel_row.addWidget(self._general_channel_combo)
        channel_row.addStretch(1)
        update_content.addLayout(channel_row)

        check_row = QHBoxLayout()
        check_ytdlp_btn = QPushButton(tr("Check for yt-dlp updates now", "MainWindow"))
        check_ytdlp_btn.clicked.connect(lambda: self._check_ytdlp_update(silent=False))
        check_row.addWidget(check_ytdlp_btn)
        check_app_btn = QPushButton(tr("Check for app updates now", "MainWindow"))
        check_app_btn.clicked.connect(lambda: self._check_app_update(silent=False))
        check_row.addWidget(check_app_btn)
        check_row.addStretch(1)
        update_content.addLayout(check_row)
        layout.addWidget(update_box)

        # -- Settings files ---------------------------------------------
        actions = QGroupBox(tr("Settings files", "MainWindow"))
        actions_row = QHBoxLayout(actions)
        for label, callback in (
            (tr("Import...", "MainWindow"), self._import_settings),
            (tr("Export...", "MainWindow"), self._export_settings),
            (tr("Restore backup...", "MainWindow"), self._restore_settings_backup),
        ):
            button = QPushButton(label)
            button.clicked.connect(callback)
            actions_row.addWidget(button)
        layout.addWidget(actions)

        layout.addStretch(1)
        return scroll

    def _build_safety_settings_group(self) -> QGroupBox:
        """Free-disk reserve, repeat handling and site rules. The controls mirror
        the ones in the options panel, which stays the single source of truth."""
        panel = self.options_panel
        group = QGroupBox(tr("Duplicates, disk space and sites", "MainWindow"))
        grid = QGridLayout(group)
        grid.addWidget(QLabel(tr("Keep this much disk free (MB)", "MainWindow")), 0, 0)
        spin = QSpinBox()
        spin.setRange(0, 10_000_000)
        spin.setSingleStep(100)
        spin.setSpecialValueText(tr("Off", "MainWindow"))
        spin.setValue(panel.min_free_space_spin.value())
        spin.setToolTip(panel.min_free_space_spin.toolTip())
        spin.setAccessibleName(tr("Disk space to keep free in MB", "MainWindow"))
        spin.valueChanged.connect(panel.min_free_space_spin.setValue)
        panel.min_free_space_spin.valueChanged.connect(spin.setValue)
        grid.addWidget(spin, 0, 1)
        grid.addWidget(QLabel(tr("When a link is already known", "MainWindow")), 1, 0)
        combo = QComboBox()
        for index in range(panel.duplicate_action_combo.count()):
            combo.addItem(panel.duplicate_action_combo.itemText(index), panel.duplicate_action_combo.itemData(index))
        combo.setCurrentIndex(panel.duplicate_action_combo.currentIndex())
        combo.setAccessibleName(tr("What to do with a link already in the queue or history", "MainWindow"))
        combo.currentIndexChanged.connect(panel.duplicate_action_combo.setCurrentIndex)
        panel.duplicate_action_combo.currentIndexChanged.connect(combo.setCurrentIndex)
        grid.addWidget(combo, 1, 1)
        rules = QPushButton(tr("Site rules...", "MainWindow"))
        rules.setToolTip(tr("A folder, queue, priority, speed limit and scan choice per site", "MainWindow"))
        rules.clicked.connect(self._open_site_rules_dialog)
        grid.addWidget(rules, 2, 0)
        profiles = QPushButton(tr("Site profiles...", "MainWindow"))
        profiles.clicked.connect(self._open_site_profiles_dialog)
        grid.addWidget(profiles, 2, 1)
        grid.setColumnStretch(1, 1)
        self.settings_min_free_spin = spin
        self.settings_duplicate_combo = combo
        return group

    def _build_download_settings(self) -> QWidget:
        scroll, layout = self._settings_page(tr("Downloads", "SettingsNavigation"))
        destination = QGroupBox(tr("Default destination", "MainWindow"))
        destination_row = QHBoxLayout(destination)
        self.settings_folder_edit = QLineEdit(self.folder_edit.text())
        self.settings_folder_edit.textChanged.connect(self.folder_edit.setText)
        self.folder_edit.textChanged.connect(self.settings_folder_edit.setText)
        destination_row.addWidget(self.settings_folder_edit, 1)
        browse = QPushButton(tr("Browse...", "MainWindow"))
        browse.clicked.connect(self._browse_settings_folder)
        destination_row.addWidget(browse)
        layout.addWidget(destination)
        layout.addWidget(self._build_safety_settings_group())

        # Phase 5 item 7: folder names for the "By type" organization
        # mode. Only takes effect when "Organize downloads" is set to
        # "By type (Videos/Audio)" in Advanced options → Files; the
        # hint text spells that out so it isn't confusing.
        type_folders = QGroupBox(
            tr("Folder names for \"By type\" organization", "MainWindow"),
        )
        tf_layout = QHBoxLayout(type_folders)
        tf_layout.addWidget(QLabel(tr("Video folder:", "MainWindow")))
        self.settings_video_folder_edit = QLineEdit(
            self.settings.get("video_folder_name", "Videos"),
        )
        self.settings_video_folder_edit.setFixedWidth(140)
        self.settings_video_folder_edit.textChanged.connect(
            lambda text: self.settings.__setitem__("video_folder_name", text)
        )
        tf_layout.addWidget(self.settings_video_folder_edit)
        tf_layout.addSpacing(12)
        tf_layout.addWidget(QLabel(tr("Audio folder:", "MainWindow")))
        self.settings_audio_folder_edit = QLineEdit(
            self.settings.get("audio_folder_name", "Audio"),
        )
        self.settings_audio_folder_edit.setFixedWidth(140)
        self.settings_audio_folder_edit.textChanged.connect(
            lambda text: self.settings.__setitem__("audio_folder_name", text)
        )
        tf_layout.addWidget(self.settings_audio_folder_edit)
        tf_layout.addStretch(1)
        layout.addWidget(type_folders)
        layout.addWidget(_muted(
            tr(
                "Only used when \"Organize downloads\" is set to "
                "\"By type (Videos/Audio)\" in Advanced options → Files.",
                "MainWindow",
            ),
        ))

        # Queue behavior: own spinner here, kept in two-way sync with
        # the Queue page's spinner. The previous code reparented the
        # Queue page's spinner into this group, which left the Queue
        # toolbar with an orphaned "Parallel:" label and made Qt log
        # "widget is already in a layout" warnings whenever either
        # page was shown. Two controls bound to the same state is what
        # the auto-update checkboxes on the General page already do,
        # and it means either page can be opened independently without
        # caring about the other's widget tree.
        concurrency = QGroupBox(tr("Queue behavior", "MainWindow"))
        concurrency_row = QHBoxLayout(concurrency)
        concurrency_row.addWidget(QLabel(tr("Parallel downloads:", "MainWindow")))
        self.settings_concurrency_spin = QSpinBox()
        self.settings_concurrency_spin.setRange(
            MIN_CONCURRENT_DOWNLOADS, MAX_CONCURRENT_DOWNLOADS_CAP,
        )
        self.settings_concurrency_spin.setValue(
            self.queue_widget.concurrency_spin.value()
        )
        # The Queue page's spinner is the one wired to
        # QueueManager.set_max_concurrent, so updates flow through it
        # in both directions and the settings page never needs to know
        # about the manager.
        self.settings_concurrency_spin.valueChanged.connect(
            self.queue_widget.concurrency_spin.setValue
        )
        self.queue_widget.concurrency_spin.valueChanged.connect(
            self.settings_concurrency_spin.setValue
        )
        concurrency_row.addWidget(self.settings_concurrency_spin)
        concurrency_row.addStretch(1)
        layout.addWidget(concurrency)

        # Scheduled start: own line edit, two-way bound to the Queue
        # page's edit. Same reasoning as the concurrency spinner
        # above - the Queue page's edit is what feeds
        # QueueManager.set_scheduled_start, so its textChanged is the
        # signal that actually changes state.
        schedule = QGroupBox(tr("Scheduled start", "MainWindow"))
        schedule_row = QHBoxLayout(schedule)
        schedule_row.addWidget(QLabel(tr("Start at:", "MainWindow")))
        self.settings_schedule_edit = QLineEdit()
        self.settings_schedule_edit.setFixedWidth(90)
        self.settings_schedule_edit.setPlaceholderText(tr("HH:MM", "MainWindow"))
        self.settings_schedule_edit.setToolTip(tr(
            "HH:MM (optional) - leave blank to start immediately.\n"
            "Recurring: append 'daily', 'weekdays', 'weekend', or a "
            "comma-separated day list (mon,wed,fri), e.g. '22:00 daily'.",
            "MainWindow",
        ))
        self.settings_schedule_edit.setText(
            self.queue_widget.scheduled_start_edit.text()
        )
        self.settings_schedule_edit.textChanged.connect(
            self.queue_widget.scheduled_start_edit.setText
        )
        self.queue_widget.scheduled_start_edit.textChanged.connect(
            self.settings_schedule_edit.setText
        )
        # R8: the two-way textChanged above keeps the two fields in
        # sync, but textChanged no longer commits to the manager on
        # the QueueWidget side (see _on_schedule_text_changed). The
        # mirror edit's own editingFinished has to route into the
        # same commit path, otherwise a value typed into the Settings
        # field would sync across visually but never reach the
        # manager. commit_scheduled_start reads whichever field the
        # user last touched - the two are guaranteed equal by the
        # bindings above - so no additional state needs to be carried.
        self.settings_schedule_edit.editingFinished.connect(
            self.queue_widget.commit_scheduled_start
        )
        schedule_row.addWidget(self.settings_schedule_edit)
        schedule_row.addWidget(_muted(tr(
            "HH:MM (optional) - leave blank to start immediately",
            "MainWindow",
        )))
        schedule_row.addStretch(1)
        layout.addWidget(schedule)

        profiles = QGroupBox(tr("Download profiles", "MainWindow"))
        profiles_row = QHBoxLayout(profiles)
        profiles_row.addWidget(_muted(tr("Save and reuse format, processing, and destination choices.", "MainWindow")), 1)
        manage = QPushButton(tr("Manage profiles...", "MainWindow"))
        manage.clicked.connect(self._manage_download_profiles)
        profiles_row.addWidget(manage)
        advanced = QPushButton(tr("Advanced defaults...", "MainWindow"))
        advanced.clicked.connect(self._open_advanced_options)
        profiles_row.addWidget(advanced)
        layout.addWidget(profiles)

        # Item 51: auto-categorisation settings.
        categorization = QGroupBox(
            tr("Auto-categorisation", "MainWindow"),
        )
        cat_layout = QVBoxLayout(categorization)
        self.categorize_enabled_check = QCheckBox(
            tr(
                "Sort downloads into category folders "
                "(Music, Podcasts, Tutorials, Other)",
                "MainWindow",
            ),
        )
        self.categorize_enabled_check.setChecked(
            self.settings.get("categorize_enabled", False),
        )
        cat_layout.addWidget(self.categorize_enabled_check)
        folder_row = QHBoxLayout()
        self._category_folder_edits = {}
        for cat_key, label in (
            ("music", tr("Music:", "MainWindow")),
            ("podcast", tr("Podcasts:", "MainWindow")),
            ("tutorial", tr("Tutorials:", "MainWindow")),
            ("other", tr("Other:", "MainWindow")),
        ):
            folder_row.addWidget(QLabel(label))
            edit = QLineEdit(
                self.settings.get(
                    f"category_folder_{cat_key}", "",
                ),
            )
            edit.setFixedWidth(110)
            self._category_folder_edits[cat_key] = edit
            folder_row.addWidget(edit)
        folder_row.addStretch(1)
        cat_layout.addLayout(folder_row)
        cat_layout.addWidget(_muted(tr(
            "Folder names applied inside the destination folder when "
            "categorisation is enabled.",
            "MainWindow",
        )))
        layout.addWidget(categorization)

        # Item 52: per-file-type subfolders.
        aux_box = QGroupBox(
            tr("Auxiliary file folders", "MainWindow"),
        )
        aux_layout = QVBoxLayout(aux_box)
        self._aux_subfolder_checks = {}
        for aux_key, label in (
            ("subtitle", tr("Put subtitles in a Subs/ subfolder", "MainWindow")),
            ("thumbnail", tr("Put thumbnails in a Thumbnails/ subfolder", "MainWindow")),
            ("infojson", tr("Put info.json in a Metadata/ subfolder", "MainWindow")),
            ("description", tr("Put .description files in a Metadata/ subfolder", "MainWindow")),
        ):
            check = QCheckBox(label)
            check.setChecked(self.settings.get(f"aux_subfolder_{aux_key}", False))
            self._aux_subfolder_checks[aux_key] = check
            aux_layout.addWidget(check)
        layout.addWidget(aux_box)

        layout.addStretch(1)
        return scroll

    def _settings_action_page(self, title: str, description: str, actions: list) -> QWidget:
        scroll, layout = self._settings_page(title)
        box = QGroupBox(title)
        content = QVBoxLayout(box)
        content.addWidget(_muted(description))
        for label, callback in actions:
            button = QPushButton(label)
            button.clicked.connect(callback)
            content.addWidget(button, 0, Qt.AlignLeft)
        layout.addWidget(box)
        layout.addStretch(1)
        return scroll

    def _build_network_settings(self) -> QWidget:
        return self._settings_action_page(
            tr("Network", "SettingsNavigation"),
            tr("Proxy, user-agent, retries, and downloader connections.", "SettingsNavigation"),
            # L13b: pass the stable English ID to _open_advanced_options;
            # the callee translates it under the OptionsPanel context.
            # Passing tr(...) here caused double-translation: caller
            # translated under SettingsNavigation, callee re-translated
            # the result under OptionsPanel — a broken lookup whenever
            # the two contexts translate the same word differently.
            [
                (tr("Open network options...", "SettingsNavigation"),
                 lambda: self._open_advanced_options("Network")),
                # Phase 5 items 1-2 + S3: bandwidth schedule and
                # per-site speed limits. The dialog's own description
                # notes that changes apply to the next download, not
                # to one already running.
                (tr("Bandwidth schedule and per-site limits...",
                    "SettingsNavigation"),
                 self._open_bandwidth_schedule_dialog),
            ],
        )

    def _build_authentication_settings(self) -> QWidget:
        return self._settings_action_page(
            tr("Authentication", "SettingsNavigation"),
            tr("Cookie profiles and login options for restricted media.", "SettingsNavigation"),
            [
                (tr("Manage cookie profiles...", "SettingsNavigation"), self._open_cookie_profiles_dialog),
                # L13b: stable English ID, not tr() output.
                (tr("Open authentication options...", "SettingsNavigation"),
                 lambda: self._open_advanced_options("Authentication")),
            ],
        )

    def _build_appearance_settings(self) -> QWidget:
        scroll, layout = self._settings_page(tr("Appearance", "SettingsNavigation"))
        layout.addWidget(self._build_appearance_box())
        layout.addStretch(1)
        return scroll

    def _build_automation_settings(self) -> QWidget:
        scroll, layout = self._settings_page(tr("Automation", "SettingsNavigation"))
        layout.addWidget(self._build_automation_box())
        layout.addStretch(1)
        return scroll

    def _build_notifications_settings(self) -> QWidget:
        """Own checkboxes here, two-way bound to the Queue page's.

        The previous code reparented `queue_widget.notify_settings_widget`
        into this page, which left the Queue page's notification block
        empty and made Qt log "widget is already in a layout" warnings.
        Two independent control sets that share state is what the
        General page's auto-update checkboxes do; the pattern is the
        same and it means neither page's layout has to know about the
        other's widget tree.

        The "only when all done" checkbox is only meaningful when its
        parent "notify on complete" is on. The Queue page keeps that
        enablement in sync via `_on_notify_settings_changed`, and this
        page mirrors it by connecting to the same toggled signal -
        `setEnabled` takes a bool, which is exactly what toggled
        emits, so the two stay in lockstep without a custom slot."""
        scroll, layout = self._settings_page(tr("Notifications", "SettingsNavigation"))
        box = QGroupBox(tr("Completion notifications", "MainWindow"))
        content = QVBoxLayout(box)

        self.settings_notify_on_complete_check = QCheckBox(
            tr("Notify when a download completes", "MainWindow"),
        )
        self.settings_notify_on_complete_check.setChecked(
            self.queue_widget.notify_on_complete_check.isChecked()
        )
        self.settings_notify_on_complete_check.toggled.connect(
            self.queue_widget.notify_on_complete_check.setChecked
        )
        self.queue_widget.notify_on_complete_check.toggled.connect(
            self.settings_notify_on_complete_check.setChecked
        )
        content.addWidget(self.settings_notify_on_complete_check)

        self.settings_notify_all_done_check = QCheckBox(
            tr("Only notify once, when the whole queue finishes", "MainWindow"),
        )
        self.settings_notify_all_done_check.setChecked(
            self.queue_widget.notify_all_done_check.isChecked()
        )
        self.settings_notify_all_done_check.setEnabled(
            self.queue_widget.notify_all_done_check.isEnabled()
        )
        self.settings_notify_all_done_check.toggled.connect(
            self.queue_widget.notify_all_done_check.setChecked
        )
        self.queue_widget.notify_all_done_check.toggled.connect(
            self.settings_notify_all_done_check.setChecked
        )
        # Mirror the Queue page's enablement rule: the "only when all
        # done" checkbox is only meaningful when its parent is on.
        self.queue_widget.notify_on_complete_check.toggled.connect(
            self.settings_notify_all_done_check.setEnabled
        )
        content.addWidget(self.settings_notify_all_done_check)

        layout.addWidget(box)
        layout.addStretch(1)
        return scroll

    def _build_privacy_settings(self) -> QWidget:
        scroll, layout = self._settings_page(tr("Privacy", "SettingsNavigation"))
        box = QGroupBox(tr("Private downloads", "MainWindow"))
        content = QVBoxLayout(box)
        self.private_mode_settings_check = QCheckBox(tr("Exclude new downloads from history and statistics", "MainWindow"))
        self.private_mode_settings_check.setChecked(self.private_mode_check.isChecked())
        self.private_mode_settings_check.toggled.connect(self.private_mode_check.setChecked)
        self.private_mode_check.toggled.connect(self.private_mode_settings_check.setChecked)
        content.addWidget(self.private_mode_settings_check)
        layout.addWidget(box)
        layout.addStretch(1)
        return scroll

    def _build_dependencies_settings(self) -> QWidget:
        return self._settings_action_page(
            tr("Diagnostics Center", "SettingsNavigation"),
            tr("Test connectivity, authentication, tools, and the destination folder.", "SettingsNavigation"),
            [(tr("Open Diagnostics Center...", "SettingsNavigation"), self._manual_dependency_check)],
        )

    def _build_developer_settings(self) -> QWidget:
        scroll, layout = self._settings_page(tr("Developer", "SettingsNavigation"))
        layout.addWidget(self._build_log_box())
        layout.addStretch(1)
        return scroll

    def _show_crash_recovery_report(self) -> None:
        """PART 2: on startup after an unclean exit, tell the user what
        the app restored. The queue-restore prompt (if any) has already
        run, so `queue_items` reflects the post-restore state."""
        ts = self._previous_crash_timestamp
        if ts is None:
            return
        try:
            when = (
                datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
                if ts > 0 else ""
            )
        except (OSError, ValueError, OverflowError):
            when = ""
        restored = len(self.queue_manager.queue_items)
        done = sum(1 for it in self.queue_manager.queue_items.values()
                   if it.get("status") == "Done")
        failed = sum(1 for it in self.queue_manager.queue_items.values()
                     if it.get("status") == "Failed")
        history_count = len(self.history_widget.history)
        lines = [
            tr("The previous session ended unexpectedly.", "MainWindow"),
        ]
        if when:
            lines.append(
                tr("Last known activity: {when}", "MainWindow").format(when=when)
            )
        lines.append("")
        lines.append(
            tr("Restored from disk:", "MainWindow")
        )
        lines.append(
            tr("  • {n} download(s) in the queue ({d} done, {f} failed)",
               "MainWindow").format(n=restored, d=done, f=failed)
        )
        lines.append(
            tr("  • {n} history entr(y/ies)", "MainWindow").format(
                n=history_count,
            )
        )
        lines.append("")
        lines.append(
            tr("Not restored: any in-flight downloads whose progress "
               "wasn't saved within 30s of the crash; partial files "
               "remain on disk and will resume if re-queued.",
               "MainWindow")
        )
        QMessageBox.information(
            self, tr("Crash recovery", "MainWindow"), "\n".join(lines),
        )

    def _show_developer_log(self) -> None:
        self._show_page("settings")
        self._show_settings_category("Developer")
        self.log_box.setFocus()

    def _browse_settings_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Choose download folder", self.settings_folder_edit.text())
        if chosen:
            self.settings_folder_edit.setText(chosen)

    def _build_appearance_box(self) -> QGroupBox:
        box = QGroupBox(tr("Appearance", "MainWindow"))
        outer = QVBoxLayout(box)

        theme_row = QHBoxLayout()
        self.theme_btn = QPushButton("\U0001f319  " + tr("Dark mode", "MainWindow"))
        self.theme_btn.clicked.connect(self._toggle_theme)
        theme_row.addWidget(self.theme_btn)

        self.effects_btn = QPushButton(tr("Colour and effects...", "MainWindow"))
        self.effects_btn.clicked.connect(self._open_appearance_dialog)
        theme_row.addWidget(self.effects_btn)

        self.follow_system_check = QCheckBox(tr("Follow system", "MainWindow"))
        self.follow_system_check.toggled.connect(self._on_follow_system_toggled)
        theme_row.addWidget(self.follow_system_check)
        theme_row.addStretch(1)
        outer.addLayout(theme_row)

        # Item 13: font-size selector. The four values are the only
        # ones persistence accepts; the combo is the sole UI for them.
        scale_row = QHBoxLayout()
        scale_row.addWidget(QLabel(tr("Font size:", "MainWindow")))
        self.font_scale_combo = QComboBox()
        for pct, label in (
            (90,  tr("Small (90%)", "MainWindow")),
            (100, tr("Normal (100%)", "MainWindow")),
            (115, tr("Large (115%)", "MainWindow")),
            (130, tr("Extra Large (130%)", "MainWindow")),
        ):
            self.font_scale_combo.addItem(label, pct)
        idx = self.font_scale_combo.findData(self.settings.get("ui_font_scale", 100))
        # Connect AFTER setCurrentIndex so initialization doesn't
        # fire _on_font_scale_changed and rebuild the stylesheet
        # before the rest of __init__ has finished.
        self.font_scale_combo.setCurrentIndex(idx if idx >= 0 else 1)
        self.font_scale_combo.currentIndexChanged.connect(self._on_font_scale_changed)
        scale_row.addWidget(self.font_scale_combo)
        scale_row.addStretch(1)
        outer.addLayout(scale_row)

        # Density: "compact" tightens padding so lists and forms show more rows.
        density_row = QHBoxLayout()
        density_row.addWidget(QLabel(tr("Density:", "MainWindow")))
        self.density_combo = QComboBox()
        self.density_combo.addItem(tr("Comfortable", "MainWindow"), "comfortable")
        self.density_combo.addItem(tr("Compact", "MainWindow"), "compact")
        idx = self.density_combo.findData(self.settings.get("ui_density", "comfortable"))
        self.density_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.density_combo.currentIndexChanged.connect(self._on_density_changed)
        density_row.addWidget(self.density_combo)
        density_row.addStretch(1)
        outer.addLayout(density_row)

        # PART 2: RTL layout support. "Auto" lets Qt follow the OS
        # locale; "LTR" / "RTL" force it. A manual override is useful
        # for RTL-language users on an LTR-locale OS (and vice-versa).
        rtl_row = QHBoxLayout()
        rtl_row.addWidget(QLabel(tr("Layout direction:", "MainWindow")))
        self.layout_direction_combo = QComboBox()
        for value, label in (
            ("auto", tr("Auto (follow system)", "MainWindow")),
            ("ltr", tr("Left-to-right", "MainWindow")),
            ("rtl", tr("Right-to-left", "MainWindow")),
        ):
            self.layout_direction_combo.addItem(label, value)
        idx = self.layout_direction_combo.findData(
            self.settings.get("ui_layout_direction", "auto"),
        )
        self.layout_direction_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.layout_direction_combo.currentIndexChanged.connect(
            self._on_layout_direction_changed
        )
        rtl_row.addWidget(self.layout_direction_combo)
        rtl_row.addStretch(1)
        outer.addLayout(rtl_row)
        return box

    def _on_density_changed(self, _index: int) -> None:
        self.settings["ui_density"] = self.density_combo.currentData() or "comfortable"
        self._apply_theme(self.dark_mode)

    def _on_layout_direction_changed(self, _index: int) -> None:
        value = self.layout_direction_combo.currentData() or "auto"
        self.settings["ui_layout_direction"] = value
        self._apply_theme(self.dark_mode)
    
    def _build_automation_box(self) -> QGroupBox:
        box = QGroupBox(tr("Automation", "MainWindow"))
        v = QVBoxLayout(box)

        self.clipboard_monitor_check = QCheckBox(tr("Watch clipboard for new video links", "MainWindow"))
        self.clipboard_monitor_check.toggled.connect(self._on_clipboard_monitor_toggled)
        v.addWidget(self.clipboard_monitor_check)

        api_row = QHBoxLayout()
        self.api_check = QCheckBox(tr("Local API for scripts, browser extension and AI assistants (this computer only)", "MainWindow"))
        self.api_check.setToolTip(tr("Listens on 127.0.0.1 only and needs the access token below.", "MainWindow"))
        self.api_check.toggled.connect(self._on_api_toggled)
        api_row.addWidget(self.api_check, 1)
        self.api_token_btn = QPushButton(tr("Copy API token", "MainWindow"))
        self.api_token_btn.clicked.connect(self._copy_api_token)
        api_row.addWidget(self.api_token_btn)
        v.addLayout(api_row)

        self.start_for_browser_check = QCheckBox(tr("Start Media Downloader in the background when the browser extension sends a link and the app is closed", "MainWindow"))
        self.start_for_browser_check.setToolTip(tr("Starts a window-less copy that queues and downloads the link. Close that copy from Task Manager before opening the app window.", "MainWindow"))
        v.addWidget(self.start_for_browser_check)

        browser_row = QHBoxLayout()
        browser_row.addWidget(QLabel(tr("Browser extension (Chrome, Edge, Brave, Firefox):", "MainWindow")), 1)
        self.browser_install_btn = QPushButton(tr("Set up browser integration", "MainWindow"))
        self.browser_install_btn.clicked.connect(self._install_browser_integration)
        browser_row.addWidget(self.browser_install_btn)
        v.addLayout(browser_row)

        v.addWidget(self._build_associations_row())

        watch_row = QHBoxLayout()
        self.watch_folder_check = QCheckBox(tr("Watch folder for link files (.txt/.url/.list):", "MainWindow"))
        self.watch_folder_check.toggled.connect(self._on_watch_folder_toggled)
        watch_row.addWidget(self.watch_folder_check)
        self.watch_folder_edit = QLineEdit()
        self.watch_folder_edit.setEnabled(False)
        # React to the path changing, regardless of how it changed:
        # typing, pasting, or Browse. Before this, the timer was only
        # started from the checkbox's toggled handler, so the "check
        # the box, then Browse to pick a folder" flow left the timer
        # stopped with the checkbox on and a valid path set - the
        # feature looked enabled but did nothing.
        self.watch_folder_edit.textChanged.connect(self._on_watch_folder_path_changed)
        watch_row.addWidget(self.watch_folder_edit, 1)
        self.watch_folder_browse_btn = QPushButton(tr("Browse...", "MainWindow"))
        self.watch_folder_browse_btn.setEnabled(False)
        self.watch_folder_browse_btn.clicked.connect(self._browse_watch_folder)
        watch_row.addWidget(self.watch_folder_browse_btn)
        v.addLayout(watch_row)

        ignored_btn = QPushButton(tr("Ignored links...", "MainWindow"))
        ignored_btn.setProperty("variant", "text")
        ignored_btn.setToolTip(
            tr("Manage links that clipboard watching / the watch folder should never auto-add", "MainWindow")
        )
        ignored_btn.clicked.connect(self._manage_ignored_links)
        v.addWidget(ignored_btn, 0, Qt.AlignLeft)

        # After each finished download: rules (convert / remux / move),
        # then an optional program. Both skip private downloads.
        rules_row = QHBoxLayout()
        self.post_rules_btn = QPushButton(tr("After-download rules...", "MainWindow"))
        self.post_rules_btn.setToolTip(tr(
            "Convert audio, change the container or move files automatically when a download finishes",
            "MainWindow"))
        self.post_rules_btn.clicked.connect(self._open_post_rules)
        rules_row.addWidget(self.post_rules_btn)
        self.post_rules_label = QLabel("")
        self.post_rules_label.setProperty("role", "muted")
        rules_row.addWidget(self.post_rules_label, 1)
        v.addLayout(rules_row)

        subs_row = QHBoxLayout()
        self.subscriptions_btn = QPushButton(tr("Subscriptions...", "MainWindow"))
        self.subscriptions_btn.setToolTip(tr(
            "Watch channels or playlists and be told (or auto-queue) when new videos appear",
            "MainWindow"))
        self.subscriptions_btn.clicked.connect(lambda: self._open_subscriptions())
        subs_row.addWidget(self.subscriptions_btn)
        subs_row.addStretch(1)
        v.addLayout(subs_row)

        command_row = QHBoxLayout()
        command_row.addWidget(QLabel(tr("Run a program after each download:", "MainWindow")))
        self.post_download_command_edit = QLineEdit(self.settings.get("post_download_command", ""))
        self.post_download_command_edit.setPlaceholderText(tr("e.g. mytool --input {file}", "MainWindow"))
        self.post_download_command_edit.editingFinished.connect(self._on_post_command_edited)
        command_row.addWidget(self.post_download_command_edit, 1)
        v.addLayout(command_row)
        command_hint = QLabel(tr(
            "{file} becomes the finished file's path. The program runs without a shell. "
            "Only use programs you trust. Private downloads never run it.", "MainWindow"))
        command_hint.setWordWrap(True)
        command_hint.setProperty("role", "muted")
        v.addWidget(command_hint)
        self._refresh_rules_summary()

        # Item 43: metered-connection hold. The checkbox is disabled
        # when the OS backend doesn't support the Metered feature, so
        # the user can see why the toggle does nothing.
        self.pause_on_metered_check = QCheckBox(tr(
            "Pause the queue on metered connections (cellular, Wi-Fi hotspot)",
            "MainWindow",
        ))
        self.pause_on_metered_check.setToolTip(tr(
            "Uses the operating system's metered-connection flag. When the "
            "network becomes metered while downloads are running, the queue "
            "is held until the connection is no longer metered or you click "
            "Resume All.",
            "MainWindow",
        ))
        self.pause_on_metered_check.setAccessibleName(
            tr("Pause the queue on metered connections", "MainWindow"),
        )
        self.pause_on_metered_check.toggled.connect(
            self._on_pause_on_metered_toggled
        )
        self.pause_on_metered_check.setEnabled(self._qnetinfo is not None)
        v.addWidget(self.pause_on_metered_check)
        self.pause_on_battery_check = QCheckBox(tr("Pause the queue while running on battery power", "MainWindow"))
        self.pause_on_battery_check.setToolTip(tr(
            "Holds the queue while this computer is unplugged and starts it again when plugged in. "
            "Resume All overrides it.", "MainWindow"))
        self.pause_on_battery_check.toggled.connect(self._on_pause_on_battery_toggled)
        v.addWidget(self.pause_on_battery_check)

        # Close-button behavior. Three options instead of the old
        # on/off checkbox, because "always hide" surprises users who
        # expected the X button to quit when nothing was downloading.
        close_box = QGroupBox(tr("When the X button is clicked", "MainWindow"))
        close_layout = QVBoxLayout(close_box)
        self.close_behavior_combo = QComboBox()
        self.close_behavior_combo.addItem(
            tr("Always minimize to tray", "MainWindow"), "tray_always",
        )
        self.close_behavior_combo.addItem(
            tr(
                "Minimize to tray only while downloads are running",
                "MainWindow",
            ),
            "tray_if_active",
        )
        self.close_behavior_combo.addItem(
            tr("Always quit the app", "MainWindow"), "quit",
        )
        self.close_behavior_combo.setAccessibleName(
            tr("Close button behavior", "MainWindow"),
        )
        idx = self.close_behavior_combo.findData(
            self.settings.get("close_behavior", "tray_always"),
        )
        self.close_behavior_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.close_behavior_combo.currentIndexChanged.connect(
            self._on_close_behavior_changed
        )
        close_layout.addWidget(self.close_behavior_combo)
        close_layout.addWidget(_muted(tr(
            "\"Only while downloads are running\" hides the app to the "
            "tray so queued downloads keep going, and quits normally "
            "when the queue is empty. Use File \u2192 Exit or the tray "
            "menu's Exit to quit at any time regardless of this setting.",
            "MainWindow",
        )))
        v.addWidget(close_box)

        # Phase 7 item 11: optional webhook notification.
        webhook_box = QGroupBox(tr("Webhook notifications", "MainWindow"))
        webhook_layout = QVBoxLayout(webhook_box)
        webhook_layout.addWidget(_muted(tr(
            "POST a small JSON payload to a URL on selected events. "
            "HTTPS only. Useful for Discord / Slack / Teams webhooks or "
            "custom automation. The URL is treated as a secret; it's "
            "not included in comprehensive exports.",
            "MainWindow",
        )))
        webhook_url_row = QHBoxLayout()
        webhook_url_row.addWidget(QLabel(tr("Webhook URL:", "MainWindow")))
        self.webhook_url_edit = QLineEdit(
            self.settings.get("webhook_url", "")
        )
        self.webhook_url_edit.setPlaceholderText("https://...")
        self.webhook_url_edit.setAccessibleName(
            tr("Webhook URL", "MainWindow"),
        )
        self.webhook_url_edit.textChanged.connect(
            self._on_webhook_url_changed
        )
        webhook_url_row.addWidget(self.webhook_url_edit, 1)
        webhook_layout.addLayout(webhook_url_row)

        self._webhook_event_checks = {}
        for event_key, event_label in (
            ("per_download", tr("Each completed download", "MainWindow")),
            ("queue_complete", tr("Queue completes successfully", "MainWindow")),
            ("queue_failed", tr("A download fails", "MainWindow")),
        ):
            check = QCheckBox(event_label)
            check.setChecked(event_key in (self.settings.get("webhook_events") or []))
            check.toggled.connect(self._on_webhook_events_changed)
            self._webhook_event_checks[event_key] = check
            webhook_layout.addWidget(check)
        v.addWidget(webhook_box)        

        # Phase 5 item 8: completion action (sleep / shutdown) with
        # optional countdown. Only activates once the user picks a
        # non-none action; defaults to none so no accidental
        # power-off. The countdown is cancellable from the Download
        # page's banner.
        completion_row = QHBoxLayout()
        completion_row.addWidget(QLabel(tr("When the queue finishes:", "MainWindow")))
        self.completion_action_combo = QComboBox()
        self.completion_action_combo.addItem(tr("Do nothing", "MainWindow"), "none")
        self.completion_action_combo.addItem(tr("Sleep", "MainWindow"), "sleep")
        self.completion_action_combo.addItem(tr("Shut down", "MainWindow"), "shutdown")
        idx = self.completion_action_combo.findData(
            self.settings.get("completion_action", "none"),
        )
        self.completion_action_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.completion_action_combo.currentIndexChanged.connect(
            self._on_completion_action_changed
        )
        completion_row.addWidget(self.completion_action_combo)
        completion_row.addWidget(QLabel(tr("after", "MainWindow")))
        self.completion_delay_spin = QSpinBox()
        self.completion_delay_spin.setRange(10, 600)
        try:
            _delay = int(self.settings.get("completion_action_delay_seconds", 60) or 60)
        except (TypeError, ValueError):
            _delay = 60
        self.completion_delay_spin.setValue(_delay)
        self.completion_delay_spin.setSuffix(tr(" s", "MainWindow"))
        self.completion_delay_spin.valueChanged.connect(
            self._on_completion_delay_changed
        )
        completion_row.addWidget(self.completion_delay_spin)
        completion_row.addStretch(1)
        v.addLayout(completion_row)

        return box

    def _build_status_bar(self) -> None:
        self.statusBar().showMessage(tr("Ready", "MainWindow"))
        self._queue_status_label = QLabel("")
        self.statusBar().addPermanentWidget(self._queue_status_label)
        self.queue_manager.summary_changed.connect(self._update_queue_status_label)
        self.queue_manager.summary_changed.connect(self._refresh_nav_badge)
        self._update_queue_status_label()
        self._refresh_nav_badge()
        self._torrent_poll_timer = QTimer(self)
        self._torrent_poll_timer.setInterval(3000)
        self._torrent_poll_timer.timeout.connect(self._poll_torrent_activity)
        self._torrent_poll_timer.start()

    def _torrent_activity(self) -> dict:
        try:
            from core import torrent as torrent_core
            return torrent_core.hub().activity()
        except Exception:  # noqa: BLE001
            return {"active": 0, "queued": 0, "paused": 0, "seeding": 0}

    def _poll_torrent_activity(self) -> None:
        """Torrents change on their own clock, so the status bar and tray are refreshed when their counts change."""
        counts = self._torrent_activity()
        if counts != getattr(self, "_last_torrent_counts", None):
            self._last_torrent_counts = counts
            self._refresh_nav_badge()
            self._update_queue_status_label()
            self._refresh_tray_state()

    def _update_queue_status_label(self) -> None:
        torrents = self._torrent_activity()
        active = self.queue_manager.active_count + torrents["active"]
        queued = len(self.queue_manager.pending_ids) + torrents["queued"]
        paused = self.queue_manager.queue_paused
        battery = self.queue_manager.battery_hold
        metered = self.queue_manager.metered_hold
        # Item 43: metered-connection hold shows a persistent banner
        # with a one-click override. Guarded on _banner_host existing
        # because this method is called from __init__ before
        # _build_ui runs; the flag is only ever True after startup.
        if hasattr(self, "_banner_host"):
            if metered and "metered_hold" not in self._banners:
                self._show_banner(
                    "metered_hold", "warning",
                    tr(
                        "The queue is on hold because this connection is metered.",
                        "MainWindow",
                    ),
                    tr("Resume anyway", "MainWindow"),
                    lambda: self.queue_manager.set_metered_hold(False),
                )
            elif not metered and "metered_hold" in self._banners:
                self._dismiss_banner("metered_hold")
        # #27: colour-blind-safe glyph prefix on the status-bar
        # text. The state is already distinguishable by reading the
        # words, but the glyph makes it visible at a glance and
        # consistent with the glyphs the queue cards, history cards
        # and tray already use (○ ▼ ⏸ ✓ ✗ ✕).
        held_reason = (
            tr("\u23f3 Queue held (metered)", "MainWindow") if metered
            else tr("\U0001F50B Queue held (on battery)", "MainWindow") if battery
            else tr("\u23f8 Queue paused", "MainWindow")
        )
        held = paused or metered or battery
        if held and (active or queued):
            self._queue_status_label.setText(
                tr("{reason} \u2022 {active} active \u2022 {queued} queued",
                   "MainWindow").format(
                    reason=held_reason, active=active, queued=queued,
                )
            )
        elif held:
            # Held-but-empty: this is the case the tray used to strand
            # the user in. Show the state explicitly so Pause All
            # doesn't look like a no-op.
            self._queue_status_label.setText(held_reason)
        elif active or queued:
            self._queue_status_label.setText(
                tr("\u25bc {active} active \u2022 {queued} queued",
                   "MainWindow").format(active=active, queued=queued)
            )
        else:
            self._queue_status_label.setText("")

    def _on_queue_paused_changed(self, paused: bool) -> None:
        """React to the whole-queue hold flag going up or down.

        Shows or hides a persistent banner on the Download page with a
        one-click Resume All. The banner is the primary user-facing
        surface for the hold state - the status bar's short text and
        the tray tooltip are secondary. Without this, the only way to
        discover that a new link is being held was to notice that it
        never progressed, which was the exact bug.

        Guarded on _banner_host existing because this signal is
        connected during __init__ *before* _build_ui runs. Nothing
        actually emits queue_paused_changed until a user clicks Pause
        All, so in practice the host is always there - the guard is
        just insurance against a future caller that fires the signal
        earlier in the lifecycle."""
        if not hasattr(self, "_banner_host"):
            return
        if paused:
            self._show_banner(
                "queue_paused", "info",
                tr(
                    "The queue is paused. New downloads will stay queued "
                    "until you resume it.", "MainWindow",
                ),
                tr("Resume All", "MainWindow"),
                self.queue_manager.resume_all,
            )
        else:
            self._dismiss_banner("queue_paused")
        self._update_queue_status_label()
        self._refresh_tray_state()

    def _wipe_private_session(self) -> None:
        """PART 2: one-click wipe of session-scoped data when private
        mode is active.

        Deliberately narrow: only stores that can carry a private
        title, URL, or thumbnail from this session — the developer
        log, the URL box, and the two in-memory caches. History,
        settings, and cookie profiles are NOT cleared; private
        downloads are already excluded from history at completion
        time, and the remaining stores are managed by their own
        dialogs — wiping them from a top-bar button would be too
        destructive.
        """
        cleared: list = []
        try:
            if self.log_box.toPlainText().strip():
                self.log_box.clear()
                cleared.append(tr("developer log", "MainWindow"))
        except RuntimeError:
            pass
        if self._url_cache:
            self._url_cache.clear()
            cleared.append(tr("cached link data", "MainWindow"))
        # N4: fetches already in flight belong to the wiped session; bump
        # the epoch so their results are ignored instead of refilling the cache.
        self._thumbnail_epoch += 1
        self._thumbnail_pending.clear()
        if self._thumbnail_cache:
            self._thumbnail_cache.clear()
            cleared.append(tr("cached thumbnails", "MainWindow"))
        if self.url_text.toPlainText().strip():
            self.url_text.clear()
            cleared.append(tr("URL box", "MainWindow"))
        if cleared:
            self._toast(
                tr("Wiped: {what}.", "MainWindow").format(what=", ".join(cleared)),
                "success",
            )
        else:
            self._toast(tr("Nothing to wipe.", "MainWindow"), "info")

    def _build_log_box(self) -> QGroupBox:
        box = QGroupBox(tr("Developer console", "MainWindow"))
        v = QVBoxLayout(box)

        toolbar = QHBoxLayout()
        copy_btn = ui_kit.IconPushButton(
            tr("Copy Log", "MainWindow"), "copy", "text",
        )
        copy_btn.clicked.connect(self._copy_log)
        clear_btn = ui_kit.IconPushButton(
            tr("Clear Log", "MainWindow"), "trash-2", "text",
        )
        clear_btn.clicked.connect(self._clear_log)
        toolbar.addWidget(copy_btn)
        toolbar.addWidget(clear_btn)
        toolbar.addStretch(1)
        v.addLayout(toolbar)

        self.log_box = QTextEdit()
        self.log_box.setObjectName("logBox")
        self.log_box.setReadOnly(True)
        self.log_box.setFixedHeight(140)
        v.addWidget(self.log_box)

        return box

    # ------------------------------------------------------------------
    # Small helpers
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Phase 6: toasts + banners
    # ------------------------------------------------------------------

    def _toast(self, message: str, level: str = "info",
               action_text: str = "", on_action=None,
               duration_ms: Optional[int] = None) -> None:
        """Non-blocking feedback. Safe to call before the toast manager
        exists (falls back to the status bar) so startup paths don't
        need to worry about ordering."""
        if not hasattr(self, "_toasts"):
            self.statusBar().showMessage(message, 5000)
            return
        self._toasts.show(message, level, action_text, on_action, duration_ms)

    def _show_banner(self, banner_id: str, level: str, message: str,
                     action_text: str = "", on_action=None) -> None:
        """Insert (or update) a persistent banner on the Download page.

        Calling with the same id twice updates the existing banner's
        text instead of stacking a second one, so a stream of similar
        failures reads as one row that refreshes."""
        existing = self._banners.get(banner_id)
        if existing is not None:
            existing.set_message(message, level)
            # BUG-35: a reused banner must act on the new target, not the
            # one from the first call.
            if on_action is not None:
                old = getattr(existing, "_on_action_cb", None)
                if old is not None:
                    try:
                        existing.action_clicked.disconnect(old)
                    except (RuntimeError, TypeError):
                        pass
                existing.action_clicked.connect(on_action)
                existing._on_action_cb = on_action
            return
        banner = ui_kit.Banner(message, level, action_text)
        if on_action is not None:
            banner.action_clicked.connect(on_action)
            banner._on_action_cb = on_action
        banner.dismissed.connect(lambda bid=banner_id: self._remove_banner(bid))
        self._banners[banner_id] = banner
        # Prepend so the newest banner sits at the top of the page.
        self._banner_host.insertWidget(0, banner)

    def _remove_banner(self, banner_id: str) -> None:
        banner = self._banners.pop(banner_id, None)
        if banner is not None:
            self._banner_host.removeWidget(banner)
            banner.deleteLater()

    def _dismiss_banner(self, banner_id: str) -> None:
        self._remove_banner(banner_id)

    def log(self, message: str) -> None:
        self.log_box.append(message)

    def _copy_log(self) -> None:
        text = self.log_box.toPlainText().strip()
        if not text:
            return
        QApplication.clipboard().setText(text)
        self.log("Log copied to clipboard.")

    def _clear_log(self) -> None:
        self.log_box.clear()

    def _browse_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Choose download folder", self.folder_edit.text())
        if chosen:
            self.folder_edit.setText(chosen)

    def _clear_urls(self) -> None:
        previous = self.url_text.toPlainText()
        self.url_text.clear()
        if previous.strip():
            count = len([line for line in previous.splitlines() if line.strip()])
            self._toast(
                tr("Cleared {n} link(s).", "MainWindow").format(n=count),
                action_text=tr("Undo", "MainWindow"),
                on_action=lambda text=previous: self._restore_url_text(text),
            )

    def _restore_url_text(self, text: str) -> None:
        # Only restore into an empty box; if the user already typed
        # something new, put the old links after it instead of losing either.
        current = self.url_text.toPlainText()
        self.url_text.setPlainText(text if not current.strip() else current.rstrip("\n") + "\n" + text)

    def _offer_history_undo(self, removed: list) -> None:
        self._toast(
            tr("History cleared ({n} entries).", "MainWindow").format(n=len(removed)),
            action_text=tr("Undo", "MainWindow"),
            on_action=lambda entries=removed: self.history_widget.restore_history(entries),
            duration_ms=10000,
        )

    def _clean_url_list(self) -> None:
        from core.utils import clean_url_list
        from core.utils import checksums_from_text
        text = self.url_text.toPlainText()
        result = clean_url_list(text, self._url_rules)
        hashes = {normalize_url(u): h for u, h in checksums_from_text(text).items()}
        self.url_text.setPlainText("\n".join(
            f"{u} {hashes[normalize_url(u)]}" if normalize_url(u) in hashes else u for u in result["kept"]
        ))
        self.log(
            f"Cleaned URL list: kept {len(result['kept'])}, "
            f"removed {result['removed']} duplicate/invalid/rule-blocked entries."
        )
        if result["blocked"]:
            self._url_status_label.setText(
                tr("{count} URL(s) removed by host rules or validation.",
                   "MainWindow").format(count=result["blocked"])
            )

    @staticmethod
    def _extract_url_candidates(text: str) -> list:
        from core.utils import extract_url_candidates
        return extract_url_candidates(text)

    def _url_allowed(self, url: str) -> bool:
        from core.utils import url_allowed
        return url_allowed(url, self._url_rules)
    
    def _preview_urls(self) -> None:
        urls = self._extract_url_candidates(self.url_text.toPlainText())
        if not urls:
            QMessageBox.information(self, tr("URL Preview", "MainWindow"), tr("No URLs were found in the input.", "MainWindow"))
            return
        dialog = URLPreviewDialog(urls, self, proxy=self.options_panel.proxy())
        if dialog.exec():
            from core.utils import checksums_from_text
            hashes = {normalize_url(u): h for u, h in checksums_from_text(self.url_text.toPlainText()).items()}
            accepted = [url for url in dialog.selected_urls() if self._url_allowed(url)]
            self.url_text.setPlainText("\n".join(
                f"{u} {hashes[normalize_url(u)]}" if normalize_url(u) in hashes else u for u in accepted
            ))

    def _manage_url_rules(self) -> None:
        dialog = URLRulesDialog(self)
        dialog.rules_changed.connect(self._on_url_rules_changed)
        dialog.exec()

    def _open_search_sites_dialog(self) -> None:
        """Phase 5 item 11: open the site-search dialog and insert the
        resulting ytsearchN: pseudo-URL into the URL box."""
        from dialogs import SearchSitesDialog
        dlg = SearchSitesDialog(self)
        if dlg.exec() == QDialog.Accepted:
            url = dlg.result_url()
            if url:
                self._insert_url_line(url)
                self.log(f"Added search: {url}")

    def _on_url_rules_changed(self, rules: dict) -> None:
        self._url_rules = rules
        self._schedule_scan()

    def _insert_url_line(self, url: str) -> None:
        current = self.url_text.toPlainText()
        if url in current.splitlines():
            return
        if current.strip():
            self.url_text.appendPlainText(url)
        else:
            self.url_text.setPlainText(url)

    # ------------------------------------------------------------------
    # Ignore list
    # ------------------------------------------------------------------

    def _show_url_context_menu(self, pos) -> None:
        cursor = self.url_text.cursorForPosition(pos)
        cursor.select(cursor.SelectionType.LineUnderCursor)
        line = cursor.selectedText().strip()

        menu = QMenu(self)
        menu.addAction(tr("Cut", "MainWindow"), self.url_text.cut)
        menu.addAction(tr("Copy", "MainWindow"), self.url_text.copy)
        menu.addAction(tr("Paste", "MainWindow"), self.url_text.paste)
        menu.addSeparator()
        ignore_action = None
        if line:
            shown = line if len(line) <= 50 else line[:47] + "..."
            ignore_action = menu.addAction(tr('Don\u2019t auto-add "{line}" again', "MainWindow").format(line=shown))
        menu.addAction(tr("Manage Ignored Links...", "MainWindow"), self._manage_ignored_links)

        chosen = menu.exec(self.url_text.viewport().mapToGlobal(pos))
        if ignore_action is not None and chosen is ignore_action:
            self._add_to_ignore_list(line)

    def _add_to_ignore_list(self, url: str) -> None:
        normalized = normalize_url(url)
        self._ignored_urls.add(normalized)
        save_ignored_urls(list(self._ignored_urls))
        remaining = [ln for ln in self.url_text.toPlainText().splitlines() if ln.strip() != url.strip()]
        self.url_text.setPlainText("\n".join(remaining))
        self.log(f"Won't auto-add {normalized} again (clipboard/watch folder).")

    def _manage_ignored_links(self) -> None:
        dlg = IgnoredLinksDialog(parent=self)
        dlg.ignored_changed.connect(lambda: setattr(self, "_ignored_urls", set(load_ignored_urls())))
        dlg.exec()
        self._ignored_urls = set(load_ignored_urls())
    def _import_urls(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr("Import URLs", "MainWindow"), "", tr("Text files (*.txt);;All files (*)", "MainWindow"))
        if not path:
            return
        try:
            with open(path, "rb") as handle:
                text = handle.read(_MAX_URL_FILE_BYTES).decode("utf-8-sig", errors="ignore")
        except OSError as e:
            self.log(f"Import failed: {e}")
            return
        urls = self._extract_url_candidates(text)
        accepted = [url for url in urls if self._url_allowed(url)]
        for url in accepted:
            self._insert_url_line(url)
        self.log(f"Imported {len(accepted)} URL(s) from {path}; filtered {len(urls) - len(accepted)} by host rules.")

    def _open_advanced_options(self, initial_category: str = "") -> None:
        dialog = AdvancedOptionsDialog(
            self.options_panel.current_settings_dict(),
            self.options_panel.quality_preset_combo.currentText(),
            initial_category,
            self,
        )
        dialog.tools_requested.connect(
            lambda: (self._show_page("settings"), self._show_settings_category("Developer"))
        )
        before_preset = self.options_panel.quality_preset_combo.currentText()
        if not dialog.exec():
            return

        self.options_panel.apply_settings(dialog.options_panel.current_settings_dict())
        preset = dialog.options_panel.quality_preset_combo.currentText()
        # Only touch the profile box when the quick preset actually changed;
        # otherwise pressing OK deselected a saved/built-in profile and cleared
        # every link's chosen format.
        if preset != before_preset:
            self.download_preset_combo.setCurrentIndex(
                max(0, self.download_preset_combo.findData(preset))
            )
        self.media_type_combo.setCurrentIndex(
            self.media_type_combo.findData(self.options_panel.media_type())
        )
        self._refresh_all_quality_options()


    def _open_command_palette(self) -> None:
        run_palette(self, self._build_commands(), self._recent_commands)

    def _confirm_enough_space(self, base_folder: Path) -> bool:
        """Warn before queueing a batch that likely won't fit. The large-
        playlist confirmation already covers this when it is shown, so this
        only speaks up for smaller batches."""
        if getattr(self, "_dry_run_dialog_shown", False):
            return True
        total, _complete = self._estimate_batch_bytes()
        free = free_disk_bytes(str(base_folder))
        shortfall = space_shortfall(total, free)
        if shortfall is None:
            return True
        reply = QMessageBox.warning(
            self, tr("Not enough free space", "MainWindow"),
            tr(
                "This batch needs about {need}, but only {free} is free in\n{folder}.\n"
                "You're about {short} short, so some downloads will probably fail.\n\n"
                "Queue it anyway?", "MainWindow",
            ).format(need=format_size(total), free=format_size(free),
                     folder=base_folder, short=format_size(shortfall)),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        return reply == QMessageBox.Yes

    def _confirm_playlist_dry_run(self, base_folder: Path) -> bool:
        self._dry_run_dialog_shown = False
        specs = self._playlist_dry_run_specs()

        total_items = sum(s["count"] for s in specs)
        if total_items <= PLAYLIST_DRY_RUN_THRESHOLD:
            return True
        self._dry_run_dialog_shown = True

        known_estimates = [s["estimate"] for s in specs if s["estimate"]]
        total_bytes = sum(known_estimates) if known_estimates else None
        size_is_partial = total_bytes is not None and len(known_estimates) < len(specs)

        lines = [
            f"  \u2022 {s['title']}: {s['count']} item(s)"
            + (f", ~{format_size(s['estimate'])}" if s["estimate"] else "")
            for s in specs
        ]
        message = f"About to queue {total_items} playlist items:\n\n" + "\n".join(lines)
        if total_bytes:
            message += f"\n\nEstimated total size: ~{format_size(total_bytes)}"
            if size_is_partial:
                message += " (some videos couldn't be estimated, so the real total may be higher)"

        free = free_disk_bytes(str(base_folder))
        if free is not None:
            message += f"\nFree disk space: {format_size(free)}"
            if total_bytes and total_bytes > free:
                message += "\n\n\u26a0 This may not fit in the available free space."

        message += "\n\nContinue?"

        reply = QMessageBox.question(
            self, tr("Confirm large playlist download", "MainWindow"), message,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        return reply == QMessageBox.Yes


    # ------------------------------------------------------------------
    # Notifications / persistence
    # ------------------------------------------------------------------

    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self._tray_icon = QSystemTrayIcon(self)
        # Base icon for the tray. Prefer the app icon; fall back to the
        # stock media-play glyph if assets/ICON.ico is missing so a run
        # without an icon still shows something recognisable. The
        # per-refresh badge/progress overlay in _do_refresh_tray_state
        # draws on top of this same QIcon.
        _tray_icon_path = _find_app_icon_path()
        if _tray_icon_path is not None:
            self._tray_base_icon = QIcon(str(_tray_icon_path))
        else:
            self._tray_base_icon = self.style().standardIcon(QStyle.SP_MediaPlay)
        self._tray_icon.setIcon(self._tray_base_icon)
        self._tray_icon.setToolTip(APP_NAME)
        menu = QMenu(self)
        restore_action = menu.addAction(tr("Restore Window", "MainWindow"))
        restore_action.triggered.connect(self._restore_from_tray)
        self._tray_status_action = menu.addAction(tr("No downloads", "MainWindow"))
        self._tray_status_action.setEnabled(False)
        menu.addSeparator()
        self._tray_pause_action = menu.addAction(tr("Pause All", "MainWindow"))
        self._tray_pause_action.triggered.connect(self.queue_manager.pause_all)
        self._tray_resume_action = menu.addAction(tr("Resume All", "MainWindow"))
        self._tray_resume_action.triggered.connect(self.queue_manager.resume_all)
        menu.addSeparator()
        exit_action = menu.addAction(tr("Exit", "MainWindow"))
        exit_action.triggered.connect(self._exit_from_tray)
        self._tray_icon.setContextMenu(menu)
        self._tray_icon.activated.connect(self._on_tray_activated)
        self._tray_icon.show()
        QApplication.instance().setQuitOnLastWindowClosed(False)
        self.queue_manager.summary_changed.connect(self._refresh_tray_state)
        self.queue_manager.item_changed.connect(lambda _item_id: self._refresh_tray_state())
        self.queue_manager.item_added.connect(lambda _item_id: self._refresh_tray_state())
        self._do_refresh_tray_state()

    def _refresh_tray_state(self, *_args) -> None:
        """L18: debounce entry point. Restarting the single-shot timer
        on every item signal collapses a burst into one rebuild."""
        if self._tray_icon is None:
            return
        self._tray_refresh_timer.start(200)

    def _do_refresh_tray_state(self) -> None:
        """The actual rebuild. Called from the coalesce timer, and
        directly from _setup_tray for the initial render."""
        if self._tray_icon is None:
            return
        items = list(self.queue_manager.queue_items.values())
        active_items = [item for item in items if item["status"] == "Downloading"]
        queued = sum(item["status"] == "Queued" for item in items)
        paused = sum(item["status"] == "Paused" for item in items)
        verifying = sum(item["status"] == "Verifying" for item in items)
        # Verifying counts as active (the queue manager does too); only the
        # progress average is limited to items that are actually downloading.
        torrents = self._torrent_activity()
        queue_active, queue_paused_items = len(active_items) + verifying, paused      # what Pause / Resume in the tray act on
        active = queue_active + torrents["active"]
        queued += torrents["queued"]
        paused += torrents["paused"]
        tracked = active + queued + paused
        progress = int(sum(item.get("percentage", 0) for item in active_items) / len(active_items)) if active_items else 0
        status = tr("{active} active, {queued} queued, {paused} paused", "MainWindow").format(
            active=active, queued=queued, paused=paused,
        )
        # #27: glyph prefix. Same reasoning as the status bar - the
        # tray menu's status line should be readable at a glance when
        # the user's only view of the app is the tray icon.
        if self.queue_manager.queue_paused:
            status = tr("\u23f8 {status} \u2022 queue held",
                        "MainWindow").format(status=status)
        elif self.queue_manager.metered_hold:
            status = tr("\u23f3 {status} \u2022 metered",
                        "MainWindow").format(status=status)
        elif self.queue_manager.battery_hold:
            status = tr("\U0001F50B {status} \u2022 on battery",
                        "MainWindow").format(status=status)
        tooltip = f"{APP_NAME}\n{status}"
        if active:
            tooltip += f"\nProgress: {progress}%"
        self._tray_icon.setToolTip(tooltip[:127])
        self._tray_status_action.setText(status)
        self._tray_pause_action.setEnabled(queue_active > 0)
        # Enable Resume when there are Paused items *or* when the queue
        # itself is held. The old check ("paused > 0") left the tray's
        # only way to release a held-but-empty queue greyed out - a
        # user who clicked Pause All when nothing was downloading had
        # no tray-side way back, and might not even realise the tray
        # was the wrong place to look.
        self._tray_resume_action.setEnabled(
            queue_paused_items > 0
            or self.queue_manager.queue_paused
            or self.queue_manager.metered_hold
            or self.queue_manager.battery_hold
        )

        # Item 42-44 patch: use the base icon stored in _setup_tray
        # (the app icon, or the stock glyph if the app icon is
        # missing). QIcon.pixmap() scales a multi-resolution .ico down
        # to 64x64 cleanly; a single-resolution .ico also works - Qt
        # smooth-scales it. Null-guard is still needed for the
        # theoretical case of a corrupt / empty icon file.
        pixmap = self._tray_base_icon.pixmap(64, 64)
        if pixmap.isNull():
            pixmap = QPixmap(64, 64)
            pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#202124"))
        badge = QRect(38, 0, 26, 22)
        painter.drawRoundedRect(badge, 10, 10)
        painter.setPen(QColor("white"))
        painter.setFont(QFont("Segoe UI", 9, QFont.Bold))
        painter.drawText(badge, Qt.AlignCenter, str(min(tracked, 99)))
        track = QRect(2, 58, 60, 5)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#737373"))
        painter.drawRoundedRect(track, 2, 2)
        if active:
            painter.setBrush(QColor("#2E8B57"))
            painter.drawRoundedRect(QRect(2, 58, max(3, int(60 * progress / 100)), 5), 2, 2)
        painter.end()
        self._tray_icon.setIcon(QIcon(pixmap))

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _on_tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self._restore_from_tray()

    def _exit_application(self) -> None:
        """File → Exit / Ctrl+Q / tray Exit.

        Sets _force_exit so closeEvent doesn't divert to
        hide-to-tray, then quits only if the window actually closes.
        Before this, File → Exit and Ctrl+Q called self.close()
        directly; with minimize_to_tray on, closeEvent saw the tray
        icon and a clean close-event and hid the window instead - so
        the menu action and Ctrl+Q both looked identical to the X
        button and the app never quit.

        The reset on cancel handles the other half of the bug: if the
        user answered No to the "downloads still running" prompt,
        close() returns False and _force_exit was left True. The next
        X-button click would then skip minimize-to-tray and re-ask the
        same question - surprising, since that click was supposed to
        hide the window. Resetting here restores the normal behavior
        for the next click."""
        self._force_exit = True
        if self.close():
            QApplication.quit()
        else:
            self._force_exit = False

    def _exit_from_tray(self) -> None:
        """Tray menu's Exit. Delegates to _exit_application so the two
        entry points share the same contract - setting _force_exit,
        closing, quitting on success, and clearing the flag on
        cancel."""
        self._exit_application()

    def _show_notification(self, title: str, message: str, success: bool) -> None:
        """Phase 6: prefer an in-window toast when the user can see it,
        and only fall back to a tray balloon when the window is hidden
        or minimized - a balloon for something already on screen is
        just noise. The status bar remains the last-resort fallback."""
        # Item 44: the low-disk warning is also delivered via
        # queue_manager.storage_warning, which main.py turns into an
        # actionable toast (with a "Clean up..." button) AND a
        # persistent banner. Skip the generic version here so the user
        # sees one consistent message, not two toasts for one event.
        if title == tr("Storage Warning", "QueueManager"):
            return
        window_visible = self.isVisible() and not self.isMinimized()
        level = "success" if success else "error"

        if window_visible and hasattr(self, "_toasts"):
            self._toasts.show(f"{title}: {message}", level)
            return

        if self._tray_icon is not None and self._tray_icon.supportsMessages():
            icon = QSystemTrayIcon.Information if success else QSystemTrayIcon.Warning
            self._tray_icon.showMessage(title, message, icon, 6000)
            return
        try:
            if TOAST_AVAILABLE:
                plyer_notification.notify(title=title, message=message, timeout=5)
                return
        except Exception as e:  # noqa: BLE001
            logger.debug(f"Notification error: {e}")
        self.statusBar().showMessage(f"{title}: {message}", 5000)

    def _handle_cli_args(self, args: list) -> None:
        """Item 57: process command-line arguments (file paths and URLs).

        Called from main() with sys.argv[1:] after the window is up
        and the event loop is running. Handles three argument kinds:

          * http/https URLs - inserted directly into the URL box
          * text files (.txt, .urls, .list) - URLs extracted and inserted
          * job files (.jobs.json or any .json) - URLs from the file
            inserted (options are NOT overridden silently; the user's
            current settings are respected, same as if they pasted the
            URLs by hand)

        This is the plumbing that makes "open a .urls file with the
        app" work on Windows once a file association is registered;
        without registration the user can still drag a file onto the
        app's URL box or run `python main.py path/to/file` from a
        terminal.
        """
        from pathlib import Path as _Path
        any_input = False
        torrent_sources: list = []
        for raw in args:
            arg = (raw or "").strip()
            if not arg:
                continue
            if arg.startswith(("http://", "https://")):
                if self._url_allowed(arg):
                    self._insert_url_line(arg)
                    any_input = True
                else:
                    self.log("Skipped a link blocked by your host rules.")
                continue
            mdu_target = _extract_mdu_scheme_url(arg)
            if mdu_target:
                if not self._url_allowed(mdu_target):
                    self.log("Skipped a link blocked by your host rules.")
                    continue
                self._insert_url_line(mdu_target)
                self.log(f"Added from mdu:// link: {mdu_target}")
                any_input = True
                continue
            if arg.lower().startswith("magnet:"):
                torrent_sources.append(arg)
                continue
            path = _Path(arg)
            if not path.is_file():
                continue
            name_lower = path.name.lower()
            if name_lower.endswith(".torrent"):
                torrent_sources.append(str(path))
                continue
            if name_lower.endswith((".txt", ".urls", ".list")):
                try:
                    with open(path, "rb") as handle:
                        text = handle.read(_MAX_URL_FILE_BYTES).decode("utf-8-sig", errors="ignore")
                except OSError as e:
                    self.log(f"Could not read {path.name}: {e}")
                    continue
                urls = self._extract_url_candidates(text)
                accepted = [u for u in urls if self._url_allowed(u)]
                for u in accepted:
                    self._insert_url_line(u)
                self.log(f"Imported {len(accepted)} URL(s) from {path.name}.")
                if accepted:
                    any_input = True
            elif name_lower.endswith((".jobs.json", ".json")):
                from core.queue_manager import import_job_file
                ok, message, payload = import_job_file(str(path))
                if ok and payload:
                    jobs = [j for j in payload["jobs"] if self._url_allowed(j["url"])]
                    for job in jobs:
                        self._insert_url_line(job["url"])
                    self.log(f"Imported {len(jobs)} URL(s) from {path.name}.")
                    any_input = any_input or bool(jobs)
                else:
                    self.log(f"Could not open {path.name}: {message}")
        if torrent_sources:
            # Magnet links and .torrent files go to the Add torrents dialog, where the folder and files are chosen.
            self._show_page("torrents")
            self.torrents_page.add_dialog(torrent_sources)
        elif any_input:
            self._show_page("download")
            self.url_text.setFocus()

    def _on_second_launch(self, args: list) -> None:
        """Another launch (a clicked magnet link, a .torrent file, the shortcut again) handed its arguments over."""
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()
        real = [a for a in args if a and a != "--raise"]
        if real:
            self._handle_cli_args(real)

    def _check_saved_queue_state(self) -> None:
        state = QueueManager.load_saved_state()
        if not state:
            return
        items = state.get("items", {})
        raw_skipped = state.get("skipped_private", 0)
        skipped_private = raw_skipped if isinstance(raw_skipped, int) and raw_skipped >= 0 else 0

        if not items:
            if skipped_private:
                QMessageBox.information(
                    self, tr("Resume Previous Session", "MainWindow"),
                    tr(
                        "{count} private download(s) from the previous session "
                        "can't be resumed (private items aren't saved to disk). "
                        "They have been discarded.",
                        "MainWindow",
                    ).format(count=skipped_private),
                )
            QueueManager.clear_saved_state()
            return

        reply = QMessageBox.question(
            self, tr("Resume Previous Session", "MainWindow"),
            tr(
                "A previous session had {count} download(s) in progress.\n\n"
                "Would you like to restore them to the queue?", "MainWindow",
            ).format(count=len(items)),
        )
        if reply == QMessageBox.Yes:
            session_options = self._current_session_options()
            restored, skipped = self.queue_manager.restore_state(
                state,
                on_item_restored=lambda item_id: self.queue_manager.apply_session_options(
                    item_id, session_options,
                ),
            )
            self.log(f"Restored {restored} download(s) from previous session.")
            if skipped:
                QMessageBox.information(
                    self, tr("Resume Previous Session", "MainWindow"),
                    tr(
                        "{count} private download(s) can't be resumed and were discarded.",
                        "MainWindow",
                    ).format(count=skipped),
                )
        QueueManager.clear_saved_state()

    def _auto_save(self) -> None:
        try:
            self.queue_manager.save_state()
        except Exception as e:  # noqa: BLE001
            logger.error(f"Auto-save error: {e}")

    # ------------------------------------------------------------------
    # History tab wiring
    # ------------------------------------------------------------------

    def _handle_history_action(self, action: str, entry: dict) -> None:
        url = entry.get("url")
        if not url:
            return

        if action == "redownload_current":
            self._redownload_from_history([url])
            return

        settings = entry.get("download_settings") or {}
        if action == "use_settings":
            panel_settings = settings.get("panel") or settings
            if not panel_settings:
                QMessageBox.information(
                    self, tr("Previous Settings", "MainWindow"),
                    tr("This history entry does not contain saved settings.", "MainWindow"),
                )
            else:
                self.options_panel.apply_settings(panel_settings)
                self.media_type_combo.setCurrentIndex(
                    self.media_type_combo.findData(self.options_panel.media_type())
                )
                if settings.get("folder"):
                    self.folder_edit.setText(settings["folder"])
                quick_preset = settings.get("quick_preset")
                if quick_preset is not None:
                    self.options_panel.quality_preset_combo.setCurrentText(quick_preset)
                self._refresh_all_quality_options()
                tab = self.video_tabs.get(url)
                if tab and tab.check_result and tab.check_result.get("valid"):
                    self._restore_history_tab_settings(tab, settings)
                else:
                    self._pending_history_settings[url] = settings
            self._redownload_from_history([url])
            return

        if action not in ("clone", "redownload_previous"):
            return
        raw_options = entry.get("download_options")
        if not isinstance(raw_options, dict) or not raw_options:
            QMessageBox.information(
                self, tr("Clone Previous Download", "MainWindow"),
                tr("This history entry does not contain saved download options.", "MainWindow"),
            )
            return

        options = _clone_safe_options(raw_options)
        clip_range = options.pop("clip_range", None)
        if isinstance(clip_range, dict) and clip_range:
            end_time = clip_range.get("end_time")
            span = {
                "start_time": clip_range.get("start_time", 0.0),
                "end_time": end_time if end_time is not None else float("inf"),
            }
            options["download_ranges"] = lambda info, ydl, _span=span: [dict(_span)]

        folder = Path(entry.get("folder") or settings.get("folder") or self.folder_edit.text())
        title = entry.get("title") or url
        video_id = entry.get("video_id")
        outtmpl = options.get("outtmpl")
        if isinstance(outtmpl, dict):
            outtmpl = outtmpl.get("default")
        outtmpl = outtmpl if isinstance(outtmpl, str) else self.options_panel.current_outtmpl()
        duplicate_action = self._duplicate_action(
            url, video_id, title, folder, outtmpl, allow_overwrite=action != "clone",
        )
        if duplicate_action == "skip":
            return
        reserved_title = None
        if duplicate_action == "overwrite":
            options["overwrites"] = True
            options["continuedl"] = False
            reserved_title = self.queue_manager.reserve_exact_title(folder, title)
        elif action == "clone" or duplicate_action == "anyway":
            if "%(title)s" in outtmpl:
                outtmpl, reserved_title = self.queue_manager.reserve_unique_title(
                    folder, outtmpl, title, True,
                )
            else:
                outtmpl, reserved_title = self.queue_manager.reserve_unique_output_template(folder, outtmpl)
        else:
            reserved_title = self.queue_manager.reserve_exact_title(folder, title)

        # R3: build the full base options dict first, then overlay the
        # history's per-download options on top. Before this, the code
        # set options["outtmpl"] = outtmpl directly (a *relative*
        # template like "%(title)s.%(ext)s") and never called
        # _build_base_options, so:
        #   * yt-dlp wrote the file into the process working directory
        #     instead of the entry's folder - outtmpl was never joined
        #     with `folder`;
        #   * ffmpeg_location / js_runtimes were missing, so merge and
        #     thumbnail-embed steps failed on any machine that relied on
        #     the bundled ffmpeg (which is exactly the configuration
        #     where users tend to hit this path);
        #   * socket_timeout, retries: 0, concurrent_fragment_downloads,
        #     aria2c, speed limit, and the current session's proxy /
        #     cookies / user-agent were all absent.
        #
        # The two-source overlay works because _history_safe_options
        # filters out outtmpl, proxy, cookiefile, cookiesfrombrowser,
        # and user_agent - none of those keys exist in `options`, so
        # base's values (outtmpl = str(folder / outtmpl), the current
        # session's proxy/cookies) survive the update. Everything else
        # in the history (format, postprocessors, merge_output_format,
        # writesubtitles, embedmetadata, sponsorblock_*, and the
        # overwrites/continuedl flags set above for the overwrite
        # branch) lands on top and wins, which is what we want - the
        # history entry is a snapshot of *how* the download was made,
        # and a clone should reproduce that.
        merged_options = self._build_base_options(folder, outtmpl)
        merged_options.update(options)

        # M24.1: item["retry_policy"] is written verbatim into
        # queue-state.json and is NOT covered by persistence's
        # _scrub_download_settings filter. Passing the entire panel dict
        # here (as the old code did when settings["panel"] existed)
        # polluted every persisted retry_policy with the panel's
        # media_type / container / preferred_quality / aria2c settings.
        # Pull out only the keys the retry path actually consumes, and
        # fall back to the live policy if the snapshot lacks them.
        snapshot_panel = settings.get("panel") or {}
        filtered_retry_policy = {
            k: snapshot_panel[k] for k in RETRY_POLICY_KEYS if k in snapshot_panel
        }
        if not filtered_retry_policy:
            filtered_retry_policy = self.options_panel.retry_policy()

        DownloadJob(
            url=url, options=merged_options, title=title, folder=str(folder),
            website=entry.get("website", "Unknown"),
            reserved_folder=str(folder), reserved_title=reserved_title,
            video_id=video_id, download_settings=settings,
            retry_policy=filtered_retry_policy,
        ).enqueue_with(self.queue_manager)
        self.statusBar().showMessage(tr("Cloned download added to the queue.", "MainWindow"), 5000)

    def _redownload_from_history(self, urls: list) -> None:
        existing = self.url_text.toPlainText()
        current_lines = set(existing.splitlines())
        new_urls = [u for u in urls if u not in current_lines]
        if new_urls:
            joined = "\n".join(new_urls)
            self.url_text.setPlainText((existing + "\n" + joined) if existing.strip() else joined)
        self._show_page("download")
        self.log(f"Re-queued {len(urls)} URL(s) from history.")
        self._toast(
            tr("Re-queued {count} URL(s) from history.", "MainWindow").format(count=len(urls)),
            "info",
        )

    # ------------------------------------------------------------------
    # Dependency checking
    # ------------------------------------------------------------------

    def _startup_dependency_check(self) -> None:
        """Phase 6: quietly check for required tools in the background
        and surface a banner if anything is missing, instead of always
        opening a modal dialog. The dialog is still one click away via
        the banner's "Fix it" button."""
        run_in_background(
            run_dependency_checks, self.folder_edit.text(),
            on_done=self._on_startup_dependencies_ready,
        )

    def _on_startup_dependencies_ready(self, results: list) -> None:
        self.log("Startup dependency check: " + summarize_dependency_results(results))
        missing = [r for r in results if r.get("required") and not r.get("ok")]
        if not missing:
            self._dismiss_banner("dependencies")
            return
        names = ", ".join(r["name"] for r in missing)
        self._show_banner(
            "dependencies", "warning",
            tr(
                "Some required tools are missing ({names}). Downloads that need "
                "them will fail until they're installed.", "MainWindow",
            ).format(names=names),
            tr("Fix it", "MainWindow"),
            self._manual_dependency_check,
        )
        self._toast(
            tr("Missing required tools: {names}", "MainWindow").format(names=names),
            "warning",
        )

    def _manual_dependency_check(self) -> None:
        dlg = DependencyDialog(
            self.folder_edit.text(), self.options_panel.proxy(),
            self.options_panel.cookie_ydl_options(), self,
        )
        dlg.results_ready.connect(
            lambda results: self.log("Dependency check: " + summarize_dependency_results(results))
        )
        dlg.exec()

    def _show_stats(self) -> None:
        from tools import StatisticsDashboard
        StatisticsDashboard(self).exec()

    def _open_supported_sites(self, initial_filter: str = "") -> None:
        """Open the supported-sites dialog. `initial_filter` is used by
        the "unsupported URL" banner's action to land the user on the
        exact hostname that failed, rather than an unfiltered list."""
        from dialogs import SupportedSitesDialog
        SupportedSitesDialog(self, initial_filter=initial_filter).exec()

    # ------------------------------------------------------------------
    # Settings export/import/restore
    # ------------------------------------------------------------------

    def _apply_window_level_settings(self, s: dict) -> None:
        # Take ownership of the settings dict up front. Before this,
        # the method only *read* from `s` and relied on every caller
        # having assigned `self.settings = s` first. Two paths today
        # (`_import_settings`, `_restore_settings_backup`) happen to
        # do that, but a future caller that didn't would leave
        # `self.settings` and the widgets pointing at different data
        # — and code that reads from `self.settings` (e.g.
        # _check_thumbnail_embed_compatibility) would silently use
        # the pre-apply value. Doing the assignment here makes the
        # contract "the argument *is* the new settings" explicit and
        # drops the implicit precondition.
        self.settings = s
        self.dark_mode = s.get("dark_mode", False)
        self.theme_mode = s.get("theme_mode", "manual")
        self.options_panel.apply_settings(s)
        self._refresh_download_profile_combo()
        selected_profile_id = s.get("download_profile_id", "")
        if selected_profile_id:
            self._apply_download_profile(selected_profile_id)
        self.media_type_combo.setCurrentIndex(
            self.media_type_combo.findData(self.options_panel.media_type())
        )
        self.folder_edit.setText(s.get("folder", str(Path.home() / "Downloads")))
        self.queue_widget.concurrency_spin.setValue(s.get("max_concurrent_downloads", 2))
        if hasattr(self.queue_widget, "speed_limit_combo"):
            self.queue_widget.speed_limit_combo.setCurrentText(
                s.get("speed_limit", SPEED_LIMIT_OPTIONS[0])
            )
        if hasattr(self.queue_widget, "custom_speed_edit"):
            self.queue_widget.custom_speed_edit.setText(
                s.get("custom_speed", "")
            )
        per_domain_cap = int(s.get("max_concurrent_per_domain", 2) or 2)
        self.queue_widget.per_domain_spin.setValue(per_domain_cap)
        self.queue_manager.set_max_concurrent_per_domain(per_domain_cap)
        # Same pattern as __init__ - see the comment there.
        self.queue_widget.load_scheduled_start(s.get("scheduled_start", ""))
        self.queue_manager.restore_schedule_target(s.get("scheduled_start_at", ""))

        self.queue_widget.notify_on_complete_check.setChecked(s.get("notify_on_complete", True))
        self.queue_widget.notify_all_done_check.setChecked(s.get("notify_only_when_all_done", False))
        self.clipboard_monitor_check.setChecked(s.get("clipboard_monitor", False))
        self.api_check.setChecked(bool(s.get("api_enabled", False)))
        self.start_for_browser_check.setChecked(bool(s.get("start_app_for_browser", False)))
        self.private_mode_check.setChecked(s.get("private_mode", False))
        self.watch_folder_edit.setText(s.get("watch_folder_path", ""))
        self.watch_folder_check.setChecked(s.get("watch_folder_enabled", False))
        if hasattr(self, "pause_on_battery_check"):
            self.pause_on_battery_check.blockSignals(True)
            self.pause_on_battery_check.setChecked(s.get("pause_on_battery", False))
            self.pause_on_battery_check.blockSignals(False)
            self._check_battery()
        if hasattr(self, "pause_on_metered_check"):
            self.pause_on_metered_check.blockSignals(True)
            self.pause_on_metered_check.setChecked(s.get("pause_on_metered", False))
            self.pause_on_metered_check.blockSignals(False)
            if self._qnetinfo is not None:
                self.queue_manager.set_metered_hold(
                    s.get("pause_on_metered", False) and self._qnetinfo.isMetered()
                )
            else:
                self.queue_manager.set_metered_hold(False)
        # Phase 5 item 8: keep the completion combo in sync with the
        # imported/restored settings. Read-only reflection; the user's
        # explicit confirmation flow only fires from manual edits.
        if hasattr(self, "completion_action_combo"):
            idx = self.completion_action_combo.findData(
                s.get("completion_action", "none"),
            )
            self.completion_action_combo.blockSignals(True)
            self.completion_action_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.completion_action_combo.blockSignals(False)
        # Close-button behavior: sync the combo when settings are
        # imported or restored. The validated dict already carries
        # close_behavior (either explicitly set or migrated from
        # minimize_to_tray), so this is straightforward.
        if hasattr(self, "close_behavior_combo"):
            idx = self.close_behavior_combo.findData(
                s.get("close_behavior", "tray_always"),
            )
            self.close_behavior_combo.blockSignals(True)
            self.close_behavior_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.close_behavior_combo.blockSignals(False)
        if hasattr(self, "completion_delay_spin"):
            self.completion_delay_spin.blockSignals(True)
            self.completion_delay_spin.setValue(
                int(s.get("completion_action_delay_seconds", 60) or 60)
            )
            self.completion_delay_spin.blockSignals(False)
        # Phase 7 item 11: sync the webhook URL and event checkboxes
        # when settings are imported or restored.
        if hasattr(self, "webhook_url_edit"):
            self.webhook_url_edit.blockSignals(True)
            self.webhook_url_edit.setText(s.get("webhook_url", ""))
            self.webhook_url_edit.blockSignals(False)
            # Re-run validation styling.
            self._on_webhook_url_changed(s.get("webhook_url", ""))
        if hasattr(self, "_webhook_event_checks"):
            wanted = set(s.get("webhook_events") or [])
            for key, check in self._webhook_event_checks.items():
                check.blockSignals(True)
                check.setChecked(key in wanted)
                check.blockSignals(False)
        # Restore the follow-system checkbox. Must happen before
        # _apply_theme below so the theme_btn label and the checkbox
        # agree with the theme that's about to be applied - and before
        # _sync_theme_with_system, which the timer branch at the end
        # of this method may call.
        #
        # setChecked fires _on_follow_system_toggled if the value
        # actually changed, which would set self.theme_mode again and
        # call _sync_theme_with_system. Both are idempotent - the
        # timer restart and the theme application are cheap and
        # produce the same state the explicit call at the end would.
        self.follow_system_check.setChecked(self.theme_mode == "system")
        # Phase 5 item 7: sync the folder-name edits when settings are
        # imported or restored.
        if hasattr(self, "settings_video_folder_edit"):
            self.settings_video_folder_edit.blockSignals(True)
            self.settings_video_folder_edit.setText(
                s.get("video_folder_name", "Videos")
            )
            self.settings_video_folder_edit.blockSignals(False)
        if hasattr(self, "settings_audio_folder_edit"):
            self.settings_audio_folder_edit.blockSignals(True)
            self.settings_audio_folder_edit.setText(
                s.get("audio_folder_name", "Audio")
            )
            self.settings_audio_folder_edit.blockSignals(False)
        # Items 51, 52: restore the category-folder widgets.
        if hasattr(self, "categorize_enabled_check"):
            self.categorize_enabled_check.setChecked(
                s.get("categorize_enabled", False),
            )
            from core.base import DEFAULT_CATEGORY_FOLDERS
            for cat_key, edit in self._category_folder_edits.items():
                edit.setText(
                    s.get(
                        f"category_folder_{cat_key}",
                        DEFAULT_CATEGORY_FOLDERS.get(cat_key, cat_key.capitalize()),
                    ),
                )
        if hasattr(self, "_aux_subfolder_checks"):
            for aux_key, check in self._aux_subfolder_checks.items():
                check.setChecked(
                    s.get(f"aux_subfolder_{aux_key}", False),
                )

        # Item 13: sync the font-scale combo when settings are imported
        # or restored from a backup.
        if hasattr(self, "font_scale_combo"):
            idx = self.font_scale_combo.findData(s.get("ui_font_scale", 100))
            if idx >= 0:
                self.font_scale_combo.blockSignals(True)
                self.font_scale_combo.setCurrentIndex(idx)
                self.font_scale_combo.blockSignals(False)
        if hasattr(self, "_auto_update_action"):
            self._auto_update_action.setChecked(s.get("auto_check_ytdlp_updates", True))
        if hasattr(self, "_auto_app_update_action"):
            self._auto_app_update_action.setChecked(s.get("auto_check_app_updates", True))
        if hasattr(self, "_app_update_channel_group"):
            wanted = s.get("app_update_channel", "Stable")
            for action in self._app_update_channel_group.actions():
                action.setChecked(action.text() == wanted)
            # Phase 5: keep the Settings → General channel dropdown in
            # sync too - it's a second view onto the same setting.
            if hasattr(self, "_general_channel_combo"):
                self._general_channel_combo.blockSignals(True)
                self._general_channel_combo.setCurrentText(wanted)
                self._general_channel_combo.blockSignals(False)
        # PART 2: sync the layout-direction combo (imported/restored
        # settings can change it).
        if hasattr(self, "layout_direction_combo"):
            idx = self.layout_direction_combo.findData(
                s.get("ui_layout_direction", "auto"),
            )
            self.layout_direction_combo.blockSignals(True)
            self.layout_direction_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.layout_direction_combo.blockSignals(False)
        # Imported / restored settings can carry raw yt-dlp options and the
        # Simple/Advanced level; both live outside the widgets above, so
        # without this the old values stayed active until a restart.
        raw_options.set_active(s.get("raw_ydl_options", ""))
        if hasattr(self, "post_rules_label"):
            self._refresh_rules_summary()
            self.post_download_command_edit.setText(s.get("post_download_command", "") or "")
        if hasattr(self, "simple_picker"):
            self._apply_ui_level(s.get("ui_level"))
            self._sync_simple_picker()
        self._apply_theme(self.dark_mode)
        if self.theme_mode == "system":
            self._sync_theme_with_system()
        else:
            self._theme_sync_timer.stop()

    def _restore_settings_backup(self) -> None:
        from core.base import CONFIG_BACKUP_PATH
        from core.base import restore_config_backup
        if not CONFIG_BACKUP_PATH.exists():
            QMessageBox.information(self, tr("Restore Settings", "MainWindow"), tr("No settings backup was found yet.", "MainWindow"))
            return
        reply = QMessageBox.question(
            self, tr("Restore Settings", "MainWindow"),
            tr("Restore settings from the last backup? This will overwrite your current settings.", "MainWindow"),
        )
        if reply != QMessageBox.Yes:
            return
        if restore_config_backup():
            # Same reasoning as _import_settings: if the apply step
            # raises, don't leave self.settings pointing at the
            # restored file while some widgets still show the
            # pre-restore values — the user would see a mix on the
            # next save. The backup file itself is already in place
            # (that's what restore_config_backup did), so "kept" here
            # means "keep the restored file but don't persist a UI
            # snapshot that doesn't match it".
            try:
                self.settings = load_settings()
                self._apply_window_level_settings(self.settings)
            except Exception as error:  # noqa: BLE001
                logger.error(f"Failed to apply restored settings: {error}")
                QMessageBox.critical(
                    self, tr("Restore Settings", "MainWindow"),
                    tr(
                        "The backup file was restored but couldn't be "
                        "fully applied (error: {err}). Restart the app "
                        "to load it cleanly, or import the backup "
                        "manually from Settings.", "MainWindow",
                    ).format(err=error),
                )
                return
            self.log("Settings restored from backup.")
            QMessageBox.information(self, tr("Restore Settings", "MainWindow"), tr("Settings restored from backup.", "MainWindow"))
        else:
            QMessageBox.critical(self, tr("Restore Settings", "MainWindow"), tr("Could not restore settings from backup.", "MainWindow"))

    def _guard_settings(self) -> dict:
        settings = self.options_panel.current_settings_dict()
        return {"min_free_space_mb": settings.get("min_free_space_mb", 500),
                "duplicate_action": settings.get("duplicate_action", "Ask")}

    def _on_duplicate_skipped(self, url: str, reason: str) -> None:
        if self._guard_settings()["duplicate_action"] == "Skip":
            return
        self._show_notification(
            tr("Already have this", "MainWindow"),
            f"{reason}: {url[:90]}. " + tr("Change 'When a link is already known' in Options to download it again.", "MainWindow"),
            False)

    def _scan_rules(self) -> dict:
        settings = self.options_panel.current_settings_dict()
        return {"mode": settings.get("virus_scan", "Risky files"), "delete": bool(settings.get("virus_scan_delete", False))}

    def _verification_rules(self) -> dict:
        from core.media import verification_rules_from_settings
        return verification_rules_from_settings(self.options_panel.current_settings_dict())

    def _current_session_options(self) -> dict:
        options: dict = {}
        proxy = self.options_panel.proxy()
        if proxy:
            options["proxy"] = proxy
        user_agent = self.options_panel.user_agent()
        if user_agent:
            # M27.1: same fix as _build_base_options — re-injected on
            # restore via QueueManager.apply_session_options, so the
            # legacy "user_agent" key here was dead. Must merge into
            # http_headers, matching the shape yt-dlp actually reads.
            options.setdefault("http_headers", {})["User-Agent"] = user_agent
        # B1: Referer and custom headers also live under http_headers,
        # which is stripped from the saved queue state. Without this
        # re-injection a restored item (or a Retry of one) loses every
        # header the user configured. Must mirror the logic in
        # _build_base_options so a download behaves identically whether
        # it was queued in this session or restored.
        referer = self.options_panel.referer()
        if referer:
            options.setdefault("http_headers", {})["Referer"] = referer
        custom_headers = parse_custom_headers(self.options_panel.custom_headers())
        if custom_headers:
            options.setdefault("http_headers", {}).update(custom_headers)
        # source_address / force_ipv4 / force_ipv6 survive the queue-state
        # scrub, but the user may have changed them mid-session - reset
        # before applying the current value so a stale saved value can't
        # win. (Pop-then-set: an empty current value removes the stale one.)
        for _key in ("source_address", "force_ipv4", "force_ipv6"):
            options.pop(_key, None)
        force_ip = self.options_panel.force_ip_mode()
        if force_ip == "ipv4":
            options["force_ipv4"] = True
        elif force_ip == "ipv6":
            options["force_ipv6"] = True
        source_address = self.options_panel.source_address()
        if source_address:
            options["source_address"] = source_address
        options.update(self.options_panel.cookie_ydl_options())
        return options

    def _current_settings_dict(self) -> dict:
        d = dict(self.settings)
        d["dark_mode"] = self.dark_mode
        d["theme_mode"] = self.theme_mode
        # PART 2: layout direction.
        if hasattr(self, "layout_direction_combo"):
            d["ui_layout_direction"] = (
                self.layout_direction_combo.currentData() or "auto"
            )
        else:
            d["ui_layout_direction"] = self.settings.get("ui_layout_direction", "auto")
        # Item 13: always write ui_font_scale, even when the user has
        # never touched the combo. Without this, a fresh-install
        # settings file would never gain the key and the validation
        # fallback (100) would fire on every load.
        d["ui_font_scale"] = self.settings.get("ui_font_scale", 100)
        try:
            d["window_geometry"] = bytes(self.saveGeometry().toBase64()).decode("ascii")
        except Exception:  # noqa: BLE001
            d["window_geometry"] = self.settings.get("window_geometry", "")
        d["last_page"] = self._current_page_name()
        d["folder"] = self.folder_edit.text()
        d["max_concurrent_downloads"] = self.queue_widget.concurrency_spin.value()
        d["speed_limit"] = (
            self.queue_widget.speed_limit_combo.currentText()
            if hasattr(self.queue_widget, "speed_limit_combo")
            else self.settings.get("speed_limit", SPEED_LIMIT_OPTIONS[0])
        )
        d["custom_speed"] = (
            self.queue_widget.custom_speed_edit.text()
            if hasattr(self.queue_widget, "custom_speed_edit")
            else self.settings.get("custom_speed", "")
        )
        d["max_concurrent_per_domain"] = self.queue_widget.per_domain_spin.value()
        d["scheduled_start"] = self.queue_widget.scheduled_start_edit.text()
        d["scheduled_start_at"] = self.queue_manager.get_schedule_target_iso()
        d["auto_check_ytdlp_updates"] = self._auto_update_action.isChecked()
        d["auto_check_app_updates"] = self._auto_app_update_action.isChecked()
        d["app_update_channel"] = self.settings.get("app_update_channel", "Stable")
        d["last_app_update_check"] = self.settings.get("last_app_update_check", "")
        d["clipboard_monitor"] = self.clipboard_monitor_check.isChecked()
        d["api_enabled"] = self.api_check.isChecked()
        d["start_app_for_browser"] = self.start_for_browser_check.isChecked()
        d["api_port"] = int(self.settings.get("api_port", 8765) or 8765)
        d["private_mode"] = self.private_mode_check.isChecked()
        d["minimize_to_tray"] = bool(self.settings.get("minimize_to_tray", True))
        selected_profile = self.download_preset_combo.currentData() or ""
        d["download_profile_id"] = selected_profile.split(":", 1)[1] if selected_profile.startswith("custom:") else ""
        # Phase 5 item 7: persist folder-name edits from their widgets.
        if hasattr(self, "settings_video_folder_edit"):
            d["video_folder_name"] = (
                self.settings_video_folder_edit.text().strip() or "Videos"
            )
        if hasattr(self, "settings_audio_folder_edit"):
            d["audio_folder_name"] = (
                self.settings_audio_folder_edit.text().strip() or "Audio"
            )
        d["watch_folder_enabled"] = self.watch_folder_check.isChecked()
        d["watch_folder_path"] = self.watch_folder_edit.text()
        if hasattr(self, "pause_on_metered_check"):
            d["pause_on_metered"] = self.pause_on_metered_check.isChecked()
        if hasattr(self, "pause_on_battery_check"):
            d["pause_on_battery"] = self.pause_on_battery_check.isChecked()
        # Close-button behavior: persist the combo value.
        if hasattr(self, "close_behavior_combo"):
            d["close_behavior"] = (
                self.close_behavior_combo.currentData() or "tray_always"
            )
            d["minimize_to_tray"] = d["close_behavior"] != "quit"
        # Phase 5 items 1, 2, 8: persist new settings from widgets.
        if hasattr(self, "completion_action_combo"):
            d["completion_action"] = (
                self.completion_action_combo.currentData() or "none"
            )
        if hasattr(self, "completion_delay_spin"):
            d["completion_action_delay_seconds"] = self.completion_delay_spin.value()
        # bandwidth_schedules and per_site_speed_limits are edited by
        # their dialogs directly into self.settings; just re-emit them
        # so the round trip through persistence includes them.
        d["bandwidth_schedules"] = self.settings.get("bandwidth_schedules", [])
        d["per_site_speed_limits"] = self.settings.get("per_site_speed_limits", {})
        d["per_site_request_delay_ms"] = self.settings.get(
            "per_site_request_delay_ms", {})
        # Phase 7 item 11: persist webhook fields from their widgets.
        if hasattr(self, "webhook_url_edit"):
            d["webhook_url"] = self.settings.get("webhook_url", "")
        if hasattr(self, "_webhook_event_checks"):
            d["webhook_events"] = [
                key for key, check in self._webhook_event_checks.items()
                if check.isChecked()
            ]
        d["notify_on_complete"] = self.queue_manager.notify_on_complete
        d["notify_only_when_all_done"] = self.queue_manager.notify_only_when_all_done
        # Items 51, 52: persist new toggles from their widgets.
        if hasattr(self, "categorize_enabled_check"):
            d["categorize_enabled"] = self.categorize_enabled_check.isChecked()
            from core.base import DEFAULT_CATEGORY_FOLDERS
            for cat_key, edit in self._category_folder_edits.items():
                text = edit.text().strip()
                d[f"category_folder_{cat_key}"] = text or (
                    DEFAULT_CATEGORY_FOLDERS.get(cat_key, cat_key.capitalize())
                )
        if hasattr(self, "_aux_subfolder_checks"):
            for aux_key, check in self._aux_subfolder_checks.items():
                d[f"aux_subfolder_{aux_key}"] = check.isChecked()
        d.update(self.options_panel.current_settings_dict())
        return d

    def _export_settings(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export Settings", "ytdlp_gui_settings_export.json", "JSON (*.json)")
        if not path:
            return
        data = self._current_settings_dict()
        reply = QMessageBox.question(
            self, tr("Export Settings", "MainWindow"),
            tr("Include private items (webhook URL, proxy, referer, custom headers, raw yt-dlp options and the "
               "post-download command)?\n\nChoose No to share the file safely; those items stay out of it.",
               "MainWindow"),
            QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel, QMessageBox.No,
        )
        if reply == QMessageBox.Cancel:
            return
        if reply != QMessageBox.Yes:
            from core.base import _DOWNLOAD_SETTINGS_SECRET_KEYS
            for key in set(_DOWNLOAD_SETTINGS_SECRET_KEYS) | {"proxy_password", "proxy_username", "api_token"}:
                data.pop(key, None)
            rules = data.get("post_download_rules")
            if isinstance(rules, list):
                # archive passwords and commands are private too
                data["post_download_rules"] = [
                    {k: v for k, v in r.items() if k not in ("passwords", "command")}
                    if isinstance(r, dict) else r
                    for r in rules
                ]
        tmp = f"{path}.{os.getpid()}.tmp"
        try:
            import json
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(tmp, path)
            self.log(f"Settings exported to {path}")
        except (OSError, TypeError, ValueError) as e:
            try:
                os.remove(tmp)
            except OSError:
                pass
            QMessageBox.critical(self, tr("Export Settings", "MainWindow"), str(e))

    def _import_settings(self) -> None:
        from core.base import validate_settings
        path, _ = QFileDialog.getOpenFileName(self, "Import Settings", "", "JSON (*.json);;All files (*)")
        if not path:
            return
        try:
            import json
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError) as e:
            QMessageBox.critical(self, tr("Import Settings", "MainWindow"), str(e))
            return
        if not isinstance(raw, dict):
            QMessageBox.critical(
                self, tr("Import Settings", "MainWindow"),
                tr("That file doesn't look like an exported settings file.", "MainWindow"),
            )
            return

        current = self._current_settings_dict()
        merged = validate_settings(raw, base=current)

        risky_command = (merged.get("post_download_command") or "").strip()
        current_command = (current.get("post_download_command") or "").strip()
        if risky_command and risky_command != current_command:
            keep = QMessageBox.warning(
                self, tr("Import Settings - Command Found", "MainWindow"),
                tr(
                    "This settings file includes a post-download command:\n\n"
                    "    {command}\n\n"
                    "Once kept, this command is saved to your settings and runs on "
                    "your computer after every successful download until you change "
                    "or clear it in Settings.\n\n"
                    "Only keep it if you trust where this settings file came from.\n\n"
                    "Keep this command?", "MainWindow",
                ).format(command=risky_command),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if keep != QMessageBox.Yes:
                merged["post_download_command"] = current_command
                self.log("Import Settings: discarded post-download command from imported file (not confirmed).")

        # I1: same confirmation gate for the webhook URL. A webhook
        # silently imported from an untrusted settings file starts
        # POSTing every finished download's title and success flag to
        # that URL - it's the same class of supply-chain risk as an
        # imported command, and the export path already strips it so
        # a hand-made file is the only way it can arrive. Prompt
        # before accepting, and also clear webhook_events when the
        # URL is rejected (events are meaningless without a URL and
        # would silently re-enable on a future import if left set).
        risky_webhook = (merged.get("webhook_url") or "").strip()
        current_webhook = (current.get("webhook_url") or "").strip()
        if risky_webhook and risky_webhook != current_webhook:
            keep = QMessageBox.warning(
                self, tr("Import Settings - Webhook URL Found", "MainWindow"),
                tr(
                    "This settings file includes a webhook URL:\n\n"
                    "    {url}\n\n"
                    "Once kept, every finished download's title and "
                    "success flag is POSTed to that URL (private "
                    "downloads are excluded). If you don't recognise "
                    "this URL, a settings file from someone else could "
                    "be exfiltrating your download history.\n\n"
                    "Only keep it if you trust where this settings file "
                    "came from.\n\n"
                    "Keep this webhook URL?", "MainWindow",
                ).format(url=risky_webhook),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if keep != QMessageBox.Yes:
                merged["webhook_url"] = current_webhook
                merged["webhook_events"] = list(
                    current.get("webhook_events", []))
                self.log(
                    "Import Settings: discarded webhook URL from imported "
                    "file (not confirmed).")

        # Raw yt-dlp flags can hold --exec, and an after-download rule can run a program: the same risk as the
        # command above, so the same confirmation. Declining keeps the current values.
        def _rule_commands(settings: dict) -> set:
            return {str(r.get("command", "")).strip() for r in (settings.get("post_download_rules") or [])
                    if isinstance(r, dict) and r.get("action") == "command" and str(r.get("command", "")).strip()}
        new_commands = _rule_commands(merged) - _rule_commands(current)
        new_raw = (merged.get("raw_ydl_options") or "").strip()
        raw_changed = bool(new_raw) and new_raw != (current.get("raw_ydl_options") or "").strip()
        if new_commands or raw_changed:
            shown = "\n".join(f"    {c}" for c in sorted(new_commands))
            if raw_changed:
                shown += ("\n" if shown else "") + f"    yt-dlp options: {new_raw[:300]}"
            keep = QMessageBox.warning(
                self, tr("Import Settings - Commands Found", "MainWindow"),
                tr("This settings file adds things that can run programs on your computer:\n\n{items}\n\n"
                   "Only keep them if you trust where this settings file came from.\n\nKeep them?", "MainWindow"
                   ).format(items=shown),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if keep != QMessageBox.Yes:
                if new_commands:
                    merged["post_download_rules"] = list(current.get("post_download_rules") or [])
                if raw_changed:
                    merged["raw_ydl_options"] = current.get("raw_ydl_options", "")
                self.log("Import Settings: discarded commands and raw options from the imported file (not confirmed).")

        diff = settings_diff(current, merged)
        if not diff:
            self._toast(
                tr("Nothing to change - the imported file matches your current settings.", "MainWindow"),
                "info",
            )
            return

        def _short(value, limit: int = 60) -> str:
            text = value if isinstance(value, str) else repr(value)
            text = text.replace("\n", " ")
            return text if len(text) <= limit else text[:limit - 1] + "\u2026"

        max_rows = 25
        rows = [f"  \u2022 {key}: {_short(old)} \u2192 {_short(new)}" for key, old, new in diff[:max_rows]]
        if len(diff) > max_rows:
            rows.append(tr("  \u2026 and {count} more change(s).", "MainWindow").format(count=len(diff) - max_rows))

        message = tr(
            "The imported file would change {count} setting(s):\n\n{rows}",
            "MainWindow",
        ).format(count=len(diff), rows="\n".join(rows))
        reply = QMessageBox.question(
            self, tr("Confirm Settings Import", "MainWindow"),
            message + "\n\n" + tr("Apply these changes?", "MainWindow"),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        # Apply the merged settings. If the apply step raises
        # partway through — a widget removed in a future refactor,
        # a value the widget refuses, an exception from the panel's
        # own apply_settings — we must not leave self.settings set
        # to the imported state while only some widgets reflect it:
        # _current_settings_dict on the next save would write a mix
        # of imported and pre-import values, and the user would
        # think the import succeeded. Roll back to `current` so
        # what's on disk matches what the widgets show.
        previous_settings = current
        try:
            self.settings = merged
            self._apply_window_level_settings(self.settings)
        except Exception as error:  # noqa: BLE001
            self.settings = previous_settings
            try:
                self._apply_window_level_settings(self.settings)
            except Exception as rollback_error:  # noqa: BLE001
                logger.error(
                    f"Settings rollback after failed import also failed: "
                    f"{rollback_error}"
                )
            QMessageBox.critical(
                self, tr("Import Settings", "MainWindow"),
                tr(
                    "The imported settings couldn't be fully applied "
                    "(error: {err}). Your previous settings have been "
                    "kept.", "MainWindow",
                ).format(err=error),
            )
            return
        self.log(f"Settings imported from {path} ({len(diff)} change(s)).")

    # ------------------------------------------------------------------
    # Shutdown
    # ------------------------------------------------------------------

    def changeEvent(self, event) -> None:
        """Deliberately does NOT hide to tray on minimize.

        The previous implementation hid the window whenever
        `isMinimized()` became True. Qt reports that state for *every*
        minimize path - the minimize button, a click on the taskbar
        icon, `Win+Down`, and programmatic minimize - so "the user
        clicked the minimize button" and "the user clicked the
        taskbar icon" were indistinguishable from inside this handler,
        and both hid the window entirely (removing it from the
        taskbar).

        That's not what the `minimize_to_tray` setting means. The
        onboarding text reads "Minimize to the system tray when I
        *close* the window" and the tooltip says "the X button" -
        both describe close-to-tray, not minimize-to-tray. `closeEvent`
        below already implements that. This method is now a pure
        passthrough: minimize behaves normally (window stays on the
        taskbar, one click on the taskbar icon restores it), and only
        the X button hides the app to the tray.
        """
        super().changeEvent(event)

    def _should_hide_to_tray(self) -> bool:
        """Decide whether the X button should hide to tray or quit.

        Centralized so the decision is testable and so closeEvent has
        exactly one branch to reason about. Three inputs:

          * Is a tray available at all? (No tray → must quit.)
          * Is this an explicit quit request? (File → Exit / tray Exit
            sets `_force_exit`, which always wins.)
          * What does the user's close_behavior setting say?

        close_behavior:
          * "tray_always"   → always hide (the pre-existing behavior).
          * "tray_if_active" → hide only if the queue has unfinished
            work (Queued / Downloading / Verifying / Paused / Failed-
            with-retry-pending). Otherwise quit, so a user with an
            empty queue doesn't accumulate tray icons.
          * "quit"          → always quit (still shows the active-
            downloads confirmation if any are running).
        """
        if self._tray_icon is None:
            return False
        if self._force_exit:
            return False
        behavior = self.settings.get("close_behavior", "tray_always")
        if behavior == "quit":
            return False
        if behavior == "tray_if_active":
            torrents = self._torrent_activity()
            return self.queue_manager.has_unfinished_work() or bool(torrents["active"] or torrents["queued"])
        # "tray_always" and any unrecognized value (which validate_settings
        # wouldn't actually produce, but defensive).
        return True

    def closeEvent(self, event) -> None:
        if self._should_hide_to_tray():
            event.ignore()
            self.hide()
            return
        active = self.queue_manager.active_count + self._torrent_activity()["active"]
        if active > 0:
            reply = QMessageBox.question(
                self, tr("Downloads Still Running", "MainWindow"),
                tr(
                    "{count} download(s) are still running.\n\n"
                    "Quit and stop them? Progress so far is kept on disk and "
                    "the queue state records them as Paused, so they can be "
                    "resumed next time the app starts.",
                    "MainWindow",
                ).format(count=active),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                event.ignore()
                # If this close was triggered by _exit_application (which
                # set _force_exit=True) and the user just declined to
                # quit, reset the flag so the next X-button click goes
                # back to normal minimize-to-tray behavior instead of
                # re-asking the same question. Without this, one cancelled
                # "Exit" turned every future X-click into a "quit?"
                # prompt.
                self._force_exit = False
                return
        shutdown_saved = True
        try:
            drained = self.queue_manager.shutdown(graceful_timeout_ms=5000)
            if active and not drained:
                self.log(
                    "Shutdown: one or more downloads didn't stop within 5s. "
                    "Partial files are left as-is; the queue state records "
                    "them as Paused so they can be resumed next launch."
                )

            # L17: flush any debounced history write before saving
            # settings. Otherwise a burst of completions right before
            # exit could leave the last few entries unsaved.
            try:
                self.history_widget.flush_pending_save()
            except Exception as error:  # noqa: BLE001
                logger.error(f"Error flushing history on exit: {error}")

            if not save_settings(self._current_settings_dict()):
                QMessageBox.warning(
                    self, tr("Settings Not Saved", "MainWindow"),
                    tr(
                        "Your settings couldn't be saved (disk full, permissions, or a similar "
                        "issue - see {log_path} for details). The app will still close, but "
                        "your changes from this session may not be there next time.", "MainWindow",
                    ).format(log_path=LOG_PATH),
                )
            if not self.queue_manager.save_state():
                logger.error("The queue state could not be saved on exit")
                shutdown_saved = False
            backup_config()
        except Exception as e:  # noqa: BLE001
            logger.error(f"Error during shutdown: {e}")
            shutdown_saved = False
        try:
            if hasattr(self, "torrents_page"):
                self.torrents_page.shutdown()              # saves every torrent's progress
        except Exception as e:  # noqa: BLE001
            logger.error(f"Error stopping torrents on exit: {e}")
        # Record a clean exit so the next launch skips the crash-recovery
        # dialog - but only when the save worked; after a failed save the
        # stale queue file should still trigger recovery next time.
        if shutdown_saved:
            try:
                from core.base import mark_session_clean
                mark_session_clean()
            except Exception:  # noqa: BLE001
                pass
        super().closeEvent(event)

        # With a tray icon present, _setup_tray calls
        # setQuitOnLastWindowClosed(False) so Qt doesn't exit the event
        # loop when the last window closes - the process would otherwise
        # stay alive with only a tray icon and the single-instance lock
        # would block a relaunch. Without this explicit quit(), turning
        # "Minimize to tray" off didn't actually make the X button quit
        # the app the way the onboarding tooltip promises; it just
        # closed the window and left the process running.
        #
        # Idempotent: if the tray isn't available (and Qt's default
        # quitOnLastWindowClosed is still True), the event loop would
        # have quit on its own; this call is a harmless no-op in that
        # case. If the user cancelled the "downloads still running"
        # prompt above, we never reach this line.
        QApplication.quit()

def _cli_main(argv: list) -> int:
    """Headless batch download (no Qt at all); see ``core.integration.cli_main``."""
    from core.integration import cli_main
    return cli_main(argv)


def _unregister_defaults() -> int:
    """Run by the uninstaller: take back everything the app wrote for default-app handling, the autostart entry
    and the browser hand-off registration. Best effort; never opens a window."""
    from core import associations, autostart, integration
    for step in (associations.unregister, lambda: autostart.set_enabled(False), integration.uninstall):
        try:
            step()
        except Exception:  # noqa: BLE001 - one failing step must not stop the others
            pass
    return 0


def main() -> None:
    # CLI dispatch: `--cli` is explicit; `--url`/`--urls-file` imply it.
    _argv = [a for a in sys.argv[1:] if a]
    if _argv and _argv[0].startswith("--") and (
        "--cli" in _argv
        or any(a in ("--url", "--urls-file", "--dry-run") for a in _argv)
    ):
        sys.exit(_cli_main(_argv))
    if "--unregister-defaults" in _argv:
        sys.exit(_unregister_defaults())

    # get_app_install_dir, not get_base_path: a pending update from
    # last run is staged next to the *executable*, not in the
    # (already-deleted) _MEIPASS extraction directory. See
    # utils.get_app_install_dir for the full distinction.
    from core.utils import apply_pending_app_update, get_app_install_dir
    apply_pending_app_update(get_app_install_dir())

    # Configure logging now that we know we're starting the app (and
    # not just importing a module for tests). See
    # persistence.configure_logging.
    from core.base import configure_logging
    configure_logging()

    # Windows taskbar icon: set a unique AppUserModelID *before*
    # QApplication is created. Without this, Windows groups the
    # process under the default "python.exe" identity, and the
    # taskbar shows the Python logo regardless of setWindowIcon()
    # (which only affects the window title bar and Alt+Tab).
    #
    # The value must be globally unique. Reverse-domain notation is
    # the convention, but any stable unique string works. Keep it
    # consistent across releases so Windows treats upgrades as the
    # same app (pinned shortcuts stay valid, taskbar position is
    # preserved).
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "media-downloader-ultra"
            )
        except (ImportError, AttributeError, OSError):
            # Non-Windows (ImportError on some builds) or a very
            # old / sandboxed Windows where the API isn't callable.
            # Not fatal: the window icon still works, only the
            # taskbar grouping falls back to python.exe.
            pass

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    from tools import install_qt_translator
    install_qt_translator()
    # Material-style hover / press / focus layers and a click ripple on every
    # button, with no change to any button's size, style rules or behaviour.
    from kit import ButtonEffects, install_accessibility_namer
    ButtonEffects.install(app)
    install_accessibility_namer(app)
    install_menu_style(app)

    # Set the application-wide icon. Qt applies this to every window
    # and dialog created after this call - including the first-run
    # wizard below and every modal opened later. Individual windows
    # (DownloaderWindow, in __init__) also set it, but that's
    # redundant when this runs; the call here makes the assignment
    # visible in one canonical place for anyone reading main().
    _app_icon_path = _find_app_icon_path()
    if _app_icon_path is not None:
        app.setWindowIcon(QIcon(str(_app_icon_path)))

    from core.base import CONFIG_PATH, APP_DATA_DIR, IS_PORTABLE
    # Item 55: portable mode needs its data directory to exist before
    # the single-instance lock file (which lives in it) can be created.
    # In normal mode `Path.home()` always exists, so mkdir(exist_ok=True)
    # is a cheap no-op.
    try:
        APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        QMessageBox.critical(
            None, tr("Cannot start", "MainWindow"),
            tr(
                "The app's data folder could not be created:\n\n"
                "    {path}\n\n"
                "If you are running in portable mode (portable.flag beside "
                "the executable), make sure the folder is writable. "
                "Otherwise check your home directory's permissions.",
                "MainWindow",
            ).format(path=APP_DATA_DIR),
        )
        return
    if IS_PORTABLE:
        # Only log in portable mode so a normal launch has no extra
        # output. Uses print() because configure_logging() hasn't
        # necessarily run yet and this message is diagnostic.
        try:
            print(f"Portable mode: app data stored at {APP_DATA_DIR}")
        except Exception:  # noqa: BLE001
            pass
    lock_path = CONFIG_PATH.with_suffix(".lock")
    instance_lock = QLockFile(str(lock_path))
    # Bump the timeout from 100ms to 1000ms: QLockFile's stale-lock
    # detection runs at most once per tryLock, and the *first*
    # tryLock after a crash may not see the stale file immediately
    # (the default staleLockTime is 30 seconds). A 1-second window
    # gives the detector more chances within one call, and a user
    # staring at the "already running" dialog can decide whether to
    # wait or investigate. Not a data-integrity issue — the lock is
    # still held by exactly one process at a time — just a smoother
    # post-crash recovery.
    if not instance_lock.tryLock(1000):
        # A magnet link, .torrent file or browser hand-off started this copy: give it to the running one.
        from instance import send_to_running, socket_name
        if "--background" in sys.argv[1:]:
            return          # started by Windows at sign-in while a copy is already running: nothing to do
        # The running copy takes the lock before it starts listening, so try again for a few seconds.
        if send_to_running(socket_name(str(APP_DATA_DIR)), [a for a in sys.argv[1:] if a], attempts=10, pause_ms=500):
            return
        QMessageBox.critical(
            None,
            tr("Already running", "MainWindow"),
            tr(
                "{app} is already running.\n\n"
                "Only one instance can use the same settings and download "
                "queue at a time - otherwise two copies of the app would "
                "race over the same partial download files.",
                "MainWindow",
            ).format(app=APP_NAME),
        )
        return
    _ = instance_lock
    # The headless server (--serve) takes this same lock, so the two can never run on one data folder together.
    from core.integration import acquire_process_lock
    serve_lock = acquire_process_lock(Path(APP_DATA_DIR) / "mdu_serve.lock")
    if serve_lock is None:
        QMessageBox.critical(
            None, tr("Already running", "MainWindow"),
            tr("The background download service is running with the same data folder. "
               "Close it first (it stops itself when its downloads finish), then open {app} again.",
               "MainWindow").format(app=APP_NAME))
        return
    _ = serve_lock

    # C4: migrate legacy Linux data from ~ to ~/.config/mdu. Must run
    # BEFORE the first_run check — otherwise a user whose data was just
    # migrated would be shown the first-run wizard, which would
    # overwrite their migrated settings with fresh defaults.
    from core.base import migrate_linux_legacy_data
    _migrated_files = migrate_linux_legacy_data()
    if _migrated_files:
        logger.info(
            f"Migrated {len(_migrated_files)} legacy data item(s) from "
            f"~ to {APP_DATA_DIR}"
        )

    first_run = not CONFIG_PATH.exists()
    wizard_make_default = False
    if first_run:
        from dialogs import run_first_run_wizard
        result = run_first_run_wizard()
        if result is None:
            return
        from core.base import validate_settings as _validate_settings
        wizard_make_default = bool(result.pop("make_default", False))
        save_settings(_validate_settings(result))

    # Item 5: after an *update* (not a first run) show a What's New
    # dialog if the new version has release notes. On a first run,
    # stamp last_seen_version = current so a subsequent launch
    # doesn't show it immediately after the wizard.
    if first_run:
        settings_for_whats_new = load_settings()
        if not settings_for_whats_new.get("last_seen_version"):
            settings_for_whats_new["last_seen_version"] = __version__
            save_settings(settings_for_whats_new)
    else:
        from dialogs import maybe_show_whats_new
        shown_version = maybe_show_whats_new(load_settings())
        if shown_version:
            settings_for_whats_new = load_settings()
            settings_for_whats_new["last_seen_version"] = shown_version
            save_settings(settings_for_whats_new)

    # C1 fix: the sentinel is *read* inside DownloaderWindow.__init__
    # and *written* by mark_session_active(). The old order (write,
    # then construct) made the constructor find the sentinel it had
    # just written, so the crash-recovery dialog appeared on every
    # clean start. Construct first (captures the previous session's
    # flag), then mark the new session.
    window = DownloaderWindow()
    from core.base import mark_session_active
    mark_session_active()
    background = "--background" in sys.argv[1:]
    if background and getattr(window, "_tray_icon", None) is not None:
        pass                # start in the tray: no window, no focus change
    elif background:
        window.showMinimized()
    else:
        window.show()
    QTimer.singleShot(2500, window._check_default_setup)
    QTimer.singleShot(600, window._apply_global_hotkey)
    if first_run and wizard_make_default:
        QTimer.singleShot(900, window._make_default_after_wizard)
    # C4: tell the user about the migration (deferred so the toast
    # manager exists — it's built during DownloaderWindow.__init__).
    if _migrated_files:
        QTimer.singleShot(1500, lambda: window._toast(
            tr(
                "Migrated {n} legacy data item(s) from your home folder to {path}.",
                "MainWindow",
            ).format(n=len(_migrated_files), path=APP_DATA_DIR),
            "info",
        ))
    # Item 57: process command-line args (URLs, .urls files, job files)
    # on the next event-loop tick, once the window is up. Using a
    # singleShot rather than a direct call means a slow arg file
    # (e.g. a huge .urls file) can't block the first paint.
    cli_args = [a for a in sys.argv[1:] if a and a != "--background"]
    if cli_args:
        QTimer.singleShot(100, lambda: window._handle_cli_args(cli_args))
    from instance import InstanceServer, socket_name
    instance_server = InstanceServer(socket_name(str(APP_DATA_DIR)), window)
    if not instance_server.listening:
        import logging
        logging.getLogger(__name__).warning("Second launches cannot hand links over: %s", instance_server._server.errorString())
        window.statusBar().showMessage(tr("Links opened from other programs may not reach this window.", "MainWindow"), 15000)
    instance_server.received.connect(window._on_second_launch)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()