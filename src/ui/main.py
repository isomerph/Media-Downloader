"""
Main window: sidebar-navigated app shell (Download / Queue / History /
Settings pages), wiring the options panel, per-URL tabs with live
quality/size info and debounced background link-checking, the queue
manager, history, menu bar, and settings import/export.
"""

import os
import sys

# Bootstrap: put `src/` (the folder holding the `core` and `ui` packages) on sys.path, so the file works whether it is
# started as `python src/ui/main.py` (Python then puts `src/ui/` first, not `src/`) or as `python -m ui.main` from `src/`.
# `src/ui/` itself is taken off the path again: every module is imported by its package name (`ui.toolkit.kit`), and
# a second route to the same file would load it twice.
# A packaged build (PyInstaller) must be left alone: there `__file__` sits in the bundle root, which is exactly the
# path entry that serves every bundled module, so taking it off sys.path makes `import core` fail.
if not getattr(sys, "frozen", False):
    _HERE = os.path.dirname(os.path.abspath(__file__))
    _SRC = os.path.dirname(_HERE)
    sys.path[:] = [p for p in sys.path if os.path.abspath(p or ".") != _HERE]
    if _SRC not in sys.path:
        sys.path.insert(0, _SRC)

if "--native-host" in sys.argv[1:]:
    # Started by the browser extension: speak native messaging on stdin/stdout. Done before the heavy
    # imports below so the browser gets an answer quickly, and no Qt is loaded.
    from core.system.integration import native_host_main as _native_host_main

    sys.exit(_native_host_main())

if __name__ == "__main__" and "--self-test" in sys.argv[1:2]:
    # Start-up check for a built package (see ui/selftest.py): offscreen, in memory, no network.
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from ui.selftest import run as _self_test

    sys.exit(_self_test())

if "--serve" in sys.argv[1:]:
    # Started by the native host when the app is closed: the headless service (API + queue), no window, no Qt.
    from core.system.integration import serve_main as _serve_main

    sys.exit(_serve_main([a for a in sys.argv[1:] if a != "--serve"]))

if "--ctl" in sys.argv[1:2]:
    # `main.py --ctl status|list|add|wait ...`: talk to a running app or server over the Local API; JSON on stdout.
    from core.system.ctl import ctl_main as _ctl_main

    sys.exit(_ctl_main(sys.argv[2:]))

# If any CLI flag is present, force offscreen Qt *before* PySide6 is
# imported. Do not raise this check into a function: the platform
# plugin is chosen on the first Qt import, and changing QT_QPA_PLATFORM
# afterwards has no effect.
if (
    __name__ == "__main__"
    and sys.argv[1:2]
    and (sys.argv[1].startswith("--") or sys.argv[1] == "-h")
    and any(
        a in sys.argv[1:]
        for a in ("--cli", "--url", "--urls-file", "--dry-run", "--db-check", "--db-rebuild", "--help", "-h")
    )
):
    # Only when the command line STARTS with a flag. A link or file handed over by Windows ("%1") comes first, so a
    # quote inside it that splits into extra arguments can never switch the app into headless mode.
    # Command-line runs never touch Qt: the core works on its own, so exit before PySide6 is imported.
    from core.system.integration import cli_main

    sys.exit(cli_main([a for a in sys.argv[1:] if a]))

import datetime
import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QByteArray, QLockFile, QRect, QSize, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QIcon,
    QKeySequence,
    QPainter,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStyle,
    QSystemTrayIcon,
    QTabWidget,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.base import repair_lazy_imports
from core.system import suppressed
from ui.pages.panels import SimpleFormatPicker, make_level_switch, run_palette
from ui.system.tools import AppearanceManager

repair_lazy_imports()

from core.base import (
    APP_ICON_PATH,
    APP_NAME,
    APP_UPDATE_CHANNELS,
    LOG_PATH,
    MAX_CONCURRENT_DOWNLOADS_CAP,
    MIN_CONCURRENT_DOWNLOADS,
    PLAYLIST_DRY_RUN_THRESHOLD,
    QUALITY_PRESETS,
    RETRY_POLICY_KEYS,
    SPEED_LIMIT_OPTIONS,
    __version__,
    backup_config,
    check_subscription,
    is_due,
    load_ignored_urls,
    load_settings,
    load_subscriptions,
    load_url_rules,
    logger,
    merge_user_edits,
    save_ignored_urls,
    save_settings,
    save_subscriptions,
    settings_diff,
    tr,
)
from core.downloads.queue_manager import DownloadJob, QueueManager
from core.utils import (
    format_size,
    free_disk_bytes,
    normalize_url,
    parse_custom_headers,
    run_dependency_checks,
    space_shortfall,
)
from ui.dialogs.dialogs import (
    AdvancedOptionsDialog,
    DependencyDialog,
    IgnoredLinksDialog,
    URLPreviewDialog,
    URLRulesDialog,
    show_about_dialog,
    show_shortcuts_dialog,
    summarize_dependency_results,
)
from ui.pages.panels import OptionsPanel, VideoTabWidget
from ui.queue_view.lists import HistoryWidget, LinkCard, QueueWidget, _confirm_plain, _safe_pct
from ui.system.tools import run_in_background
from ui.toolkit.kit import (
    FadeStack,
    NavRailDelegate,
    NavRailList,
    UrlDropTextEdit,
    _extract_urls_from_mime,
    install_menu_style,
)
from ui.toolkit.screen_fit import install_screen_fit
from ui.window.main_parts import _NAV_ITEMS, DownloaderWindowParts, _extract_mdu_scheme_url
from ui.window.main_support import (  # noqa: F401  (re-exported: other modules and tests use these names from main)
    _MAX_URL_FILE_BYTES,
    DEFAULT_WINDOW_SIZE,
    MIN_WINDOW_SIZE,
    _clone_safe_options,
    _find_app_icon_path,
    _muted,
)
from ui.window.main_win_dialogs import (
    TOAST_AVAILABLE,  # noqa: F401
    DialogsMixin,
)
from ui.window.main_win_dropzone import DropZoneMixin
from ui.window.main_win_events import EventsMixin
from ui.window.main_win_links import LinksMixin
from ui.window.main_win_misc import MiscMixin
from ui.window.main_win_pages import PagesMixin
from ui.window.main_win_queue import QueueMixin
from ui.window.main_win_settings import SettingsMixin
from ui.window.main_win_shell import ShellMixin

