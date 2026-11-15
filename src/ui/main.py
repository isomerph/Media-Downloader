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
#   * `from ui.qt_bridge import ...` / `from ui import i18n_qt` -> needs src/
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
    from core.native_host import main as _native_host_main
    sys.exit(_native_host_main())

from core import *  # noqa: F401,F403 — re-export transitional shims
import time
import uuid
from pathlib import Path
from typing import Dict, Optional
import datetime
from surfaces import install_menu_style
from playlist_page import PlaylistPicker
from simple_panel import SimpleFormatPicker, make_level_switch
from command_palette import RawOptionsDialog, run_palette
from appearance import AppearanceDialog, AppearanceManager
from core import command_search, raw_options
from core import format_choice
# If any CLI flag is present, force offscreen Qt *before* PySide6 is
# imported. Do not raise this check into a function: the platform
# plugin is chosen on the first Qt import, and changing QT_QPA_PLATFORM
# afterwards has no effect.
if any(a in sys.argv[1:] for a in ("--cli", "--url", "--urls-file", "--dry-run")):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QByteArray, QEvent, Qt, QTimer, QSize, QRect, QLockFile
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QScrollArea, QLabel, QPushButton, QTextEdit, QLineEdit,
    QFileDialog, QGroupBox, QTabWidget, QMessageBox, QCheckBox, QComboBox, QMenu, QInputDialog,
    QStackedWidget, QListWidget, QListWidgetItem, QSystemTrayIcon, QStyle, QFrame, QToolButton,
    QDialog, QDialogButtonBox, QRadioButton, QSpinBox,
)
from PySide6.QtGui import (
    QAction, QIcon, QPainter, QColor, QPixmap, QFont,
    QShortcut, QKeySequence,
)

from core.pyenv import repair_lazy_imports
repair_lazy_imports()

from core.constants import (
    APP_NAME, __version__, URL_SCAN_DEBOUNCE_MS, URL_CACHE_TTL_SECONDS,
    APP_ICON_PATH,
    MAX_PLAYLIST_ENTRIES_TO_QUEUE, WATCH_FOLDER_POLL_MS, WATCH_FOLDER_URL_RE,
    LOG_PATH, PLAYLIST_DRY_RUN_THRESHOLD, QUALITY_PRESETS,
    QUALITY_PRESET_MAP,
    APP_UPDATE_CHANNELS,
    # Used by __init__ to seed the speed-limit combo's current value
    # from a fresh-or-missing "speed_limit" setting, and by
    # _current_settings_dict / _apply_window_level_settings as the
    # round-trip default. The custom-value parser (utils.parse_speed)
    # is what actually converts the field's text into a rate; this
    # list only supplies the fixed-rate preset names.
    SPEED_LIMIT_OPTIONS,
    # Used by the Downloads settings page's own copy of the
    # parallel-downloads spinner - see _build_download_settings.
    MIN_CONCURRENT_DOWNLOADS, MAX_CONCURRENT_DOWNLOADS_CAP,
    # Renamed "4K HDR" preset - see constants.LEGACY_QUALITY_PRESET_ALIASES.
    normalize_quality_preset,
    # M24.1: filter a historical panel snapshot down to just the retry
    # fields before it becomes an item's retry_policy.
    RETRY_POLICY_KEYS,
)
from core.persistence import (
    load_settings, save_settings, logger, backup_config, load_ignored_urls, save_ignored_urls,
    load_url_rules,
    load_download_profiles, save_download_profiles, settings_diff,
    _scrub_download_settings,
)
import theme
import ui_kit
import icons
from sidebar_nav import NavRailDelegate, NavRailList
from surfaces import FadeStack, install_menu_style
from link_card import LinkCard
from core.utils import (
    validate_url, check_link_status, check_folder_writable, resolve_download_folder,
    resolve_entry_url, resolve_outtmpl_for_entry, resolve_optional_ydl_extras,
    build_aria2c_ydl_options, resolve_playlist_folder, normalize_url, extract_urls_from_text,
    url_matches_host_rules, format_size,
    estimate_playlist_total_size, free_disk_bytes, space_shortfall,
    app_update_repo_configured,
     # Phase 6:
    run_dependency_checks, categorize_error,
    # R-Support: site-support diagnostic hint for the download card.
    site_support_hint, parse_custom_headers
)
from ui.qt_bridge import run_in_background
from core.subscriptions import (
    check_subscription, is_due, load_subscriptions, merge_user_edits, save_subscriptions,
)
from options_panel import OptionsPanel
from advanced_options_dialog import AdvancedOptionsDialog
from video_tab import VideoTabWidget
from core.queue_manager import QueueManager
from queue_widget import QueueWidget
from history_widget import HistoryWidget
from dialogs import (
    DependencyDialog, show_about_dialog, show_shortcuts_dialog,
    summarize_dependency_results, IgnoredLinksDialog, PlaylistDownloadDialog,
    URLPreviewDialog, URLRulesDialog, BandwidthScheduleDialog,
)
from url_drop_text_edit import UrlDropTextEdit, _extract_urls_from_mime
from core.i18n import tr
from update_checker import UpdateCheckMixin
from core.download_job import DownloadJob
from format_dialog import FormatDialog, format_summary_text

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

def _extract_mdu_scheme_url(text: str) -> Optional[str]:
    """If `text` is an mdu:// URL of the form ``mdu://add?url=<url>``
    (or ``mdu://?url=<url>``), return the decoded, validated inner URL.
    Otherwise return None.

    Lets a "Send to Media Downloader" browser bookmarklet, an external
    tool, or a shell script feed a link into the app via a custom URL
    scheme. The scheme itself has to be registered with the OS (a
    packaging concern, not an app concern); this helper handles the
    format once the string has reached the app — whether via argv,
    the clipboard monitor, or a future IPC channel.

    Accepts both ``mdu://add?url=X`` (host=add) and ``mdu://?url=X``
    (host empty) because a bookmarklet can't reliably know which form
    the OS handler will forward.
    """
    if not isinstance(text, str):
        return None
    text = text.strip()
    if not text.lower().startswith("mdu://"):
        return None
    from urllib.parse import urlparse, parse_qs
    try:
        parsed = urlparse(text)
    except ValueError:
        return None
    params = parse_qs(parsed.query)
    url_values = params.get("url") or params.get("u")
    if not url_values:
        return None
    candidate = (url_values[0] or "").strip()
    if not candidate:
        return None
    ok, checked = validate_url(candidate)
    return checked if ok else None

def _muted(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setProperty("role", "muted")
    lbl.setWordWrap(True)
    return lbl


# Phase 2: sidebar nav model. (key, icon_name, translated_label) rows.
# Kept as one module constant so _build_sidebar and _build_ui agree on
# order and count without threading tuples between them.
_NAV_ITEMS = (
    ("download", "download",    "Download"),
    ("queue",    "list-checks", "Queue"),
    ("history",  "history",     "History"),
    ("tools",    "wrench",      "Tools"),
    ("settings", "settings",    "Settings"),
)

# Phase 2: window sizing. 1280x820 matches the approved screenshot
# target; 1024x680 is the smaller approved size and the hard minimum.
DEFAULT_WINDOW_SIZE = (1280, 820)
MIN_WINDOW_SIZE = (1024, 680)

# Phase 3: thumbnail-fetch cap - a runaway 20MB "thumbnail" would sit in
# memory forever, so cap at 2MB, which is plenty for a cover image.
_MAX_THUMBNAIL_BYTES = 2_000_000
# Largest URL list file read on the GUI thread (import, command-line argument).
_MAX_URL_FILE_BYTES = 8 * 1024 * 1024


class _ThumbnailEmbedChoiceDialog(QDialog):
    """Small modal that explains the WebM/embed conflict and asks the
    user how to proceed. Two non-cancel options, plus a remember
    checkbox that persists the choice to settings.

    Kept as a module-level class so it can be unit-tested without
    spinning up the whole app. The static `ask` method returns
    (choice, remember) where choice is "mkv" | "skip" | "cancel"."""

    def __init__(self, reason: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Thumbnail embedding not supported", "MainWindow"))
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 16)
        layout.setSpacing(12)

        header = QLabel(tr("Thumbnail embedding not supported for this format", "MainWindow"))
        header.setProperty("role", "header")
        header.setWordWrap(True)
        layout.addWidget(header)

        body_text = {
            "video_webm": tr(
                "You've chosen WebM as the video container. WebM can't hold "
                "an embedded thumbnail, so the thumbnail would be written "
                "next to the video instead of attached to it.",
                "MainWindow",
            ),
            "video_auto_maybe_webm": tr(
                "Your container is set to \"Auto\". YouTube's higher-quality "
                "streams (VP9 / AV1) merge into a .webm file, which can't "
                "hold an embedded thumbnail. H.264-only sources are fine, "
                "so this only affects some downloads.",
                "MainWindow",
            ),
            "audio_auto_maybe_webm": tr(
                "Your audio format is set to \"Auto (keep original)\". Most "
                "video sites serve the audio inside a .webm container, "
                "which can't hold an embedded thumbnail.",
                "MainWindow",
            ),
            "audio_wav": tr(
                "WAV files can't hold an embedded thumbnail. The thumbnail "
                "would be written next to the audio instead.",
                "MainWindow",
            ),
        }.get(reason, tr("The chosen format can't hold an embedded thumbnail.", "MainWindow"))

        body = QLabel(body_text)
        body.setWordWrap(True)
        layout.addWidget(body)

        layout.addSpacing(4)
        prompt = QLabel(tr("What would you like to do?", "MainWindow"))
        prompt.setProperty("role", "title")
        layout.addWidget(prompt)

        self.mkv_radio = QRadioButton(tr(
            "Switch to a compatible container (MKV for video, Opus for audio) and embed",
            "MainWindow",
        ))
        self.mkv_radio.setChecked(True)
        layout.addWidget(self.mkv_radio)

        mkv_hint = QLabel(tr(
            "Lossless remux — no re-encoding, no quality change. Only the "
            "container extension changes.",
            "MainWindow",
        ))
        mkv_hint.setProperty("role", "muted")
        mkv_hint.setWordWrap(True)
        mkv_hint.setIndent(24)
        layout.addWidget(mkv_hint)

        self.skip_radio = QRadioButton(tr(
            "Keep the current format and don't embed — download the thumbnail alongside",
            "MainWindow",
        ))
        layout.addWidget(self.skip_radio)

        skip_hint = QLabel(tr(
            "The image file stays next to the video or audio file instead "
            "of being attached.",
            "MainWindow",
        ))
        skip_hint.setProperty("role", "muted")
        skip_hint.setWordWrap(True)
        skip_hint.setIndent(24)
        layout.addWidget(skip_hint)

        self.remember_check = QCheckBox(tr("Remember my choice for future downloads", "MainWindow"))
        self.remember_check.setChecked(False)
        layout.addSpacing(6)
        layout.addWidget(self.remember_check)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel,
        )
        buttons.button(QDialogButtonBox.Ok).setText(tr("Continue", "MainWindow"))
        buttons.button(QDialogButtonBox.Ok).setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.finished.connect(self.deleteLater)

    @classmethod
    def ask(cls, parent, reason: str):
        dlg = cls(reason, parent)
        accepted = dlg.exec() == QDialog.Accepted
        if not accepted:
            return "cancel", False
        choice = "mkv" if dlg.mkv_radio.isChecked() else "skip"
        return choice, dlg.remember_check.isChecked()

