"""Lists: split into lists_queue, lists_history, lists_history_card, lists_link_card, lists_library.

This module re-exports all of it so `import lists` / `from lists import X` keep working."""
# ruff: noqa: F401

import csv
import math
from ui.toolkit import kit as theme
from ui.toolkit import kit as ui_kit
from ui.toolkit import kit as motion
import os
import sys as _sys
import threading
import time
import uuid
from PySide6.QtCore import QEvent, QObject, QPoint, QPropertyAnimation, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)
from ui.toolkit.kit import CardProgress, focus_sibling_card, StatusChip, tone_for_status
from pathlib import Path
from typing import Dict, List, Optional
from ui.system.tools import run_in_background
from core.downloads import services as library
from core.downloads import services as library_thumbs
from core.base import (
    HISTORY_SEARCH_DEBOUNCE_MS,
    load_history,
    MAX_CONCURRENT_DOWNLOADS_CAP,
    MIN_CONCURRENT_DOWNLOADS,
    PRIORITY_LEVELS,
    QUEUE_FILTER_DEBOUNCE_MS,
    save_history,
    SPEED_LIMIT_MAP,
    SPEED_LIMIT_OPTIONS,
    tr,
    UNDO_BAR_HIDE_MS,
)
from core.processing.media import _csv_safe_cell
from core.safe import clamp_pct
from core.downloads.queue_manager import QueueManager
from core.downloads.services import heavy_pool
from core.utils import (
    categorize_error,
    fix_actions_for,
    format_bytes_progress,
    format_count,
    format_duration,
    format_eta,
    format_size,
    format_speed,
    format_upload_date,
    open_file,
    open_folder,
    parse_speed,
    retry_overrides,
    translated_error_text,
)

# Former module names. Call sites such as `icons.pixmap(...)` read the same as before the merge.
library_dialogs = _sys.modules[__name__]

from ui.queue_view.lists_queue import (
    _safe_pct,
    _confirm_plain,
    _group_status_display,
    _status_display,
    _priority_display,
    _muted,
    QueueItemCard,
    QueueGroupHeader,
    QueueWidget,
)
from ui.queue_view.lists_history import (
    _VIDEO_EXTS,
    _AUDIO_EXTS,
    _muted_plain,
    _entry_status_display,
    _verification_display,
    _verification_status_text,
    _reverify_paths,
    VerificationHistoryDialog,
    HistoryWidget,
)
from ui.queue_view.lists_history_card import (
    _status_pill_colors,
    _verification_text_and_color,
    HistoryCard,
)
from ui.queue_view.lists_link_card import (
    LinkCard,
)
from ui.queue_view.lists_library import (
    _table,
    _cell,
    MonthlyBars,
    StorageDashboardDialog,
    _ScanBridge,
    FolderIntegrityDialog,
    preview_available,
    PreviewDialog,
)