# Re-exports kept for existing callers and for tests that patch these names (see E6 in the roadmap).
__all__ = [
    "APP_ICON_PATH",
    "APP_UPDATE_CHANNELS",
    "AdvancedOptionsDialog",
    "AppearanceManager",
    "DEFAULT_WINDOW_SIZE",
    "DependencyDialog",
    "DownloadJob",
    "FadeStack",
    "HistoryWidget",
    "IgnoredLinksDialog",
    "LOG_PATH",
    "LinkCard",
    "MAX_CONCURRENT_DOWNLOADS_CAP",
    "MIN_CONCURRENT_DOWNLOADS",
    "MIN_WINDOW_SIZE",
    "NavRailDelegate",
    "NavRailList",
    "Optional",
    "OptionsPanel",
    "PLAYLIST_DRY_RUN_THRESHOLD",
    "QAction",
    "QByteArray",
    "QCheckBox",
    "QColor",
    "QComboBox",
    "QDialog",
    "QFileDialog",
    "QFont",
    "QFrame",
    "QGridLayout",
    "QGroupBox",
    "QHBoxLayout",
    "QKeySequence",
    "QLabel",
    "QLineEdit",
    "QListWidget",
    "QListWidgetItem",
    "QMenu",
    "QPainter",
    "QPixmap",
    "QPushButton",
    "QRect",
    "QScrollArea",
    "QShortcut",
    "QSize",
    "QSpinBox",
    "QStyle",
    "QSystemTrayIcon",
    "QTabWidget",
    "QTextEdit",
    "QToolButton",
    "QUALITY_PRESETS",
    "QVBoxLayout",
    "QWidget",
    "Qt",
    "QueueManager",
    "QueueWidget",
    "RETRY_POLICY_KEYS",
    "SPEED_LIMIT_OPTIONS",
    "SimpleFormatPicker",
    "TOAST_AVAILABLE",
    "URLPreviewDialog",
    "URLRulesDialog",
    "UrlDropTextEdit",
    "VideoTabWidget",
    "_MAX_URL_FILE_BYTES",
    "_NAV_ITEMS",
    "_clone_safe_options",
    "_confirm_plain",
    "_extract_mdu_scheme_url",
    "_extract_urls_from_mime",
    "_muted",
    "_safe_pct",
    "backup_config",
    "check_subscription",
    "datetime",
    "format_size",
    "free_disk_bytes",
    "is_due",
    "load_ignored_urls",
    "load_subscriptions",
    "load_url_rules",
    "make_level_switch",
    "merge_user_edits",
    "normalize_url",
    "parse_custom_headers",
    "run_dependency_checks",
    "run_in_background",
    "run_palette",
    "save_ignored_urls",
    "save_subscriptions",
    "settings_diff",
    "show_about_dialog",
    "show_shortcuts_dialog",
    "space_shortfall",
    "summarize_dependency_results",
    "time",
]


class DownloaderWindow(
    DropZoneMixin,
    ShellMixin,
    PagesMixin,
    LinksMixin,
    QueueMixin,
    SettingsMixin,
    DialogsMixin,
    EventsMixin,
    MiscMixin,
    QMainWindow,
    DownloaderWindowParts,
):
    """DownloaderWindow

    The methods live in the mixins above, one file per area; the order matters only for super() calls."""

    pass


def _cli_main(argv: list) -> int:
    """Headless batch download (no Qt at all); see ``core.system.integration.cli_main``."""
    from core.system.integration import cli_main

    return cli_main(argv)


def _unregister_defaults() -> int:
    """Run by the uninstaller: take back everything the app wrote for default-app handling, the autostart entry
    and the browser hand-off registration. Best effort; never opens a window."""
    from core.system import associations, autostart, integration

    for step in (associations.unregister, lambda: autostart.set_enabled(False), integration.uninstall):
        try:
            step()
        except Exception:  # noqa: BLE001 - one failing step must not stop the others
            suppressed.note()
    return 0