class DownloaderWindow(QMainWindow, UpdateCheckMixin):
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
        from core.persistence import session_crashed_last_time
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

        from ui.qt_bridge import QueueManagerAdapter, init_scheduler
        self._qt_scheduler = init_scheduler(self)
        self._core_queue_manager = QueueManager(scheduler=self._qt_scheduler)
        self.queue_manager = QueueManagerAdapter(self._core_queue_manager, self)
        self.queue_manager.verification_rules_provider = self._verification_rules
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
            from core.constants import DEFAULT_CATEGORY_FOLDERS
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
                icons.pixmap(icon_name, palette["on_container"], 18, 2),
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
        choice_row.addWidget(QLabel(tr("Download as", "MainWindow")))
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
        v = QVBoxLayout(box)

        self.url_text = UrlDropTextEdit()
        self.url_text.setFixedHeight(90)
        self.url_text.setPlaceholderText(tr("Paste one or more links, one per line...", "MainWindow"))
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
        from browser_login import webengine_available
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

        cards_row = QHBoxLayout()
        cards_row.setSpacing(12)
        for icon_name, translated_title, translated_description, callback in items:
            cards_row.addWidget(self._build_tool_card(
                icon_name, translated_title, translated_description, callback,
            ))
        cards_row.addStretch(1)
        section_layout.addLayout(cards_row)
        return section

    def _build_tool_card(self, icon_name: str, title: str, description: str, on_click) -> QGroupBox:
        box = QGroupBox()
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
            from browser_login import webengine_available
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
        from browser_login import LoginBrowserDialog
        LoginBrowserDialog(parent=self).exec()

    def _open_media_inspector(self) -> None:
        from media_tools_dialog import MediaInspectorDialog
        MediaInspectorDialog(parent=self).exec()

    def _open_metadata_editor(self) -> None:
        from media_tools_dialog import MetadataEditorDialog
        MetadataEditorDialog(parent=self).exec()

    def _open_ffprobe(self) -> None:
        from media_tools_dialog import FFprobeDialog
        FFprobeDialog(parent=self).exec()

    def _open_duplicate_file_finder(self) -> None:
        from media_tools_dialog import DuplicateFilesDialog
        DuplicateFilesDialog(parent=self).exec()

    def _open_audio_processing(self) -> None:
        """P1 (items 23-30): open the audio-processing dialog."""
        from audio_processing_dialog import AudioProcessingDialog
        AudioProcessingDialog(
            parent=self, default_folder=self.folder_edit.text(),
        ).exec()

    def _open_video_processing(self) -> None:
        """P2 (items 32-41): open the video-processing dialog."""
        from video_processing_dialog import VideoProcessingDialog
        VideoProcessingDialog(
            parent=self, default_folder=self.folder_edit.text(),
        ).exec()

    def _export_diagnostic_bundle(self) -> None:
        """PART 2: package logs + redacted settings + versions for a bug
        report. The user sees exactly what will be included before the
        file is written.
        """
        from core.diagnostics_bundle import create_bundle, describe_bundle_contents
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
        from subscriptions_dialog import SubscriptionsDialog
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
        from post_rules_dialog import PostRulesDialog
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

        browser_row = QHBoxLayout()
        browser_row.addWidget(QLabel(tr("Browser extension (Chrome, Edge, Brave, Firefox):", "MainWindow")), 1)
        self.browser_install_btn = QPushButton(tr("Set up browser integration", "MainWindow"))
        self.browser_install_btn.clicked.connect(self._install_browser_integration)
        browser_row.addWidget(self.browser_install_btn)
        v.addLayout(browser_row)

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

    def _update_queue_status_label(self) -> None:
        active = self.queue_manager.active_count
        queued = len(self.queue_manager.pending_ids)
        paused = self.queue_manager.queue_paused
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
            else tr("\u23f8 Queue paused", "MainWindow")
        )
        held = paused or metered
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
        from core.url_ops import clean_url_list
        result = clean_url_list(self.url_text.toPlainText(), self._url_rules)
        self.url_text.setPlainText("\n".join(result["kept"]))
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
        from core.url_ops import extract_url_candidates
        return extract_url_candidates(text)

    def _url_allowed(self, url: str) -> bool:
        from core.url_ops import url_allowed
        return url_allowed(url, self._url_rules)
    
    def _preview_urls(self) -> None:
        urls = self._extract_url_candidates(self.url_text.toPlainText())
        if not urls:
            QMessageBox.information(self, tr("URL Preview", "MainWindow"), tr("No URLs were found in the input.", "MainWindow"))
            return
        dialog = URLPreviewDialog(urls, self, proxy=self.options_panel.proxy())
        if dialog.exec():
            accepted = [url for url in dialog.selected_urls() if self._url_allowed(url)]
            self.url_text.setPlainText("\n".join(accepted))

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

    # ------------------------------------------------------------------
    # Clipboard watching
    # ------------------------------------------------------------------

    def _api_controller(self):
        if getattr(self, "_api", None) is None:
            from api_bridge import ApiController
            self._api = ApiController(self)
            QApplication.instance().aboutToQuit.connect(self._api.stop)
        return self._api

    def _on_api_toggled(self, checked: bool) -> None:
        port = int(self.settings.get("api_port", 8765) or 8765)
        error = self._api_controller().apply(checked, port)
        if error:
            self.log(error)
            self._toast(error, "error")
            blocker = self.api_check.blockSignals(True)
            self.api_check.setChecked(False)
            self.api_check.blockSignals(blocker)
        elif checked:
            self.log(f"Local API listening on {self._api.url}")

    def _install_browser_integration(self) -> None:
        """Register the native host, turn the local API on, and show how to load the extension."""
        from core import browser_integration
        from core.constants import APP_DATA_DIR
        try:
            browser_integration.install(APP_DATA_DIR)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, tr("Browser integration", "MainWindow"), str(exc))
            return
        self.api_check.setChecked(True)
        folder = browser_integration.extension_dir()
        QMessageBox.information(
            self, tr("Browser integration", "MainWindow"),
            tr("The app side is ready and the local API is on.\n\nNow add the extension from this folder:\n{folder}\n\n"
               "Chrome / Edge / Brave: open the extensions page, switch on Developer mode, choose \"Load unpacked\" and "
               "pick that folder.\nFirefox: open about:debugging, choose \"This Firefox\" > \"Load Temporary Add-on\" and "
               "pick manifest.json in that folder.", "MainWindow").replace("{folder}", str(folder)))

    def _copy_api_token(self) -> None:
        QApplication.clipboard().setText(self._api_controller().token)
        self._toast(tr("API token copied.", "MainWindow"), "info")

    def _on_clipboard_monitor_toggled(self, checked: bool) -> None:
        if checked:
            try:
                self._last_seen_clipboard = QApplication.clipboard().text()
            except Exception:  # noqa: BLE001
                self._last_seen_clipboard = ""
            self._clipboard_timer.start(1200)
            self.log("Clipboard watching enabled - copy a video link to auto-add it.")
        else:
            self._clipboard_timer.stop()

    def _poll_clipboard(self) -> None:
        try:
            current = QApplication.clipboard().text()
        except Exception:  # noqa: BLE001
            current = self._last_seen_clipboard
        if current != self._last_seen_clipboard:
            self._last_seen_clipboard = current
            candidate = current.strip()
            mdu_target = _extract_mdu_scheme_url(candidate)
            if mdu_target:
                if (normalize_url(mdu_target) not in self._ignored_urls
                        and self._url_allowed(mdu_target)):
                    self._insert_url_line(mdu_target)
                    self.log(f"Clipboard: added {mdu_target} (from mdu:// link)")
                    self._toast(
                        tr("Added from clipboard: {url}", "MainWindow").format(
                            url=mdu_target),
                        "info",
                    )
                return
            already_in_box = candidate in self.url_text.toPlainText()
            if already_in_box:
                return
            for url in self._extract_url_candidates(candidate):
                if normalize_url(url) in self._ignored_urls:
                    continue
                if not self._url_allowed(url):
                    self.log(f"Clipboard: blocked by URL host rules: {url}")
                    continue
                if self.history_widget.url_in_history(url):
                    self.log(f"Clipboard: {url} was already downloaded before - added anyway, remove if not wanted.")
                self._insert_url_line(url)
                self.log(f"Clipboard: added {url}")
                self._toast(
                    tr("Added from clipboard: {url}", "MainWindow").format(url=url),
                    "info",
                )

    # ------------------------------------------------------------------
    # Watch folder
    # ------------------------------------------------------------------

    def _browse_watch_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose folder to watch", self.watch_folder_edit.text())
        if path:
            self.watch_folder_edit.setText(path)

    def _on_watch_folder_toggled(self, checked: bool) -> None:
        self.watch_folder_edit.setEnabled(checked)
        self.watch_folder_browse_btn.setEnabled(checked)
        self._refresh_watch_folder_timer()

    def _on_watch_folder_path_changed(self, _text: str) -> None:
        """Restart the watch-folder poll when the path edit changes.

        Called for every keystroke, paste, and Browse-selected path.
        Clearing `_watch_folder_seen` here means a file that was
        already sitting in the newly-picked folder is processed on the
        next tick rather than being skipped as if it had been seen
        before - the seen-cache is keyed by full path, so the entries
        from a previous folder would never have matched anyway, but
        clearing it makes the transition explicit.
        """
        self._watch_folder_seen.clear()
        self._refresh_watch_folder_timer()

    # ------------------------------------------------------------------
    # Item 43: metered-connection detection
    # ------------------------------------------------------------------

    def _setup_metered_detection(self) -> None:
        """Initialise QNetworkInformation and wire its isMeteredChanged
        signal to _on_metered_changed.

        Safe to call when PySide6.QtNetwork is unavailable (very old
        PySide6), when the platform backend refuses to load, or when
        the backend doesn't support the Metered feature. In every
        failure case `self._qnetinfo` stays None and the settings
        toggle becomes a harmless no-op.

        Loading the backend: Qt 6.7 deprecated
        QNetworkInformation.load(features) - the feature-flag argument
        was never actually honored by the backends (they always loaded
        whatever they could and ignored the filter), so the correct
        call is QNetworkInformation.loadDefaultBackend(). We prefer
        it when it exists and fall back to the older API with the
        deprecation warning suppressed on older PySide6 builds, since
        the observable outcome (loaded vs not) is identical either
        way and the Metered support check below is what actually
        decides whether the feature is usable."""
        try:
            from PySide6.QtNetwork import QNetworkInformation
        except ImportError:
            return
        try:
            if hasattr(QNetworkInformation, "loadDefaultBackend"):
                # Qt 6.7+ (and PySide6 versions that ship with it).
                # Returns False when no platform backend is available
                # (e.g. a minimal Linux image without NetworkManager,
                # or a headless CI runner with no network at all).
                if not QNetworkInformation.loadDefaultBackend():
                    return
            else:
                # Qt 6.1-6.6 / older PySide6: fall back to the
                # deprecated call. The warning it emits is a Qt
                # version marker, not an actionable signal to the
                # user - the app's behaviour is identical either way,
                # so suppressing it here avoids polluting stderr on
                # every launch for users who can't upgrade PySide6.
                import warnings
                with warnings.catch_warnings():
                    warnings.filterwarnings(
                        "ignore",
                        category=DeprecationWarning,
                        message=r".*QNetworkInformation\.load.*",
                    )
                    if not QNetworkInformation.load(
                        QNetworkInformation.Feature.Metered,
                    ):
                        return
            info = QNetworkInformation.instance()
        except (RuntimeError, AttributeError):
            return
        if info is None:
            return
        try:
            if not info.supports(QNetworkInformation.Feature.Metered):
                return
        except AttributeError:
            return
        self._qnetinfo = info
        info.isMeteredChanged.connect(self._on_metered_changed)
        # The "Pause on metered" checkbox is created disabled (its
        # setEnabled call in _build_automation_box ran while
        # `_qnetinfo` was still None, i.e. before this method had a
        # chance to detect whether the backend supports the feature).
        # Now that detection has succeeded, enable the checkbox so
        # the user can actually tick it. Only the *enabled* state
        # depends on detection — the *checked* state is restored
        # separately further down in __init__.
        if hasattr(self, "pause_on_metered_check"):
            self.pause_on_metered_check.setEnabled(True)
        # Apply the initial state so a user who launched on an already-
        # metered connection sees the hold immediately.
        if self.settings.get("pause_on_metered", False) and info.isMetered():
            self.queue_manager.set_metered_hold(True)

    def _on_metered_changed(self, metered: bool) -> None:
        if not self.settings.get("pause_on_metered", False):
            return
        self.queue_manager.set_metered_hold(metered)
        if metered:
            self.log("Connection is metered; holding the queue.")
        else:
            self.log("Connection is no longer metered; releasing the queue.")

    def _on_pause_on_metered_toggled(self, checked: bool) -> None:
        self.settings["pause_on_metered"] = bool(checked)
        if self._qnetinfo is None:
            return
        if checked:
            self.queue_manager.set_metered_hold(self._qnetinfo.isMetered())
        else:
            self.queue_manager.set_metered_hold(False)

    # ------------------------------------------------------------------
    # Phase 7 item 11: remote notification webhook
    # ------------------------------------------------------------------

    def _on_webhook_event(self, event_kind: str, title: str, success: bool) -> None:
        """Fire the configured webhook (if any) for this event.

        Runs the HTTP POST on the heavy pool so a slow endpoint or an
        unreachable host can't block the GUI. The result is logged but
        never surfaced as a notification: a webhook failure is the
        user's own configuration problem and shouldn't be mixed into
        the app's normal error reporting.
        """
        url = str(self.settings.get("webhook_url", "") or "").strip()
        if not url or not url.startswith("https://"):
            return
        if event_kind not in (self.settings.get("webhook_events") or []):
            return
        payload = {
            "event": event_kind,
            "title": title,
            "success": success,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "app": APP_NAME,
            "version": __version__,
        }
        from core.workers import heavy_pool
        proxy = self.options_panel.proxy()   # read on the GUI thread
        run_in_background(
            self._post_webhook, url, payload, proxy,
            on_done=lambda result: self._on_webhook_done(event_kind, result),
            pool=heavy_pool,
        )

    def _post_webhook(self, url: str, payload: dict, proxy: str = ""):
        """Worker-thread body. Returns (ok, status_or_error).

        `proxy` is the string captured on the GUI thread by
        `_on_webhook_event`. This method must not read any Qt widget
        itself - it runs on a worker thread.
        """
        import json
        import urllib.error
        import urllib.request
        from core.utils import build_proxy_opener
        try:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=data,
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": f"{APP_NAME.replace(' ', '-')}/{__version__}",
                },
            )
            opener = build_proxy_opener(proxy)
            with opener.open(req, timeout=10) as resp:
                return True, getattr(resp, "status", 200)
        except urllib.error.HTTPError as error:
            error.close()          # the error owns the response body; release it
            return False, f"HTTP {error.code}"
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            return False, str(error)

    def _on_webhook_done(self, event_kind: str, result) -> None:
        ok, detail = result if isinstance(result, tuple) else (False, result)
        if ok:
            self.log(f"Webhook: {event_kind} delivered (HTTP {detail}).")
        else:
            # Log only - a webhook failure shouldn't interrupt the user.
            self.log(f"Webhook: {event_kind} failed: {detail}")

    def _on_close_behavior_changed(self, _index: int) -> None:
        value = self.close_behavior_combo.currentData() or "tray_always"
        self.settings["close_behavior"] = value
        # Keep the legacy key in sync so any code that still reads it
        # (including a downgrade to an older app version) sees a
        # consistent answer.
        self.settings["minimize_to_tray"] = value != "quit"

    def _on_completion_action_changed(self, _index: int) -> None:
        action = self.completion_action_combo.currentData() or "none"
        if action != "none":
            # Explicit confirmation so a user who clicked by accident
            # isn't surprised when their machine powers off later.
            verb = tr("shut down", "MainWindow") if action == "shutdown" \
                   else tr("sleep", "MainWindow")
            reply = QMessageBox.question(
                self, tr("Confirm automatic action", "MainWindow"),
                tr(
                    "When the queue finishes, the computer will {verb} "
                    "after the configured delay. You can cancel from the "
                    "banner on the Download page.\n\nEnable this?",
                    "MainWindow",
                ).format(verb=verb),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                self.completion_action_combo.blockSignals(True)
                self.completion_action_combo.setCurrentIndex(0)
                self.completion_action_combo.blockSignals(False)
                return
        self.settings["completion_action"] = action

    def _on_completion_delay_changed(self, value: int) -> None:
        self.settings["completion_action_delay_seconds"] = int(value)

    def _on_webhook_url_changed(self, text: str) -> None:
        """Persist the webhook URL, refusing HTTP. The field's
        validation happens on every keystroke; a red border shows the
        problem but the value is still stored so a partial URL doesn't
        silently get lost."""
        value = (text or "").strip()
        # Flag non-HTTPS with a red border (same pattern as the
        # custom-speed field).
        invalid = bool(value) and not value.startswith("https://")
        self.webhook_url_edit.setProperty("invalid", invalid)
        self.webhook_url_edit.style().unpolish(self.webhook_url_edit)
        self.webhook_url_edit.style().polish(self.webhook_url_edit)
        # Store only well-formed values, so a stray "http://" doesn't
        # get saved and then silently used as a webhook.
        self.settings["webhook_url"] = value if (not value or not invalid) else ""

    def _on_webhook_events_changed(self, _checked: bool) -> None:
        self.settings["webhook_events"] = [
            key for key, check in self._webhook_event_checks.items()
            if check.isChecked()
        ]

    # ------------------------------------------------------------------
    # Item 44: storage cleanup
    # ------------------------------------------------------------------

    def _on_storage_warning(self, folder: str, free_bytes: int) -> None:
        """Turn the low-disk signal into a persistent banner + an
        actionable toast. Both call _open_storage_cleanup, which
        offers three non-destructive options."""
        self._show_banner(
            "low_disk", "warning",
            tr(
                "Low disk space ({free} free at {folder}).",
                "MainWindow",
            ).format(free=format_size(free_bytes), folder=folder),
            tr("Clean up...", "MainWindow"),
            lambda: self._open_storage_cleanup(folder),
        )
        self._toast(
            tr(
                "Low disk space: {free} free at {folder}.",
                "MainWindow",
            ).format(free=format_size(free_bytes), folder=folder),
            "warning",
            tr("Clean up...", "MainWindow"),
            lambda: self._open_storage_cleanup(folder),
            duration_ms=12000,
        )

    def _open_storage_cleanup(self, folder: str) -> None:
        from dialogs import StorageCleanupDialog
        dlg = StorageCleanupDialog(
            folder, self.queue_manager,
            history=self.history_widget.history,
            on_changed=self.history_widget.save_now,
            parent=self,
        )
        dlg.exec()


    def _refresh_watch_folder_timer(self) -> None:
        """Start or stop the watch-folder poll from the current state.

        Shared by the checkbox's toggled handler and the path edit's
        textChanged handler so the timer's state always matches
        (checkbox checked AND path non-empty). The log line fires only
        on the inactive-to-active transition, so typing a path one
        character at a time doesn't spam the developer console.

        Before this existed, the timer was started or stopped only
        from the checkbox handler. Every way of arriving at
        "checked + non-empty path" that didn't go through that handler
        - most notably Browse-picking a folder after ticking the box -
        silently left the timer stopped."""
        should_run = (
            self.watch_folder_check.isChecked()
            and bool(self.watch_folder_edit.text().strip())
        )
        if should_run:
            if not self._watch_folder_timer.isActive():
                self.log("Watch folder enabled - links added to files there will be queued automatically.")
                self._watch_folder_timer.start(WATCH_FOLDER_POLL_MS)
        else:
            self._watch_folder_timer.stop()

    def _poll_watch_folder(self) -> None:
        # M20: bail out early on an empty path or a path that isn't a
        # real directory. Path("").glob("*.txt") either raises or (on
        # some platforms) silently resolves to the cwd and starts
        # watching the app folder; a typo'd or deleted path was
        # quietly skipped with no indication the feature was doing
        # nothing.
        text = self.watch_folder_edit.text().strip()
        if not text:
            return
        folder = Path(text)
        if not folder.is_dir():
            # The folder may have been deleted or renamed after being
            # chosen. Stop the timer so we're not waking up every
            # WATCH_FOLDER_POLL_MS to do nothing; toggling the checkbox
            # or fixing the path restarts it.
            if self._watch_folder_timer.isActive():
                self._watch_folder_timer.stop()
                self.log(f"Watch folder stopped: {folder} is not a directory.")
            return
        try:
            candidates = list(folder.glob("*.txt")) + list(folder.glob("*.url")) + list(folder.glob("*.list"))
        except OSError:
            candidates = []

        for path in candidates:
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            if self._watch_folder_seen.get(str(path)) == mtime:
                continue
            try:
                # R-DoS: cap the read at 1 MB, same as the drop handler
                # (url_drop_text_edit._read_text_file_safely). A 1 GB
                # .txt dropped into a watched folder would otherwise be
                # read fully into memory and regex-scanned synchronously
                # on the GUI thread, freezing the UI. Not a code-exec
                # risk - extracted URLs go through the same validate_url
                # / extract_urls_from_text gates as pasted links - but a
                # filesystem-level DoS.
                with open(path, "rb") as f:
                    raw = f.read(1024 * 1024)
                text = raw.decode("utf-8", errors="ignore")
            except OSError:
                continue
            self._watch_folder_seen[str(path)] = mtime
            links = [u.rstrip(").,;'\"") for u in WATCH_FOLDER_URL_RE.findall(text)]
            links = [u for u in links if u.startswith("http")]
            links = [u for u in links if normalize_url(u) not in self._ignored_urls]
            links = [u for u in links if self._url_allowed(u)]
            if links:
                for url in links:
                    self._insert_url_line(url)
                self.log(f"Watch folder: added {len(links)} link(s) from {path.name}")
                self._toast(
                    tr("Added {count} link(s) from {name}", "MainWindow")
                        .format(count=len(links), name=path.name),
                    "info",
                )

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

    def _export_urls(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, tr("Export URLs", "MainWindow"), "urls.txt", tr("Text files (*.txt)", "MainWindow"))
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.url_text.toPlainText())
            self.log(f"Exported URLs to {path}")
        except OSError as e:
            self.log(f"Export failed: {e}")


    def _export_queue_report(self, fmt: str = "") -> None:
        """Item 47: export the current queue as JSON, CSV, or HTML.

        Called from the Queue page's More menu with an explicit format.
        When invoked without one (e.g. from a future keyboard shortcut)
        a small format chooser opens.
        """
        from core.queue_report import generate_report
        from PySide6.QtWidgets import QInputDialog
        if not fmt:
            formats = ["JSON", "CSV", "HTML"]
            choice, ok = QInputDialog.getItem(
                self, tr("Queue Report", "MainWindow"),
                tr("Format:", "MainWindow"), formats, 0, False,
            )
            if not ok:
                return
            fmt = choice.lower()
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Save queue report", "MainWindow"),
            f"queue-report.{fmt}",
            f"{fmt.upper()} (*.{fmt})",
        )
        if not path:
            return
        try:
            content = generate_report(self.queue_manager.queue_items, fmt)
        except ValueError as e:
            QMessageBox.critical(
                self, tr("Queue Report", "MainWindow"), str(e),
            )
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
        except OSError as e:
            QMessageBox.critical(
                self, tr("Queue Report", "MainWindow"), str(e),
            )
            return
        self.log(f"Queue report exported to {path}.")

    def _export_job_file(self) -> None:
        """Item 48: write the current URL box + panel snapshot as a
        reusable job file."""
        from core.job_files import export_job_file
        urls = self._extract_url_candidates(self.url_text.toPlainText())
        if not urls:
            QMessageBox.information(
                self, tr("Export Job File", "MainWindow"),
                tr("No URLs to export.", "MainWindow"),
            )
            return
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Export job file", "MainWindow"),
            "batch.jobs.json", "JSON (*.json)",
        )
        if not path:
            return
        panel_settings = _scrub_download_settings({
            "panel": self.options_panel.current_settings_dict(),
            "folder": self.folder_edit.text(),
        })
        ok, message = export_job_file(path, urls, panel_settings)
        if not ok:
            QMessageBox.critical(
                self, tr("Export Job File", "MainWindow"), message,
            )
            return
        self.log(message)

    def _import_job_file(self) -> None:
        """Item 48: load URLs and options from a saved job file."""
        from core.job_files import import_job_file
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Import job file", "MainWindow"),
            "", "JSON (*.json);;All files (*)",
        )
        if not path:
            return
        ok, message, payload = import_job_file(path)
        if not ok or payload is None:
            QMessageBox.critical(
                self, tr("Import Job File", "MainWindow"), message,
            )
            return
        # Apply the options first so subsequent URL checks reflect them.
        options = payload.get("options") or {}
        panel_settings = options.get("panel") if isinstance(options, dict) else None
        if isinstance(panel_settings, dict) and panel_settings:
            self.options_panel.apply_settings(panel_settings)
            self._refresh_all_quality_options()
        # C4: the folder from an imported file used to be applied
        # silently. Since a job file is typically shared between
        # machines (that's the point of the export), the folder path
        # in it usually belongs to the *author's* filesystem, not the
        # recipient's. Ask before replacing the local folder with one
        # that may not exist and that the user didn't choose.
        if isinstance(options, dict) and options.get("folder"):
            imported_folder = str(options["folder"]).strip()
            current_folder = self.folder_edit.text().strip()
            if imported_folder and imported_folder != current_folder:
                reply = QMessageBox.question(
                    self,
                    tr("Import Job File - Folder", "MainWindow"),
                    tr(
                        "This job file was saved with a download folder:\n\n"
                        "    {folder}\n\n"
                        "Your current folder is:\n\n"
                        "    {current}\n\n"
                        "Switch to the job file's folder?",
                        "MainWindow",
                    ).format(folder=imported_folder, current=current_folder),
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if reply == QMessageBox.Yes:
                    self.folder_edit.setText(imported_folder)
                    self.log(
                        f"Imported job file: folder changed to {imported_folder}."
                    )
                else:
                    self.log(
                        "Imported job file: folder kept (job file suggested "
                        f"{imported_folder})."
                    )
        # Then add the URLs. _insert_url_line deduplicates.
        added = 0
        for job in payload["jobs"]:
            before = self.url_text.toPlainText()
            self._insert_url_line(job["url"])
            if self.url_text.toPlainText() != before:
                added += 1
        self._show_page("download")
        self._toast(
            tr("Imported {n} job(s) from {name}.", "MainWindow").format(
                n=added, name=Path(path).name,
            ),
            "success",
        )
        self.log(message)

    # ------------------------------------------------------------------
    # Phase 7 item 13: comprehensive export/import
    # ------------------------------------------------------------------

    def _export_everything(self) -> None:
        from core.comprehensive_export import export_all
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Export Everything", "MainWindow"),
            "media-downloader-export.json",
            "JSON (*.json);;All files (*)",
        )
        if not path:
            return
        ok, message = export_all(self._current_settings_dict(), path)
        if not ok:
            QMessageBox.critical(
                self, tr("Export Everything", "MainWindow"), message,
            )
            return
        self._toast(
            tr(
                "Exported settings, profiles, rules, and site defaults "
                "to {path}. Credentials have been stripped.",
                "MainWindow",
            ).format(path=Path(path).name),
            "success",
        )
        self.log(message)

    def _import_everything(self) -> None:
        from core.comprehensive_export import load_export_file, describe_payload
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Import Everything", "MainWindow"),
            "", "JSON (*.json);;All files (*)",
        )
        if not path:
            return
        ok, message, payload = load_export_file(path)
        if not ok or payload is None:
            QMessageBox.critical(
                self, tr("Import Everything", "MainWindow"), message,
            )
            return
        summary = describe_payload(payload)
        reply = QMessageBox.question(
            self, tr("Import Everything", "MainWindow"),
            tr(
                "The file at {name} contains:\n\n{summary}\n\n"
                "Importing will overwrite your current settings, "
                "profiles, rules, site defaults, and ignored URLs. "
                "Cookie profiles will be imported without file paths, "
                "so you'll need to re-point each one.\n\n"
                "Proceed?",
                "MainWindow",
            ).format(name=Path(path).name, summary=summary),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        failed = self._apply_export_payload(payload)
        if failed:
            self._toast(
                tr("Imported from {name}, but these parts could not be applied: {parts}. "
                   "See the log for details.", "MainWindow").format(
                    name=Path(path).name, parts=", ".join(failed),
                ),
                "warning",
            )
            return
        self._toast(
            tr("Imported everything from {name}.", "MainWindow").format(
                name=Path(path).name,
            ),
            "success",
        )

    def _apply_export_payload(self, payload: dict) -> list:
        """Apply the sections of a comprehensive export. Each section
        is applied independently; if one fails the others still go
        through, and the failure is logged. This is deliberate - a
        partially-imported state (say, settings updated but profiles
        failed) is more useful than a full rollback that leaves the
        user with nothing."""
        from core.persistence import (
            validate_settings, save_download_profiles, save_cookie_profiles,
            save_url_rules, save_ignored_urls,
        )
        failed: list = []
        # 1. Settings.
        try:
            current = self._current_settings_dict()
            merged = validate_settings(payload["settings"], base=current)
            self.settings = merged
            self._apply_window_level_settings(self.settings)
            self.log("Comprehensive import: settings applied.")
        except Exception as e:  # noqa: BLE001
            failed.append(tr("settings", "MainWindow"))
            self.log(f"Comprehensive import: settings failed: {e}")
        # 2. Download profiles.
        try:
            # BUG-50: merge by id instead of replacing the whole list, so
            # a file without this section (or with an empty one) can't wipe
            # the profiles you already have.
            from core.comprehensive_export import merge_download_profiles
            from core.persistence import load_download_profiles as _load_profiles
            if save_download_profiles(merge_download_profiles(
                    _load_profiles(), payload.get("download_profiles"))):
                self._refresh_download_profile_combo()
                self.log("Comprehensive import: download profiles applied.")
            else:
                self.log("Comprehensive import: download profiles could not be saved.")
                failed.append(tr("download profiles", "MainWindow"))
        except Exception as e:  # noqa: BLE001
            self.log(f"Comprehensive import: download profiles failed: {e}")
            failed.append(tr("download profiles", "MainWindow"))
        # 3. Cookie profiles.
        #
        # X2: preserve the local file_path when a profile with the same
        # id already exists. The export intentionally strips file_path
        # (it's an absolute path under the exporting machine's home
        # directory), but if this import is onto the *same* machine
        # that produced it, the local path still points at a working
        # cookie file. Overwriting unconditionally would blank a path
        # that the user is actively using.
        try:
            from core.persistence import load_cookie_profiles as _load_cookie_profiles
            existing_profiles = {
                p["id"]: p for p in _load_cookie_profiles()
                if isinstance(p, dict) and p.get("id")
            }
            merged_profiles = []
            for incoming in payload["cookie_profiles"]:
                if not isinstance(incoming, dict):
                    continue
                entry = dict(incoming)
                prior = existing_profiles.get(entry.get("id"))
                if prior and prior.get("file_path"):
                    entry["file_path"] = prior["file_path"]
                merged_profiles.append(entry)
            if save_cookie_profiles(merged_profiles):
                self.log("Comprehensive import: cookie profiles applied.")
            else:
                self.log("Comprehensive import: cookie profiles could not be saved.")
                failed.append(tr("cookie profiles", "MainWindow"))
        except Exception as e:  # noqa: BLE001
            self.log(f"Comprehensive import: cookie profiles failed: {e}")
            failed.append(tr("cookie profiles", "MainWindow"))
        # 4. URL rules.
        try:
            if save_url_rules(payload["url_rules"]):
                self._url_rules = load_url_rules()
                self._schedule_scan()
                self.log("Comprehensive import: URL rules applied.")
            else :
                failed.append(tr("URL rules", "MainWindow"))
        except Exception as e:  # noqa: BLE001
            self.log(f"Comprehensive import: URL rules failed: {e}")
            failed.append(tr("URL rules", "MainWindow"))
        # 5. Site profiles.
        try:
            from core.site_profiles import save_site_profiles
            if save_site_profiles(payload["site_profiles"]):
                self.log("Comprehensive import: site profiles applied.")
            else :
                failed.append(tr("site profiles", "MainWindow"))
        except Exception as e:  # noqa: BLE001
            self.log(f"Comprehensive import: site profiles failed: {e}")
            failed.append(tr("site profiles", "MainWindow"))
        # 6. Ignored URLs.
        try:
            if save_ignored_urls(payload["ignored_urls"]):
                self._ignored_urls = set(load_ignored_urls())
                self.log("Comprehensive import: ignored URLs applied.")
            else :
                failed.append(tr("ignored URLs", "MainWindow"))
        except Exception as e:  # noqa: BLE001
            self.log(f"Comprehensive import: ignored URLs failed: {e}")
            failed.append(tr("ignored URLs", "MainWindow"))
        return failed

    # ------------------------------------------------------------------
    # Theming
    # ------------------------------------------------------------------

    def _apply_theme(self, dark: bool) -> None:
        veil = self.appearance.begin_fade()
        self.dark_mode = dark
        name = "dark" if dark else "light"
        self.appearance.refresh_palettes()
        # Item 13: read the font scale on every call so a change made
        # in Settings → Appearance takes effect immediately (the
        # handler re-invokes this method). try/except is belt-and-
        # braces against a hand-edited settings file - validation
        # already coerces to 90/100/115/130, but this method is also
        # called from places (theme sync timer, system-mode auto-switch)
        # that don't go through validation.
        try:
            scale = float(self.settings.get("ui_font_scale", 100)) / 100.0
        except (TypeError, ValueError):
            scale = 1.0
        qss = self.appearance.decorate(theme.apply_density(
            theme.build_stylesheet(name, scale),
            str(self.settings.get("ui_density", "comfortable")),
        ))
        if qss != getattr(self, "_applied_qss", None):
            QApplication.instance().setStyleSheet(qss)
            self._applied_qss = qss
        ui_kit.set_theme(name)
        self.appearance.apply_window(name)
        self.theme_btn.setText(("\u2600  " + tr("Light mode", "MainWindow")) if dark else ("\U0001f319  " + tr("Dark mode", "MainWindow")))
        # PART 2: layout direction. Applied here so every theme change
        # also re-syncs it; the setting itself is read via .get() because
        # __init__ calls _apply_theme before the Appearance widgets exist.
        try:
            direction = str(self.settings.get("ui_layout_direction", "auto") or "auto").lower()
            if direction == "rtl":
                QApplication.instance().setLayoutDirection(Qt.RightToLeft)
            elif direction == "ltr":
                QApplication.instance().setLayoutDirection(Qt.LeftToRight)
            else:
                QApplication.instance().setLayoutDirection(Qt.LayoutDirectionAuto)
        except Exception:  # noqa: BLE001
            pass
        self.appearance.end_fade(veil)

    def _toggle_theme(self) -> None:
        self.theme_mode = "manual"
        if self.follow_system_check.isChecked():
            self.follow_system_check.blockSignals(True)
            self.follow_system_check.setChecked(False)
            self.follow_system_check.blockSignals(False)
            self._theme_sync_timer.stop()
        self._apply_theme(not self.dark_mode)

    def _on_follow_system_toggled(self, checked: bool) -> None:
        """Follow-system checkbox handler. Sets theme_mode and starts
        or stops the periodic theme-sync timer.

        Called once from __init__ via _build_appearance_box's signal
        wiring, and again whenever the user clicks the checkbox in
        Settings → Appearance.

        When checked: switch to "system" mode and immediately sync
        once (which also starts the 30 s timer via
        _sync_theme_with_system). When unchecked: drop back to
        "manual" and stop the timer so we don't keep polling the OS.
        """
        self.theme_mode = "system" if checked else "manual"
        if checked:
            self._sync_theme_with_system()
        else:
            self._theme_sync_timer.stop()

    def _on_font_scale_changed(self, _index: int) -> None:
        """Item 13: rebuild the stylesheet at the new font scale.

        The stylesheet rebuild is cheap (a few dozen KB of QSS) and
        every widget is already on screen, so there's no flicker.
        Writing to self.settings (not just calling _apply_theme) is
        what makes the choice persist to disk on next autosave /
        closeEvent."""
        pct = self.font_scale_combo.currentData()
        if pct is None:
            return
        self.settings["ui_font_scale"] = int(pct)
        self._apply_theme(self.dark_mode)

    def _detect_system_dark_mode(self) -> bool:
        try:
            import platform
            system = platform.system()
            if system == "Windows":
                import winreg
                key = winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
                )
                value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return value == 0
            if system == "Darwin":
                import subprocess
                result = subprocess.run(
                    ["defaults", "read", "-g", "AppleInterfaceStyle"],
                    capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=2,
                )
                return "dark" in result.stdout.lower()
            if system == "Linux":
                # GNOME 42+ / KDE 5.24+ expose a color-scheme hint.
                # gsettings covers GNOME (and KDE if the shim is
                # installed); kreadconfig6 is the KDE-native query.
                import subprocess
                try:
                    result = subprocess.run(
                        ["gsettings", "get",
                         "org.gnome.desktop.interface", "color-scheme"],
                        capture_output=True, text=True,
                        encoding="utf-8", errors="replace", timeout=2,
                    )
                    text = (result.stdout or "").lower()
                    if "dark" in text:
                        return True
                    if "light" in text or "default" in text:
                        return False
                except (OSError, subprocess.TimeoutExpired):
                    pass
                try:
                    result = subprocess.run(
                        ["kreadconfig6", "--group", "General",
                         "--key", "ColorScheme"],
                        capture_output=True, text=True,
                        encoding="utf-8", errors="replace", timeout=2,
                    )
                    return "dark" in (result.stdout or "").lower()
                except (OSError, subprocess.TimeoutExpired):
                    pass
        except Exception:
            pass
        return self.dark_mode

    def _sync_theme_with_system(self) -> None:
        if self.theme_mode == "system":
            # L18: only re-apply when the detected mode actually
            # changed. _apply_theme rebuilds the whole stylesheet
            # (~100 KB of QSS) and re-tints every icon; doing it every
            # 30 s even when nothing changed caused visible flicker on
            # some compositors and a periodic UI stall on machines
            # with large queues.
            new_dark = self._detect_system_dark_mode()
            if new_dark != self.dark_mode:
                self._apply_theme(new_dark)
        self._theme_sync_timer.start(30000)

    # ------------------------------------------------------------------
    # App-update check guard (H16)
    # ------------------------------------------------------------------

    def _maybe_auto_check_app_update(self) -> None:
        if not app_update_repo_configured():
            self.log(
                "App update check skipped: constants.APP_UPDATE_REPO is still "
                "the shipped placeholder. Set it to the real GitHub "
                "\"owner/repo\" before publishing a release."
            )
            return
        super()._maybe_auto_check_app_update()

    # ------------------------------------------------------------------
    # URL scanning (Phase 3: drives link cards)
    # ------------------------------------------------------------------

    def _schedule_scan(self) -> None:
        self._scan_timer.start(URL_SCAN_DEBOUNCE_MS)

    def _scan_urls(self) -> None:
        raw = self.url_text.toPlainText()
        candidates = self._extract_url_candidates(raw)
        urls = [url for url in candidates if self._url_allowed(url)]
        rejected = len(candidates) - len(urls)
        self._url_status_label.setText(
            tr("{count} URL(s) hidden by allow/block rules.", "MainWindow").format(count=rejected)
            if rejected else ""
        )

        for url in list(self.video_tabs.keys()):
            if url not in urls:
                self._remove_video_tab(url)

        for url in urls:
            if url not in self.video_tabs:
                self._add_video_tab(url)

        # Reorder cards to match the URL box order, then re-sync the
        # selection - the selected card may have been removed above.
        self._reorder_cards(urls)
        if self._selected_url not in self.video_tabs:
            self._selected_url = urls[0] if urls else None
        self._link_cards_frame.setVisible(bool(urls))
        self._on_selection_changed()
        self._update_add_all_button()

    def _add_video_tab(self, url: str) -> None:
        # The state-holder tab. Never parented, never added to a layout,
        # never shown - VideoTabWidget's own widgets are what main.py and
        # FormatDialog read from and write to, but they aren't painted.
        tab = VideoTabWidget(url)
        tab.quality_selected.connect(lambda u=url: self._on_quality_selected(u))
        self.video_tabs[url] = tab
        if self._pending_quality_preset:
            tab.apply_preset_format_selector(self._pending_quality_preset)

        # The visible summary card.
        card = LinkCard(url)
        card.clicked.connect(self._on_card_clicked)
        card.change_format_requested.connect(self._on_card_change_format)
        card.more_info_requested.connect(self._on_card_more_info)
        card.fix_requested.connect(self._on_card_fix)
        self._link_cards[url] = card
        self._link_cards_layout.addWidget(card)

        if self._selected_url is None:
            self._selected_url = url

        tab.set_checking()
        card.set_checking()
        self._checking_count += 1
        self._update_add_all_button()

        cached = self._url_cache.get(url)
        if cached is not None and (time.time() - cached[0]) < URL_CACHE_TTL_SECONDS:
            self._on_tab_check_complete(url, cached[1])
        else:
            cookie_opts = self.options_panel.cookie_ydl_options()
            run_in_background(
                check_link_status, url, cookie_opts,
                on_done=lambda result, u=url, t=tab: self._on_tab_check_complete(u, result, t),
                on_error=lambda err, u=url, t=tab: self._on_tab_check_complete(u, {"valid": False, "error": err}, t),
            )

    def _reorder_cards(self, urls: list) -> None:
        """Inserts each URL's card at its URL-box index, which Qt
        interprets as "move the widget" when the card is already in the
        layout. Result: card order always matches URL-box order."""
        for index, url in enumerate(urls):
            card = self._link_cards.get(url)
            if card is not None:
                self._link_cards_layout.insertWidget(index, card)

    def _remove_video_tab(self, url: str) -> None:
        tab = self.video_tabs.pop(url, None)
        if tab is not None:
            tab.deleteLater()
        card = self._link_cards.pop(url, None)
        if card is not None:
            self._link_cards_layout.removeWidget(card)
            card.deleteLater()
        if self._selected_url == url:
            self._selected_url = None
        # Item 5: clear any per-URL banner that was showing for this
        # link. Without this, removing a link that produced a filter
        # warning leaves a stale banner claiming a filter is
        # unsatisfied for a link that's no longer in the box.
        self._dismiss_banner(f"filter_mismatch_{url}")
        # N1: the size-cap banners are per link too.
        self._dismiss_banner(f"size_cap_unavailable_{url}")
        self._dismiss_banner(f"size_cap_partial_{url}")
        self._forget_failed_check(url)
        self._update_add_all_button()

    def _forget_failed_check(self, url: str) -> None:
        """Drop `url` from the network-failure list and keep its banner true."""
        if url not in self._failed_check_urls:
            return
        self._failed_check_urls.discard(url)
        if not self._failed_check_urls:
            self._dismiss_banner("check_failed")
        elif "check_failed" in self._banners:
            self._banners["check_failed"].set_message(
                tr(
                    "{count} link check(s) failed due to a network problem.",
                    "MainWindow",
                ).format(count=len(self._failed_check_urls)),
                "error",
            )

    def _selected_tab(self) -> Optional[VideoTabWidget]:
        if self._selected_url is None:
            return None
        return self.video_tabs.get(self._selected_url)

    def _on_card_clicked(self, url: str) -> None:
        self._selected_url = url
        self._on_selection_changed()

    def _on_card_change_format(self, url: str) -> None:
        self._selected_url = url
        self._on_selection_changed()
        self._open_format_dialog()

    def _on_card_more_info(self, url: str) -> None:
        """Open the read-only Link Info dialog for this URL. Reads the
        live check_result off the tab so the dialog reflects whatever
        the latest check returned, not a stale snapshot from when the
        card was built."""
        tab = self.video_tabs.get(url)
        if tab is None or not tab.check_result:
            return
        from link_info_dialog import LinkInfoDialog
        LinkInfoDialog(url, tab.check_result, self).exec()

    def _on_selection_changed(self) -> None:
        for url, card in self._link_cards.items():
            card.set_selected(url == self._selected_url)
        self._refresh_format_summary()
        if hasattr(self, "apply_to_all_btn"):
            self.apply_to_all_btn.setVisible(len(self._link_cards) > 1)
            tab = self._selected_tab()
            self.apply_to_all_btn.setEnabled(
                len(self._link_cards) > 1
                and bool(tab and tab.check_result and tab.check_result.get("valid"))
            )
        # Item 50: "Default for site" appears when a card is selected -
        # it needs a specific host to apply to, so it has no meaning in
        # the empty state.
        if hasattr(self, "set_site_default_btn"):
            self.set_site_default_btn.setVisible(self._selected_url is not None)

    # ------------------------------------------------------------------
    # Thumbnails (Phase 3)
    # ------------------------------------------------------------------

    def _maybe_fetch_thumbnail(self, url: str, info: dict) -> None:
        thumbnail_url = (info or {}).get("thumbnail")
        if not thumbnail_url:
            return
        # Already rendered (a re-check of the same URL) - re-apply and return.
        if url in self._thumbnail_cache:
            card = self._link_cards.get(url)
            if card is not None:
                card.set_thumbnail(self._thumbnail_cache[url])
            return
        # Already in flight - the eventual _on_thumbnail_ready will
        # update every card for this URL.
        if url in self._thumbnail_pending:
            return
        self._thumbnail_pending.add(url)
        proxy = self.options_panel.proxy()   # read on the GUI thread
        run_in_background(
            self._fetch_thumbnail_bytes, thumbnail_url, proxy,
            on_done=lambda data, u=url, ep=self._thumbnail_epoch: self._on_thumbnail_ready(u, data, ep),
        )

    def _on_thumbnail_ready(self, url: str, data, epoch: Optional[int] = None) -> None:
        if epoch is not None and epoch != self._thumbnail_epoch:
            return
        self._thumbnail_pending.discard(url)
        if not data:
            return
        pixmap = QPixmap()
        if not pixmap.loadFromData(data):
            return
        # The cached pixmap is just the raw raster from the network -
        # no DPR tag here. The previous code set the pixmap's DPR from
        # the primary screen, which is what made the card render at
        # half size: the card scales to a *physical* target and reads
        # back physical .width()/.height(), but Qt's QPainter draws a
        # pixmap at its *logical* size (physical / DPR). The mismatch
        # put an 80x45 image in the top-left of a 160x90 slot on any
        # 2x display. DPR handling now lives entirely in the card,
        # which is the only thing that knows the target size and the
        # display it will actually be shown on.
        self._thumbnail_cache[url] = pixmap
        card = self._link_cards.get(url)
        if card is not None:
            card.set_thumbnail(pixmap)
        # Phase 4: if any queue card is using this URL, give it the image
        # too, so a video that finished checking after it was queued
        # still gets its thumbnail.
        queue_widget = getattr(self, "queue_widget", None)
        if queue_widget is not None:
            queue_widget.apply_thumbnail(url, pixmap)

    def _fetch_thumbnail_bytes(self, thumb_url: str,
                               proxy: str = "") -> Optional[bytes]:
        """Downloads a thumbnail image on a worker thread. Returns None
        on any failure (the card's placeholder then just stays in place
        - a missing thumbnail is never worth surfacing as an error).

        `proxy` is the string captured on the GUI thread by
        `_maybe_fetch_thumbnail`. This method must not read any Qt
        widget itself - it runs on a worker thread.

        Two defensive measures that used to be missing:

          * The URL must have an http/https scheme. Thumbnail URLs come
            from extractor metadata, which is attacker-influenced - a
            malicious playlist can supply any string in a "thumbnail"
            field. Passing a file:// URL to urlopen reads a local file
            and hands the bytes back to the caller, which then tries
            to decode them as a QPixmap. That's a file-disclosure
            primitive for whatever an extractor wanted to read, so the
            scheme is checked before the request goes out.

          * The request goes through the user's configured proxy when
            one is set. Before this, the thumbnail fetch silently
            bypassed the proxy entirely - the panel proxy was passed to
            yt-dlp for the download itself, but the thumbnail preview
            that fires before the download connected directly, telling
            every CDN the extractor named the user's real IP. The same
            is true of the redirect-preview path; see utils.
            expand_url_redirect."""
        from core.utils import _is_http_url, build_proxy_opener

        if not _is_http_url(thumb_url):
            return None
        import urllib.request
        try:
            request = urllib.request.Request(
                thumb_url, headers={"User-Agent": "Mozilla/5.0"},
            )
            opener = build_proxy_opener(proxy)
            with opener.open(request, timeout=8) as response:
                data = response.read(_MAX_THUMBNAIL_BYTES)
                return data or None
        except Exception:  # noqa: BLE001
            return None

    # ------------------------------------------------------------------
    # Card lifecycle / status
    # ------------------------------------------------------------------

    def _refresh_card_for_url(self, url: str) -> None:
        """Re-renders a single card from the current state of its tab.
        Called after every check completion - a full rebuild would lose
        card selection and re-request thumbnails for every URL."""
        card = self._link_cards.get(url)
        tab = self.video_tabs.get(url)
        if card is None or tab is None:
            return
        if tab.check_result is None:
            card.set_checking()
            return
        if not tab.check_result.get("valid"):
            # Augment the raw yt-dlp error with a site-support hint
            # for the categories users can act on. The card's
            # meta_label wraps, so a two-paragraph error reads fine;
            # the hint is what turns "Unsupported URL" into "here's
            # why and here's where to check". Copy into a new dict
            # rather than mutating tab.check_result - other views
            # (LinkInfoDialog, FormatDialog) read the raw error for
            # their own display, and shouldn't show the augmented
            # text.
            result_for_card = dict(tab.check_result)
            raw_error = result_for_card.get("error", "")
            hint = site_support_hint(url, raw_error)
            if hint and raw_error:
                result_for_card["error"] = f"{raw_error}\n\n{hint}"
            card.set_result(result_for_card)
            return
        summary = format_summary_text(tab, self.options_panel)
        # PART 2: pre-download warnings surfaced on the card so a user
        # sees the problem before enqueueing. The current set is
        # (a) missing FFmpeg for a step the current options will need,
        # (b) the source is region-blocked per extractor metadata
        # (best-effort — most extractors don't expose this reliably),
        # (c) the link reports a live stream, which finalises only
        # after the stream ends.
        warnings: list = []
        from core.utils import find_ffmpeg, _is_http_url  # noqa: F401 - _is_http_url re-exported by utils
        if find_ffmpeg() is None and self._selection_needs_ffmpeg():
            warnings.append(tr("Missing FFmpeg — merge / embed steps will fail", "MainWindow"))
        live_status = str((tab.check_result.get("info") or {}).get("live_status") or "").lower()
        if live_status == "is_live":
            warnings.append(tr("Live stream — download completes only when the stream ends", "MainWindow"))
        card.set_result(tab.check_result, summary, warnings=warnings)
        info = tab.check_result.get("info") or {}
        self._maybe_fetch_thumbnail(url, info)

    def _check_user_constraints_after_check(self, url: str, result: dict) -> None:
        """Item 1 + item 5: after a link check finishes, warn the user
        if their current options can't be satisfied for this link.

        - Item 1: user has set a "max size (MB)" cap. If no format fits,
          show a warning banner. If some formats have unknown size, show
          an info banner noting that the cap may not be fully enforced.
        - Item 5: user has narrowed FPS/vcodec/acodec. If the filter
          matches nothing, log a warning so the user knows before they
          queue the download (yt-dlp would otherwise fall back silently).

        Only runs for single-video links; playlists are handled per-entry
        at enqueue time (the first-video sample in check_link_status
        isn't necessarily representative).
        """
        if not result.get("valid") or result.get("is_playlist"):
            return

        # Item 1: size cap.
        cap_mb = self.options_panel.max_size_mb()
        if cap_mb > 0:
            from core.utils import pick_format_under_size
            pick = pick_format_under_size(
                result.get("formats", []), cap_mb * 1024 * 1024,
            )
            if not pick["format_id"]:
                self._show_banner(
                    f"size_cap_unavailable_{url}", "warning",
                    tr(
                        "The size cap ({mb} MB) can't be met by any "
                        "format this video offers. The download will "
                        "exceed it.", "MainWindow",
                    ).format(mb=cap_mb),
                )
            elif not pick["cap_enforced"]:
                self._show_banner(
                    f"size_cap_partial_{url}", "info",
                    tr(
                        "Some formats don't report their size; the "
                        "{mb} MB cap may not be fully enforced.",
                        "MainWindow",
                    ).format(mb=cap_mb),
                )
            else:
                self._dismiss_banner(f"size_cap_unavailable_{url}")
                self._dismiss_banner(f"size_cap_partial_{url}")

        # Item 5: filter mismatch. Only meaningful in simple mode (in
        # advanced mode the user picks an exact format_id so the filters
        # don't apply).
        if self.options_panel.advanced_formats():
            return
        tab = self.video_tabs.get(url)
        if tab is None or not tab.has_friendly_filters():
            return
        fps, vcodec, acodec = tab.friendly_filters()
        formats = result.get("formats", [])
        from core.utils import (
            available_fps_values, available_vcodec_labels, available_acodec_labels,
        )
        # Each check produces a short user-facing label for the banner.
        # Unlike the previous log-only version, a mismatch now surfaces
        # in the same banner host that the size-cap warning uses, so a
        # user who never opens the Developer console still sees it.
        mismatches = []
        if fps and fps not in available_fps_values(formats):
            mismatches.append(tr("{fps} FPS", "MainWindow").format(fps=fps))
        if vcodec and vcodec not in available_vcodec_labels(formats):
            mismatches.append(tr("{codec} codec", "MainWindow").format(codec=vcodec))
        if acodec and acodec not in available_acodec_labels(formats):
            mismatches.append(
                tr("{codec} audio codec", "MainWindow").format(codec=acodec)
            )
        banner_id = f"filter_mismatch_{url}"
        if mismatches:
            # Dismiss-first so a re-check on a different URL gets a
            # fresh banner with the new per-URL action closure -
            # Banner.set_message only updates the text, not the action.
            self._dismiss_banner(banner_id)
            self._show_banner(
                banner_id, "warning",
                tr(
                    "The filter(s) {filters} match no format this link "
                    "offers. yt-dlp will fall back to the best available "
                    "format instead.",
                    "MainWindow",
                ).format(filters=", ".join(mismatches)),
                tr("Reset to Any", "MainWindow"),
                lambda u=url: self._reset_tab_filters(u),
            )
            self.log(
                f"Filter mismatch for {url}: {', '.join(mismatches)}"
            )
        else:
            self._dismiss_banner(banner_id)

    def _reset_tab_filters(self, url: str) -> None:
        """Reset FPS/vcodec/acodec filters to "Any" on the given tab.

        Called from the filter-mismatch banner's "Reset to Any" action
        after a user narrowed one of these filters to a value no format
        for the link offers. Without this, yt-dlp silently falls back
        to ``best`` (the ``<=?`` clause makes yt-dlp treat the missing
        field as "unknown, passes"), which looks like the filter was
        ignored — the user needs an explicit way to drop the dead
        filter, not just a warning that it won't match."""
        tab = self.video_tabs.get(url)
        if tab is None:
            return
        any_label = tr("Any", "VideoTab")
        for combo in (tab.fps_combo, tab.vcodec_combo, tab.acodec_combo):
            combo.blockSignals(True)
            combo.setCurrentText(any_label)
            combo.blockSignals(False)
        tab.update_size_estimate(
            self.options_panel.media_type(),
            self.options_panel.advanced_formats(),
        )
        self._refresh_card_for_url(url)
        self._dismiss_banner(f"filter_mismatch_{url}")
        self.log(f"Reset format filters to Any for {url}")

    def _refresh_format_summary(self) -> None:
        self._sync_simple_picker()
        tab = self._selected_tab()
        if tab is None:
            self._format_summary_label.setText(
                tr("Add a link to choose its format", "MainWindow")
            )
            return
        self._format_summary_label.setText(
            tr("Selected: {summary}", "MainWindow").format(
                summary=format_summary_text(tab, self.options_panel),
            )
        )

