"""Main_parts: split into main_update, main_helpers, main_window_parts.

This module re-exports all of it so `import main_parts` / `from main_parts import X` keep working."""
# ruff: noqa: F401

from ui.toolkit import kit as theme
from ui.toolkit import kit as ui_kit
import time
import uuid
import math
from core.safe import ascii_digits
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
from datetime import datetime
from ui.dialogs.dialogs import (
    BandwidthScheduleDialog,
    format_summary_text,
    FormatDialog,
    show_shortcuts_dialog,
)
from ui.queue_view.lists import LinkCard
from ui.pages.panels import PlaylistPicker, RawOptionsDialog, VideoTabWidget
from pathlib import Path
from ui.system.tools import AppearanceDialog, run_in_background
from typing import Callable, Optional
from core.processing import media as raw_options
from core.processing import media as format_choice
from core import utils as command_search
from core.base import (
    __version__,
    _scrub_download_settings,
    APP_NAME,
    APP_UPDATE_CHANNELS,
    APP_UPDATE_CHECK_INTERVAL_SECONDS,
    load_download_profiles,
    load_ignored_urls,
    load_url_rules,
    MAX_PLAYLIST_ENTRIES_TO_QUEUE,
    normalize_quality_preset,
    QUALITY_PRESET_MAP,
    QUALITY_PRESETS,
    save_download_profiles,
    tr,
    URL_CACHE_TTL_SECONDS,
    URL_SCAN_DEBOUNCE_MS,
    WATCH_FOLDER_POLL_MS,
    WATCH_FOLDER_URL_RE,
)
from core.net.metalink import MetalinkError, is_metalink_url
from core.downloads.queue_manager import DownloadJob, build_direct_job, build_metalink_jobs, site_folder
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

from ui.window.main_update import (
    _ascii_digits,
    UpdateCheckMixin,
)
from ui.window.main_helpers import (
    _extract_mdu_scheme_url,
    _NAV_ITEMS,
    _MAX_THUMBNAIL_BYTES,
    _ThumbnailEmbedChoiceDialog,
)
from ui.window.main_window_parts import (
    DownloaderWindowParts,
)