def main() -> None:
    # CLI dispatch: `--cli` is explicit; `--url`/`--urls-file` imply it.
    _argv = [a for a in sys.argv[1:] if a]
    if _argv and (
        _argv[0] in ("-h", "--help")
        or _argv[0].startswith("--")
        and ("--cli" in _argv or any(a in ("--url", "--urls-file", "--dry-run") for a in _argv))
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

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("media-downloader-ultra")
        except (ImportError, AttributeError, OSError):
            # Non-Windows (ImportError on some builds) or a very
            # old / sandboxed Windows where the API isn't callable.
            # Not fatal: the window icon still works, only the
            # taskbar grouping falls back to python.exe.
            pass

    from core.pseudo import install as install_pseudo_locale

    install_pseudo_locale()  # MDU_PSEUDO_LOCALE=1: bracketed, 40% longer strings to expose clipping
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    from core.net.warmup import start as start_warmup

    start_warmup()  # loads yt-dlp's extractors while the window opens, so the first pasted link is not slow
    from ui.system.tools import install_qt_translator

    install_qt_translator()
    # Material-style hover / press / focus layers and a click ripple on every
    # button, with no change to any button's size, style rules or behaviour.
    from ui.toolkit.kit import ButtonEffects, install_accessibility_namer

    ButtonEffects.install(app)
    install_accessibility_namer(app)
    install_menu_style(app)
    install_screen_fit(app)

    # Set the application-wide icon. Qt applies this to every window
    # and dialog created after this call - including the first-run
    # wizard below and every modal opened later. Individual windows
    # (DownloaderWindow, in __init__) also set it, but that's
    # redundant when this runs; the call here makes the assignment
    # visible in one canonical place for anyone reading main().
    _app_icon_path = _find_app_icon_path()
    if _app_icon_path is not None:
        app.setWindowIcon(QIcon(str(_app_icon_path)))

    from core.base import APP_DATA_DIR, CONFIG_PATH, IS_PORTABLE

    # Item 55: portable mode needs its data directory to exist before
    # the single-instance lock file (which lives in it) can be created.
    # In normal mode `Path.home()` always exists, so mkdir(exist_ok=True)
    # is a cheap no-op.
    try:
        APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        QMessageBox.critical(
            None,
            tr("Cannot start", "MainWindow"),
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
            suppressed.note()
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
        from ui.system.instance import send_to_running, socket_name

        if "--background" in sys.argv[1:]:
            return  # started by Windows at sign-in while a copy is already running: nothing to do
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
    from core.system.integration import acquire_process_lock

    serve_lock = acquire_process_lock(Path(APP_DATA_DIR) / "mdu_serve.lock")
    if serve_lock is None:
        QMessageBox.critical(
            None,
            tr("Already running", "MainWindow"),
            tr(
                "The background download service is running with the same data folder. "
                "Close it first (it stops itself when its downloads finish), then open {app} again.",
                "MainWindow",
            ).format(app=APP_NAME),
        )
        return
    _ = serve_lock

    # C4: migrate legacy Linux data from ~ to ~/.config/mdu. Must run
    # BEFORE the first_run check — otherwise a user whose data was just
    # migrated would be shown the first-run wizard, which would
    # overwrite their migrated settings with fresh defaults.
    from core.base import migrate_linux_legacy_data

    _migrated_files = migrate_linux_legacy_data()
    if _migrated_files:
        logger.info(f"Migrated {len(_migrated_files)} legacy data item(s) from ~ to {APP_DATA_DIR}")

    first_run = not CONFIG_PATH.exists()
    wizard_make_default = False
    if first_run:
        from ui.dialogs.dialogs import run_first_run_wizard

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
        from ui.dialogs.dialogs import maybe_show_whats_new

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
        pass  # start in the tray: no window, no focus change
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
        QTimer.singleShot(
            1500,
            lambda: window._toast(
                tr(
                    "Migrated {n} legacy data item(s) from your home folder to {path}.",
                    "MainWindow",
                ).format(n=len(_migrated_files), path=APP_DATA_DIR),
                "info",
            ),
        )
    # Item 57: process command-line args (URLs, .urls files, job files)
    # on the next event-loop tick, once the window is up. Using a
    # singleShot rather than a direct call means a slow arg file
    # (e.g. a huge .urls file) can't block the first paint.
    cli_args = [a for a in sys.argv[1:] if a and a != "--background"]
    if cli_args:
        QTimer.singleShot(100, lambda: window._handle_cli_args(cli_args))
    from ui.system.instance import InstanceServer, socket_name

    instance_server = InstanceServer(socket_name(str(APP_DATA_DIR)), window)
    if not instance_server.listening:
        import logging

        logging.getLogger(__name__).warning(
            "Second launches cannot hand links over: %s", instance_server._server.errorString()
        )
        window.statusBar().showMessage(
            tr("Links opened from other programs may not reach this window.", "MainWindow"), 15000
        )
    instance_server.received.connect(window._on_second_launch)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