# ------------------------------------------------------------------
    # Command palette and raw yt-dlp options (Part 6)
    # ------------------------------------------------------------------

    def _build_commands(self) -> list:
        Command = command_search.Command
        nav = tr("Go to", "MainWindow")
        commands = [
            Command(f"go.{name}", f"{nav} {tr(label, 'MainWindow')}", tr("Navigate", "MainWindow"),
                    (name,), f"Ctrl+{index}", icon_name,
                    lambda n=name: self._show_page(n))
            for index, (name, icon_name, label) in enumerate(_NAV_ITEMS, 1)
        ]
        commands += [
            Command("url.focus", tr("Paste or type a link", "MainWindow"), tr("Download", "MainWindow"),
                    ("add", "url", "new"), "Ctrl+N", "link",
                    lambda: (self._show_page("download"), self._focus_url_box())),
            Command("url.clear", tr("Clear all links", "MainWindow"), tr("Download", "MainWindow"),
                    ("remove", "reset"), "", "trash-2", self._clear_urls),
            Command("level.simple", tr("Use the Simple download screen", "MainWindow"),
                    tr("Interface", "MainWindow"), ("easy", "basic"), "", "sparkles",
                    lambda: self.level_switch.setValue("simple"),
                    lambda: self.level_switch.value() != "simple"),
            Command("level.advanced", tr("Use the Advanced download screen", "MainWindow"),
                    tr("Interface", "MainWindow"), ("power", "expert", "profile"), "", "sliders-horizontal",
                    lambda: self.level_switch.setValue("advanced"),
                    lambda: self.level_switch.value() != "advanced"),
            Command("options.advanced", tr("Advanced options...", "MainWindow"),
                    tr("Download", "MainWindow"), ("settings", "format", "subtitles"), "", "settings",
                    self._open_advanced_options),
            Command("settings.search", tr("Search settings", "MainWindow"),
                    tr("Settings", "MainWindow"), ("find", "option", "preferences"), "", "search",
                    self._focus_settings_search),
            Command("subscriptions.open", tr("Subscriptions...", "MainWindow"),
                    tr("Download", "MainWindow"), ("channel", "playlist", "watch", "new videos", "follow"), "", "bell",
                    self._open_subscriptions),
            Command("library.open", tr("Open the Library (thumbnail grid)", "MainWindow"),
                    tr("History", "MainWindow"), ("thumbnails", "grid", "browse", "downloads", "favourites", "tags"), "", "folder-open",
                    self._open_library_view),
            Command("library.storage", tr("Storage and clean-up...", "MainWindow"),
                    tr("History", "MainWindow"), ("disk", "space", "largest", "delete"), "", "folder-open",
                    lambda: (self._show_page("history"), self.history_widget._show_storage())),
            Command("library.check", tr("Check a folder for damaged files...", "MainWindow"),
                    tr("History", "MainWindow"), ("integrity", "verify", "corrupt", "truncated"), "", "folder-open",
                    lambda: (self._show_page("history"), self.history_widget._check_folder())),
            Command("raw.options", tr("Raw yt-dlp options...", "MainWindow"),
                    tr("Power", "MainWindow"), ("flags", "cli", "command line", "arguments"), "", "terminal",
                    self._open_raw_options),
            Command("theme.toggle", tr("Switch light / dark theme", "MainWindow"),
                    tr("Appearance", "MainWindow"), ("dark mode", "light mode", "theme"), "", "moon",
                    self._toggle_theme),
            Command("appearance", tr("Colour and effects...", "MainWindow"), tr("Appearance", "MainWindow"),
                    ("accent", "mica", "acrylic", "color", "colour", "wallpaper", "material"), "", "palette",
                    self._open_appearance_dialog),
            Command("deps.check", tr("Check dependencies", "MainWindow"), tr("Tools", "MainWindow"),
                    ("ffmpeg", "yt-dlp", "update"), "F5", "stethoscope",
                    self._manual_dependency_check),
            Command("shortcuts", tr("Keyboard shortcuts", "MainWindow"), tr("Help", "MainWindow"),
                    ("keys", "hotkeys", "help"), "F1", "keyboard",
                    lambda: show_shortcuts_dialog(self)),
        ]
        return commands

    def _open_command_palette(self) -> None:
        run_palette(self, self._build_commands(), self._recent_commands)

    def _open_appearance_dialog(self) -> None:
        AppearanceDialog(self.appearance, self).exec()

    def _open_raw_options(self) -> None:
        dialog = RawOptionsDialog(self.settings.get("raw_ydl_options", ""), self)
        if not dialog.exec():
            return
        text = dialog.text().strip()
        self.settings["raw_ydl_options"] = text
        raw_options.set_active(text)
        self.log(
            "Raw yt-dlp options cleared." if not text
            else f"Raw yt-dlp options saved ({raw_options.active().count} applied)."
        )

    # ------------------------------------------------------------------
    # Simple / Advanced level and the Simple format picker (Part 5)
    # ------------------------------------------------------------------

    def _apply_ui_level(self, level) -> None:
        level = format_choice.normalize_ui_level(level)
        self.settings["ui_level"] = level
        simple = level == "simple"
        for widget in getattr(self, "_advanced_only_widgets", []):
            widget.setVisible(not simple)
        self.simple_picker.setVisible(simple)
        if hasattr(self, "level_switch"):
            self.level_switch.setValue(level, emit=False)

    def _on_ui_level_changed(self, level) -> None:
        self._apply_ui_level(level)
        self._sync_simple_picker()

    def _sync_simple_picker(self) -> None:
        picker = getattr(self, "simple_picker", None)
        if picker is None or getattr(self, "_simple_syncing", False):
            return
        tab = self._selected_tab()
        result = tab.check_result if tab is not None else None
        if not (result and result.get("valid")):
            picker.clear()
        elif self.options_panel.media_type() == "audio":
            picker.set_unavailable(tr("Audio only: the best audio quality is used.", "MainWindow"))
        elif self.options_panel.advanced_formats() or tab.preset_format_selector:
            picker.set_unavailable(tr(
                "A custom format is active. Switch to Advanced to change it.", "MainWindow"))
        else:
            picker.set_state(
                result.get("formats") or [], tab.quality_combo.currentText() or "Best",
                self.options_panel.container(),
            )

    def _on_simple_quality(self, quality: str) -> None:
        tab = self._selected_tab()
        if tab is None:
            return
        self._simple_syncing = True
        try:
            if tab.quality_combo.findText(quality) >= 0:
                tab.quality_combo.setCurrentText(quality)
            self._refresh_card_for_url(self._selected_url)
        finally:
            self._simple_syncing = False
        self._refresh_format_summary()

    def _on_simple_container(self, container: str) -> None:
        self._simple_syncing = True
        try:
            self.options_panel.container_combo.setCurrentText(container)
        finally:
            self._simple_syncing = False
        self._refresh_format_summary()

    def _on_tab_check_complete(self, url: str, result: dict, expected_tab=None) -> None:
        self._checking_count = max(0, self._checking_count - 1)
        if self._sub_auto_queue:
            QTimer.singleShot(0, self._maybe_auto_queue_subscription)
        tab = self.video_tabs.get(url)
        if tab is None or (expected_tab is not None and tab is not expected_tab):
            # N11: the link was removed (or removed and re-added) while this
            # check ran; its result belongs to a tab that no longer exists.
            self._update_add_all_button()
            return

        # N3: only successful checks are cached. A failed one (login
        # required, region block) must be re-run after the user changes
        # cookies or logs in, not served from cache for ten minutes.
        if result.get("valid"):
            self._url_cache[url] = (time.time(), result)
            self._forget_failed_check(url)
        tab.set_result(result)

        if not result.get("valid"):
            self.log(f"Check failed: {url} - {result.get('error', '')}")
            self._refresh_card_for_url(url)
            self._update_add_all_button()
            category = categorize_error(result.get("error", "")).get("category")

            # Phase 6: a network failure is the one class of error the
            # user can usually fix and re-try immediately, so it earns a
            # persistent banner with a Retry action instead of a toast
            # that vanishes before they can act on it.
            if category in ("network", "timeout"):
                self._failed_check_urls.add(url)
                self._show_banner(
                    "check_failed", "error",
                    tr(
                        "{count} link check(s) failed due to a network problem.",
                        "MainWindow",
                    ).format(count=len(self._failed_check_urls)),
                    tr("Retry", "MainWindow"),
                    self._retry_failed_checks,
                )
            elif category == "unsupported":
                # Site-support diagnostic: yt-dlp has no suitable
                # extractor for this URL. The banner's "View supported
                # sites" action opens the extractor list pre-filtered
                # to the failing host, so the user can immediately
                # see whether (a) the site isn't supported at all, or
                # (b) they pasted a URL shape the site's extractor
                # doesn't match (e.g. a search page rather than a
                # video page).
                try:
                    from urllib.parse import urlparse as _urlparse
                    host = (_urlparse(url).hostname or "").lower()
                except (ValueError, AttributeError):
                    host = ""
                if host.startswith("www."):
                    host = host[4:]
                self._show_banner(
                    "unsupported_url", "warning",
                    tr(
                        "yt-dlp couldn't find an extractor for "
                        "{host_or_url}. The URL may be to a page "
                        "yt-dlp doesn't handle, or the site isn't "
                        "supported at all.", "MainWindow",
                    ).format(host_or_url=host or url),
                    tr("View supported sites", "MainWindow"),
                    lambda h=host: self._open_supported_sites(h),
                )
            elif category in ("login", "age_restricted"):
                # Both classes are cookie-fixable; show a distinct
                # message for each so the user knows whether they need
                # to log in or specifically prove their age.
                #
                # #9: the previous action opened the *manage* dialog,
                # which requires the user to already have a cookie file
                # or browser source. The direct fix is the in-app login
                # browser: click, log in, save the session as a
                # profile. Falls back to "Manage cookie profiles" when
                # QtWebEngine isn't installed.
                if category == "age_restricted":
                    message = tr(
                        "This content requires age verification. Log "
                        "into the site (or save cookies from a browser "
                        "where you're already age-verified) and pick "
                        "the resulting profile in Advanced options "
                        "\u2192 Authentication.", "MainWindow",
                    )
                    banner_id = "age_restricted"
                else:
                    message = tr(
                        "This link needs a login. Log in to the site "
                        "(or save cookies from a browser where you're "
                        "already signed in) and pick the resulting "
                        "profile in Advanced options \u2192 "
                        "Authentication.", "MainWindow",
                    )
                    banner_id = "login_required"
                from browser_login import webengine_available
                if webengine_available():
                    action_text = tr("Log in & save cookies", "MainWindow")
                    action = self._open_login_browser
                else:
                    action_text = tr("Manage cookie profiles", "MainWindow")
                    action = self._open_cookie_profiles_dialog
                self._show_banner(banner_id, "warning", message,
                                  action_text, action)
            elif category == "extraction":
                self._show_banner(
                    "extraction_failed", "warning",
                    tr(
                        "yt-dlp couldn't parse this page. The site may "
                        "have changed since your yt-dlp was last updated.",
                        "MainWindow",
                    ),
                    tr("Update yt-dlp", "MainWindow"),
                    lambda: self._check_ytdlp_update(silent=False),
                )
            elif category == "drm":
                self._show_banner(
                    "drm_protected", "warning",
                    tr(
                        "This content is DRM-protected, which yt-dlp "
                        "can't download. Try a different source.",
                        "MainWindow",
                    ),
                    tr("Open page in browser", "MainWindow"),
                    lambda u=url: self._open_url_in_browser(u),
                )
            elif category == "expired_url":
                # Dismiss first so a re-trigger on another URL installs
                # a fresh per-URL action closure (see the filter-mismatch
                # banner for the same reasoning).
                self._dismiss_banner("expired_url")
                self._show_banner(
                    "expired_url", "warning",
                    tr(
                        "This link's signed URL has expired. Re-check "
                        "it to fetch a fresh signed URL.", "MainWindow",
                    ),
                    tr("Re-check link", "MainWindow"),
                    lambda u=url: self._recheck_url(u),
                )
            elif category == "rate_limit":
                self._show_banner(
                    "rate_limit", "warning",
                    tr(
                        "The server is rate-limiting requests. Wait a "
                        "few minutes before retrying, or open network "
                        "options to lower the parallelism.", "MainWindow",
                    ),
                    tr("Open network options", "MainWindow"),
                    lambda: self._open_advanced_options("Network"),
                )
            elif category == "region":
                self._show_banner(
                    "region_blocked", "warning",
                    tr(
                        "This content is blocked in your region. A VPN "
                        "or proxy may help.", "MainWindow",
                    ),
                    tr("Open network options", "MainWindow"),
                    lambda: self._open_advanced_options("Network"),
                )
            return

        tab.refresh_quality_options(
            self.options_panel.media_type(),
            self.options_panel.advanced_formats(),
            self.options_panel.preferred_quality(),
        )
        saved_settings = self._pending_history_settings.pop(url, None)
        if saved_settings:
            self._restore_history_tab_settings(tab, saved_settings)
        self.log(f"Checked: {result['info'].get('title', url)}")
        self._refresh_card_for_url(url)
        if url == self._selected_url:
            self._refresh_format_summary()
        self._update_add_all_button()
        # Item 1 + item 5: actionable diagnostics right after the check
        # completes, so a user who set a size cap or a specific
        # FPS/codec filter finds out immediately when the check proves
        # it can't be satisfied.
        self._check_user_constraints_after_check(url, result)

    def _restore_history_tab_settings(self, tab: VideoTabWidget, settings: dict) -> None:
        tab.apply_preset_format_selector(settings.get("selector") or None)
        tab.video_bitrate_limit = settings.get("video_bitrate_limit")
        for combo, key in (
            (tab.fps_combo, "fps"),
            (tab.vcodec_combo, "vcodec"),
            (tab.acodec_combo, "acodec"),
        ):
            value = settings.get(key)
            if value is not None:
                combo.setCurrentText(str(value))
        quality = settings.get("quality")
        if quality and tab.quality_combo.findText(quality) >= 0:
            tab.quality_combo.setCurrentText(quality)
        tab.update_size_estimate(
            self.options_panel.media_type(), self.options_panel.advanced_formats(),
        )

    def _on_media_type_choice_changed(self, _index: int) -> None:
        media_type = self.media_type_combo.currentData()
        self.options_panel.video_radio.setChecked(media_type == "video")
        self.options_panel.audio_radio.setChecked(media_type == "audio")
        # M24.4: a video-only format selector left over from a previous
        # preset would otherwise ride along onto newly added audio tabs
        # (harmless at the yt-dlp layer — build_media_options ignores
        # format_selector_override for audio — but visible in state and
        # reapplied if the user flips back to video, silently overriding
        # whatever quality they had since picked by hand).
        #
        # Only clear tabs whose selector matches the preset's, so an
        # explicitly-picked FormatDialog selector survives.
        if media_type == "audio" and self._pending_quality_preset:
            preset_selector = self._pending_quality_preset
            self._pending_quality_preset = None
            for tab in self.video_tabs.values():
                if tab.preset_format_selector == preset_selector:
                    tab.apply_preset_format_selector(None)

    def _on_download_preset_changed(self, _index: int) -> None:
        preset = self.download_preset_combo.currentData() or ""
        if preset.startswith("custom:"):
            profile_id = preset.split(":", 1)[1]
            self.settings["download_profile_id"] = profile_id
            self._apply_download_profile(profile_id)
            return
        # Item 49: built-in profiles share the apply path with user
        # profiles; the id prefix routes _apply_download_profile to
        # BUILTIN_DOWNLOAD_PROFILES.
        if preset.startswith("builtin:"):
            builtin_id = preset.split(":", 1)[1]
            self.settings["download_profile_id"] = ""
            self._apply_download_profile(f"builtin:{builtin_id}")
            return

        self.settings["download_profile_id"] = ""
        # M24.3: only flip the media-type combo when the *preset itself*
        # implies a type. Picking "Recommended" (data="") used to force
        # Video and silently undo a user's Audio selection; picking any
        # video preset used to do the same. If the user is on Audio and
        # wants no preset, they should stay on Audio.
        if preset == "Audio only":
            self.media_type_combo.setCurrentIndex(self.media_type_combo.findData("audio"))
        elif preset:
            self.media_type_combo.setCurrentIndex(self.media_type_combo.findData("video"))

        self.options_panel.quality_preset_combo.setCurrentText(preset)
        if not preset:
            self._pending_quality_preset = None
            for tab in self.video_tabs.values():
                tab.apply_preset_format_selector(None)
            self._refresh_all_quality_options()

    def _refresh_download_profile_combo(self) -> None:
        current = self.download_preset_combo.currentData() if hasattr(self, "download_preset_combo") else ""
        saved_id = self.settings.get("download_profile_id", "")
        profiles = load_download_profiles()
        # Item 49: built-in profiles (only "archive" today) are shown
        # at the top of the "custom profiles" section so users see
        # them without a separate UI. The "builtin:" prefix tells
        # _apply_download_profile where to load from.
        from core.constants import BUILTIN_DOWNLOAD_PROFILES

        self.download_preset_combo.blockSignals(True)
        self.download_preset_combo.clear()
        self.download_preset_combo.addItem(tr("Recommended", "MainWindow"), "")
        for preset in QUALITY_PRESETS:
            self.download_preset_combo.addItem(preset, preset)
        for bid, bprofile in BUILTIN_DOWNLOAD_PROFILES.items():
            self.download_preset_combo.addItem(
                bprofile["name"], f"builtin:{bid}",
            )
        for profile in profiles:
            self.download_preset_combo.addItem(profile["name"], f"custom:{profile['id']}")
        wanted = current if self.download_preset_combo.findData(current) >= 0 else (
            f"custom:{saved_id}" if saved_id else ""
        )
        self.download_preset_combo.setCurrentIndex(max(0, self.download_preset_combo.findData(wanted)))
        self.download_preset_combo.blockSignals(False)

    def _save_download_profile(self) -> None:
        selected = self.download_preset_combo.currentData() or ""
        existing = next(
            (profile for profile in load_download_profiles() if f"custom:{profile['id']}" == selected),
            None,
        )
        name, ok = QInputDialog.getText(
            self, tr("Save Download Profile", "MainWindow"),
            tr("Profile name:", "MainWindow"), text=existing["name"] if existing else "",
        )
        name = name.strip()
        if not ok or not name:
            return

        profiles = load_download_profiles()
        same_name = next((p for p in profiles if p["name"].casefold() == name.casefold()), None)
        if same_name and (existing is None or same_name["id"] != existing["id"]):
            answer = QMessageBox.question(
                self, tr("Replace Profile", "MainWindow"),
                tr("A profile named '{name}' already exists. Replace it?", "MainWindow").format(name=name),
            )
            if answer != QMessageBox.Yes:
                return
            existing = same_name

        settings = self.options_panel.current_settings_dict()
        settings["folder"] = self.folder_edit.text()
        tab = self._selected_tab()
        format_intent = {key: "" for key in ("quality", "height", "bitrate", "vbr", "selector", "fps", "vcodec", "acodec", "format_id")}
        if tab is not None:
            format_intent["quality"] = tab.quality_combo.currentText()
            format_intent["selector"] = tab.preset_format_selector or ""
            fps, vcodec, acodec = tab.friendly_filters()
            format_intent.update({"fps": str(fps or ""), "vcodec": vcodec or "", "acodec": acodec or ""})
            if self.options_panel.media_type() == "video":
                video_info = tab.video_format_map.get(tab.quality_combo.currentText()) or {}
                format_intent["height"] = str(video_info.get("height") or "")
                format_intent["format_id"] = str(video_info.get("format_id") or "")
                format_intent["vbr"] = str(tab.video_bitrate_limit or "")
            else:
                format_id = tab.audio_format_map.get(tab.quality_combo.currentText())
                audio_info = next(
                    (item for item in (tab.check_result or {}).get("audio_formats", [])
                     if item.get("format_id") == format_id),
                    {},
                )
                format_intent["bitrate"] = str(audio_info.get("abr") or "")

        profile = {
            "id": existing["id"] if existing else uuid.uuid4().hex[:12],
            "name": name,
            "settings": settings,
            "destination": self.folder_edit.text(),
            "quick_preset": self.options_panel.quality_preset_combo.currentText(),
            "format": format_intent,
        }
        profiles = [p for p in profiles if p["id"] != profile["id"]]
        profiles.append(profile)
        if not save_download_profiles(profiles):
            QMessageBox.warning(self, tr("Save Profile", "MainWindow"), tr("Could not save the profile.", "MainWindow"))
            return
        self._refresh_download_profile_combo()
        self.download_preset_combo.setCurrentIndex(self.download_preset_combo.findData(f"custom:{profile['id']}"))

    def _manage_download_profiles(self) -> None:
        from dialogs import DownloadProfilesDialog
        DownloadProfilesDialog(self).exec()
        selected = self.download_preset_combo.currentData() or ""
        self._refresh_download_profile_combo()
        if selected.startswith("custom:") and self.download_preset_combo.findData(selected) < 0:
            self.download_preset_combo.setCurrentIndex(0)

    def _apply_download_profile(self, profile_id: str) -> None:
        # Item 49: accept a "builtin:<id>" prefix for shipped profiles.
        if profile_id.startswith("builtin:"):
            from core.constants import BUILTIN_DOWNLOAD_PROFILES
            profile = BUILTIN_DOWNLOAD_PROFILES.get(
                profile_id.split(":", 1)[1],
            )
        else:
            profile = next(
                (p for p in load_download_profiles() if p["id"] == profile_id),
                None,
            )
        if profile is None:
            self._refresh_download_profile_combo()
            return

        # Map legacy preset names ("4K HDR") to their current form
        # ("4K") before using the value anywhere. Profiles saved under
        # the old name still carry it, and without this normalization
        # the combo's setCurrentText would silently no-op (the item no
        # longer exists in the combo) and QUALITY_PRESET_MAP.get would
        # return None, dropping the selector and reverting the profile
        # to "Recommended". See constants.LEGACY_QUALITY_PRESET_ALIASES.
        quick_preset = normalize_quality_preset(profile.get("quick_preset", ""))
        self.options_panel.apply_settings(profile["settings"])
        self.media_type_combo.setCurrentIndex(
            self.media_type_combo.findData(self.options_panel.media_type())
        )
        self.folder_edit.setText(profile.get("destination") or profile["settings"].get("folder", ""))
        self.options_panel.quality_preset_combo.setCurrentText(quick_preset)
        format_intent = profile.get("format", {})
        selector = format_intent.get("selector") or QUALITY_PRESET_MAP.get(quick_preset)
        if quick_preset == "Audio only":
            selector = None
        self._pending_quality_preset = selector
        media_type = self.options_panel.media_type()
        advanced = self.options_panel.advanced_formats()

        for url, tab in self.video_tabs.items():
            if not tab.check_result or not tab.check_result.get("valid"):
                tab.apply_preset_format_selector(selector)
                tab.video_bitrate_limit = int(format_intent["vbr"]) if format_intent.get("vbr", "").isdigit() else None
                continue
            tab.apply_preset_format_selector(selector)
            tab.video_bitrate_limit = int(format_intent["vbr"]) if format_intent.get("vbr", "").isdigit() else None
            quality = format_intent.get("quality", "")
            if media_type == "video":
                if advanced and tab.video_format_map:
                    format_id = format_intent.get("format_id", "")
                    label = next(
                        (name for name, info in tab.video_format_map.items() if info.get("format_id") == format_id),
                        None,
                    )
                    height = int(format_intent["height"]) if format_intent.get("height", "").isdigit() else None
                    if label:
                        tab.quality_combo.setCurrentText(label)
                    elif height:
                        label = min(
                            tab.video_format_map,
                            key=lambda name: abs((tab.video_format_map[name].get("height") or 0) - height),
                        )
                        tab.quality_combo.setCurrentText(label)
                else:
                    if quality not in [tab.quality_combo.itemText(i) for i in range(tab.quality_combo.count())]:
                        height = format_intent.get("height", "")
                        quality = f"{height}p" if height else self.options_panel.preferred_quality()
                    tab.apply_preferred_quality("video", False, quality)
                for combo, key in ((tab.fps_combo, "fps"), (tab.vcodec_combo, "vcodec"), (tab.acodec_combo, "acodec")):
                    index = combo.findText(format_intent.get(key, ""))
                    if index >= 0:
                        combo.setCurrentIndex(index)
            else:
                try:
                    wanted_bitrate = float(format_intent.get("bitrate") or 0)
                except (TypeError, ValueError):     # hand-edited / imported profile
                    wanted_bitrate = 0.0
                audio_formats = tab.check_result.get("audio_formats", [])
                if wanted_bitrate and audio_formats:
                    nearest = min(audio_formats, key=lambda item: abs((item.get("abr") or 0) - wanted_bitrate))
                    label = next((name for name, fid in tab.audio_format_map.items() if fid == nearest.get("format_id")), None)
                    if label:
                        tab.quality_combo.setCurrentText(label)
            tab.update_size_estimate(media_type, advanced)
            self._refresh_card_for_url(url)

        self._refresh_all_quality_options()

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

    def _open_format_dialog(self) -> None:
        tab = self._selected_tab()
        if tab is None:
            QMessageBox.information(
                self, tr("Format", "MainWindow"),
                tr("Select a link card first.", "MainWindow"),
            )
            return
        dlg = FormatDialog(tab, self.options_panel, self)
        if dlg.exec():
            self._refresh_all_quality_options()
            self._refresh_format_summary()
            if self._selected_url:
                self._refresh_card_for_url(self._selected_url)

    def _update_add_all_button(self) -> None:
        self._refresh_format_summary()
        total = len(self.video_tabs)
        if self._checking_count > 0:
            done = max(0, total - self._checking_count)
            self.add_all_btn.set_icon_name(None)
            self.add_all_btn.setText(
                tr("Checking links... ({done}/{total})", "MainWindow").format(done=done, total=total)
            )
            self.add_all_btn.setEnabled(False)
            self._sticky_summary.setText(
                tr("Checking {checking} of {total} link(s)...", "MainWindow").format(
                    checking=self._checking_count, total=total,
                )
            )
            return
        if total == 0:
            self.add_all_btn.set_icon_name("download")
            self.add_all_btn.setText(tr("Download", "MainWindow"))
            self.add_all_btn.setEnabled(False)
            self._sticky_summary.setText("")
            return
        valid_count = sum(
            1 for t in self.video_tabs.values() if t.check_result and t.check_result.get("valid")
        )
        if valid_count == 0:
            self.add_all_btn.set_icon_name("download")
            self.add_all_btn.setText(tr("Download", "MainWindow"))
            self.add_all_btn.setEnabled(False)
            self._sticky_summary.setText(tr("No valid links.", "MainWindow"))
        else:
            label = (
                tr("Download ({count} video)", "MainWindow") if valid_count == 1
                else tr("Download ({count} videos)", "MainWindow")
            )
            self.add_all_btn.set_icon_name("download")
            self.add_all_btn.setText(label.format(count=valid_count))
            self.add_all_btn.setEnabled(True)
            self._sticky_summary.setText(
                tr("{count} link(s) ready.", "MainWindow").format(count=valid_count)
            )

    def _retry_failed_checks(self) -> None:
        """Drops the cached failure for each failed URL so _scan_urls
        will actually re-run the check instead of hitting the cache,
        then clears the banner.

        Also removes each failed URL's tab/card first. _scan_urls only
        creates a tab for URLs not already in video_tabs (see its
        `if url not in self.video_tabs: self._add_video_tab(url)`
        loop), and a failed check leaves the tab in place in the
        invalid state - so without this, "Retry" would clear the cache,
        call _scan_urls, and dispatch nothing, because the existing
        (failed) tab would be reused as-is. Popping the tab forces
        _scan_urls to re-add it, which is what actually triggers the
        background check."""
        for url in list(self._failed_check_urls):
            self._url_cache.pop(url, None)
            self._remove_video_tab(url)
        self._failed_check_urls.clear()
        self._dismiss_banner("check_failed")
        self._scan_urls()

    def _recheck_url(self, url: str) -> None:
        """Force a fresh link check for `url`, bypassing the cache.

        Wired to the "expired_url" banner's "Re-check link" action: a
        signed URL whose token has expired needs a fresh extraction,
        which the cached ``check_result`` won't provide. Removing the
        tab first is required for the same reason documented on
        ``_retry_failed_checks`` — ``_scan_urls`` only dispatches a
        fresh check for URLs *not* already present in ``video_tabs``,
        so a stale failed tab would otherwise be reused."""
        self._url_cache.pop(url, None)
        self._remove_video_tab(url)
        self._dismiss_banner("expired_url")
        self._scan_urls()

    def _on_quality_selected(self, url: str) -> None:
        tab = self.video_tabs.get(url)
        if tab is not None:
            # L6: any manual change to the quality / fps / codec combos
            # means the user no longer wants whatever preset was active.
            # Two problems if we don't clear it:
            #  1. The preset combo keeps showing "1080p H.264" while the
            #     tab's actual quality is different.
            #  2. Worse: `preset_format_selector` still holds the
            #     preset's full selector, and build_media_options uses
            #     it in preference to the quality combo — so the manual
            #     change was silently ignored at download time.
            if tab.preset_format_selector is not None:
                tab.apply_preset_format_selector(None)
            # N2: links added after this must not pick up the old preset.
            self._pending_quality_preset = None
            # Clear the combo (blockSignals to avoid re-entering the
            # preset-applied path via currentTextChanged). This is the
            # "no preset is currently active" signal.
            if self.options_panel.quality_preset_combo.currentText():
                self.options_panel.quality_preset_combo.blockSignals(True)
                self.options_panel.quality_preset_combo.setCurrentIndex(0)
                self.options_panel.quality_preset_combo.blockSignals(False)
            tab.update_size_estimate(self.options_panel.media_type(), self.options_panel.advanced_formats())

    # ------------------------------------------------------------------
    # Options-panel-driven refresh across all tabs
    # ------------------------------------------------------------------

    def _refresh_all_quality_options(self) -> None:
        for url, tab in self.video_tabs.items():
            tab.refresh_quality_options(
                self.options_panel.media_type(),
                self.options_panel.advanced_formats(),
                self.options_panel.preferred_quality(),
            )
            self._refresh_card_for_url(url)
        self._refresh_format_summary()

    def _apply_preferred_quality_to_all(self) -> None:
        if self.options_panel.advanced_formats():
            self.log(
                "Preferred quality applies to the simple resolution list - uncheck "
                "'Show advanced formats' to use it, or set each tab's format by hand."
            )
            return
        target = self.options_panel.preferred_quality()
        applied = sum(
            1 for tab in self.video_tabs.values()
            if tab.apply_preferred_quality(self.options_panel.media_type(), False, target)
        )
        if applied:
            self.log(f"Applied preferred quality ({target}) to {applied} checked video(s).")
            for url in self.video_tabs:
                self._refresh_card_for_url(url)
        else:
            self.log("No checked videos to apply preferred quality to yet.")

    def _apply_selected_format_to_all(self) -> None:
        """Phase 3: "Apply to all" button handler.

        Copies the selected card's format choices (quality, bitrate
        limit, fps, codecs) to every other card that has a valid check
        result. Source card comes from self._selected_tab() (a lookup
        by self._selected_url) instead of Phase 2's
        video_stack.currentWidget(), and each affected card is
        re-rendered at the end so its "1080p · H.264" summary chip
        reflects the newly-copied format."""
        source = self._selected_tab()
        if source is None or not source.check_result or not source.check_result.get("valid"):
            return

        media_type = self.options_panel.media_type()
        advanced = self.options_panel.advanced_formats()
        source_quality = source.quality_combo.currentText()
        selector = source.preset_format_selector
        applied = 0

        for target in self.video_tabs.values():
            if target is source or not target.check_result or not target.check_result.get("valid"):
                continue

            target.apply_preset_format_selector(selector)
            if media_type == "video":
                target.video_bitrate_limit = source.video_bitrate_limit
                if advanced:
                    source_info = source.video_format_map.get(source_quality) or {}
                    wanted_height = source_info.get("height")
                    choices = target.video_format_map
                    if source_quality in choices:
                        target.quality_combo.setCurrentText(source_quality)
                    elif choices and wanted_height:
                        nearest = min(
                            choices,
                            key=lambda label: abs((choices[label].get("height") or 0) - wanted_height),
                        )
                        target.quality_combo.setCurrentText(nearest)
                else:
                    target.apply_preferred_quality("video", False, source_quality)
                    if not advanced:
                        for source_combo, target_combo in (
                            (source.fps_combo, target.fps_combo),
                            (source.vcodec_combo, target.vcodec_combo),
                            (source.acodec_combo, target.acodec_combo),
                        ):
                            index = target_combo.findText(source_combo.currentText())
                            if index >= 0:
                                target_combo.setCurrentIndex(index)
            else:
                source_id = source.audio_format_map.get(source_quality)
                source_format = next(
                    (fmt for fmt in source.check_result.get("audio_formats", [])
                     if fmt.get("format_id") == source_id),
                    None,
                )
                if source_format and target.audio_format_map:
                    source_bitrate = source_format.get("abr") or 0
                    target_formats = target.check_result.get("audio_formats", [])
                    nearest_format = min(
                        target_formats,
                        key=lambda fmt: abs((fmt.get("abr") or 0) - source_bitrate),
                    ) if target_formats else None
                    if nearest_format:
                        label = next(
                            (name for name, format_id in target.audio_format_map.items()
                             if format_id == nearest_format.get("format_id")),
                            None,
                        )
                        if label:
                            target.quality_combo.setCurrentText(label)

            target.update_size_estimate(media_type, advanced)
            # Re-render every affected card so its format summary chip
            # reflects the newly-copied format.
            url_for_target = next(
                (u for u, t in self.video_tabs.items() if t is target), None,
            )
            if url_for_target:
                self._refresh_card_for_url(url_for_target)
            applied += 1

        self.log(tr("Applied the selected format to {count} other link(s).", "MainWindow").format(count=applied))
        self._refresh_format_summary()

    def _apply_quality_preset_to_all(self, selector: Optional[str]) -> None:
        preset_name = self.options_panel.quality_preset_combo.currentText()
        if selector is None:
            self.media_type_combo.setCurrentIndex(self.media_type_combo.findData("audio"))
            self.log(f"Applied preset '{preset_name}': media type set to Audio.")
            return
        self.media_type_combo.setCurrentIndex(self.media_type_combo.findData("video"))
        applied = sum(1 for tab in self.video_tabs.values() if tab.apply_preset_format_selector(selector))
        if applied:
            self.log(f"Applied preset '{preset_name}' to {applied} checked video(s).")
            for url in self.video_tabs:
                self._refresh_card_for_url(url)
        else:
            self.log(f"Preset '{preset_name}' will apply to videos as they finish checking.")
        self._pending_quality_preset = selector

    # ------------------------------------------------------------------
    # Building yt-dlp options for the queue
    # ------------------------------------------------------------------

    def _build_base_options(self, folder: Path, outtmpl: str) -> dict:
        from core.download_service import build_base_options
        retry_policy = self.options_panel.retry_policy()
        self.queue_manager.set_retry_policy(retry_policy)
        opts, aria2c_warning = build_base_options(
            self.options_panel, retry_policy, folder, outtmpl,
            aux_paths=self._aux_subfolder_paths(folder),
        )
        if aria2c_warning and not self._aria2c_missing_warned:
            self.log(aria2c_warning)
            self._aria2c_missing_warned = True
        return opts

    def _selection_needs_ffmpeg(self) -> bool:
        """Item 1: True when the current options will invoke an FFmpeg
        step (merge, remux, convert, embed, chapter-split, or
        SponsorBlock). Used by _add_all_to_queue's pre-download
        warning so an FFmpeg-less install warns before queueing
        rather than producing a Failed row per link.

        Deliberately permissive: returns True for any configuration
        where an FFmpeg subprocess is *likely*, because a false
        positive (warning when not strictly needed) is much cheaper
        than a false negative (silently queueing a batch that all
        fail). The user can always choose "Yes" to proceed."""
        op = self.options_panel
        if op.media_type() == "video":
            # Almost every video download from YouTube-style sites
            # merges separate video+audio streams; that's an FFmpeg
            # step. Only "Single format" (combined) downloads avoid
            # it, and we can't know the source layout before enqueue.
            return True
        if op.container() != "Auto":
            return True
        if op.audio_format() not in ("Auto",):
            return True
        if op.download_subs() or op.embed_subs():
            return True
        if op.download_thumb() and op.embed_thumb_in_file():
            return True
        if op.embed_metadata() or op.embed_chapters():
            return True
        if op.sponsorblock_enabled():
            return True
        if op.clip_enabled() or op.split_chapters():
            return True
        return False

    from contextlib import contextmanager as _cm  # noqa: E402 - local import for readability

    @_cm
    def _site_profile_applied(self, url: str, tab):
        """Item 50 / S4: temporarily apply the site profile for `url`'s host.
        ...
        """
        from core.site_profiles import site_profile_for_url
        profile = site_profile_for_url(url)
        if profile is None:
            yield
            return
        saved_panel = self.options_panel.current_settings_dict()
        saved_folder = self.folder_edit.text()
        saved_tab = None
        if tab is not None:
            saved_tab = {
                "selector": tab.preset_format_selector,
                "vbr": tab.video_bitrate_limit,
                "quality": tab.quality_combo.currentText(),
            }
        try:
            self.options_panel.apply_settings(profile.get("settings") or {})
            # Destination override: a profile that carries a
            # "destination" string overrides the session folder for
            # this one enqueue. The folder_edit is the source of
            # truth for _resolve_standalone_folder's base_folder
            # (see _add_all_to_queue, which now reads it inside the
            # with-block rather than using a pre-computed local).
            profile_destination = (profile.get("destination") or "").strip()
            if profile_destination:
                self.folder_edit.setText(profile_destination)
            if tab is not None:
                fmt = profile.get("format") or {}
                if fmt.get("selector"):
                    tab.apply_preset_format_selector(fmt["selector"])
                if fmt.get("vbr"):
                    try:
                        tab.video_bitrate_limit = int(fmt["vbr"])
                    except (TypeError, ValueError):
                        pass
                if fmt.get("quality") and tab.quality_combo.findText(fmt["quality"]) >= 0:
                    tab.quality_combo.setCurrentText(fmt["quality"])
            yield
        finally:
            self.options_panel.apply_settings(saved_panel)
            self.folder_edit.setText(saved_folder)
            if saved_tab is not None:
                tab.apply_preset_format_selector(saved_tab["selector"])
                tab.video_bitrate_limit = saved_tab["vbr"]
                if saved_tab["quality"] and tab.quality_combo.findText(saved_tab["quality"]) >= 0:
                    tab.quality_combo.setCurrentText(saved_tab["quality"])

    def _set_site_default_for_selected(self) -> None:
        """Item 50: save the current profile as the default for the
        selected link's host. Called from the "Set as site default"
        button shown when exactly one card is selected."""
        if self._selected_url is None:
            return
        from urllib.parse import urlparse
        try:
            host = (urlparse(self._selected_url).hostname or "").lower()
        except (ValueError, AttributeError):
            host = ""
        if host.startswith("www."):
            host = host[4:]
        if not host:
            return
        profile_data = self.download_preset_combo.currentData() or ""
        if not (profile_data.startswith("custom:") or profile_data.startswith("builtin:")):
            QMessageBox.information(
                self, tr("Set Site Default", "MainWindow"),
                tr(
                    "Select a saved or built-in profile in the Profile "
                    "dropdown first, then click again.",
                    "MainWindow",
                ),
            )
            return
        # S1: keep the "builtin:" prefix intact. site_profiles._resolve_profile
        # branches on profile_id.startswith("builtin:") to look up the
        # built-in profile - stripping the prefix turned "builtin:archive"
        # into "archive", which then fell through to the user-profile
        # lookup and matched nothing. Custom (user) profiles are stored
        # by bare id, so those still need the prefix stripped.
        if profile_data.startswith("builtin:"):
            profile_id = profile_data
        else:
            profile_id = profile_data.split(":", 1)[1]
        from core.site_profiles import set_site_profile
        if set_site_profile(host, profile_id):
            self._toast(
                tr("Profile saved as default for {host}.", "MainWindow").format(host=host),
                "success",
            )
        else:
            QMessageBox.warning(
                self, tr("Set Site Default", "MainWindow"),
                tr("Could not save the site profile.", "MainWindow"),
            )

    def _open_site_profiles_dialog(self) -> None:
        from dialogs import SiteProfilesDialog
        SiteProfilesDialog(parent=self).exec()

    def _aux_subfolder_paths(self, folder: Path) -> dict:
        """Item 52: build the yt-dlp `paths` dict for auxiliary files.

        Reads from the checkbox widgets for the same reason
        _category_folder_for does - a change in Settings → Downloads
        must affect downloads immediately, not just after a restart.
        """
        from core.download_service import aux_subfolder_paths
        checks = getattr(self, "_aux_subfolder_checks", {}) or {}
        enabled = {k: v.isChecked() for k, v in checks.items()}
        return aux_subfolder_paths(
            folder, enabled_checks=enabled, settings=self.settings,
        )

    def _history_video_ids(self) -> set:
        return {
            str(entry["video_id"]) for entry in self.history_widget.history
            if entry.get("status") == "Completed" and entry.get("video_id")
        }

    def _history_urls(self) -> set:
        return {
            normalize_url(entry["url"]) for entry in self.history_widget.history
            if entry.get("status") == "Completed" and entry.get("url")
        }

    def _history_duplicate(self, url: str, video_id: Optional[str]) -> Optional[dict]:
        normalized = normalize_url(url)
        return next((
            entry for entry in reversed(self.history_widget.history)
            if entry.get("status") == "Completed" and (
                (video_id and entry.get("video_id") == video_id)
                or (normalized and normalize_url(entry.get("url", "")) == normalized)
            )
        ), None)

    def _duplicate_action(self, url: str, video_id: Optional[str], title: str,
                          folder: Path, outtmpl: str, allow_overwrite: bool = True) -> str:
        # L22: if the user already chose "Skip all" or "Download all
        # anyway" earlier in this batch, honour it silently.
        if self._bulk_duplicate_choice is not None:
            return self._bulk_duplicate_choice
        files = self.queue_manager.existing_files_for_title(folder, outtmpl, title)
        queued = self.queue_manager.is_already_queued(url) or self.queue_manager.queued_item_for_video_id(video_id)
        history_entry = self._history_duplicate(url, video_id)
        reserved = self.queue_manager.title_is_reserved(folder, title)
        if not (files or queued or history_entry or reserved):
            return "download"

        reasons = []
        if history_entry:
            when = str(history_entry.get("date") or "")[:10]
            try:
                from datetime import datetime as _dt
                when = _dt.strptime(when, "%Y-%m-%d").strftime("%d %b %Y").lstrip("0")
            except ValueError:
                pass
            reasons.append(
                tr("You already downloaded this on {date}.", "MainWindow").format(date=when)
                if when else tr("This video appears in completed download history.", "MainWindow"))
            self._show_notification(tr("Already downloaded", "MainWindow"), title, False)
        if queued:
            reasons.append(tr("This video is already in the queue.", "MainWindow"))
        if files:
            reasons.append(tr("A file with this output name already exists:", "MainWindow") + "\n" + str(files[0]))
            self._show_notification(tr("File already exists", "MainWindow"), files[0].name, False)
        elif reserved:
            reasons.append(tr("Another queued download has reserved this filename.", "MainWindow"))

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle(tr("Possible duplicate download", "MainWindow"))
        box.setText("\n\n".join(reasons))
        skip_btn = box.addButton(tr("Skip", "MainWindow"), QMessageBox.RejectRole)
        overwrite_btn = box.addButton(tr("Overwrite", "MainWindow"), QMessageBox.DestructiveRole)
        anyway_btn = box.addButton(tr("Download Anyway", "MainWindow"), QMessageBox.AcceptRole)
        # L22: batch-scoped choices. "Skip all" and "Download all
        # anyway" both stick for the rest of this Add-to-Queue call, so
        # a 100-item playlist that's already been downloaded doesn't
        # pop 100 identical dialogs.
        skip_all_btn = box.addButton(tr("Skip All", "MainWindow"), QMessageBox.RejectRole)
        anyway_all_btn = box.addButton(
            tr("Download All Anyway", "MainWindow"), QMessageBox.AcceptRole,
        )
        overwrite_btn.setEnabled(bool(
            allow_overwrite and (files or history_entry) and not queued and not reserved
        ))
        box.setDefaultButton(skip_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked is overwrite_btn:
            return "overwrite"
        if clicked is anyway_btn:
            return "anyway"
        if clicked is skip_all_btn:
            self._bulk_duplicate_choice = "skip"
            return "skip"
        if clicked is anyway_all_btn:
            self._bulk_duplicate_choice = "anyway"
            return "anyway"
        return "skip"

    def _download_settings_snapshot(self, tab: VideoTabWidget, folder: Path) -> dict:
        """Snapshot of the options panel for this download. Persisted to
        the queue-state file and to every history entry, so the panel
        dict is scrubbed of credential-bearing fields before it leaves
        this method. See persistence._scrub_download_settings.

        Scrub here (at the source) rather than only at the persistence
        boundary, so the in-memory snapshot agrees with what ends up on
        disk: any future code that inspects item["download_settings"]
        sees the same scrubbed shape the file has, and there's exactly
        one place to reason about what's in it."""
        from core.download_service import download_settings_snapshot
        fps, vcodec, acodec = tab.friendly_filters()
        return download_settings_snapshot(
            panel=self.options_panel.current_settings_dict(),
            quick_preset=self.options_panel.quality_preset_combo.currentText(),
            folder=folder,
            quality=tab.quality_combo.currentText(),
            selector=tab.preset_format_selector,
            vbr=tab.video_bitrate_limit,
            fps=fps, vcodec=vcodec, acodec=acodec,
        )

    def _build_download_options(self, tab: VideoTabWidget, folder: Path,
                                title_override: Optional[str] = None,
                                duplicate_action: str = "download",
                                outtmpl_override: Optional[str] = None):
        title = title_override or (tab.check_result["info"].get("title", "") if tab.check_result else "")
        base_outtmpl = outtmpl_override or self.options_panel.current_outtmpl()
        if duplicate_action == "overwrite":
            outtmpl = base_outtmpl
            reserved_title = self.queue_manager.reserve_exact_title(folder, title)
        elif duplicate_action == "anyway" and "%(title)s" not in base_outtmpl:
            outtmpl, reserved_title = self.queue_manager.reserve_unique_output_template(folder, base_outtmpl)
        else:
            outtmpl, reserved_title = self.queue_manager.reserve_unique_title(
                folder, base_outtmpl, title,
                self.options_panel.avoid_overwrite() or duplicate_action == "anyway",
            )
        options = self._build_base_options(folder, outtmpl)
        if duplicate_action == "overwrite":
            options["overwrites"] = True
            options["continuedl"] = False
        result = tab.check_result
        media_type = self.options_panel.media_type()
        audio_formats = result["audio_formats"] if media_type == "audio" else None
        audio_format_id = tab.audio_format_map.get(tab.quality_combo.currentText()) if audio_formats else None
        video_format_info = None
        if media_type == "video" and self.options_panel.advanced_formats():
            video_format_info = tab.video_format_map.get(tab.quality_combo.currentText())
        fps, vcodec, acodec = tab.friendly_filters()
        options.update(self.options_panel.build_media_options(
            tab.quality_combo.currentText(), audio_formats, audio_format_id, video_format_info,
            format_selector_override=tab.preset_format_selector,
            fps=fps, vcodec=vcodec, acodec=acodec, max_vbr=tab.video_bitrate_limit,
        ))
        # If the user chose "skip embed, keep current format" from the
        # compatibility prompt, strip the EmbedThumbnail postprocessor
        # here. writethumbnail stays on so the thumbnail still lands as
        # a side file - only the attachment step is removed.
        if getattr(self, "_skip_embed_this_batch", False):
            pps = options.get("postprocessors")
            if isinstance(pps, list):
                options["postprocessors"] = [
                    pp for pp in pps if pp.get("key") != "EmbedThumbnail"
                ]
        return options, str(folder), reserved_title

    def _effective_base_folder(self, private: bool) -> Path:
        """The download folder as it is *now* (a site profile may have just
        changed the folder box), moved into the hidden subfolder when the
        download is private."""
        base = Path(self.folder_edit.text())
        if private:
            from core.utils import resolve_private_folder
            base = resolve_private_folder(base)
        return base

    def _resolve_standalone_folder(self, base_folder: Path, website: str,
                                    category_folder: str = "") -> Path:
        from core.download_service import resolve_standalone_folder
        return resolve_standalone_folder(
            base_folder, website,
            folder_structure=self.options_panel.folder_structure(),
            media_type=self.options_panel.media_type(),
            subdirectory_extractor=self.options_panel.subdirectory_extractor(),
            category_folder=category_folder,
            video_folder_name=self.settings.get("video_folder_name", "Videos"),
            audio_folder_name=self.settings.get("audio_folder_name", "Audio"),
        )

    def _category_folder_for(self, info: dict) -> str:
        """Item 51: resolve the category subfolder name for this info
        dict, or "" when auto-categorisation is disabled.

        Reads from the checkbox widgets, not self.settings: the
        settings dict is only harvested on close (`_current_settings_
        dict`), so a change made in Settings → Downloads would
        otherwise not affect downloads until the next app launch.
        Falls back to self.settings when the widgets don't exist yet
        (defensive - the only path that could run before _build_ui is
        a caller that enqueues programmatically, which doesn't exist).
        """
        from core.download_service import category_folder_for
        enabled = (
            self.categorize_enabled_check.isChecked()
            if hasattr(self, "categorize_enabled_check")
            else self.settings.get("categorize_enabled", False)
        )
        edits = (
            {k: v.text() for k, v in self._category_folder_edits.items()}
            if hasattr(self, "_category_folder_edits") else {}
        )
        return category_folder_for(
            info,
            enabled=enabled,
            category_folder_edits=edits,
            settings=self.settings,
        )

    def _open_save_folder(self, _unused: str = "") -> None:
        folder = Path(self.folder_edit.text())
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            QMessageBox.critical(self, tr("Invalid folder", "MainWindow"), tr("Can't use that folder:\n{err}", "MainWindow").format(err=e))
            return
        from core.utils import open_folder
        open_folder(str(folder))

    # ------------------------------------------------------------------
    # Phase 5 items 1-2: speed-limit provider
    # ------------------------------------------------------------------

    def _current_per_site_request_delay(self, url: str):
        """#17: per-site request-delay provider.

        Returns (min_ms, max_ms) when a per-site delay is configured
        for this URL's host, or (None, None) when the per-site dict
        has no match (the global min/max_request_interval_ms already
        applied by _build_base_options is used in that case)."""
        from core.bandwidth_schedule import per_site_request_delay
        try:
            matched, delay_ms = per_site_request_delay(
                url, self.settings.get("per_site_request_delay_ms", {}),
            )
        except Exception:  # noqa: BLE001
            return None, None
        if matched:
            return delay_ms, delay_ms
        return None, None

    def _current_speed_limit(self, url: str = "") -> Optional[int]:
        """Composite speed-limit provider: per-site override first,
        then time-of-day schedule, then the manual limit."""
        # 1. Per-site override (Phase 5 item 2).
        from core.bandwidth_schedule import per_site_limit
        matched, limit = per_site_limit(
            url, self.settings.get("per_site_speed_limits", {}),
        )
        if matched:
            return limit
        # 2. Time-of-day schedule (Phase 5 item 1).
        from core.bandwidth_schedule import current_schedule
        matched, limit = current_schedule(
            self.settings.get("bandwidth_schedules", []),
        )
        if matched:
            return limit
        # 3. Manual limit from the queue widget's combo (fallback).
        return self.queue_widget.speed_limit_bytes()

    def _open_bandwidth_schedule_dialog(self) -> None:
        dlg = BandwidthScheduleDialog(
            self.settings.get("bandwidth_schedules", []),
            self.settings.get("per_site_speed_limits", {}),
            parent=self,
            per_site_request_delays=self.settings.get(
                "per_site_request_delay_ms", {}
            ),
        )
        if dlg.exec() == QDialog.Accepted:
            self.settings["bandwidth_schedules"] = dlg.result_schedules()
            self.settings["per_site_speed_limits"] = dlg.result_per_site_limits()
            self.settings["per_site_request_delay_ms"] = (
                dlg.result_per_site_request_delay()
            )
            self._toast(
                tr("Bandwidth settings updated.", "MainWindow"),
                "success",
            )
    # ------------------------------------------------------------------
    # Phase 5 item 8: queue completion action
    # ------------------------------------------------------------------

    def _on_queue_complete(self) -> None:
        action = str(self.settings.get("completion_action", "none") or "none").lower()
        if action not in ("sleep", "shutdown"):
            return
        try:
            delay = int(self.settings.get("completion_action_delay_seconds", 60) or 60)
        except (TypeError, ValueError):
            delay = 60
        self._completion_action_kind = action
        self._completion_action_remaining = max(10, delay)
        self._completion_action_timer.start()
        self._refresh_completion_banner()

    def _refresh_completion_banner(self) -> None:
        """Update (or create) the countdown banner."""
        if self._completion_action_kind == "sleep":
            title = tr("Queue complete - sleeping in {s}s", "MainWindow")
        else:
            title = tr("Queue complete - shutting down in {s}s", "MainWindow")
        message = title.format(s=self._completion_action_remaining)
        self._show_banner(
            "completion_action", "info", message,
            tr("Cancel", "MainWindow"),
            self._cancel_completion_action,
        )

    def _completion_still_valid(self, action: str) -> bool:
        """False when the countdown should be dropped: the user changed the
        completion action, or new work arrived since the queue finished."""
        current = str(self.settings.get("completion_action", "none") or "none").lower()
        if current != action:
            return False
        return not any(
            item.get("status") in ("Queued", "Downloading", "Verifying")
            for item in self.queue_manager.queue_items.values()
        )

    def _tick_completion_action(self) -> None:
        if not self._completion_still_valid(self._completion_action_kind):
            self._cancel_completion_action()
            return
        self._completion_action_remaining -= 1
        if self._completion_action_remaining <= 0:
            self._completion_action_timer.stop()
            self._dismiss_banner("completion_action")
            self._execute_completion_action()
            return
        self._refresh_completion_banner()

    def _cancel_completion_action(self) -> None:
        self._completion_action_timer.stop()
        self._completion_action_kind = ""
        self._completion_action_remaining = 0
        self._dismiss_banner("completion_action")
        self._toast(
            tr("Automatic action cancelled.", "MainWindow"),
            "info",
        )

    def _execute_completion_action(self) -> None:
        import platform
        import subprocess as _sp
        action = self._completion_action_kind
        self._completion_action_kind = ""
        if action not in ("sleep", "shutdown"):
            return
        if not self._completion_still_valid(action):
            return
        system = platform.system()
        try:
            if action == "sleep":
                if system == "Windows":
                    _sp.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
                elif system == "Darwin":
                    _sp.Popen(["pmset", "sleepnow"])
                else:
                    # Linux: loginctl first (no root needed for the
                    # logged-in user), systemctl as fallback.
                    try:
                        _sp.Popen(["loginctl", "suspend"])
                    except FileNotFoundError:
                        _sp.Popen(["systemctl", "suspend"])
                self.log(f"Completion action: sleep ({system})")
            else:  # shutdown
                if system == "Windows":
                    _sp.Popen(["shutdown", "/s", "/t", "0"])
                elif system == "Darwin":
                    _sp.Popen([
                        "osascript", "-e",
                        'tell app "System Events" to shut down',
                    ])
                else:
                    try:
                        _sp.Popen(["loginctl", "poweroff"])
                    except FileNotFoundError:
                        _sp.Popen(["systemctl", "poweroff"])
                self.log(f"Completion action: shutdown ({system})")
        except (OSError, FileNotFoundError) as exc:
            self.log(f"Completion action failed: {exc}")
            QMessageBox.warning(
                self, tr("Automatic action failed", "MainWindow"),
                tr(
                    "The queue completed successfully, but the automatic "
                    "{action} action could not be started:\n\n{error}\n\n"
                    "On Linux and macOS this can happen when the desktop "
                    "requires authentication for sleep/power-off. You may "
                    "need to run {action} manually.",
                    "MainWindow",
                ).format(action=action, error=exc),
            )

    # ------------------------------------------------------------------
    # Add to Queue
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Thumbnail-embed compatibility (WebM output can't hold a cover)
    # ------------------------------------------------------------------

    def _check_thumbnail_embed_compatibility(self) -> bool:
        """Return False if the user cancels the enqueue.

        Runs before any download is queued. Detects the case where the
        user has embed-thumbnail on but the output container can't hold
        an attached picture (WebM), and either recalls a saved
        preference or shows a dialog asking what to do.

        Also handles the audio side: with "Save as: Auto (keep
        original)" on a source whose audio lives in a .webm container,
        the output is likewise .webm and the embed fails. That case is
        flagged as "audio_auto" and worded slightly differently in the
        dialog, but the choices are the same."""
        from core.download_service import check_thumbnail_embed_compatibility
        action, reason = check_thumbnail_embed_compatibility(
            embed_thumb=self.options_panel.embed_thumb_in_file(),
            media_type=self.options_panel.media_type(),
            container=self.options_panel.container(),
            audio_format=self.options_panel.audio_format(),
            saved_choice=self.settings.get("thumbnail_webm_choice", ""),
        )
        if action == "ok":
            return True
        if action == "use_mkv":
            self._apply_thumbnail_embed_container_choice()
            return True
        if action == "skip_embed":
            self._skip_embed_this_batch = True
            return True
        # action == "ask"
        choice, remember = _ThumbnailEmbedChoiceDialog.ask(self, reason)
        if choice == "cancel":
            return False
        if remember:
            self.settings["thumbnail_webm_choice"] = choice
        if choice == "mkv":
            self._apply_thumbnail_embed_container_choice()
        elif choice == "skip":
            self._skip_embed_this_batch = True
        return True

    def _detect_thumbnail_incompatibility(self) -> str:
        """Returns "" if the current settings will produce a
        compatible container, or a short reason code:
        "video_webm", "video_auto_maybe_webm", "audio_auto_maybe_webm",
        "audio_wav". The reason code selects the wording in the dialog.

        Uses the container / audio-format settings rather than
        inspecting individual sources, because those are the only
        things that reliably determine the output container
        independent of which site the user pasted. A per-source check
        would be more precise but would also mean a different dialog
        per URL in a mixed batch - too much friction for too little
        gain."""
        from core.download_service import detect_thumbnail_incompatibility
        return detect_thumbnail_incompatibility(
            media_type=self.options_panel.media_type(),
            container=self.options_panel.container(),
            audio_format=self.options_panel.audio_format(),
        )

    def _apply_thumbnail_embed_container_choice(self) -> None:
        """Switch the container combo to MKV (video) or Opus (audio)
        so the embed works. Called when the user picks "switch format"
        from the compatibility dialog, or when a saved "mkv" preference
        exists."""
        if self.options_panel.media_type() == "video":
            if self.options_panel.container_combo.currentText() in ("Auto", "WebM"):
                self.options_panel.container_combo.setCurrentText("MKV")
        else:
            if self.options_panel.audio_format_combo.currentData() in ("Auto", "WAV"):
                # Switch to a compatible lossy container. Opus preserves
                # the source quality 1:1 (the file is re-containerized,
                # not re-encoded) and needs mutagen, which is now a
                # declared dependency.
                idx = self.options_panel.audio_format_combo.findData("Opus")
                if idx >= 0:
                    self.options_panel.audio_format_combo.setCurrentIndex(idx)

    def _check_format_fallbacks(self) -> bool:
        """Item 2: before enqueue, verify each tab's *exact* format
        request is still present in its check_result. Show a dialog
        offering the closest available format when it isn't, and let
        the user pick "use closest", "skip this link", or "cancel
        the whole batch". Returns False only when the user cancels
        the batch entirely.

        Silently changing a requested format is what this is
        avoiding: the current post-download ``format_warning`` in
        ``_complete_download`` detects the mismatch *after* the file
        lands, which means the user waited for a download at the
        wrong quality and only learned about it afterwards. Detecting
        it here — while the check_result is still fresh and the user
        can act on it — is strictly better.

        Only exact-format requests are checked (``format_id`` or a
        selector whose video side is a specific ``format_id``). Simple
        mode's filter-based selectors fall back by design and are
        excluded: their "best matching" is the whole point."""
        from core.queue_manager import _requested_video_format_id

        to_skip: set = set()
        for url, tab in list(self.video_tabs.items()):
            result = tab.check_result
            if not result or not result.get("valid"):
                continue
            selector = tab.preset_format_selector or ""
            wanted_id = _requested_video_format_id(selector)
            if not wanted_id:
                continue
            formats = result.get("formats") or []
            if not formats:
                continue
            if any(str(f.get("format_id")) == wanted_id for f in formats):
                continue  # exact match present - nothing to do

            # The exact format is gone. Find the closest substitute:
            # prefer same-codec same-height, then same-height any-codec,
            # then nearest height.
            def height_of(fmt):
                try:
                    return int(fmt.get("height") or 0)
                except (TypeError, ValueError):
                    return 0

            wanted_height = None
            wanted_codec_prefix = None
            # The wanted format_id isn't in formats anymore, so we
            # can't read its height from the result - it was removed
            # upstream. Best we can do is read it from the tab's
            # last-remembered video_format_map key (if the user
            # picked via Advanced mode) or fall back to nothing.
            vfm = tab.video_format_map or {}
            for label, info in vfm.items():
                if str(info.get("format_id")) == wanted_id:
                    wanted_height = info.get("height")
                    vcodec_raw = str(info.get("vcodec") or "").lower()
                    for prefix in ("avc1", "hvc1", "hev1", "vp9", "av01"):
                        if vcodec_raw.startswith(prefix):
                            wanted_codec_prefix = prefix
                            break
                    break

            candidates = [f for f in formats if height_of(f) > 0]
            if not candidates:
                # No usable substitute at all - skip this link.
                to_skip.add(url)
                continue

            def sort_key(f):
                h = height_of(f)
                same_h = 0 if (wanted_height and h == wanted_height) else 1
                if wanted_height:
                    h_dist = abs(h - int(wanted_height))
                else:
                    h_dist = -h  # prefer highest if wanted_height unknown
                same_codec = 0
                if wanted_codec_prefix:
                    vc = str(f.get("vcodec") or "").lower()
                    same_codec = 0 if vc.startswith(wanted_codec_prefix) else 1
                return (same_h, h_dist, same_codec)

            best = min(candidates, key=sort_key)
            best_id = str(best.get("format_id") or "")
            best_label = ""
            for name, info in vfm.items():
                if str(info.get("format_id")) == best_id:
                    best_label = name
                    break
            if not best_label:
                h = height_of(best)
                best_label = f"{h}p" if h else best_id

            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle(tr("Requested format unavailable", "MainWindow"))
            box.setText(tr(
                "This link's format {wanted} is no longer offered by "
                "the source. The closest available format is {label}.",
                "MainWindow",
            ).format(wanted=wanted_id, label=best_label))
            use_btn = box.addButton(
                tr("Use closest format", "MainWindow"),
                QMessageBox.AcceptRole,
            )
            box.addButton(
                tr("Skip this link", "MainWindow"),
                QMessageBox.RejectRole,
            )
            cancel_btn = box.addButton(
                tr("Cancel batch", "MainWindow"),
                QMessageBox.DestructiveRole,
            )
            box.setDefaultButton(use_btn)
            box.exec()
            clicked = box.clickedButton()
            # L1: same Esc-handling fix as _check_filter_fallbacks.
            if clicked is None or clicked is cancel_btn:
                return False
            if clicked is use_btn:
                tab.apply_preset_format_selector(best_id)
                self.log(
                    f"Format fallback: {url} - substituted {best_id} "
                    f"for missing {wanted_id}."
                )
                self._refresh_card_for_url(url)
            else:
                to_skip.add(url)

        for url in to_skip:
            self.log(f"Skipped {url}: requested format unavailable.")
            self._remove_video_tab(url)
        if to_skip:
            # N6: also take the link out of the URL box, or the next scan
            # adds it straight back.
            kept = [line for line in self.url_text.toPlainText().splitlines()
                    if line.strip() not in to_skip]
            self.url_text.setPlainText("\n".join(kept))
        return True

    def _check_filter_fallbacks(self) -> bool:
        """Return False if the user cancels the batch.

        The exact-format prompt in `_check_format_fallbacks` fires only
        when a concrete `format_id` is missing. Simple-mode filters
        (fps / vcodec / acodec) use yt-dlp's `<=?` and `^=` clauses,
        which *fall back silently* when nothing matches. This prompts
        before enqueue so the user sees the mismatch while still able
        to change it - not after a file lands at a different quality.

        Skips:
          * non-video tabs,
          * tabs whose `_filters_active` is False (Advanced mode or
            audio - the friendly combos aren't consulted),
          * tabs with a `preset_format_selector` set - the override
            wins over filters, so a filter mismatch has no effect.
        """
        from core.utils import (
            available_fps_values, available_vcodec_labels,
            available_acodec_labels,
        )

        to_skip: set = set()
        for url, tab in list(self.video_tabs.items()):
            result = tab.check_result
            if not result or not result.get("valid"):
                continue
            if not tab.has_friendly_filters():
                continue
            if tab.preset_format_selector:
                continue
            fps, vcodec, acodec = tab.friendly_filters()
            if not any((fps, vcodec, acodec)):
                continue
            formats = result.get("formats") or []
            if not formats:
                continue

            mismatches = []
            if fps and fps not in available_fps_values(formats):
                mismatches.append((tr("FPS", "MainWindow"), str(fps)))
            if vcodec and vcodec not in available_vcodec_labels(formats):
                mismatches.append((tr("Video codec", "MainWindow"), vcodec))
            if acodec and acodec not in available_acodec_labels(formats):
                mismatches.append((tr("Audio codec", "MainWindow"), acodec))
            if not mismatches:
                continue

            labels = ", ".join(f"{label}={value}" for label, value in mismatches)
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle(
                tr("Requested filter not available", "MainWindow"))
            box.setText(
                tr(
                    "This link doesn't offer any format matching the "
                    "selected filter(s): {filters}.\n\n"
                    "yt-dlp would fall back to the best available format, "
                    "which may not be what you picked.",
                    "MainWindow",
                ).format(filters=labels))
            relax_btn = box.addButton(
                tr("Relax filters for this link", "MainWindow"),
                QMessageBox.AcceptRole,
            )
            box.addButton(
                tr("Skip this link", "MainWindow"),
                QMessageBox.RejectRole,
            )
            cancel_btn = box.addButton(
                tr("Cancel batch", "MainWindow"),
                QMessageBox.DestructiveRole,
            )
            box.setDefaultButton(relax_btn)
            box.exec()
            clicked = box.clickedButton()
            # L1: pressing Esc or closing the dialog returns None from
            # clickedButton(). Without the None check that fell into the
            # "Skip this link" branch below, silently dropping the user's
            # link on what they might have intended as "get me out of
            # here". Treat any non-explicit click as Cancel batch - the
            # user gets another chance to fix the filters.
            if clicked is None or clicked is cancel_btn:
                return False
            if clicked is relax_btn:
                any_label = tr("Any", "VideoTab")
                for label, _value in mismatches:
                    combo = {
                        tr("FPS", "MainWindow"): tab.fps_combo,
                        tr("Video codec", "MainWindow"): tab.vcodec_combo,
                        tr("Audio codec", "MainWindow"): tab.acodec_combo,
                    }[label]
                    combo.blockSignals(True)
                    combo.setCurrentText(any_label)
                    combo.blockSignals(False)
                tab.update_size_estimate(
                    self.options_panel.media_type(),
                    self.options_panel.advanced_formats(),
                )
                self._refresh_card_for_url(url)
                self._check_user_constraints_after_check(url, result)
                self.log(f"Filter fallback: {url} - relaxed {labels}")
            else:
                to_skip.add(url)

        for url in to_skip:
            self.log(f"Skipped {url}: requested filters unavailable.")
            self._remove_video_tab(url)
        if to_skip:
            # Same as the format-fallback skip: drop the line too, or the
            # next scan adds the link straight back.
            kept = [line for line in self.url_text.toPlainText().splitlines()
                    if line.strip() not in to_skip]
            self.url_text.setPlainText("\n".join(kept))
        return True

    def _add_all_to_queue(self) -> None:
        # Reset the per-batch "skip embed" flag BEFORE anything can
        # early-return. _check_thumbnail_embed_compatibility (called a
        # few lines below) sets this flag again when the user - or a
        # saved preference - asks for the embed to be skipped. Doing
        # the reset here, rather than at the end of the method,
        # guarantees that a cancelled or failed previous run can't leak
        # the flag into this one. The early returns below are: no
        # links, still checking, cancelled compatibility prompt,
        # unwritable folder, cancelled playlist dialog, declined large-
        # playlist confirmation - every one of them used to skip the
        # trailing reset and leave the flag True, which silently
        # stripped EmbedThumbnail from the *next* batch's options even
        # when the user had picked "switch to MKV".
        self._skip_embed_this_batch = False
        # L22: reset the sticky duplicate choice at the start of each
        # bulk operation. A "Skip all" from a previous playlist must not
        # silently suppress every duplicate in this new one.
        self._bulk_duplicate_choice = None

        if not self.video_tabs:
            QMessageBox.warning(self, tr("No links", "MainWindow"), tr("Paste at least one video URL first.", "MainWindow"))
            return
        if self._checking_count > 0:
            QMessageBox.information(self, tr("Still checking", "MainWindow"), tr("Some links are still being checked - please wait a moment.", "MainWindow"))
            return
        # NEW: ask about the WebM-thumbnail conflict before doing any
        # of the enqueue work. Returns False if the user cancels; may
        # set self._skip_embed_this_batch if they choose "skip embed";
        # may change the container choice if they choose "switch to
        # MKV"; may save a persistent preference if they tick
        # "remember my choice".
        if not self._check_thumbnail_embed_compatibility():
            return

        # Item 2: catch silent format substitutions *before* the
        # download runs. If a link's exact requested format is no
        # longer offered by the source, offer the closest available
        # format here rather than silently downloading something
        # different (or, worse, letting yt-dlp fall back to "best").
        if not self._check_format_fallbacks():
            return

        # B1: same pre-enqueue prompt, but for the Simple-mode filters.
        # Exact-format-id and filter-based selectors are orthogonal
        # (the id lives in `preset_format_selector`, the filters live
        # in the friendly combos), but running them back to back in
        # one pass keeps the "pause and ask" UX consistent - the user
        # fixes one thing, then the next, without ever reaching the
        # queue in an untested-options state.
        if not self._check_filter_fallbacks():
            return

        # Item 1: pre-download FFmpeg check. Merging, remuxing, audio
        # conversion, subtitle embedding, chapter splitting and
        # SponsorBlock all require FFmpeg. If the current selection
        # needs it and the binary isn't available, warn once before
        # any item is queued so the user doesn't discover the problem
        # from a Failed row after a full round-trip to the extractor.
        # Cheap check - the search is memoised in utils._find_binary.
        from core.utils import find_ffmpeg
        if find_ffmpeg() is None and self._selection_needs_ffmpeg():
            reply = QMessageBox.warning(
                self,
                tr("FFmpeg is required", "MainWindow"),
                tr(
                    "The current download options need FFmpeg "
                    "(merging audio+video, remuxing, converting, or "
                    "embedding), but no FFmpeg binary was found.\n\n"
                    "The download will likely fail. Install FFmpeg "
                    "(see the Diagnostics Center) or change the "
                    "options to avoid the FFmpeg-requiring step.\n\n"
                    "Continue anyway?", "MainWindow",
                ),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return

        # Item 20: burn-in falls back to embed when it can't be done
        # cleanly. build_media_options has already decided the actual
        # PP, but there's no log handle there - announce the fallback
        # here where the user will see it.
        if (
            self.options_panel.download_subs()
            and self.options_panel.subtitle_delivery_mode() == "burn_in"
            and self.options_panel.media_type() == "video"
        ):
            _langs = self.options_panel.sub_langs()
            if len(_langs) != 1:
                self.log(
                    f"Burn-in requires exactly one subtitle language; "
                    f"{len(_langs)} selected. Falling back to embed for "
                    "this batch."
                )
        
        # M14: validate the clip range before doing any enqueue work.
        # An invalid clip time used to be silently coerced to 0.0 (or
        # to "no clip at all"), which meant a typo downloaded the
        # whole video. Fail loud instead, and point at the field
        # that needs fixing.
        if self.options_panel.clip_enabled():
            from core.utils import validate_clip
            ok, error = validate_clip(
                self.options_panel.clip_start(), self.options_panel.clip_end(),
            )
            if not ok:
                QMessageBox.warning(
                    self, tr("Invalid clip range", "MainWindow"),
                    tr(
                        "The clip time range is invalid: {error}\n\n"
                        "Fix the clip fields in Advanced options, or uncheck "
                        "\"Clip a time range only\".", "MainWindow",
                    ).format(error=error),
                )
                return

        base_folder = Path(self.folder_edit.text())

        try:
            base_folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            QMessageBox.critical(self, tr("Invalid folder", "MainWindow"), tr("Can't use that folder:\n{err}", "MainWindow").format(err=e))
            return

        is_private = self.private_mode_check.isChecked()
        if is_private:
            from core.utils import resolve_private_folder
            base_folder = resolve_private_folder(base_folder)

        writable_ok, writable_detail = check_folder_writable(str(base_folder))
        if not writable_ok:
            QMessageBox.critical(self, tr("Invalid folder", "MainWindow"), writable_detail)
            return

        self._pending_playlist_choices = {}
        if not self._choose_playlist_downloads():
            return
        if not self._confirm_playlist_dry_run(base_folder):
            return
        if not self._confirm_enough_space(base_folder):
            return

        added = 0
        skipped_invalid = 0
        skipped_duplicate = 0
        skipped_by_rules = 0

        for url, tab in list(self.video_tabs.items()):
            if not self._url_allowed(url):
                skipped_by_rules += 1
                continue
            result = tab.check_result
            if not result or not result.get("valid"):
                skipped_invalid += 1
                continue

            is_playlist = result["is_playlist"]
            playlist_choice = self._pending_playlist_choices.get(url)
            if is_playlist and playlist_choice:
                # S4: site profiles wrap playlist enqueues too. Without
                # this, a user who set "archive MKV" as the youtube.com
                # default got archive MKV for single videos but the
                # panel's *current* format for every entry in a
                # playlist.
                with self._site_profile_applied(url, tab):
                    playlist_base = self._effective_base_folder(is_private)
                    if playlist_choice["mode"] == "video":
                        added += self._enqueue_selected_playlist_video(
                            tab, result, playlist_base, private=is_private,
                            naming_template=playlist_choice.get("naming_template"),
                        )
                    elif playlist_choice["mode"] == "selected":
                        added += self._enqueue_selected_playlist_entries(
                            tab, result, playlist_base, private=is_private,
                            selected_entries=playlist_choice.get("entries", []),
                            naming_template=playlist_choice.get("naming_template"),
                        )
                    else:
                        added += self._enqueue_playlist_group(
                            tab, result, playlist_base, private=is_private,
                            selected_range=(playlist_choice["start"], playlist_choice["end"]),
                            naming_template=playlist_choice.get("naming_template"),
                        )
                continue
            # Item 50 / S4: apply the site default profile (if one exists
            # for this URL's host) BEFORE folder resolution, duplicate
            # checking, and option building. The profile's destination
            # ("destination" field in the profile dict, loaded into the
            # panel via apply_settings) and its duplicate-avoid setting
            # both need to be in force by the time _resolve_standalone_folder
            # and _duplicate_action run.
            #
            # The context manager restores the panel afterwards, so a
            # mixed-site batch queues each URL with its own site profile
            # without disturbing the session panel.
            with self._site_profile_applied(url, tab):
                category_folder = self._category_folder_for(result["info"])
                # Read folder_edit inside the with-block: the site
                # profile may have overridden the destination, and
                # base_folder (the pre-loop snapshot) is stale.
                effective_base = self._effective_base_folder(is_private)
                folder = self._resolve_standalone_folder(
                    effective_base, result.get("website", ""),
                    category_folder=category_folder,
                )
                title = result["info"].get("title", url)
                website = result.get("website", "Unknown")
                duplicate_action = self._duplicate_action(
                    url, result.get("video_id"), title, folder,
                    self.options_panel.current_outtmpl(),
                )
                if duplicate_action == "skip":
                    skipped_duplicate += 1
                    continue
                options, reserved_folder, reserved_title = self._build_download_options(
                    tab, folder, duplicate_action=duplicate_action,
                )
                job = DownloadJob(
                    url=url, options=options, title=title, folder=str(folder), website=website,
                    reserved_folder=reserved_folder, reserved_title=reserved_title,
                    private=is_private, video_id=result.get("video_id"),
                    download_settings=self._download_settings_snapshot(tab, folder),
                    retry_policy=self.options_panel.retry_policy(),
                    estimated_size_bytes=tab.estimate_size_bytes(
                        self.options_panel.media_type(),
                        self.options_panel.advanced_formats(),
                    ),
                )
            job.enqueue_with(self.queue_manager)
            added += 1

        notes = []
        if skipped_invalid:
            notes.append(f"skipped {skipped_invalid} link(s) still checking or invalid")
        if skipped_duplicate:
            notes.append(f"skipped {skipped_duplicate} already-queued video(s)")
        if skipped_by_rules:
            notes.append(f"skipped {skipped_by_rules} URL(s) blocked by host rules")
        if notes:
            self.log("Add to queue: " + ", ".join(notes) + ".")
        if added == 0 and not notes:
            QMessageBox.information(self, tr("Nothing to add", "MainWindow"), tr("None of the links have finished checking yet.", "MainWindow"))
        elif added:
            # If the queue is held, a plain "Added N" success toast is
            # actively misleading: the user has just been told their
            # download was accepted, and it's sitting Queued because
            # pause_all is still holding the queue. Say so explicitly,
            # and use the warning level so it doesn't get lost.
            if self.queue_manager.queue_paused:
                self._toast(
                    tr(
                        "Added {count} to the queue. The queue is paused, "
                        "so they will wait until you resume it.", "MainWindow",
                    ).format(count=added),
                    "warning",
                )
            else:
                self._toast(
                    tr("Added {count} to the queue.", "MainWindow").format(count=added),
                    "success",
                )

    def _choose_playlist_downloads(self) -> bool:
        self._pending_playlist_choices = {}
        for url, tab in self.video_tabs.items():
            result = tab.check_result
            if not (result and result.get("valid") and result.get("is_playlist") and result.get("entries")):
                continue
            entries = result["entries"]
            selected = result.get("selected_video_entry")
            if selected is None and result.get("selected_video_id"):
                selected = next(
                    (entry for entry in entries if str(entry.get("id")) == result["selected_video_id"]),
                    None,
                )
            selected_label = (
                selected.get("title") or selected.get("id") or resolve_entry_url(selected)
                if selected else ""
            )
            dialog = PlaylistPicker(
                result["info"].get("title", "Playlist"), len(entries),
                selected_label, entries, self,
                is_channel=result.get("url_type") == "channel",
                url=url,
                cookie_opts=self.options_panel.cookie_ydl_options(),
                proxy=self.options_panel.proxy(),
                known_ids=self._history_video_ids(),
                known_urls=self._history_urls(),
            )
            if not dialog.exec():
                self._pending_playlist_choices.clear()
                return False
            choice = dialog.choice()
            if choice["mode"] == "video":
                choice["entry"] = selected
            elif choice["mode"] == "selected":
                choice["entries"] = [entry for entry in choice.get("entries", []) if entry]
            self._pending_playlist_choices[url] = choice
        return True

    def _playlist_dry_run_specs(self) -> list:
        specs = []
        for tab in self.video_tabs.values():
            result = tab.check_result
            choice = self._pending_playlist_choices.get(tab.url)
            if not (
                result and result.get("valid") and result.get("is_playlist")
                and choice and choice["mode"] in ("all", "range", "selected")
            ):
                continue
            entries = result.get("entries") or []
            if choice["mode"] == "selected":
                selected_entries = list(choice.get("entries") or [])
                count = min(len(selected_entries), MAX_PLAYLIST_ENTRIES_TO_QUEUE)
                if count <= 0:
                    continue
                estimate = estimate_playlist_total_size(
                    result.get("formats") or [], tab.quality_combo.currentText(), count
                )
                specs.append({
                    "title": result["info"].get("title") or "Playlist",
                    "count": count,
                    "estimate": estimate,
                })
                continue
            start, end = choice["start"], choice["end"]
            if start > 1 or end < len(entries):
                entries = entries[start - 1:end]
            count = min(len(entries), MAX_PLAYLIST_ENTRIES_TO_QUEUE)
            if count <= 0:
                continue
            estimate = estimate_playlist_total_size(
                result.get("formats") or [], tab.quality_combo.currentText(), count
            )
            specs.append({
                "title": result["info"].get("title") or "Playlist",
                "count": count,
                "estimate": estimate,
            })
        return specs

    def _estimate_batch_bytes(self):
        """(total estimated bytes, complete?) for everything about to be
        queued: single videos from their chosen format, playlists from the
        sampled first video times the number of items."""
        total = 0
        complete = True
        for tab in self.video_tabs.values():
            result = tab.check_result
            if not (result and result.get("valid")) or result.get("is_playlist"):
                continue
            size = tab.estimate_size_bytes(
                self.options_panel.media_type(), self.options_panel.advanced_formats(),
            )
            if size:
                total += size
            else:
                complete = False
        for spec in self._playlist_dry_run_specs():
            if spec["estimate"]:
                total += spec["estimate"]
            else:
                complete = False
        return total, complete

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

    def _enqueue_playlist_group(self, tab: VideoTabWidget, result: dict, base_folder: Path,
                                 private: bool = False,
                                 selected_range: Optional[tuple] = None,
                                 naming_template: Optional[str] = None) -> int:
        entries = result.get("entries") or []
        start, end = selected_range or (1, len(entries))
        if start > 1 or end < len(entries):
            entries = entries[start - 1:end]
            self.log(f"Playlist range: queuing items {start}-{end} of the playlist.")

        total_found = len(entries)
        if total_found > MAX_PLAYLIST_ENTRIES_TO_QUEUE:
            self.log(
                f"Playlist has {total_found} videos - only queuing the first "
                f"{MAX_PLAYLIST_ENTRIES_TO_QUEUE} to keep the queue manageable. "
                "Run Add All to Queue again later to queue more (duplicates are skipped)."
            )
            entries = entries[:MAX_PLAYLIST_ENTRIES_TO_QUEUE]

        playlist_title = result["info"].get("title") or "Playlist"
        # Item 51: category folder goes between the extractor folder
        # (when on) and the playlist title (when on), so a music
        # playlist lands in .../Music/My Album/ not .../My Album/Music/.
        playlist_category = self._category_folder_for(result["info"])
        playlist_folder = resolve_playlist_folder(
            base_folder, playlist_title, result.get("website", ""),
            subdirectory_extractor=self.options_panel.subdirectory_extractor(),
            subdirectory_playlist_title=self.options_panel.subdirectory_playlist_title(),
            category_folder=playlist_category,
        )
        template = naming_template or self.options_panel.current_outtmpl()
        group_id = self.queue_manager.new_group_id()

        playlist_quality_value = tab.quality_combo.currentText()
        preset_override = tab.preset_format_selector
        if self.options_panel.media_type() == "video" and self.options_panel.advanced_formats():
            info = tab.video_format_map.get(tab.quality_combo.currentText())
            height = info.get("height") if info else None
            playlist_quality_value = f"{height}p" if height else "Best"
            self.log(
                f"'{playlist_title}': advanced format picks are only sampled from the first "
                f"video, so playlist entries will target {playlist_quality_value} instead."
            )

        playlist_fps, playlist_vcodec, playlist_acodec = tab.friendly_filters()

        added = 0
        skipped_duplicate = 0
        skipped_unresolved = 0
        skipped_by_rules = 0
        # Item 2: reverse_order reverses the *queue order* but preserves
        # each entry's original playlist index (so %(playlist_index)03d
        # filenames still match the source's order, not the reversed
        # one). Build the (index, entry) pairs first, then flip if
        # requested.
        reverse_order = bool(
            (self._pending_playlist_choices.get(tab.url) or {}).get("reverse_order")
        )
        indexed_entries = list(enumerate(entries, start=start))
        if reverse_order:
            indexed_entries.reverse()
        for index, entry in indexed_entries:
            video_url = resolve_entry_url(entry)
            if not video_url:
                skipped_unresolved += 1
                continue
            if not self._url_allowed(video_url):
                skipped_by_rules += 1
                continue
            title = entry.get("title") or "Untitled"
            entry_template = resolve_outtmpl_for_entry(template, index)
            duplicate_action = self._duplicate_action(
                video_url, str(entry.get("id") or "") or None, title,
                playlist_folder, entry_template,
            )
            if duplicate_action == "skip":
                skipped_duplicate += 1
                continue

            if duplicate_action == "overwrite":
                reserved_title = self.queue_manager.reserve_exact_title(playlist_folder, title)
            elif duplicate_action == "anyway" and "%(title)s" not in entry_template:
                entry_template, reserved_title = self.queue_manager.reserve_unique_output_template(
                    playlist_folder, entry_template,
                )
            else:
                entry_template, reserved_title = self.queue_manager.reserve_unique_title(
                    playlist_folder, entry_template, title,
                    self.options_panel.avoid_overwrite() or duplicate_action == "anyway",
                )
            options = self._build_base_options(playlist_folder, entry_template)
            if duplicate_action == "overwrite":
                options["overwrites"] = True
                options["continuedl"] = False
            options.update(self.options_panel.build_media_options(
                playlist_quality_value, audio_formats=None, format_selector_override=preset_override,
                fps=playlist_fps, vcodec=playlist_vcodec, acodec=playlist_acodec,
                max_vbr=tab.video_bitrate_limit,
            ))
            # Match _build_download_options: a "skip embed" choice made
            # for this batch is honored on every item, playlist entries
            # included. Without this, a batch containing a playlist
            # got EmbedThumbnail on every playlist entry even though
            # the user had picked "skip embed" — which then silently
            # no-ops on the WebM sources that triggered the prompt, and
            # orphans the .webp side file next to the download.
            if getattr(self, "_skip_embed_this_batch", False):
                pps = options.get("postprocessors")
                if isinstance(pps, list):
                    options["postprocessors"] = [
                        pp for pp in pps if pp.get("key") != "EmbedThumbnail"
                    ]

            job = DownloadJob(
                url=video_url, options=options, title=title, folder=str(playlist_folder),
                group_id=group_id, website=result.get("website", "Unknown"),
                reserved_folder=str(playlist_folder), reserved_title=reserved_title,
                group_title=playlist_title, private=private,
                video_id=str(entry.get("id") or "") or None,
                download_settings=self._download_settings_snapshot(tab, playlist_folder),
                retry_policy=self.options_panel.retry_policy(),
                # Same estimate for every entry: only the sample
                # video's formats are known at enqueue time. Rough,
                # but better than 0 for the queue-wide remaining
                # figure, which otherwise can't see queued items.
                estimated_size_bytes=tab.estimate_size_bytes(
                    self.options_panel.media_type(),
                    self.options_panel.advanced_formats(),
                ),
            )
            # L21: enqueue without auto-start so a batch of N items
            # doesn't call _try_start_next (O(n)) N times.
            job.enqueue_with(self.queue_manager, auto_start=False)
            added += 1

        # L21: single scheduler kick after the whole batch is queued.
        if added:
            self.queue_manager._try_start_next()

        if skipped_duplicate or skipped_unresolved or skipped_by_rules:
            self.log(
                f"'{playlist_title}': skipped {skipped_duplicate} already-queued and "
                f"{skipped_unresolved} unresolvable and {skipped_by_rules} blocked video(s)."
            )
        if added == 0:
            self.log(f"'{playlist_title}': nothing new to queue.")

        return added

    def _enqueue_selected_playlist_entries(self, tab: VideoTabWidget, result: dict, base_folder: Path,
                                           private: bool = False,
                                           selected_entries: Optional[list] = None,
                                           naming_template: Optional[str] = None) -> int:
        entries = list(selected_entries or [])
        if not entries:
            return 0
        playlist_title = result["info"].get("title") or "Playlist"
        playlist_category = self._category_folder_for(result["info"])
        playlist_folder = resolve_playlist_folder(
            base_folder, playlist_title, result.get("website", ""),
            subdirectory_extractor=self.options_panel.subdirectory_extractor(),
            subdirectory_playlist_title=self.options_panel.subdirectory_playlist_title(),
            category_folder=playlist_category,
        )
        template = naming_template or self.options_panel.current_outtmpl()
        group_id = self.queue_manager.new_group_id()
        playlist_quality_value = tab.quality_combo.currentText()
        preset_override = tab.preset_format_selector
        if self.options_panel.media_type() == "video" and self.options_panel.advanced_formats():
            info = tab.video_format_map.get(tab.quality_combo.currentText())
            height = info.get("height") if info else None
            playlist_quality_value = f"{height}p" if height else "Best"
        playlist_fps, playlist_vcodec, playlist_acodec = tab.friendly_filters()

        added = 0
        skipped_duplicate = 0
        skipped_unresolved = 0
        skipped_by_rules = 0
        # L21: precompute the (id -> index) map once so the per-item
        # lookup is O(1) instead of O(n) x2 (the previous code did both
        # `entry in list` and `list.index(entry)` for every entry — an
        # effective O(n²) over the playlist).
        original_entries = result.get("entries") or []
        entries_by_id = {
            entry.get("id"): idx
            for idx, entry in enumerate(original_entries, start=1)
            if entry.get("id")
        }
        # Item 2: reverse_order is honored here the same way as in
        # _enqueue_playlist_group - queue order flips, but
        # %(playlist_index) filenames use each entry's original index.
        reverse_order = bool(
            (self._pending_playlist_choices.get(tab.url) or {}).get("reverse_order")
        )
        indexed_entries = list(enumerate(entries, start=1))
        if reverse_order:
            indexed_entries.reverse()
        for index, entry in indexed_entries:
            video_url = resolve_entry_url(entry)
            if not video_url:
                skipped_unresolved += 1
                continue
            if not self._url_allowed(video_url):
                skipped_by_rules += 1
                continue
            title = entry.get("title") or "Untitled"
            # O(1) lookup; fallback to the enumerate index if the entry
            # has no id or was not present in the original playlist.
            item_index = entries_by_id.get(entry.get("id"), index)
            entry_template = resolve_outtmpl_for_entry(template, item_index)
            duplicate_action = self._duplicate_action(
                video_url, str(entry.get("id") or "") or None, title,
                playlist_folder, entry_template,
            )
            if duplicate_action == "skip":
                skipped_duplicate += 1
                continue
            if duplicate_action == "overwrite":
                reserved_title = self.queue_manager.reserve_exact_title(playlist_folder, title)
            elif duplicate_action == "anyway" and "%(title)s" not in entry_template:
                entry_template, reserved_title = self.queue_manager.reserve_unique_output_template(
                    playlist_folder, entry_template,
                )
            else:
                entry_template, reserved_title = self.queue_manager.reserve_unique_title(
                    playlist_folder, entry_template, title,
                    self.options_panel.avoid_overwrite() or duplicate_action == "anyway",
                )
            options = self._build_base_options(playlist_folder, entry_template)
            if duplicate_action == "overwrite":
                options["overwrites"] = True
                options["continuedl"] = False
            options.update(self.options_panel.build_media_options(
                playlist_quality_value, audio_formats=None, format_selector_override=preset_override,
                fps=playlist_fps, vcodec=playlist_vcodec, acodec=playlist_acodec,
                max_vbr=tab.video_bitrate_limit,
            ))
            # See _enqueue_playlist_group: honor this batch's
            # "skip embed" choice on playlist-selected entries too.
            if getattr(self, "_skip_embed_this_batch", False):
                pps = options.get("postprocessors")
                if isinstance(pps, list):
                    options["postprocessors"] = [
                        pp for pp in pps if pp.get("key") != "EmbedThumbnail"
                    ]

            job = DownloadJob(
                url=video_url, options=options, title=title, folder=str(playlist_folder),
                group_id=group_id, website=result.get("website", "Unknown"),
                reserved_folder=str(playlist_folder), reserved_title=reserved_title,
                group_title=playlist_title, private=private,
                video_id=str(entry.get("id") or "") or None,
                download_settings=self._download_settings_snapshot(tab, playlist_folder),
                retry_policy=self.options_panel.retry_policy(),
                estimated_size_bytes=tab.estimate_size_bytes(
                    self.options_panel.media_type(),
                    self.options_panel.advanced_formats(),
                ),
            )
            # L21: same auto_start suppression as _enqueue_playlist_group.
            job.enqueue_with(self.queue_manager, auto_start=False)
            added += 1

        # L21: single scheduler kick after the whole batch is queued.
        if added:
            self.queue_manager._try_start_next()

        if skipped_duplicate or skipped_unresolved or skipped_by_rules:
            self.log(
                f"'{playlist_title}': skipped {skipped_duplicate} already-queued and "
                f"{skipped_unresolved} unresolvable and {skipped_by_rules} blocked video(s)."
            )
        if added == 0:
            self.log(f"'{playlist_title}': nothing new to queue.")
        return added

    def _enqueue_selected_playlist_video(self, tab: VideoTabWidget, result: dict,
                                         base_folder: Path, private: bool = False,
                                         naming_template: Optional[str] = None) -> int:
        choice = self._pending_playlist_choices.get(tab.url, {})
        entry = choice.get("entry")
        video_url = resolve_entry_url(entry) if entry else None
        if not video_url:
            self.log("Selected playlist video could not be resolved; nothing was queued.")
            return 0
        if not self._url_allowed(video_url):
            self.log(f"Selected playlist video blocked by URL host rules: {video_url}")
            return 0
        title = entry.get("title") or video_url
        folder = self._resolve_standalone_folder(
            base_folder, result.get("website", ""),
            category_folder=self._category_folder_for(result.get("info") or {}),
        )
        video_id = str(entry.get("id") or "") or result.get("video_id")
        template = naming_template or self.options_panel.current_outtmpl()
        playlist_entries = result.get("entries") or []
        entry_index = next(
            (index for index, candidate in enumerate(playlist_entries, start=1) if candidate is entry),
            None,
        )
        if entry_index is None:
            entry_index = next(
                (
                    index for index, candidate in enumerate(playlist_entries, start=1)
                    if entry.get("id") and str(candidate.get("id")) == str(entry.get("id"))
                ),
                1,
            )
        template = resolve_outtmpl_for_entry(template, entry_index)
        duplicate_action = self._duplicate_action(
            video_url, video_id, title, folder, template,
        )
        if duplicate_action == "skip":
            return 0
        options, reserved_folder, reserved_title = self._build_download_options(
            tab, folder, title, duplicate_action, outtmpl_override=template,
        )
        DownloadJob(
            url=video_url, options=options, title=title, folder=str(folder),
            website=result.get("website", "Unknown"), reserved_folder=reserved_folder,
            reserved_title=reserved_title, private=private, video_id=video_id,
            download_settings=self._download_settings_snapshot(tab, folder),
            retry_policy=self.options_panel.retry_policy(),
            estimated_size_bytes=tab.estimate_size_bytes(
                self.options_panel.media_type(),
                self.options_panel.advanced_formats(),
            ),
        ).enqueue_with(self.queue_manager)
        return 1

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
        active = len(active_items) + verifying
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
        tooltip = f"{APP_NAME}\n{status}"
        if active:
            tooltip += f"\nProgress: {progress}%"
        self._tray_icon.setToolTip(tooltip[:127])
        self._tray_status_action.setText(status)
        self._tray_pause_action.setEnabled(active > 0)
        # Enable Resume when there are Paused items *or* when the queue
        # itself is held. The old check ("paused > 0") left the tray's
        # only way to release a held-but-empty queue greyed out - a
        # user who clicked Pause All when nothing was downloading had
        # no tray-side way back, and might not even realise the tray
        # was the wrong place to look.
        self._tray_resume_action.setEnabled(
            paused > 0
            or self.queue_manager.queue_paused
            or self.queue_manager.metered_hold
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
        for raw in args:
            arg = (raw or "").strip()
            if not arg:
                continue
            if arg.startswith(("http://", "https://")):
                self._insert_url_line(arg)
                any_input = True
                continue
            mdu_target = _extract_mdu_scheme_url(arg)
            if mdu_target:
                self._insert_url_line(mdu_target)
                self.log(f"Added from mdu:// link: {mdu_target}")
                any_input = True
                continue
            path = _Path(arg)
            if not path.is_file():
                continue
            name_lower = path.name.lower()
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
                from core.job_files import import_job_file
                ok, message, payload = import_job_file(str(path))
                if ok and payload:
                    for job in payload["jobs"]:
                        self._insert_url_line(job["url"])
                    self.log(f"Imported {len(payload['jobs'])} URL(s) from {path.name}.")
                    any_input = True
                else:
                    self.log(f"Could not open {path.name}: {message}")
        if any_input:
            self._show_page("download")
            self.url_text.setFocus()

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

        options = dict(raw_options)
        clip_range = options.pop("clip_range", None)
        if clip_range:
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
        from stats_dashboard import StatisticsDashboard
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
        self.private_mode_check.setChecked(s.get("private_mode", False))
        self.watch_folder_edit.setText(s.get("watch_folder_path", ""))
        self.watch_folder_check.setChecked(s.get("watch_folder_enabled", False))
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
            from core.constants import DEFAULT_CATEGORY_FOLDERS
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
        from core.constants import CONFIG_BACKUP_PATH
        from core.persistence import restore_config_backup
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

    def _verification_rules(self) -> dict:
        from core.media_verify import verification_rules_from_settings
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
            from core.constants import DEFAULT_CATEGORY_FOLDERS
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
        try:
            import json
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self._current_settings_dict(), f, indent=2)
            self.log(f"Settings exported to {path}")
        except OSError as e:
            QMessageBox.critical(self, tr("Export Settings", "MainWindow"), str(e))

    def _import_settings(self) -> None:
        from core.persistence import validate_settings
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
            return self.queue_manager.has_unfinished_work()
        # "tray_always" and any unrecognized value (which validate_settings
        # wouldn't actually produce, but defensive).
        return True

    def closeEvent(self, event) -> None:
        if self._should_hide_to_tray():
            event.ignore()
            self.hide()
            return
        active = self.queue_manager.active_count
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
        # Record a clean exit so the next launch skips the crash-recovery
        # dialog - but only when the save worked; after a failed save the
        # stale queue file should still trigger recovery next time.
        if shutdown_saved:
            try:
                from core.persistence import mark_session_clean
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
    """Headless batch download. Returns a process exit code.

    0 = all succeeded, 1 = at least one failed, 2 = bad arguments.
    Reuses QueueManager and DownloadJob unchanged; only the surrounding
    window plumbing is replaced. History is still written so a later
    GUI launch sees the result.
    """
    from core.cli import build_parser, urls_from_args

    args = build_parser().parse_args(argv)
    urls = urls_from_args(args)
    if not urls:
        print("mdu: no URLs given (use --url or --urls-file)", file=sys.stderr)
        return 2

    from core.utils import validate_url
    accepted = []
    for url in urls:
        ok, checked = validate_url(url)
        if ok:
            accepted.append(checked)
        else:
            print(f"mdu: skipping invalid URL {url!r}: {checked}", file=sys.stderr)
    if not accepted:
        return 2

    from core.persistence import configure_logging, load_settings, validate_settings
    configure_logging()
    settings = validate_settings(load_settings())

    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(["mdu-cli"])

    from core.queue_manager import QueueManager
    from core.download_job import DownloadJob
    from options_panel import OptionsPanel
    from core.constants import BUILTIN_DOWNLOAD_PROFILES
    from ui.qt_bridge import init_scheduler

    scheduler = init_scheduler()
    manager = QueueManager(scheduler=scheduler)
    panel = OptionsPanel()
    # The saved settings come first (as in the GUI); a profile, if any,
    # is applied on top of them.
    panel.apply_settings(settings)

    # Resolve the requested profile (id takes precedence over name).
    from core.cli import find_profile
    from core.persistence import load_download_profiles
    profile, profile_warning = find_profile(
        args.profile_id, args.profile, load_download_profiles(),
        BUILTIN_DOWNLOAD_PROFILES,
    )
    if profile_warning:
        print(f"mdu: warning: {profile_warning}", file=sys.stderr)
    if profile:
        panel.apply_settings(profile.get("settings") or {})

    folder = Path(
        args.folder
        or panel.current_settings_dict().get("folder")
        or settings.get("folder")
        or Path.home() / "Downloads"
    ).expanduser()

    # A dry run only reports; it must not create the folder.
    if args.dry_run:
        for url in accepted:
            print(f"would queue: {url}")
        return 0

    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f"mdu: cannot create folder {folder}: {e}", file=sys.stderr)
        return 2

    failures = []

    def on_history(entry):
        status = entry.get("status")
        if status == "Failed":
            failures.append(entry.get("title") or entry.get("url") or "?")
        if not args.quiet:
            label = entry.get("title") or entry.get("url")
            print(f"{status}: {label}", file=sys.stderr)

    manager.history_entry.connect(on_history)
    manager.queue_complete.connect(app.quit)

    timed_out = []

    def on_timeout():
        # Cancel what is left so nothing keeps running (or half-writing
        # files) after we report; the short delay lets cancels settle.
        timed_out.append(True)
        print("mdu: timeout reached; cancelling the remaining downloads",
              file=sys.stderr)
        manager.cancel_all()
        QTimer.singleShot(3000, app.quit)

    if args.timeout > 0:
        QTimer.singleShot(args.timeout * 1000, on_timeout)

    base_outtmpl = panel.current_outtmpl()
    retry_policy = panel.retry_policy()
    manager.set_retry_policy(retry_policy)

    from job_builder import build_download_job

    for url in accepted:
        # C2 fix: build the *full* yt-dlp options the same way the GUI
        # does, so the profile's format / audio / container / subtitle
        # / thumbnail / metadata choices actually take effect.
        build_download_job(
            panel, folder, base_outtmpl, retry_policy, url, "CLI",
        ).enqueue_with(manager, auto_start=True)
        if not args.quiet:
            print(f"queued: {url}", file=sys.stderr)

    app.exec()
    from core.cli import exit_code
    return exit_code(failures, bool(timed_out))

def main() -> None:
    # CLI dispatch: `--cli` is explicit; `--url`/`--urls-file` imply it.
    _argv = [a for a in sys.argv[1:] if a]
    if _argv and (
        "--cli" in _argv
        or any(a in ("--url", "--urls-file", "--dry-run") for a in _argv)
    ):
        sys.exit(_cli_main(_argv))

    # get_app_install_dir, not get_base_path: a pending update from
    # last run is staged next to the *executable*, not in the
    # (already-deleted) _MEIPASS extraction directory. See
    # utils.get_app_install_dir for the full distinction.
    from core.utils import apply_pending_app_update, get_app_install_dir
    apply_pending_app_update(get_app_install_dir())

    # Configure logging now that we know we're starting the app (and
    # not just importing a module for tests). See
    # persistence.configure_logging.
    from core.persistence import configure_logging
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
    from ui import i18n_qt
    i18n_qt.install()
    # Material-style hover / press / focus layers and a click ripple on every
    # button, with no change to any button's size, style rules or behaviour.
    from kit_base import ButtonEffects
    ButtonEffects.install(app)
    install_menu_style(app)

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

    from core.constants import CONFIG_PATH, APP_DATA_DIR, IS_PORTABLE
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

    # C4: migrate legacy Linux data from ~ to ~/.config/mdu. Must run
    # BEFORE the first_run check — otherwise a user whose data was just
    # migrated would be shown the first-run wizard, which would
    # overwrite their migrated settings with fresh defaults.
    from core.persistence import migrate_linux_legacy_data
    _migrated_files = migrate_linux_legacy_data()
    if _migrated_files:
        logger.info(
            f"Migrated {len(_migrated_files)} legacy data item(s) from "
            f"~ to {APP_DATA_DIR}"
        )

    first_run = not CONFIG_PATH.exists()
    if first_run:
        from onboarding import run_first_run_wizard
        result = run_first_run_wizard()
        if result is None:
            return
        from core.persistence import validate_settings as _validate_settings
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
        from onboarding import maybe_show_whats_new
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
    from core.persistence import mark_session_active
    mark_session_active()
    window.show()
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
    cli_args = [a for a in sys.argv[1:] if a]
    if cli_args:
        QTimer.singleShot(100, lambda: window._handle_cli_args(cli_args))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()