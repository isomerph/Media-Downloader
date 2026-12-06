"""Dialogs: split into dialogs_basic, onboarding, browser_login, subscriptions_dialog, post_rules_dialog, queues_dialog, advanced_options_dialog, format_dialog.

This module re-exports all of it so `import dialogs` / `from dialogs import X` keep working."""
# ruff: noqa: F401

import json
import math
import os
import platform
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.base import (
    APP_NAME,
    AUDIO_BITRATES,
    AUDIO_FORMAT_OPTIONS,
    AUDIO_FORMATS_WITH_BITRATE,
    BROWSER_LOGIN_COOKIES_DIR,
    BROWSER_LOGIN_QUICK_SITES,
    COMMON_LANGUAGES,
    CONTAINER_OPTIONS,
    COOKIE_PROFILE_BROWSER_MAP,
    COOKIE_PROFILE_FILE_OPTION,
    COOKIE_PROFILE_SOURCE_OPTIONS,
    LANGUAGE_NAMES,
    MAX_SUBSCRIPTIONS,
    __version__,
    is_hhmm,
    load_cookie_profiles,
    load_download_profiles,
    load_ignored_urls,
    load_url_rules,
    logger,
    new_subscription,
    normalize_subscriptions,
    save_cookie_profiles,
    save_download_profiles,
    save_ignored_urls,
    save_url_rules,
    tr,
)
from core.processing.media import (
    AUDIO_FORMATS,
    MAX_RULES,
    POST_RULE_CONTAINERS,
    default_rule,
    normalize_rule,
    normalize_rules,
)
from core.utils import (
    available_video_bitrate_values,
    build_channel_tab_url,
    build_format_explorer_rows,
    cookie_profile_expiry_info,
    detect_url_type,
    format_selector_for_row,
    normalize_host_rule,
    normalize_url,
    open_folder,
    parse_language_list,
    preview_url,
    run_diagnostic_checks,
    sanitize_filename,
    validate_url,
    write_netscape_cookiefile,
)
from ui.dialogs.advanced_options_dialog import (
    AdvancedOptionsDialog,
)
from ui.dialogs.browser_login import (
    LoginBrowserDialog,
    _qcookie_to_dict,
    webengine_available,
)
from ui.dialogs.dialogs_basic import (
    _REPAIR_HINTS,
    BandwidthScheduleDialog,
    CookieProfileEditDialog,
    CookieProfilesDialog,
    DependencyDialog,
    DownloadProfilesDialog,
    FormatExplorerDialog,
    IgnoredLinksDialog,
    PlaylistDownloadDialog,
    SearchSitesDialog,
    SiteProfilesDialog,
    StorageCleanupDialog,
    SubtitleLanguagesDialog,
    SupportedSitesDialog,
    URLPreviewDialog,
    URLRulesDialog,
    _guarded,
    _muted,
    _number_sort_key,
    _playlist_duration_text,
    _playlist_entry_date,
    _playlist_entry_duration,
    _playlist_entry_failed,
    _playlist_entry_key,
    _preview_url_batch,
    _SortableTableItem,
    show_about_dialog,
    show_shortcuts_dialog,
    summarize_dependency_results,
)
from ui.dialogs.format_dialog import (
    FormatDialog,
    _estimated_size_text,
    format_summary_text,
)
from ui.dialogs.onboarding import (
    _WHATS_NEW_NOTES,
    FirstRunWizard,
    WhatsNewDialog,
    _header,
    maybe_show_whats_new,
    run_first_run_wizard,
    setup_check_lines,
)
from ui.dialogs.post_rules_dialog import (
    _ACTION_LABELS,
    _KIND_LABELS,
    PostRulesDialog,
)
from ui.dialogs.queues_dialog import (
    QueuesDialog,
)
from ui.dialogs.subscriptions_dialog import (
    SubscriptionsDialog,
    describe_status,
)
from ui.pages.panels import OptionsPanel
from ui.system.tools import run_in_background
from ui.toolkit import kit as ui_kit
