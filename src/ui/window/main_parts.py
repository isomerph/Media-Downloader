"""Main_parts: split into main_update, main_helpers, main_window_parts.

This module re-exports all of it so `import main_parts` / `from main_parts import X` keep working."""

import math
import time
import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from core.base import (
    APP_NAME,
    APP_UPDATE_CHANNELS,
    APP_UPDATE_CHECK_INTERVAL_SECONDS,
    MAX_PLAYLIST_ENTRIES_TO_QUEUE,
    QUALITY_PRESET_MAP,
    QUALITY_PRESETS,
    URL_CACHE_TTL_SECONDS,
    URL_SCAN_DEBOUNCE_MS,
    WATCH_FOLDER_POLL_MS,
    WATCH_FOLDER_URL_RE,
    __version__,
    _scrub_download_settings,
    load_download_profiles,
    load_ignored_urls,
    load_url_rules,
    normalize_quality_preset,
    save_download_profiles,
    tr,
)
from core.downloads.queue_manager import DownloadJob, build_direct_job, build_metalink_jobs, site_folder
from core.net.metalink import MetalinkError, is_metalink_url
from core.safe import ascii_digits
from core.utils import (
    app_update_repo_configured,
    categorize_error,
    check_folder_writable,
    check_link_auto,
    checksums_from_text,
    estimate_playlist_total_size,
    format_size,
    normalize_url,
    resolve_entry_url,
    resolve_outtmpl_for_entry,
    resolve_playlist_folder,
    site_support_hint,
    validate_url,
)
from ui.dialogs.dialogs import (
    BandwidthScheduleDialog,
    FormatDialog,
    format_summary_text,
    show_shortcuts_dialog,
)
from ui.pages.panels import PlaylistPicker, RawOptionsDialog, VideoTabWidget
from ui.queue_view.lists import LinkCard
from ui.system.tools import AppearanceDialog, run_in_background
from ui.window.main_helpers import (
    _MAX_THUMBNAIL_BYTES,
    _NAV_ITEMS,
    _extract_mdu_scheme_url,
    _ThumbnailEmbedChoiceDialog,
)
from ui.window.main_update import (
    UpdateCheckMixin,
    _ascii_digits,
)
from ui.window.main_window_parts import (
    DownloaderWindowParts,
)

# Re-exports kept for existing callers and for tests that patch these names (see E6 in the roadmap).
__all__ = [
    "APP_NAME",
    "APP_UPDATE_CHANNELS",
    "APP_UPDATE_CHECK_INTERVAL_SECONDS",
    "AppearanceDialog",
    "BandwidthScheduleDialog",
    "Callable",
    "DownloadJob",
    "DownloaderWindowParts",
    "FormatDialog",
    "LinkCard",
    "MAX_PLAYLIST_ENTRIES_TO_QUEUE",
    "MetalinkError",
    "Optional",
    "Path",
    "PlaylistPicker",
    "QAction",
    "QActionGroup",
    "QApplication",
    "QCheckBox",
    "QDialog",
    "QDialogButtonBox",
    "QFileDialog",
    "QHBoxLayout",
    "QInputDialog",
    "QLabel",
    "QMessageBox",
    "QPixmap",
    "QPushButton",
    "QRadioButton",
    "QTimer",
    "QUALITY_PRESETS",
    "QUALITY_PRESET_MAP",
    "QVBoxLayout",
    "QWidget",
    "Qt",
    "RawOptionsDialog",
    "URL_CACHE_TTL_SECONDS",
    "URL_SCAN_DEBOUNCE_MS",
    "UpdateCheckMixin",
    "VideoTabWidget",
    "WATCH_FOLDER_POLL_MS",
    "WATCH_FOLDER_URL_RE",
    "_MAX_THUMBNAIL_BYTES",
    "_NAV_ITEMS",
    "_ThumbnailEmbedChoiceDialog",
    "__version__",
    "_ascii_digits",
    "_extract_mdu_scheme_url",
    "_scrub_download_settings",
    "app_update_repo_configured",
    "ascii_digits",
    "build_direct_job",
    "build_metalink_jobs",
    "categorize_error",
    "check_folder_writable",
    "check_link_auto",
    "checksums_from_text",
    "datetime",
    "estimate_playlist_total_size",
    "format_size",
    "format_summary_text",
    "is_metalink_url",
    "load_download_profiles",
    "load_ignored_urls",
    "load_url_rules",
    "math",
    "normalize_quality_preset",
    "normalize_url",
    "resolve_entry_url",
    "resolve_outtmpl_for_entry",
    "resolve_playlist_folder",
    "run_in_background",
    "save_download_profiles",
    "show_shortcuts_dialog",
    "site_folder",
    "site_support_hint",
    "time",
    "tr",
    "uuid",
    "validate_url",
]
