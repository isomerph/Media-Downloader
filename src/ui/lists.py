"""Lists: queue_widget, history_widget, history_card, link_card, library_dialogs.

Merged from separate modules; each section keeps its original name in the banner."""

import csv
import math
import kit as theme
import kit as ui_kit
import kit as motion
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
from kit import CardProgress, focus_sibling_card, StatusChip, tone_for_status
from pathlib import Path
from typing import Dict, List, Optional
from tools import run_in_background
from core import services as library, services as library_thumbs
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
from core.media import _csv_safe_cell
from core.queue_manager import QueueManager
from core.services import heavy_pool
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

# ============================================================================
# queue_widget - Queue tab: download cards (default) plus a compact table view, driven
# ============================================================================

# 2.5: relabel "Open File" → "Play" for audio/video. Same local sets
# as history_widget, for the same reason (avoid pulling media_tools
# into the widget module).
_VIDEO_EXTS = frozenset({
    ".mp4", ".mkv", ".webm", ".mov", ".avi", ".flv", ".m4v",
    ".ts", ".wmv", ".mpg", ".mpeg", ".3gp", ".ogv",
})
_AUDIO_EXTS = frozenset({
    ".mp3", ".m4a", ".aac", ".opus", ".ogg", ".oga",
    ".flac", ".wav", ".wma",
})

def _safe_pct(value) -> float:
    """A progress figure clamped to 0-100; junk, NaN and infinity count as 0."""
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(100.0, number)) if math.isfinite(number) else 0.0


def _confirm_plain(parent, title: str, text: str) -> bool:
    """Yes/No question whose text is shown literally (a download title like "<b>x</b>" must not render as markup)."""
    box = QMessageBox(QMessageBox.Question, title, text, QMessageBox.Yes | QMessageBox.No, parent)
    box.setTextFormat(Qt.PlainText)
    box.setDefaultButton(QMessageBox.No)
    return box.exec() == QMessageBox.Yes


def _group_status_display(summary: dict) -> str:
    """Translated text for a playlist-group's Status column, derived
    from group_summary()'s "tag" (queue_manager.py) rather than its
    "status_text" field - "tag" is already the semantic key ("done",
    "downloading", "paused", "failed", "queued")."""
    tag = summary.get("tag")
    if tag == "failed":
        return tr("{done}/{total} done", "QueueWidget").format(done=summary["done"], total=summary["total"])
    return {
        "done": tr("Done", "QueueWidget"),
        "downloading": tr("Downloading", "QueueWidget"),
        "paused": tr("Paused", "QueueWidget"),
        "queued": tr("Queued", "QueueWidget"),
    }.get(tag, tag or "")


def _status_display(item: dict) -> str:
    """Translated text for a queue item's status. item["status"] itself
    stays the plain English constant it's always been - it's compared
    against literals throughout queue_manager.py's control flow and is
    what gets persisted in queue-state JSON. This only translates what
    reaches the user's eyes."""
    override = item.get("_status_text_override")
    if override is not None:
        kind = override[0] if isinstance(override, tuple) else override
        if kind == "pausing":
            return tr("Pausing...", "QueueWidget")
        # C.11: distinct message for pause-during-post-processing.
        # The pause is set but won't take effect until the running
        # FFmpeg step finishes; without this the user sees the same
        # "Pausing..." during a 30-second merge as during a chunk
        # download, and assumes the pause button is broken.
        if kind == "pausing_after_pp":
            return tr("Pausing... (after post-processing)", "QueueWidget")
        if kind == "canceling":
            return tr("Canceling...", "QueueWidget")
        if kind == "processing":
            return tr("Processing...", "QueueWidget")
        if kind == "retry_in":
            seconds = override[1]
            return tr("Retry in {seconds:.0f}s", "QueueWidget").format(seconds=seconds)
        return str(override)
    # Item 7: each status carries a glyph prefix so a colour-blind user
    # can tell states apart without relying on the QSS's border colour
    # alone. The glyphs were chosen to be visually distinct in shape
    # (circle, chevron, half-moon, pause bars, check, cross, X) so they
    # remain distinguishable at a glance even in greyscale. Colour +
    # glyph + text - three redundant signals.
    return {
        "Queued": "\u25cb " + tr("Queued", "QueueWidget"),
        "Downloading": "\u25bc " + tr("Downloading", "QueueWidget"),
        "Verifying": "\u25d0 " + tr("Verifying file...", "QueueWidget"),
        "Paused": "\u23f8 " + tr("Paused", "QueueWidget"),
        "Done": "\u2713 " + tr("Done", "QueueWidget"),
        "Failed": "\u2717 " + tr("Failed", "QueueWidget"),
        "Canceled": "\u2715 " + tr("Canceled", "QueueWidget"),
    }.get(item["status"], item["status"])


def _priority_display(level: str) -> str:
    return {
        "High": tr("High", "QueueWidget"),
        "Normal": tr("Normal", "QueueWidget"),
        "Low": tr("Low", "QueueWidget"),
    }.get(level, level)


def _muted(text: str = "") -> QLabel:
    lbl = QLabel(text)
    lbl.setTextFormat(Qt.PlainText)
    lbl.setProperty("role", "muted")
    lbl.setWordWrap(True)
    return lbl


# ---------------------------------------------------------------------------
# Per-item card
# ---------------------------------------------------------------------------

class QueueItemCard(QFrame):
    """One download in the cards view.

    Layout: [thumbnail] [title + status chip / meta / progress bar] [quick action] [menu]
    Colour-coded via a `status` dynamic property that the QSS rules
    in theme.py match against (`[status="downloading"]`, etc.)."""

    clicked = Signal(str)
    double_clicked = Signal(str)
    primary_action = Signal(str, str)     # (item_id, action)
    menu_requested = Signal(str, QPoint)  # (item_id, global pos)

    THUMB_W = 96
    THUMB_H = 54

    def _device_pixel_ratio(self) -> float:
        """See LinkCard._device_pixel_ratio for the full rationale -
        same idea, same fallback, same reason it's a method (so tests
        can patch it)."""
        try:
            dpr = float(self.thumbnail.devicePixelRatioF())
        except AttributeError:
            dpr = float(self.thumbnail.devicePixelRatio())
        return dpr if dpr > 0 else 1.0

    def __init__(self, item_id: str, parent=None):
        super().__init__(parent)
        self.item_id = item_id
        self._status = "Queued"
        self._has_thumbnail = False
        self.setProperty("queueCard", True)
        self.setProperty("selected", False)
        self.setProperty("status", "queued")
        self.setFrameShape(QFrame.NoFrame)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(self.THUMB_H + 20)
        # StrongFocus so the card is Tab-reachable and the
        #   QFrame[queueCard="true"]:focus
        # QSS rule actually applies. Before this, the rule was dead CSS:
        # no card could ever receive focus, so Enter/Space did nothing
        # and the focus ring never drew.
        self.setFocusPolicy(Qt.StrongFocus)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 8, 8)
        layout.setSpacing(12)

        # -- Thumbnail ------------------------------------------------
        self.thumbnail = QLabel()
        self.thumbnail.setObjectName("queueCardThumb")
        self.thumbnail.setFixedSize(self.THUMB_W, self.THUMB_H)
        self.thumbnail.setAlignment(Qt.AlignCenter)
        self._render_placeholder()
        layout.addWidget(self.thumbnail, 0, Qt.AlignTop)

        # -- Middle column --------------------------------------------
        middle = QVBoxLayout()
        middle.setContentsMargins(0, 0, 0, 0)
        middle.setSpacing(4)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(8)

        self.title_label = QLabel()
        self.title_label.setTextFormat(Qt.PlainText)
        self.title_label.setProperty("role", "title")
        self.title_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        top_row.addWidget(self.title_label, 1)

        self.status_chip = StatusChip()
        top_row.addWidget(self.status_chip, 0, Qt.AlignTop)

        middle.addLayout(top_row)

        self.meta_label = QLabel()
        self.meta_label.setTextFormat(Qt.PlainText)
        self.meta_label.setProperty("role", "muted")
        middle.addWidget(self.meta_label)

        self.progress_bar = CardProgress()
        middle.addWidget(self.progress_bar)

        layout.addLayout(middle, 1)

        # -- Right column: quick action + menu ------------------------
        self.quick_btn = ui_kit.icon_button("pause", tr("Pause", "QueueWidget"))
        self.quick_btn.clicked.connect(self._on_quick_clicked)
        self.quick_btn.setVisible(False)
        layout.addWidget(self.quick_btn, 0, Qt.AlignTop)

        self.menu_btn = ui_kit.icon_button("ellipsis", tr("More actions", "QueueWidget"))
        self.menu_btn.clicked.connect(self._on_menu_clicked)
        layout.addWidget(self.menu_btn, 0, Qt.AlignTop)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def has_thumbnail(self) -> bool:
        return self._has_thumbnail

    def update_from_item(self, item: dict) -> None:
        status = item.get("status", "Queued")
        self._status = status
        self.setProperty("status", self._status_tag(status))
        self.style().unpolish(self)
        self.style().polish(self)

        raw_title = item.get("title") or item.get("url") or "Untitled"
        display_title = raw_title if len(raw_title) <= 90 else raw_title[:87] + "\u2026"
        self.title_label.setText(display_title)
        self.title_label.setToolTip(raw_title)

        self.status_chip.setText(_status_display(item))
        self.status_chip.set_tone(tone_for_status(status))

        meta_parts = []
        site = item.get("website") or ""
        if site and site != "Unknown":
            meta_parts.append(site)
        # Item 6: surface a format-fallback warning inline. Shown as a
        # distinct part so it doesn't get lost among the progress stats.
        if item.get("format_warning"):
            meta_parts.append(f"\u26a0 {item['format_warning']}")
        if status in ("Downloading", "Verifying"):
            # Byte progress: "downloaded / total". This is what answers
            # "how much has been downloaded" and "what's the file size"
            # - neither was visible on the card before, only speed and
            # ETA and percentage, none of which tells the user how much
            # data has actually arrived.
            #
            # Fallback chain, in order:
            #   * during Downloading: downloaded_bytes / total_bytes
            #   * during Verifying:   final_downloaded_bytes /
            #                         file_size_bytes (the *_bytes
            #                         fields are moved to final_* by
            #                         _on_finished when the attempt
            #                         ends; file_size_bytes is set by
            #                         _on_file_ready on the same tick)
            # format_bytes_progress() itself returns "" for the "nothing
            # has arrived yet" and "total unknown" cases, so a live
            # stream with no size simply doesn't show the byte fragment
            # rather than showing a misleading "0 B / Unknown".
            downloaded = (
                item.get("downloaded_bytes")
                or item.get("final_downloaded_bytes")
            )
            total = (
                item.get("total_bytes")
                or item.get("file_size_bytes")
            )
            bytes_text = format_bytes_progress(downloaded, total)
            if bytes_text:
                meta_parts.append(bytes_text)
            speed = item.get("speed")
            if speed:
                meta_parts.append(format_speed(speed))
            eta = item.get("eta")
            if eta is not None:
                meta_parts.append(tr("ETA {eta}", "QueueWidget").format(eta=format_eta(eta)))
            pct = _safe_pct(item.get("percentage"))
            meta_parts.append(f"{pct:.0f}%")
        elif status == "Queued" and item.get("waiting_for") == "disk space":
            meta_parts.append(tr("Waiting for disk space", "QueueWidget"))
        elif status == "Done":
            size = item.get("file_size_bytes")
            if size:
                meta_parts.append(format_size(size))
            scan = item.get("scan_status")
            if scan == "clean":
                meta_parts.append("\u2713 " + tr("Scanned, clean", "QueueWidget"))
            elif scan == "infected":
                meta_parts.append("\u26a0 " + tr("Scan flagged this file", "QueueWidget"))
        elif status in ("Failed", "Canceled"):
            err = item.get("error_title") or item.get("error") or ""
            if err:
                meta_parts.append(str(err)[:100])
        self.meta_label.setText("  \u00b7  ".join(meta_parts) if meta_parts else "")
        self.meta_label.setToolTip("  \u00b7  ".join(meta_parts) if meta_parts else "")

        if status == "Done":
            pct = 100
        else:
            pct = int(_safe_pct(item.get("percentage")))
        self.progress_bar.set_waving(status == "Downloading")
        self.progress_bar.setValue(pct)
        self.progress_bar.setVisible(
            status in ("Downloading", "Verifying", "Paused") or pct > 0
        )

        action = self._primary_action_for_status(status)
        if action:
            self.quick_btn.set_icon_name(self._icon_for_action(action))
            tip = {
                "pause": tr("Pause", "QueueWidget"),
                "resume": tr("Resume", "QueueWidget"),
                "retry": tr("Retry", "QueueWidget"),
                "remove": tr("Remove from queue", "QueueWidget"),
            }.get(action, "Action")
            self.quick_btn.setToolTip(tip)
            self.quick_btn.setAccessibleName(tip)
            self.quick_btn.setVisible(True)
        else:
            self.quick_btn.setVisible(False)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", bool(selected))
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def set_thumbnail(self, pixmap: Optional[QPixmap]) -> None:
        if pixmap is None or pixmap.isNull():
            if not self._has_thumbnail:
                self._render_placeholder()
            return

        dpr = self._device_pixel_ratio()
        physical_w = int(round(self.THUMB_W * dpr))
        physical_h = int(round(self.THUMB_H * dpr))

        source = pixmap
        if source.devicePixelRatio() != 1.0:
            source = source.copy()
            source.setDevicePixelRatio(1.0)

        scaled = source.scaled(
            physical_w, physical_h, Qt.KeepAspectRatio, Qt.SmoothTransformation,
        )
        scaled.setDevicePixelRatio(dpr)

        canvas = QPixmap(physical_w, physical_h)
        canvas.setDevicePixelRatio(dpr)
        canvas.fill(Qt.transparent)

        painter = QPainter(canvas)
        scaled_logical_w = scaled.width() / dpr
        scaled_logical_h = scaled.height() / dpr
        x = int(round((self.THUMB_W - scaled_logical_w) / 2))
        y = int(round((self.THUMB_H - scaled_logical_h) / 2))
        painter.drawPixmap(x, y, scaled)
        painter.end()
        self.thumbnail.setPixmap(canvas)
        self._has_thumbnail = True

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    @staticmethod
    def _status_tag(status: str) -> str:
        return {
            "Queued": "queued", "Downloading": "downloading", "Verifying": "downloading",
            "Done": "done", "Failed": "failed", "Canceled": "canceled", "Paused": "paused",
        }.get(status, "queued")

    @staticmethod
    def _primary_action_for_status(status: str) -> Optional[str]:
        return {
            "Downloading": "pause",
            "Verifying": "pause",
            "Paused": "resume",
            "Failed": "retry",
            "Canceled": "retry",
            "Queued": "remove",
        }.get(status)

    @staticmethod
    def _icon_for_action(action: str) -> str:
        return {
            "pause": "pause", "resume": "play",
            "retry": "rotate-ccw", "remove": "x",
        }.get(action, "play")

    def set_kind_icon(self, kind: str) -> None:
        """A file-type icon in the thumbnail slot, for downloads that are plain files."""
        self.thumbnail.setPixmap(
            ui_kit.file_kind_pixmap(kind, self.THUMB_W, self.THUMB_H, self._device_pixel_ratio())
        )
        self._has_thumbnail = True

    def _render_placeholder(self) -> None:
        dpr = self._device_pixel_ratio()
        physical_w = int(round(self.THUMB_W * dpr))
        physical_h = int(round(self.THUMB_H * dpr))
        pm = QPixmap(physical_w, physical_h)
        pm.setDevicePixelRatio(dpr)
        pm.fill(QColor(0, 0, 0, 20))
        self.thumbnail.setPixmap(pm)

    def _on_quick_clicked(self) -> None:
        action = self._primary_action_for_status(self._status)
        if action:
            self.primary_action.emit(self.item_id, action)

    def _on_menu_clicked(self) -> None:
        pos = self.menu_btn.mapToGlobal(QPoint(self.menu_btn.width(), self.menu_btn.height()))
        self.menu_requested.emit(self.item_id, pos)

    def mouseReleaseEvent(self, event) -> None:
        if (event.button() == Qt.LeftButton
                and self.rect().contains(event.position().toPoint())):
            self.clicked.emit(self.item_id)
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        # Enter/Return/Space activate the card, matching LinkCard and
        # ui_kit.Card. The card's quick-action and menu buttons are
        # themselves focusable, so Tab within the card cycles
        # card -> quick action -> menu button; this handler only fires
        # when the card itself has focus.
        if focus_sibling_card(self, event.key()):
            event.accept()
            return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit(self.item_id)
            event.accept()
            return
        super().keyPressEvent(event)
        
    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.double_clicked.emit(self.item_id)
        super().mouseDoubleClickEvent(event)


# ---------------------------------------------------------------------------
# Playlist group header
# ---------------------------------------------------------------------------

class QueueGroupHeader(QFrame):
    """Section header above a playlist's cards. Shows the playlist title,
    an overall progress bar, a "3/10 done" summary, and an ellipsis menu
    for playlist-level actions (cancel remaining, remove finished, remove
    the whole group)."""

    menu_requested = Signal(str, QPoint)

    def __init__(self, group_id: str, parent=None):
        super().__init__(parent)
        self.group_id = group_id
        self.setProperty("groupHeader", True)
        self.setFrameShape(QFrame.NoFrame)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 8, 8)
        layout.setSpacing(10)

        # Store the icon label and name so a theme change can re-render
        # it. The pixmap is a rendered PNG-like raster - switching to a
        # new palette doesn't affect it, and the QSS doesn't either
        # because QLabel::setPixmap bypasses any stylesheet tint. So
        # the icon has to be re-rendered explicitly.
        self._icon_label = QLabel()
        self._icon_label.setFixedSize(18, 18)
        self._icon_name = "list-video"
        self._apply_header_icon()
        ui_kit.theme_changed().connect(self._apply_header_icon)
        layout.addWidget(self._icon_label, 0, Qt.AlignVCenter)

        self.title_label = QLabel()
        self.title_label.setTextFormat(Qt.PlainText)
        self.title_label.setProperty("role", "title")
        layout.addWidget(self.title_label, 1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(4)
        self.progress_bar.setFixedWidth(120)
        layout.addWidget(self.progress_bar)

        self.summary_label = QLabel()
        self.summary_label.setProperty("role", "muted")
        layout.addWidget(self.summary_label)

        self.menu_btn = ui_kit.icon_button("ellipsis", tr("Playlist actions", "QueueWidget"))
        self.menu_btn.clicked.connect(self._on_menu_clicked)
        layout.addWidget(self.menu_btn)

    def update_from_summary(self, summary: dict) -> None:
        self.title_label.setText(summary.get("title") or "Playlist")
        self.progress_bar.setValue(int(_safe_pct(summary.get("pct"))))
        self.summary_label.setText(
            tr("{done}/{total} done", "QueueWidget").format(
                done=summary.get("done", 0), total=summary.get("total", 0),
            )
        )

    def _apply_header_icon(self, *_args) -> None:
        """Re-render the group icon against the current palette.
        Called once at construction and again on every theme change;
        the *_args catch-all absorbs the theme_changed(str) signal so
        the same method can serve as a connection target and a plain
        call site."""
        self._icon_label.setPixmap(ui_kit.icons.pixmap(
            self._icon_name,
            ui_kit.palette()["on_secondary_container"],
            18, 2,
        ))

    def _on_menu_clicked(self) -> None:
        pos = self.menu_btn.mapToGlobal(QPoint(self.menu_btn.width(), self.menu_btn.height()))
        self.menu_requested.emit(self.group_id, pos)


# ---------------------------------------------------------------------------
# Main queue widget
# ---------------------------------------------------------------------------

class QueueWidget(QWidget):
    open_folder_requested = Signal(str)
    # Item 47: emitted from the More menu with a format string.
    report_export_requested = Signal(str)
    # A one-click fix chosen on a failed item: (action id, item id). The
    # main window maps ids from core.utils to real handlers.
    fix_action_requested = Signal(str, str)

    VIEW_CARDS = "cards"
    VIEW_TABLE = "table"

    def __init__(self, manager: QueueManager, dark_mode_getter, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.manager = manager
        self._dark_mode_getter = dark_mode_getter
        self._tree_items: Dict[str, QTreeWidgetItem] = {}
        self._progress_bars: Dict[str, QProgressBar] = {}
        self._cards: Dict[str, QueueItemCard] = {}
        self._group_headers: Dict[str, QueueGroupHeader] = {}
        self._undo_batch: Optional[dict] = None
        self._undo_after_id: Optional[QTimer] = None
        self._view_mode: str = self.VIEW_CARDS
        self._selected_item_id: Optional[str] = None
        # Optional callable(url: str) -> Optional[QPixmap], set by
        # main.py after construction. When present, queue cards look up
        # the same thumbnail cache the Download page uses.
        self.thumbnail_provider = None

        self._build()
        self._wire_manager()

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        # -- Toolbar: summary + labelled limits + folder / clear ----------
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self.summary_label = _muted(tr("Nothing queued yet", "QueueWidget"))
        toolbar.addWidget(self.summary_label, 1)

        toolbar.addWidget(QLabel(tr("Parallel:", "QueueWidget")))
        self.concurrency_spin = QSpinBox()
        self.concurrency_spin.setRange(MIN_CONCURRENT_DOWNLOADS, MAX_CONCURRENT_DOWNLOADS_CAP)
        self.concurrency_spin.setValue(2)
        self.concurrency_spin.setFixedWidth(56)
        self.concurrency_spin.setToolTip(tr("How many downloads may run at once", "QueueWidget"))
        self.concurrency_spin.setAccessibleName(tr("Parallel downloads limit", "QueueWidget"))
        self.concurrency_spin.valueChanged.connect(self.manager.set_max_concurrent)
        toolbar.addWidget(self.concurrency_spin)

        toolbar.addWidget(QLabel(tr("Site limit:", "QueueWidget")))
        self.per_domain_spin = QSpinBox()
        self.per_domain_spin.setRange(1, MAX_CONCURRENT_DOWNLOADS_CAP)
        self.per_domain_spin.setValue(2)
        self.per_domain_spin.setFixedWidth(56)
        self.per_domain_spin.setToolTip(tr("Maximum simultaneous downloads from the same website", "QueueWidget"))
        self.per_domain_spin.setAccessibleName(tr("Site concurrency limit", "QueueWidget"))
        self.per_domain_spin.valueChanged.connect(self.manager.set_max_concurrent_per_domain)
        toolbar.addWidget(self.per_domain_spin)

        toolbar.addWidget(QLabel(tr("Speed limit:", "QueueWidget")))
        self.speed_limit_combo = QComboBox()
        self.speed_limit_combo.addItems(SPEED_LIMIT_OPTIONS)
        self.speed_limit_combo.setMinimumWidth(120)
        self.speed_limit_combo.setAccessibleName(tr("Speed limit", "QueueWidget"))
        self.speed_limit_combo.currentTextChanged.connect(self._on_speed_limit_changed)
        toolbar.addWidget(self.speed_limit_combo)

        self.custom_speed_edit = QLineEdit()
        self.custom_speed_edit.setFixedWidth(90)
        self.custom_speed_edit.setEnabled(False)
        self.custom_speed_edit.setVisible(False)
        self.custom_speed_edit.setPlaceholderText(tr("e.g. 500K, 1.5M", "QueueWidget"))
        self.custom_speed_edit.setToolTip(tr(
            "Custom rate limit. Accepts a K, M, or G suffix (\"1.5M\" "
            "= 1.5 MB/s). A bare number is interpreted as KB/s.",
            "QueueWidget",
        ))
        self.custom_speed_edit.setAccessibleName(tr("Custom speed limit", "QueueWidget"))
        self.custom_speed_edit.textChanged.connect(self._on_custom_speed_changed)
        toolbar.addWidget(self.custom_speed_edit)
        # The "KB/s" unit label that used to sit here was removed:
        # parse_speed now reads the unit from the field itself, and a
        # label that says "KB/s" next to a field that accepts "1.5M"
        # actively contradicts the placeholder. The tooltip and
        # placeholder are the entire explanation the user needs.

        open_folder_btn = ui_kit.icon_button("folder-open", tr("Open download folder", "QueueWidget"),
                                             lambda: self.open_folder_requested.emit(""))
        toolbar.addWidget(open_folder_btn)

        clear_btn = ui_kit.icon_button("trash-2", tr("Clear completed / failed", "QueueWidget"),
                                       self._clear_completed)
        toolbar.addWidget(clear_btn)
        layout.addLayout(toolbar)

        # -- Schedule row -------------------------------------------------
        self.schedule_settings_widget = QWidget()
        schedule_row = QHBoxLayout(self.schedule_settings_widget)
        schedule_row.setContentsMargins(0, 0, 0, 0)
        schedule_row.addWidget(QLabel(tr("Start at:", "QueueWidget")))
        self.scheduled_start_edit = QLineEdit()
        self.scheduled_start_edit.setFixedWidth(88)
        self.scheduled_start_edit.setPlaceholderText(tr("HH:MM", "QueueWidget"))
        self.scheduled_start_edit.setToolTip(tr(
            "HH:MM (optional) - leave blank to start immediately.\n"
            "Recurring: append 'daily', 'weekdays', 'weekend', or a "
            "comma-separated day list (mon,wed,fri), e.g. '22:00 daily'.",
            "QueueWidget",
        ))
        # R8: validate on every keystroke for the red-border feedback,
        # but only commit to the manager when the user finishes editing.
        # Before this, textChanged was wired straight to
        # set_scheduled_start, so typing "22:00" recomputed the pinned
        # schedule target once per character (each partial value
        # invalidated the pin, so between "2" and "22:00" the queue sat
        # with no target at all) and, when there was queued work
        # waiting, fired the "Invalid Scheduled Time" notification once
        # per distinct partial value.
        self.scheduled_start_edit.textChanged.connect(self._on_schedule_text_changed)
        self.scheduled_start_edit.editingFinished.connect(self._on_schedule_editing_finished)
        schedule_row.addWidget(self.scheduled_start_edit)
        schedule_row.addWidget(_muted(tr("HH:MM (optional) - leave blank to start immediately", "QueueWidget")))
        schedule_row.addStretch(1)
        self.queues_btn = QPushButton(tr("Queues...", "QueueWidget"))
        self.queues_btn.setToolTip(tr("Named queues with their own limit, pause switch and time window.", "QueueWidget"))
        self.queues_btn.clicked.connect(self._edit_queues)
        schedule_row.addWidget(self.queues_btn)
        layout.addWidget(self.schedule_settings_widget)

        # -- Notification settings -----------------------------------------
        self.notify_settings_widget = QWidget()
        notify_row = QHBoxLayout(self.notify_settings_widget)
        notify_row.setContentsMargins(0, 0, 0, 0)
        self.notify_on_complete_check = QCheckBox(tr("Notify when a download completes", "QueueWidget"))
        self.notify_on_complete_check.setChecked(self.manager.notify_on_complete)
        self.notify_on_complete_check.toggled.connect(self._on_notify_settings_changed)
        notify_row.addWidget(self.notify_on_complete_check)

        self.notify_all_done_check = QCheckBox(tr("Only notify once, when the whole queue finishes", "QueueWidget"))
        self.notify_all_done_check.setChecked(self.manager.notify_only_when_all_done)
        self.notify_all_done_check.setEnabled(self.manager.notify_on_complete)
        self.notify_all_done_check.toggled.connect(self._on_notify_settings_changed)
        notify_row.addWidget(self.notify_all_done_check)
        notify_row.addStretch(1)
        layout.addWidget(self.notify_settings_widget)

        # -- Bulk actions + view toggle ------------------------------------
        bulk = QHBoxLayout()
        pause_all_btn = ui_kit.icon_button("pause", tr("Pause All", "QueueWidget"), self._pause_all)
        bulk.addWidget(pause_all_btn)
        resume_all_btn = ui_kit.icon_button("play", tr("Resume All", "QueueWidget"), self._resume_all)
        bulk.addWidget(resume_all_btn)
        cancel_all_btn = ui_kit.icon_button("x", tr("Cancel All", "QueueWidget"), self._cancel_all)
        bulk.addWidget(cancel_all_btn)

        more_btn = QToolButton()
        more_btn.setText(tr("More", "QueueWidget"))
        more_btn.setPopupMode(QToolButton.InstantPopup)
        more_menu = QMenu(more_btn)
        more_menu.addAction(tr("Retry Failed", "QueueWidget"), self._retry_all_failed)
        self.retry_reason_menu = more_menu.addMenu(tr("Retry failed by reason", "QueueWidget"))
        self.retry_reason_menu.aboutToShow.connect(self._fill_retry_reason_menu)
        more_menu.addAction(tr("Remove Failed", "QueueWidget"), self._remove_all_failed)
        # Item 47: report export hooks into a new signal the widget
        # doesn't own; main.py connects it to _export_queue_report.
        more_menu.addSeparator()
        more_menu.addAction(
            tr("Export report (JSON)...", "QueueWidget"),
            lambda: self.report_export_requested.emit("json"),
        )
        more_menu.addAction(
            tr("Export report (CSV)...", "QueueWidget"),
            lambda: self.report_export_requested.emit("csv"),
        )
        more_menu.addAction(
            tr("Export report (HTML)...", "QueueWidget"),
            lambda: self.report_export_requested.emit("html"),
        )
        more_btn.setMenu(more_menu)
        bulk.addWidget(more_btn)
        bulk.addStretch(1)

        # Cards / Table toggle. QButtonGroup keeps them mutually exclusive.
        self.view_toggle = QWidget()
        self.view_toggle.setObjectName("queueViewToggle")
        toggle_layout = QHBoxLayout(self.view_toggle)
        toggle_layout.setContentsMargins(2, 2, 2, 2)
        toggle_layout.setSpacing(2)

        self.cards_view_btn = QToolButton()
        self.cards_view_btn.setText(tr("Cards", "QueueWidget"))
        self.cards_view_btn.setCheckable(True)
        self.cards_view_btn.setChecked(True)
        toggle_layout.addWidget(self.cards_view_btn)

        self.table_view_btn = QToolButton()
        self.table_view_btn.setText(tr("Table", "QueueWidget"))
        self.table_view_btn.setCheckable(True)
        toggle_layout.addWidget(self.table_view_btn)

        self._view_group = QButtonGroup(self)
        self._view_group.setExclusive(True)
        self._view_group.addButton(self.cards_view_btn)
        self._view_group.addButton(self.table_view_btn)
        self.cards_view_btn.clicked.connect(lambda: self._switch_view(self.VIEW_CARDS))
        self.table_view_btn.clicked.connect(lambda: self._switch_view(self.VIEW_TABLE))

        bulk.addWidget(self.view_toggle)
        layout.addLayout(bulk)

        # -- Overall progress ----------------------------------------------
        progress_row = QHBoxLayout()
        self.overall_progress_label = _muted("")
        progress_row.addWidget(self.overall_progress_label, 1)
        self.overall_progress_bar = QProgressBar()
        self.overall_progress_bar.setFixedWidth(150)
        self.overall_progress_bar.setTextVisible(False)
        progress_row.addWidget(self.overall_progress_bar)
        layout.addLayout(progress_row)

        # -- Filter box ----------------------------------------------------
        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel(tr("Filter:", "QueueWidget")))
        self.filter_edit = QLineEdit()
        self.filter_edit.setToolTip(tr("Filter by title or URL", "QueueWidget"))
        self.filter_edit.setAccessibleName(tr("Filter queue by title or URL", "QueueWidget"))
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.timeout.connect(self._apply_filter)
        self.filter_edit.textChanged.connect(lambda: self._filter_timer.start(QUEUE_FILTER_DEBOUNCE_MS))
        filter_row.addWidget(self.filter_edit, 1)
        clear_filter_btn = QPushButton(tr("Clear", "QueueWidget"))
        clear_filter_btn.clicked.connect(lambda: self.filter_edit.setText(""))
        filter_row.addWidget(clear_filter_btn)
        layout.addLayout(filter_row)

        # -- Content stack: empty / cards / tree ---------------------------
        self.content_stack = QStackedWidget()

        self.empty_state = ui_kit.EmptyState(
            "inbox",
            tr("Your queue is empty", "QueueWidget"),
            tr("Add a link on the Download page to start a download.", "QueueWidget"),
            tr("Clear filter", "QueueWidget"),
            lambda: self.filter_edit.clear(),
        )
        self.empty_state.action_button.setVisible(False)

        self.cards_scroll = QScrollArea()
        self.cards_scroll.setObjectName("queueCardsScroll")
        self.cards_scroll.setWidgetResizable(True)
        self.cards_scroll.setFrameShape(QScrollArea.NoFrame)
        self._cards_host = QWidget()
        self.cards_scroll.setWidget(self._cards_host)
        self._cards_layout = QVBoxLayout(self._cards_host)
        self._cards_layout.setContentsMargins(2, 2, 2, 2)
        self._cards_layout.setSpacing(8)
        self._cards_layout.addStretch(1)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(7)
        self.tree.setHeaderLabels([
            tr(h, "QueueWidget")
            for h in [
                "Title / URL", "Status", "Priority", "Progress",
                "Size", "Speed", "ETA",
            ]
        ])
        self.tree.setColumnWidth(0, 320)
        # Size column: "downloaded / total" while downloading, final
        # file size when done, dash otherwise. The widest realistic
        # value is something like "1.2 GB / 3.4 GB", so 130px keeps
        # the numbers readable without truncation on any platform.
        self.tree.setColumnWidth(4, 130)
        self.tree.setAlternatingRowColors(True)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_context_menu)
        self.tree.itemDoubleClicked.connect(self._on_double_click)
        self.tree.itemSelectionChanged.connect(self._on_tree_selection_changed)
        self.tree.setSelectionMode(QTreeWidget.ExtendedSelection)

        self.content_stack.addWidget(self.empty_state)
        self.content_stack.addWidget(self.cards_scroll)
        self.content_stack.addWidget(self.tree)
        layout.addWidget(self.content_stack, 1)

        # -- Detail panel: hidden when nothing is selected ----------------
        self.detail_container = QWidget()
        detail_layout = QVBoxLayout(self.detail_container)
        detail_layout.setContentsMargins(0, 4, 0, 0)
        detail_layout.setSpacing(4)
        self.detail_label = _muted("")
        detail_layout.addWidget(self.detail_label)
        self.detail_progress = QProgressBar()
        self.detail_progress.setTextVisible(False)
        detail_layout.addWidget(self.detail_progress)
        self.detail_container.setVisible(False)
        layout.addWidget(self.detail_container)

        layout.addWidget(_muted(
            tr(
                "Right-click a card for more actions - pause, resume, cancel, "
                "retry, remove, open file/folder, download again, reorder, set priority",
                "QueueWidget",
            )
        ))

        # -- Undo bar ------------------------------------------------------
        self.undo_bar = QWidget()
        self.undo_bar.setObjectName("undoBar")
        undo_layout = QHBoxLayout(self.undo_bar)
        self.undo_label = QLabel("")
        undo_layout.addWidget(self.undo_label)
        undo_btn = QPushButton(tr("Undo", "QueueWidget"))
        undo_btn.clicked.connect(self._undo_last_remove)
        undo_layout.addWidget(undo_btn)
        dismiss_btn = QPushButton(tr("Dismiss", "QueueWidget"))
        dismiss_btn.setFixedWidth(80)
        dismiss_btn.clicked.connect(self._hide_undo_bar)
        undo_layout.addWidget(dismiss_btn)
        undo_layout.addStretch(1)
        self.undo_bar.setVisible(False)
        layout.addWidget(self.undo_bar)

        # -- Keyboard shortcuts on the tree view only ----------------------
        self.tree.installEventFilter(self)
        self.tree.setToolTip(tr(
            "Delete: remove \u00b7 Space: pause/resume \u00b7 Enter: open file or "
            "error details \u00b7 Ctrl+R: retry failed \u00b7 Ctrl+\u2191/\u2193: reorder "
            "\u00b7 right-click several rows for bulk actions", "QueueWidget",
        ))

    def eventFilter(self, obj, event) -> bool:
        if obj is self.tree and event.type() == QEvent.KeyPress:
            key = event.key()
            rows = self._selected_item_ids()
            if key == Qt.Key_Delete and rows:
                self._remove_items_with_undo(rows, tr("Removed", "QueueWidget"))
                return True
            if key == Qt.Key_Up and event.modifiers() & Qt.ControlModifier and len(rows) == 1:
                self.manager.move_item(rows[0], "up")
                return True
            if key == Qt.Key_Down and event.modifiers() & Qt.ControlModifier and len(rows) == 1:
                self.manager.move_item(rows[0], "down")
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter) and len(rows) == 1:
                item = self.manager.get_item(rows[0])
                if item and item["status"] == "Done" and item.get("file_path"):
                    open_file(item["file_path"])
                    return True
                if item and item["status"] == "Failed":
                    self._show_error_details(rows[0])
                    return True
            if key == Qt.Key_R and event.modifiers() & Qt.ControlModifier and rows:
                failed = self._bulk_buckets(rows)
                redo = failed["failed"] + failed["canceled"]
                if redo:
                    self._bulk_retry(redo)
                return True
            if key == Qt.Key_Space and len(rows) == 1:
                item = self.manager.get_item(rows[0])
                if item:
                    if item["status"] == "Downloading":
                        self.manager.pause_item(rows[0])
                    elif item["status"] == "Paused":
                        self.manager.resume_item(rows[0])
                return True
        return super().eventFilter(obj, event)

    # ------------------------------------------------------------------
    # Speed limit
    # ------------------------------------------------------------------

    def _on_speed_limit_changed(self, choice: str) -> None:
        is_custom = choice == "Custom"
        self.custom_speed_edit.setEnabled(is_custom)
        self.custom_speed_edit.setVisible(is_custom)

    def _on_schedule_text_changed(self, text: str) -> None:
        """Update the red-border / tooltip state only - never commit.

        Committing happens from editingFinished (user typed something
        and moved focus away or hit Enter) or from an explicit
        commit_scheduled_start() call (settings-load paths in main.py,
        and the Settings page's mirror edit). Until then the manager
        keeps whatever value it had.

        A blank field is deliberately considered valid: "no schedule"
        is a legal, intended state, and painting a red border on a
        field the user just cleared would be misleading."""
        invalid = bool(text.strip()) and not QueueManager.is_valid_schedule_time(text)
        self.scheduled_start_edit.setProperty("invalid", invalid)
        # QSS doesn't re-evaluate dynamic properties on its own; the
        # unpolish/polish pair forces the style to re-read them. Same
        # pattern as queue_widget._on_custom_speed_changed and
        # link_card.set_selected.
        self.scheduled_start_edit.style().unpolish(self.scheduled_start_edit)
        self.scheduled_start_edit.style().polish(self.scheduled_start_edit)
        self.scheduled_start_edit.setToolTip(
            tr(
                "Not a valid schedule. Use HH:MM, or HH:MM followed by "
                "daily / weekdays / weekend / a comma-separated day list "
                "(e.g. '22:00 daily').",
                "QueueWidget",
            )
            if invalid else
            tr(
                "HH:MM (optional) - leave blank to start immediately.\n"
                "Recurring: append 'daily', 'weekdays', 'weekend', or a "
                "comma-separated day list (mon,wed,fri).",
                "QueueWidget",
            )
        )

    def _on_schedule_editing_finished(self) -> None:
        """Called by the field's own editingFinished signal (focus loss
        or Enter). Delegates to commit_scheduled_start so the same
        validation path is used by the two programmatic entry points."""
        self.commit_scheduled_start()

    def commit_scheduled_start(self) -> None:
        """Public commit path. Reads the field's current text and hands
        it to the manager only if it passes validation.

        Called from:
          * the field's own editingFinished (user finished typing);
          * main.py after a settings-load setText, so the manager's pin
            is seeded from the restored value rather than left stale;
          * the Settings page's mirror edit's editingFinished, so a
            value typed there reaches the manager through the same
            validation rule.

        Invalid text is deliberately NOT forwarded - the red border is
        the entire feedback, and the manager keeps its previous value
        (usually the last valid one, or the default empty string on
        first launch). The user can then fix the field or clear it
        without the queue ever having seen the malformed value."""
        text = self.scheduled_start_edit.text()
        if QueueManager.is_valid_schedule_time(text):
            self.manager.set_scheduled_start(text)

    def load_scheduled_start(self, text: str) -> None:
        """Load a value from persisted settings and commit it to the
        manager *unconditionally*, even if invalid.

        This is the one path where an invalid value is allowed to reach
        the manager. The reason is the notification: when the queue has
        pending work and the schedule field is malformed, the manager's
        _try_start_next fires a one-time user-facing notice explaining
        why downloads are being held. If settings load an invalid
        value, that notice is exactly the behaviour a user wants - it
        tells them the saved field is broken and needs correcting.
        User typing goes through commit_scheduled_start instead, which
        filters invalid text so the notification doesn't fire once per
        keystroke.

        Note the ordering contract with restore_schedule_target: this
        method commits first (seeding the pin from "now" or clearing it
        for an invalid value), and the caller then calls
        restore_schedule_target to override the pin with the persisted
        one. Both are called back-to-back from main.py."""
        self.scheduled_start_edit.setText(text)
        self.manager.set_scheduled_start(text)

    def _on_custom_speed_changed(self, text: str) -> None:
        """Mark the custom-speed field with a red border when the text
        can't be parsed. The value is still saved to settings as-is
        (persistence.validate_settings accepts any string for
        "custom_speed"), so the user can come back and fix a typo
        later without losing what they typed - the border just tells
        them the field is doing nothing until it's corrected.

        Empty text is deliberately valid: clearing the field is the
        intended way to remove a custom limit, and a red border on an
        empty field would be confusing. The apply-from-settings path
        re-runs this via the widget's own textChanged, so a bad value
        loaded from disk also paints the border."""
        invalid = bool(text.strip()) and parse_speed(text) is None
        self.custom_speed_edit.setProperty("invalid", invalid)
        # QSS doesn't re-evaluate dynamic properties on its own -
        # setProperty alone does nothing visible. The unpolish/polish
        # pair forces the style to re-read the property and re-apply
        # the matching rule.
        self.custom_speed_edit.style().unpolish(self.custom_speed_edit)
        self.custom_speed_edit.style().polish(self.custom_speed_edit)        

    def _on_notify_settings_changed(self, _checked: bool = False) -> None:
        on_complete = self.notify_on_complete_check.isChecked()
        self.notify_all_done_check.setEnabled(on_complete)
        self.manager.set_notify_settings(on_complete, self.notify_all_done_check.isChecked())

    def speed_limit_bytes(self) -> Optional[int]:
        """Bytes/sec for the current speed-limit choice, or None for
        "no limit".

        The custom branch delegates to utils.parse_speed, which
        understands "1.5M", "500K", "2G", and a bare number (KB/s).
        Before this, the code did float(text) * 1024, so any of those
        suffixed values raised ValueError and the method returned None
        - a user who typed "1.5M" got no limit at all, silently."""
        choice = self.speed_limit_combo.currentText()
        if choice == "Unlimited":
            return None
        if choice == "Custom":
            return parse_speed(self.custom_speed_edit.text())
        return SPEED_LIMIT_MAP.get(choice)

    # ------------------------------------------------------------------
    # Wiring to QueueManager signals
    # ------------------------------------------------------------------

    def _wire_manager(self) -> None:
        m = self.manager
        m.item_added.connect(self._on_item_added)
        m.item_changed.connect(self._on_item_changed)
        m.item_removed.connect(self._on_item_removed)
        m.group_added.connect(self._on_group_added)
        m.group_changed.connect(self._on_group_changed)
        m.group_removed.connect(self._on_group_removed)
        m.queue_reordered.connect(self._on_queue_reordered)
        m.summary_changed.connect(self._refresh_summary)
        m.summary_changed.connect(self._refresh_content_state)
        m.overall_progress_changed.connect(self._refresh_overall_progress)
        # The hold flag can flip without any item changing state (Pause
        # All with nothing active), so summary_changed alone doesn't
        # cover every case where the summary label needs to redraw.
        m.queue_paused_changed.connect(lambda _paused: self._refresh_summary())
        self._refresh_content_state()

    # ------------------------------------------------------------------
    # View switching
    # ------------------------------------------------------------------

    def _switch_view(self, mode: str) -> None:
        if mode == self._view_mode:
            return
        self._view_mode = mode
        self.cards_view_btn.setChecked(mode == self.VIEW_CARDS)
        self.table_view_btn.setChecked(mode == self.VIEW_TABLE)
        self._refresh_content_state()
        # Sync the tree's selection to whatever was selected in cards
        # (or vice versa) so the detail panel keeps showing the same item.
        if self._selected_item_id:
            row = self._tree_items.get(self._selected_item_id)
            if row is not None:
                self.tree.setCurrentItem(row)

    def _refresh_content_state(self) -> None:
        if not self.manager.queue_items:
            self.empty_state.title_label.setText(tr("Your queue is empty", "QueueWidget"))
            self.empty_state.hint_label.setText(
                tr("Add a link on the Download page to start a download.", "QueueWidget")
            )
            self.empty_state.action_button.setVisible(False)
            self.content_stack.setCurrentWidget(self.empty_state)
            return

        has_visible = self._has_visible_items()
        if has_visible:
            if self._view_mode == self.VIEW_CARDS:
                self.content_stack.setCurrentWidget(self.cards_scroll)
            else:
                self.content_stack.setCurrentWidget(self.tree)
        else:
            self.empty_state.title_label.setText(tr("No matching downloads", "QueueWidget"))
            self.empty_state.hint_label.setText(tr("Try changing your filter.", "QueueWidget"))
            self.empty_state.action_button.setVisible(True)
            self.content_stack.setCurrentWidget(self.empty_state)

    def _has_visible_items(self) -> bool:
        if self._view_mode == self.VIEW_CARDS:
            return any(not c.isHidden() for c in self._cards.values())
        return any(not r.isHidden() for r in self._tree_items.values())

    # ------------------------------------------------------------------
    # Card positioning
    # ------------------------------------------------------------------

    def _reposition_cards(self) -> None:
        """Insert cards and group headers into `_cards_layout` in the
        manager's canonical display order.

        The display order is built as: non-queued items (Downloading,
        Verifying, Paused, Done, Failed, Canceled) keep their original
        insertion-order slots; queued items fill the queued slots in
        ``manager.get_pending_order()`` order. This mirrors what
        ``_on_queue_reordered`` does for the tree view, and is what
        makes the "Move Up / Down / Top / Bottom" menu actions visible
        on the cards view.

        Before this fix the method iterated ``queue_items`` (dict
        insertion order) for the whole list, so ``pending_ids`` - which
        is the only thing ``move_item`` mutates - was ignored entirely.
        The tree re-laid out correctly; the cards did not.

        ``insertWidget`` at a given index *moves* a widget that's
        already in the layout, so this both adds new widgets and
        reorders existing ones in a single pass.
        """
        pending_order = list(self.manager.get_pending_order())

        # First pass: build an ordered list of item_ids. Walk the
        # queue_items insertion order; each slot occupied by a
        # currently-Queued item is refilled with the next id from
        # pending_order, and non-queued slots are emitted as-is. The
        # "shape" of the queue - where the queued rows sit relative to
        # Downloading / Done rows - is preserved; only the queued rows
        # themselves are permuted, which is exactly what Move Up/Down
        # should do.
        display_ids: list = []
        pending_iter = iter(pending_order)
        placed: set = set()

        for item_id, item in self.manager.queue_items.items():
            if item.get("status") == "Queued":
                next_id = next(pending_iter, None)
                if next_id is None:
                    # More queued slots than pending ids (transient
                    # during a status change). Skip this slot rather
                    # than dropping a real item into the wrong place.
                    continue
                if next_id in self.manager.queue_items:
                    display_ids.append(next_id)
                    placed.add(next_id)
                continue
            display_ids.append(item_id)
            placed.add(item_id)

        # Defensive: any pending ids we didn't place (e.g. a queued
        # item was added between the pending_order snapshot and this
        # loop) go at the end, in pending order, so nothing can be
        # orphaned in the layout.
        for item_id in pending_order:
            if item_id not in placed and item_id in self.manager.queue_items:
                display_ids.append(item_id)
                placed.add(item_id)

        # Defensive: any queue_items entries still not placed (should
        # be unreachable) go at the end too - a card that isn't in the
        # layout at all would visually vanish.
        for item_id in self.manager.queue_items:
            if item_id not in placed:
                display_ids.append(item_id)

        # Second pass: translate ids to widgets, emitting a group
        # header the first time each group_id is seen.
        seen_groups: set = set()
        ordered_widgets: list = []
        for item_id in display_ids:
            item = self.manager.queue_items.get(item_id)
            if item is None:
                continue
            gid = item.get("group_id")
            if gid and gid not in seen_groups:
                header = self._group_headers.get(gid)
                if header is not None:
                    ordered_widgets.append(header)
                seen_groups.add(gid)
            card = self._cards.get(item_id)
            if card is not None:
                ordered_widgets.append(card)

        for i, widget in enumerate(ordered_widgets):
            current = self._cards_layout.itemAt(i)
            if current is not None and current.widget() is widget:
                continue                      # already in place: re-inserting a thousand cards per add made adding quadratic
            self._cards_layout.insertWidget(i, widget)

    # ------------------------------------------------------------------
    # Thumbnail plumbing
    # ------------------------------------------------------------------

    def apply_thumbnail(self, url: str, pixmap: QPixmap) -> None:
        """Push a newly-fetched thumbnail to every queue card for `url`.
        Called by main.py when the Download page's thumbnail fetch
        completes, so a card whose item was queued before the fetch
        finished still gets the image."""
        for item_id, item in self.manager.queue_items.items():
            if item.get("url") == url:
                card = self._cards.get(item_id)
                if card is not None and not card.has_thumbnail:
                    card.set_thumbnail(pixmap)

    def _apply_thumbnail_to_card(self, item_id: str) -> None:
        card = self._cards.get(item_id)
        item = self.manager.get_item(item_id)
        if card is not None and item is not None and not card.has_thumbnail \
                and (item.get("options") or {}).get("_job_kind") == "direct":
            # A plain file never has a thumbnail: give it its type icon instead of a grey box.
            from core.utils import link_file_kind
            card.set_kind_icon(link_file_kind(item.get("url", "")))
            return
        if card is None or item is None or self.thumbnail_provider is None:
            return
        if card.has_thumbnail:
            return
        url = item.get("url", "")
        if not url:
            return
        pm = self.thumbnail_provider(url)
        if pm is not None and not pm.isNull():
            card.set_thumbnail(pm)

    # ------------------------------------------------------------------
    # Worker signal handlers -> both views
    # ------------------------------------------------------------------

    def _status_tag_color(self, tag: str) -> QColor:
        name = "dark" if self._dark_mode_getter() else "light"
        colors = theme.status_colors(name)
        return QColor(colors.get(tag, colors["queued"]))

    def _status_row_values(self, item: dict) -> tuple:
        status_text = _status_display(item)
        site = item.get("website") or "Unknown site"
        status = item.get("status", "")
        # Size column: the "file size / how much downloaded" info the
        # tree used to omit entirely. Ordering matches _item_detail_text
        # so the two surfaces read the same way:
        #   Done       -> file_size_bytes
        #   else       -> downloaded_bytes / total_bytes (falling back
        #                 to final_* / file_size_bytes after the
        #                 attempt ends, e.g. during Verifying)
        #   nothing    -> em dash
        if status == "Done":
            size_text = (
                format_size(item["file_size_bytes"])
                if item.get("file_size_bytes") else "\u2014"
            )
        else:
            downloaded = (
                item.get("downloaded_bytes")
                or item.get("final_downloaded_bytes")
            )
            total = (
                item.get("total_bytes")
                or item.get("file_size_bytes")
            )
            size_text = format_bytes_progress(downloaded, total) or "\u2014"
            # B2: a queued item has no bytes yet, so the progress
            # formatter returns the "—" placeholder. Surface the
            # enqueue-time estimate instead, tagged so the user knows
            # it's not a measurement.
            if (size_text == "\u2014" and status in ("Queued", "Paused")
                    and item.get("estimated_size_bytes")):
                size_text = format_size(item["estimated_size_bytes"]) + " (est.)"
        return (
            f"{item['title']}\n{site}",
            status_text,
            _priority_display(item.get("priority", "Normal")),
            "",  # Progress column - replaced by the bar widget below
            size_text,  # NEW: Size column
            format_speed(item.get("speed")),
            format_eta(item.get("eta")),
        )

    def _status_tag(self, status: str) -> str:
        return {
            "Queued": "queued", "Downloading": "downloading", "Verifying": "downloading",
            "Done": "done", "Failed": "failed", "Canceled": "canceled", "Paused": "paused",
        }.get(status, "queued")

    def _update_row_progress(self, key: str, row: QTreeWidgetItem, item: dict) -> None:
        bar = self._progress_bars.get(key)
        if bar is None:
            bar = QProgressBar()
            bar.setRange(0, 100)
            # M25.1: theme.py's QProgressBar rule sets max-height:8px and
            # color:transparent, so even with setTextVisible(True) the
            # percentage text was clipped out of the 8px box and drawn
            # in transparent ink — the tree progress column looked empty.
            # Every other bar in the app (queue card, group header,
            # overall, detail) already passes setTextVisible(False).
            # The setFormat() calls below remain as no-ops so this stays
            # a one-line change if a future theme wants text back.
            bar.setTextVisible(False)
            bar.setFixedHeight(18)
            self._progress_bars[key] = bar
            self.tree.setItemWidget(row, 3, bar)
        percentage = int(_safe_pct(item.get("percentage")))
        fragment_count = item.get("fragment_count")
        fragment_index = item.get("fragment_index") or 0
        fragment_text = ""
        if isinstance(fragment_count, int) and fragment_count > 0:
            fragment_text = f" \u2022 {fragment_index}/{fragment_count}"
        bar.setValue(percentage)
        if item["status"] == "Verifying":
            bar.setFormat(tr("Verifying file...", "QueueWidget"))
        elif item["status"] in ("Queued", "Paused") and percentage == 0:
            label = tr("Waiting", "QueueWidget") if item["status"] == "Queued" else tr("Paused", "QueueWidget")
            bar.setFormat(label + fragment_text)
        else:
            bar.setFormat(f"{percentage}%{fragment_text}")

    def _on_item_added(self, item_id: str) -> None:
        item = self.manager.get_item(item_id)
        if item is None:
            return

        # -- Tree row (table view) ----------------------------------------
        parent_row = self._tree_items.get(item["group_id"]) if item.get("group_id") else None
        row = QTreeWidgetItem()
        if parent_row is not None:
            parent_row.addChild(row)
            parent_row.setExpanded(True)
        else:
            self.tree.addTopLevelItem(row)
        for col, value in enumerate(self._status_row_values(item)):
            row.setText(col, str(value))
        row.setSizeHint(0, QSize(0, 44))
        row.setToolTip(0, item.get("url", ""))
        row.setForeground(1, self._status_tag_color(self._status_tag(item["status"])))
        self._update_row_progress(item_id, row, item)
        self._tree_items[item_id] = row

        # -- Card (cards view) --------------------------------------------
        card = QueueItemCard(item_id)
        card.clicked.connect(self._on_card_clicked)
        card.double_clicked.connect(self._on_card_double_clicked)
        card.primary_action.connect(self._on_card_primary_action)
        card.menu_requested.connect(self._on_card_menu_requested)
        self._cards[item_id] = card
        card.update_from_item(item)
        self._apply_thumbnail_to_card(item_id)

        self._reposition_cards()
        self._apply_filter_to_row(item_id)
        self._apply_filter_to_card(item_id)

    def _on_item_changed(self, item_id: str) -> None:
        item = self.manager.get_item(item_id)
        row = self._tree_items.get(item_id)
        if item is None or row is None:
            return
        for col, value in enumerate(self._status_row_values(item)):
            row.setText(col, str(value))
        row.setForeground(1, self._status_tag_color(self._status_tag(item["status"])))
        row.setToolTip(0, item.get("url", ""))
        self._update_row_progress(item_id, row, item)

        card = self._cards.get(item_id)
        if card is not None:
            card.update_from_item(item)
            self._apply_thumbnail_to_card(item_id)

        if self._selected_item_id == item_id:
            self._refresh_detail(item_id)

    def _on_item_removed(self, item_id: str) -> None:
        row = self._tree_items.pop(item_id, None)
        self._progress_bars.pop(item_id, None)
        if row is not None:
            parent = row.parent()
            if parent is not None:
                parent.removeChild(row)
            else:
                idx = self.tree.indexOfTopLevelItem(row)
                if idx != -1:
                    self.tree.takeTopLevelItem(idx)

        card = self._cards.pop(item_id, None)
        if card is not None:
            self._cards_layout.removeWidget(card)
            card.deleteLater()

        if self._selected_item_id == item_id:
            self._set_selected_item(None)

    def _on_group_added(self, group_id: str) -> None:
        group = self.manager.get_group(group_id)
        if group is None:
            return

        row = QTreeWidgetItem()
        row.setText(0, group["title"])
        # M25.4: derive the status from the summary rather than
        # hard-coding "Queued". For the very first item in a new group
        # this looks identical (it really is Queued at emit time), but
        # a batch restore enqueues every member with auto_start=False
        # and only kicks the scheduler at the end — so if any member
        # was already "Downloading" when restore ran, its group would
        # show "Queued" until the next group_changed fired. Cheap and
        # correct either way.
        initial_summary = self.manager.group_summary(group_id)
        row.setText(
            1,
            _group_status_display(initial_summary) if initial_summary
            else tr("Queued", "QueueWidget"),
        )
        self.tree.addTopLevelItem(row)
        row.setExpanded(True)
        self._tree_items[group_id] = row

        header = QueueGroupHeader(group_id)
        header.menu_requested.connect(self._on_group_menu_requested)
        self._group_headers[group_id] = header
        self._reposition_cards()

    def _on_group_changed(self, group_id: str) -> None:
        summary = self.manager.group_summary(group_id)
        row = self._tree_items.get(group_id)
        if summary is None:
            return
        if row is not None:
            extra = tr(", {failed} failed", "QueueWidget").format(failed=summary['failed']) if summary["failed"] else ""
            eta_note = f" \u00b7 ~{format_eta(summary['max_eta'])} left" if summary["max_eta"] else ""
            row.setText(0, tr("{title}  ({done}/{total} done{extra}{eta})", "QueueWidget").format(
                title=summary['title'], done=summary['done'], total=summary['total'], extra=extra, eta=eta_note,
            ))
            row.setText(1, _group_status_display(summary))
            row.setText(3, f"{_safe_pct(summary['pct']):.0f}%")
            row.setForeground(1, self._status_tag_color(summary["tag"]))

        header = self._group_headers.get(group_id)
        if header is not None:
            header.update_from_summary(summary)

        if self._selected_item_id == group_id:
            self._refresh_detail(group_id)

    def _on_group_removed(self, group_id: str) -> None:
        row = self._tree_items.pop(group_id, None)
        if row is not None:
            idx = self.tree.indexOfTopLevelItem(row)
            if idx != -1:
                self.tree.takeTopLevelItem(idx)

        header = self._group_headers.pop(group_id, None)
        if header is not None:
            self._cards_layout.removeWidget(header)
            header.deleteLater()

    def _on_queue_reordered(self) -> None:
        """Re-lay-out only the rows/cards whose status is Queued to match
        manager.get_pending_order(); Downloading/Done/etc. keep their
        positions."""
        order = self.manager.get_pending_order()
        # Tree view: same logic as before.
        for item_id in order:
            row = self._tree_items.get(item_id)
            if row is None:
                continue
            parent = row.parent()
            container = parent if parent is not None else self.tree.invisibleRootItem()
            container.removeChild(row)
        for item_id in order:
            item = self.manager.get_item(item_id)
            row = self._tree_items.get(item_id)
            if item is None or row is None:
                continue
            parent_id = item.get("group_id")
            parent_row = self._tree_items.get(parent_id) if parent_id else None
            if parent_row is not None:
                parent_row.addChild(row)
            else:
                self.tree.addTopLevelItem(row)
        # Cards view: full re-layout is cheap at queue sizes.
        self._reposition_cards()

    def _refresh_summary(self) -> None:
        counts = self.manager.summary_counts()
        total = sum(counts.values())
        if total == 0:
            text = tr("Nothing queued yet", "QueueWidget")
        else:
            text = tr(
                "Active: {active}   |   Queued: {queued}   |   "
                "Paused: {paused}   |   Done: {done}   |   "
                "Failed/Canceled: {failed}", "QueueWidget",
            ).format(
                active=counts['active'], queued=counts['queued'], paused=counts['paused'],
                done=counts['done'], failed=counts['failed'],
            )
        # #27: colour-blind-safe glyph prefix on the queue summary.
        # Same glyphs as the queue card status chips and the status
        # bar, so the paused / active / idle states read consistently
        # without relying on the label wording alone.
        if self.manager.queue_paused:
            text = tr("\u23f8 Queue paused \u2014 {summary}",
                      "QueueWidget").format(summary=text)
        self.summary_label.setText(text)

    def _refresh_overall_progress(self) -> None:
        p = self.manager.overall_progress()
        if p["total"] == 0:
            self.overall_progress_label.setText("")
            self.overall_progress_bar.setValue(0)
            return
        text = tr("Overall: {done}/{total} done", "QueueWidget").format(done=p['done'], total=p['total'])
        if p["downloading"]:
            text += tr(" \u2022 {active} active", "QueueWidget").format(active=p['downloading'])
        # B2: remaining bytes across Downloading / Verifying / Paused
        # / Queued items. When total_bytes is known (an active or
        # paused item), use the real figure. When it isn't (a queued
        # item that's never started), fall back to the enqueue-time
        # estimate threaded through DownloadJob.estimated_size_bytes.
        # Before this, queued items contributed nothing, so a
        # 20-item queue showed "1 GB left" (the one active item)
        # instead of the 20 GB the user was actually waiting for.
        def _remaining_bytes(item: dict) -> int:
            status = item.get("status")
            if status not in ("Downloading", "Verifying", "Paused", "Queued"):
                return 0
            downloaded = item.get("downloaded_bytes") or 0
            total = item.get("total_bytes") or 0
            if total:
                return max(0, total - downloaded)
            estimate = item.get("estimated_size_bytes") or 0
            if estimate:
                return max(0, estimate - downloaded)
            return 0

        remaining_bytes = sum(
            _remaining_bytes(item) for item in self.manager.queue_items.values()
        )
        if remaining_bytes > 0:
            text += tr(" \u2022 {size} left", "QueueWidget").format(
                size=format_size(remaining_bytes),
            )
        total_eta = self.manager.queue_total_eta()
        if total_eta is not None:
            text += tr(" \u2022 Queue ETA ~{eta}", "QueueWidget").format(eta=format_eta(total_eta))
        elif p["queued"] or p["downloading"]:
            text += tr(" \u2022 Queue ETA estimating", "QueueWidget")
        self.overall_progress_label.setText(text)
        self.overall_progress_bar.setValue(int(_safe_pct(p["pct"])))

    # ------------------------------------------------------------------
    # Selection
    # ------------------------------------------------------------------

    def _set_selected_item(self, item_id: Optional[str]) -> None:
        self._selected_item_id = item_id
        for iid, card in self._cards.items():
            card.set_selected(iid == item_id)
        if item_id is None:
            self.tree.clearSelection()
            self.detail_container.setVisible(False)
            return
        row = self._tree_items.get(item_id)
        if row is not None and self.tree.currentItem() is not row:
            self.tree.blockSignals(True)
            self.tree.setCurrentItem(row)
            self.tree.blockSignals(False)
        self._refresh_detail(item_id)

    def _on_card_clicked(self, item_id: str) -> None:
        self._set_selected_item(item_id)

    def _on_card_double_clicked(self, item_id: str) -> None:
        item = self.manager.get_item(item_id)
        if item and item["status"] == "Done" and item.get("folder"):
            open_folder(item["folder"])

    def _on_double_click(self, item, _col: int) -> None:
        """Tree-view double-click handler: opens the containing folder
        for a Done item. The cards view uses _on_card_double_clicked
        for the same purpose - kept as two methods because the tree
        signal passes a QTreeWidgetItem and a column index, while the
        card signal passes the item_id string."""
        key = self._row_key_for(item)
        if key is None:
            return
        entry = self.manager.get_item(key)
        if entry and entry["status"] == "Done" and entry.get("folder"):
            open_folder(entry["folder"])

    def _on_card_primary_action(self, item_id: str, action: str) -> None:
        self._dispatch_item_action(item_id, action)

    def _on_card_menu_requested(self, item_id: str, global_pos: QPoint) -> None:
        item = self.manager.get_item(item_id)
        if item is None:
            return
        self._show_item_menu(item_id, global_pos)

    def _on_group_menu_requested(self, group_id: str, global_pos: QPoint) -> None:
        self._show_group_menu(group_id, global_pos)

    def _dispatch_item_action(self, item_id: str, action: str) -> None:
        if action == "pause":
            self.manager.pause_item(item_id)
        elif action == "resume":
            self.manager.resume_item(item_id)
        elif action == "retry":
            self.manager.retry_item(item_id)
        elif action == "remove":
            self._remove_items_with_undo([item_id], tr("Removed", "QueueWidget"))

    def _on_tree_selection_changed(self) -> None:
        current = self.tree.currentItem()
        if current is None:
            return
        key = self._row_key_for(current)
        if key is not None:
            self._selected_item_id = key
            for iid, card in self._cards.items():
                card.set_selected(iid == key)
            self._refresh_detail(key)

    def _selected_item_ids(self) -> List[str]:
        # Cards view has single selection; if the tree is focused, use its
        # multi-selection so Delete and bulk actions keep working.
        if self._view_mode == self.VIEW_CARDS and self._selected_item_id:
            return [self._selected_item_id]
        ids = []
        for row in self.tree.selectedItems():
            key = self._row_key_for(row)
            if key is not None and key in self.manager.queue_items:
                ids.append(key)
        return ids

    def _row_key_for(self, row: QTreeWidgetItem) -> Optional[str]:
        for key, r in self._tree_items.items():
            if r is row:
                return key
        return None

    def _update_selection_actions(self, key: str) -> None:
        # Detail-panel buttons are gone in Phase 4 - actions live on the
        # card now. Kept as a no-op hook for any future per-selection
        # control that isn't on the card itself.
        pass

    def _refresh_detail(self, key: str) -> None:
        if not key:
            self.detail_container.setVisible(False)
            return
        if self.manager.get_group(key) is not None:
            summary = self.manager.group_summary(key)
            if summary:
                self.detail_progress.setValue(int(_safe_pct(summary["pct"])))
                self.detail_label.setText(tr("{title} - {done}/{total} videos done", "QueueWidget").format(
                    title=summary['title'], done=summary['done'], total=summary['total'],
                ))
                self.detail_container.setVisible(True)
            return
        item = self.manager.get_item(key)
        if not item:
            self.detail_container.setVisible(False)
            return
        self.detail_progress.setValue(int(_safe_pct(item.get("percentage"))))
        self.detail_label.setText(self._item_detail_text(item))
        self.detail_container.setVisible(True)

    @staticmethod
    def _item_detail_text(item: dict) -> str:
        parts = [item["title"], f"{_safe_pct(item.get('percentage')):.1f}%"]
        bytes_text = format_bytes_progress(item.get("downloaded_bytes"), item.get("total_bytes"))
        if bytes_text:
            parts.append(bytes_text)
        elif item.get("status") == "Done" and item.get("file_size_bytes"):
            parts.append(format_size(item["file_size_bytes"]))
        parts.append(format_speed(item.get("speed")))
        parts.append(tr("ETA {eta}", "QueueWidget").format(eta=format_eta(item.get("eta"))))
        fragment_count = item.get("fragment_count")
        if fragment_count:
            parts.append(tr("Fragment {index}/{count}", "QueueWidget").format(
                index=item.get("fragment_index") or 0, count=fragment_count,
            ))
        detail = [" - ".join(parts)]
        total = item.get("total_bytes") or item.get("final_total_bytes")
        downloaded = item.get("downloaded_bytes")
        if downloaded is None:
            downloaded = item.get("final_downloaded_bytes", 0)
        if item.get("status") == "Done":
            remaining = "0 B"
        elif total is not None:
            remaining = format_size(max(0, total - downloaded))
        else:
            remaining = tr("Unknown", "QueueWidget")
        stats = [tr("Remaining {size}", "QueueWidget").format(size=remaining)]
        if item.get("average_speed") is not None:
            stats.append(tr("Avg {speed}", "QueueWidget").format(speed=format_speed(item["average_speed"])))
        if item.get("peak_speed") is not None:
            stats.append(tr("Peak {speed}", "QueueWidget").format(speed=format_speed(item["peak_speed"])))
        elapsed = item.get("downloaded_time")
        if isinstance(elapsed, (int, float)) and math.isfinite(elapsed):
            stats.append(tr("Downloaded {time}", "QueueWidget").format(
                time=format_duration(max(1, int(elapsed))),
            ))
        connections = item.get("connection_count")
        if connections is not None:
            stats.append(tr("Connections {count}", "QueueWidget").format(count=connections))
        detail.append("  |  ".join(stats))
        return "\n".join(detail)

    # ------------------------------------------------------------------
    # Bulk action buttons
    # ------------------------------------------------------------------

    def _pause_all(self) -> None:
        n = self.manager.pause_all()
        if n == 0:
            self.manager.log.emit(
                "Pause All: nothing was downloading, but the queue is now "
                "held - new downloads will wait until you click Resume All."
            )
        else:
            self.manager.log.emit(
                f"Pause All: pausing {n} download(s). The queue is held "
                "until you click Resume All."
            )

    def _resume_all(self) -> None:
        n = self.manager.resume_all()
        if n == 0:
            # Distinguished from the old "nothing is paused" message -
            # the flag itself has changed, so the queue is no longer
            # held, even if there were no Paused rows to requeue.
            self.manager.log.emit("Resume All: the queue is no longer held.")
        else:
            self.manager.log.emit(f"Resume All: resumed {n} download(s).")
    def _cancel_all(self) -> None:
        # M9: cancel_all now covers Verifying and Paused and
        # Failed-with-retry-pending too, so the second return value is
        # no longer just "queued" - call it what it is.
        active, removed = self.manager.cancel_all()
        if active == 0 and removed == 0:
            self.manager.log.emit("Cancel All: nothing in the queue to cancel.")
        else:
            self.manager.log.emit(
                f"Cancel All: cancelled {active} active download(s) "
                f"and removed {removed} item(s)."
            )

    def _retry_all_failed(self) -> None:
        n = self.manager.retry_all_failed()
        if n == 0:
            self.manager.log.emit("Retry Failed: no failed downloads to retry.")
        else:
            self.manager.log.emit(f"Retrying {n} failed download(s).")

    def _fill_retry_reason_menu(self) -> None:
        """One entry per failure reason with its count, so "all the timeouts" can be retried on their own."""
        menu = self.retry_reason_menu
        menu.clear()
        groups = self.manager.failed_by_reason()
        if not groups:
            menu.addAction(tr("No failed downloads", "QueueWidget")).setEnabled(False)
            return
        for category, ids in sorted(groups.items(), key=lambda pair: -len(pair[1])):
            name = category.replace("_", " ").capitalize() if category else tr("Unknown reason", "QueueWidget")
            menu.addAction(f"{name} ({len(ids)})", lambda _=False, c=category: self._retry_reason(c))

    def _retry_reason(self, category: str) -> None:
        n = self.manager.retry_all_failed(category)
        self.manager.log.emit(f"Retrying {n} failed download(s).")

    def _remove_all_failed(self) -> None:
        failed_ids = self.manager.ids_with_status("Failed", "Canceled")
        if not failed_ids:
            self.manager.log.emit("Remove Failed: no failed downloads to remove.")
            return
        self._remove_items_with_undo(failed_ids, tr("Removed", "QueueWidget"))
        self.manager.log.emit(f"Removed {len(failed_ids)} failed/canceled download(s) - use Undo to restore.")

    def _clear_completed(self) -> None:
        ids = self.manager.ids_with_status("Done", "Failed", "Canceled")
        if ids:
            self._remove_items_with_undo(ids, tr("Cleared", "QueueWidget"))

    # ------------------------------------------------------------------
    # Undo
    # ------------------------------------------------------------------

    def _remove_items_with_undo(self, item_ids: List[str], label: str) -> None:
        records = []
        removable_ids = []
        kept_active = 0
        for item_id in item_ids:
            item = self.manager.get_item(item_id)
            # N12: "Verifying" is an active state too; the manager defers its
            # removal, and Undo would queue the finished file again.
            if not item:
                continue
            if item["status"] in ("Downloading", "Verifying"):
                kept_active += 1
                continue
            import copy
            removable_ids.append(item_id)
            if item["status"] == "Done":
                # Undo would queue a finished file again and download it twice.
                continue
            records.append({
                "url": item["url"], "options": copy.deepcopy(item["options"]),
                "title": item["title"], "folder": item.get("folder"),
                "group_id": item.get("group_id"),
                "group_title": item.get("group_title") or "",
                "website": item.get("website"),
                "reserved_folder": item.get("reserved_folder"),
                "reserved_title": item.get("reserved_title"),
                "priority": item.get("priority", "Normal"),
                "retry_count": item.get("retry_count", 0),
                # M25.2: fields that were silently dropped before.
                # Private items came back public (defeating private
                # mode); a video-only row lost its duplicate-detection
                # id; a playlist child re-created its group under the
                # default name "Playlist".
                "video_id": item.get("video_id"),
                "download_settings": copy.deepcopy(item.get("download_settings") or {}),
                "retry_policy": copy.deepcopy(item.get("retry_policy") or {}),
                "private": bool(item.get("private", False)),
            })
        if kept_active:
            # N8: a running download is never cancelled by Remove; say so.
            self.manager.log.emit(
                f"Kept {kept_active} download(s) in progress - cancel "
                "them first to remove them."
            )
        if not removable_ids:
            return
        # N8: remove only what was recorded for Undo. Looping over every
        # requested id also cancelled running downloads that Undo could
        # not bring back.
        for item_id in removable_ids:
            self.manager.remove_item(item_id)
        if records:
            self._undo_batch = {"label": label, "items": records}
            self._show_undo_bar(len(records), label)

    def _undo_last_remove(self) -> None:
        batch = self._undo_batch
        self._undo_batch = None
        self._hide_undo_bar()
        if not batch:
            return
        restored = 0
        for rec in batch["items"]:
            if self.manager.is_already_queued(rec["url"]):
                continue
            if rec.get("reserved_folder") and rec.get("reserved_title"):
                self.manager.add_reservation(rec["reserved_folder"], rec["reserved_title"])
            # M25.2: preserve every field that made this item what it
            # was. Without this an undone private item came back public
            # (landed in history/stats, defeating private mode), an
            # undone video-only row lost its duplicate-detection id (the
            # next "Add all" from the same URL re-downloaded it), and
            # an undone playlist child lost the group's real title
            # because the group was torn down when it was removed and
            # recreated as "Playlist" by the next enqueue.
            self.manager.enqueue(
                rec["url"], rec["options"], rec["title"], rec.get("folder"),
                group_id=rec.get("group_id"), website=rec.get("website"),
                reserved_folder=rec.get("reserved_folder"), reserved_title=rec.get("reserved_title"),
                priority=rec.get("priority"), retry_count=rec.get("retry_count", 0),
                group_title=rec.get("group_title") or None,
                private=rec.get("private", False),
                video_id=rec.get("video_id"),
                download_settings=rec.get("download_settings"),
                retry_policy=rec.get("retry_policy"),
            )
            restored += 1
        self.manager.log.emit(f"Undo: restored {restored} item(s) to the end of the queue.")

    def _show_undo_bar(self, count: int, label: str) -> None:
        self.undo_label.setText(tr("{label} {count} item(s).", "QueueWidget").format(label=label, count=count))
        self.undo_bar.setVisible(True)
        if self._undo_after_id is not None:
            self._undo_after_id.stop()
        self._undo_after_id = QTimer(self)
        self._undo_after_id.setSingleShot(True)
        self._undo_after_id.timeout.connect(self._hide_undo_bar)
        self._undo_after_id.start(UNDO_BAR_HIDE_MS)

    def _hide_undo_bar(self) -> None:
        if self._undo_after_id is not None:
            self._undo_after_id.stop()
            self._undo_after_id = None
        self.undo_bar.setVisible(False)

    # ------------------------------------------------------------------
    # Filter
    # ------------------------------------------------------------------

    def _apply_filter(self) -> None:
        for item_id in list(self._tree_items.keys()):
            self._apply_filter_to_row(item_id)
        for item_id in list(self._cards.keys()):
            self._apply_filter_to_card(item_id)
        for group_id in list(self._group_headers.keys()):
            self._apply_filter_to_group_header(group_id)
        self._refresh_content_state()

    def _apply_filter_to_row(self, item_id: str, query: Optional[str] = None) -> None:
        if query is None:
            query = self.filter_edit.text().strip().lower()
        row = self._tree_items.get(item_id)
        if row is None:
            return
        if not query:
            row.setHidden(False)
            return
        item = self.manager.get_item(item_id)
        group = self.manager.get_group(item_id)
        haystack = ""
        if item:
            haystack = f"{item.get('title', '')} {item.get('url', '')}".lower()
        elif group:
            haystack = group.get("title", "").lower()
            # L11: a group row should also be visible when any of its
            # children matches, even if the group title doesn't. Before
            # this, searching for a video inside a playlist hid the
            # whole playlist in tree view (Qt hides a subtree whenever
            # the parent is hidden, so the matching child was also
            # gone). Computing the child match here rather than relying
            # on the child's own isHidden() makes this independent of
            # iteration order in _apply_filter.
            for child_id in group.get("child_ids", []):
                child_item = self.manager.get_item(child_id)
                if child_item:
                    child_haystack = (
                        f"{child_item.get('title', '')} {child_item.get('url', '')}".lower()
                    )
                    if query in child_haystack:
                        row.setHidden(False)
                        return
        row.setHidden(query not in haystack)

    def _apply_filter_to_card(self, item_id: str, query: Optional[str] = None) -> None:
        if query is None:
            query = self.filter_edit.text().strip().lower()
        card = self._cards.get(item_id)
        if card is None:
            return
        if not query:
            card.setVisible(True)
            return
        item = self.manager.get_item(item_id)
        if item is None:
            card.setVisible(False)
            return
        haystack = f"{item.get('title','')} {item.get('url','')}".lower()
        matched = query in haystack
        if not matched and item.get("group_id"):
            group = self.manager.get_group(item["group_id"])
            if group and query in (group.get("title", "").lower()):
                matched = True
        card.setVisible(matched)

    def _apply_filter_to_group_header(self, group_id: str, query: Optional[str] = None) -> None:
        if query is None:
            query = self.filter_edit.text().strip().lower()
        header = self._group_headers.get(group_id)
        group = self.manager.get_group(group_id)
        if header is None or group is None:
            return
        children_visible = any(
            not self._cards[c].isHidden()
            for c in group.get("child_ids", []) if c in self._cards
        )
        title_matches = bool(query) and query in group.get("title", "").lower()
        header.setVisible(children_visible or title_matches)

    def _edit_queues(self) -> None:
        from dialogs import QueuesDialog
        dialog = QueuesDialog(self.manager.queue_settings, self.manager.queue_names(), self)
        if dialog.exec() == QDialog.Accepted:
            self.manager.set_queue_settings(dialog.settings())

    def _add_queue_menu(self, menu, item_id: str, item: dict) -> None:
        """"Move to queue" submenu for a waiting or paused item."""
        queue_menu = menu.addMenu(tr("Move to queue", "QueueWidget"))
        current = item.get("queue", "Default")
        for name in self.manager.queue_names():
            label = f"\u2713 {name}" if name == current else name
            queue_menu.addAction(label, lambda n=name: self.manager.set_item_queue(item_id, n))

    # ------------------------------------------------------------------
    # Context menus
    # ------------------------------------------------------------------

    def _show_context_menu(self, pos) -> None:
        row = self.tree.itemAt(pos)
        if row is None:
            return
        global_pos = self.tree.viewport().mapToGlobal(pos)
        # Right-clicking inside a multi-selection keeps it and opens the
        # bulk menu; setCurrentItem would have collapsed it to one row.
        if row.isSelected() and len(self.tree.selectedItems()) > 1:
            ids = self._bulk_item_ids()
            if len(ids) > 1:
                self._show_bulk_menu(ids, global_pos)
                return
        self.tree.setCurrentItem(row)
        key = self._row_key_for(row)
        if key is None:
            return
        if self.manager.get_group(key) is not None:
            self._show_group_menu(key, global_pos)
        else:
            self._show_item_menu(key, global_pos)

    def _bulk_item_ids(self) -> List[str]:
        """Selected download rows (group header rows are skipped)."""
        ids = []
        for row in self.tree.selectedItems():
            key = self._row_key_for(row)
            if (key is not None and key in self.manager.queue_items
                    and self.manager.get_group(key) is None):
                ids.append(key)
        return ids

    def _bulk_buckets(self, ids: List[str]) -> Dict[str, List[str]]:
        buckets = {"queued": [], "active": [], "paused": [], "failed": [],
                   "done": [], "canceled": []}
        for item_id in ids:
            item = self.manager.get_item(item_id)
            if not item:
                continue
            status = item.get("status")
            if status == "Queued":
                buckets["queued"].append(item_id)
            elif status in ("Downloading", "Verifying"):
                buckets["active"].append(item_id)
            elif status == "Paused":
                buckets["paused"].append(item_id)
            elif status == "Failed":
                buckets["failed"].append(item_id)
            elif status == "Done":
                buckets["done"].append(item_id)
            elif status == "Canceled":
                buckets["canceled"].append(item_id)
        return buckets

    def _show_bulk_menu(self, ids: List[str], global_pos: QPoint) -> None:
        b = self._bulk_buckets(ids)
        menu = QMenu(self)
        menu.addAction(
            tr("{n} items selected", "QueueWidget").format(n=len(ids))
        ).setEnabled(False)
        menu.addSeparator()
        if b["queued"]:
            prio = menu.addMenu(
                tr("Set priority ({n} queued)", "QueueWidget").format(n=len(b["queued"]))
            )
            for level in PRIORITY_LEVELS:
                prio.addAction(
                    _priority_display(level),
                    lambda l=level: self._bulk_set_priority(b["queued"], l),
                )
        if b["active"]:
            menu.addAction(
                tr("Pause {n} running", "QueueWidget").format(n=len(b["active"])),
                lambda: [self.manager.pause_item(i) for i in b["active"]],
            )
        if b["paused"]:
            menu.addAction(
                tr("Resume {n} paused", "QueueWidget").format(n=len(b["paused"])),
                lambda: [self.manager.resume_item(i) for i in b["paused"]],
            )
        if b["failed"] or b["canceled"]:
            redo = b["failed"] + b["canceled"]
            menu.addAction(
                tr("Retry {n} failed/canceled", "QueueWidget").format(n=len(redo)),
                lambda: self._bulk_retry(redo),
            )
        if b["queued"] or b["active"] or b["paused"]:
            cancelable = b["queued"] + b["active"] + b["paused"]
            menu.addAction(
                tr("Cancel {n}", "QueueWidget").format(n=len(cancelable)),
                lambda: [self.manager.cancel_item(i) for i in cancelable],
            )
        menu.addSeparator()
        menu.addAction(
            tr("Copy {n} URLs", "QueueWidget").format(n=len(ids)),
            lambda: self._copy_to_clipboard("\n".join(
                (self.manager.get_item(i) or {}).get("url", "") for i in ids
                if (self.manager.get_item(i) or {}).get("url")
            )),
        )
        menu.addAction(
            tr("Remove {n}", "QueueWidget").format(n=len(ids)),
            lambda: self._remove_items_with_undo(ids, tr("Removed", "QueueWidget")),
        )
        menu.exec(global_pos)

    def _bulk_set_priority(self, ids: List[str], level: str) -> None:
        for item_id in ids:
            self.manager.set_item_priority(item_id, level)

    def _bulk_retry(self, ids: List[str]) -> None:
        for item_id in list(ids):
            self.manager.retry_item(item_id)

    def _show_item_menu(self, item_id: str, global_pos: QPoint) -> None:
        item = self.manager.get_item(item_id)
        if item is None:
            return
        self._set_selected_item(item_id)

        menu = QMenu(self)
        status = item["status"]
        if status not in self.manager.EDITABLE_STATUSES_EXCLUDED:
            menu.addAction(tr("Properties...", "QueueWidget"), lambda: self._edit_properties(item_id))
            menu.addSeparator()
        if status == "Queued":
            menu.addAction(tr("Remove from Queue", "QueueWidget"),
                           lambda: self._remove_items_with_undo([item_id], tr("Removed", "QueueWidget")))
            menu.addSeparator()
            menu.addAction(tr("Move Up", "QueueWidget"), lambda: self.manager.move_item(item_id, "up"))
            menu.addAction(tr("Move Down", "QueueWidget"), lambda: self.manager.move_item(item_id, "down"))
            menu.addAction(tr("Move to Top", "QueueWidget"), lambda: self.manager.move_item(item_id, "top"))
            menu.addAction(tr("Move to Bottom", "QueueWidget"), lambda: self.manager.move_item(item_id, "bottom"))
            menu.addSeparator()
            priority_menu = menu.addMenu(tr("Priority", "QueueWidget"))
            current = item.get("priority", "Normal")
            for level in PRIORITY_LEVELS:
                label = f"\u2713 {_priority_display(level)}" if level == current else _priority_display(level)
                priority_menu.addAction(label, lambda l=level: self.manager.set_item_priority(item_id, l))
            self._add_queue_menu(menu, item_id, item)
        elif status in ("Downloading", "Verifying"):
            menu.addAction(tr("Pause", "QueueWidget"), lambda: self.manager.pause_item(item_id))
            menu.addAction(tr("Cancel Download", "QueueWidget"), lambda: self.manager.cancel_item(item_id))
        elif status == "Paused":
            menu.addAction(tr("Restart", "QueueWidget"), lambda: self._restart_item(item_id))
            menu.addAction(tr("Resume", "QueueWidget"), lambda: self.manager.resume_item(item_id))
            # M9: cancel a paused item. Previously only Remove existed,
            # which popped the item without going through the cancel
            # path - functionally the same for a Paused item, but
            # inconsistent with the Downloading/Verifying rows above
            # and with what "Cancel" means in the rest of the UI.
            menu.addAction(tr("Cancel", "QueueWidget"), lambda: self.manager.cancel_item(item_id))
            menu.addAction(tr("Remove", "QueueWidget"), lambda: self.manager.remove_item(item_id))
        elif status in ("Failed", "Canceled"):
            if status == "Failed":
                fixes = fix_actions_for(
                    categorize_error(item.get("error") or "")["category"]
                )
                for action_id, label in fixes:
                    menu.addAction(
                        tr(label, "QueueWidget"),
                        lambda a=action_id: self.fix_action_requested.emit(a, item_id),
                    )
                if fixes:
                    menu.addSeparator()
            menu.addAction(tr("Restart", "QueueWidget"), lambda: self._restart_item(item_id))
            menu.addAction(tr("Retry", "QueueWidget"), lambda: self.manager.retry_item(item_id))
            self._add_retry_with_menu(menu, item_id, item)
            # Item 14: even a failed item has a URL worth copying -
            # whether to open it in a browser, share it, or paste it
            # somewhere else to retry manually. Previously only Done
            # items exposed Copy URL, which was inconsistent (history
            # cards expose it on every entry regardless of status).
            if item.get("url"):
                menu.addAction(
                    tr("Copy URL", "QueueWidget"),
                    lambda u=item["url"]: self._copy_to_clipboard(u),
                )
            # M9: a Failed row with an auto-retry timer armed offers
            # "Cancel Retry" - picking it kills the timer and removes
            # the row, so the pending auto-retry can't resurrect it.
            if self.manager.has_pending_retry(item_id):
                menu.addAction(
                    tr("Cancel Retry", "QueueWidget"),
                    lambda: self.manager.cancel_item(item_id),
                )
            menu.addAction(tr("Show Error Details", "QueueWidget"), lambda: self._show_error_details(item_id))
            # Explicit partial-cleanup action: a cancelled or failed
            # download leaves .part / .ytdl / .aria2 files behind so a
            # later Retry can resume. When the user is done with the
            # row entirely, they should have a one-click way to reclaim
            # that space without opening the folder and hunting for
            # matching filenames.
            menu.addAction(
                tr("Clean Up Partial Files", "QueueWidget"),
                lambda: self._cleanup_partials(item_id),
            )
            menu.addAction(tr("Remove", "QueueWidget"), lambda: self.manager.remove_item(item_id))
        elif status == "Done":
            menu.addAction(tr("Restart", "QueueWidget"), lambda: self._restart_item(item_id))
            if item.get("file_path") and os.path.isfile(item.get("file_path", "")):
                # 2.5: "Play" for audio/video, "Open File" for the
                # rest. Both call open_file (extension allow-listed).
                _ext = Path(item["file_path"]).suffix.lower()
                _is_media = _ext in _VIDEO_EXTS or _ext in _AUDIO_EXTS
                _label = tr("Play", "QueueWidget") if _is_media else tr("Open File", "QueueWidget")
                menu.addAction(_label, lambda: open_file(item["file_path"]))
                menu.addAction(tr("Delete File", "QueueWidget"), lambda: self._delete_item_file(item_id))
            if item.get("folder"):
                menu.addAction(tr("Open Containing Folder", "QueueWidget"), lambda: open_folder(item["folder"]))
            if item.get("file_path"):
                menu.addAction(tr("Copy File Path", "QueueWidget"),
                               lambda: self._copy_to_clipboard(item["file_path"]))
            if item.get("url"):
                menu.addAction(tr("Copy URL", "QueueWidget"),
                               lambda: self._copy_to_clipboard(item["url"]))
            menu.addSeparator()
            menu.addAction(tr("Remove", "QueueWidget"), lambda: self.manager.remove_item(item_id))

        menu.exec(global_pos)

    def _show_group_menu(self, group_id: str, global_pos: QPoint) -> None:
        group = self.manager.get_group(group_id)
        if not group:
            return
        child_ids = [c for c in group["child_ids"] if c in self.manager.queue_items]
        if not child_ids:
            return

        menu = QMenu(self)
        any_active = any(self.manager.queue_items[c]["status"] in ("Queued", "Downloading", "Verifying", "Paused") for c in child_ids)
        any_finished = any(self.manager.queue_items[c]["status"] in ("Done", "Failed", "Canceled") for c in child_ids)
        all_finished = all(self.manager.queue_items[c]["status"] in ("Done", "Failed", "Canceled") for c in child_ids)

        if any_active:
            menu.addAction(tr("Cancel All Remaining", "QueueWidget"), lambda: self.manager.cancel_group(group_id))
        if any_finished:
            menu.addAction(tr("Remove Finished from This Playlist", "QueueWidget"), lambda: self.manager.clear_group_finished(group_id))
        if all_finished:
            menu.addAction(tr("Remove Playlist Group", "QueueWidget"), lambda: self.manager.remove_group(group_id))

        menu.exec(global_pos)

    def _edit_properties(self, item_id: str) -> None:
        """Address, referer, speed limit, connections and login for one download; saving restarts it."""
        from logins import DownloadPropertiesDialog
        from core import logins as login_store
        item = self.manager.get_item(item_id)
        if item is None:
            return
        dialog = DownloadPropertiesDialog(item, self)
        try:
            if not dialog.exec():
                return
            values = dialog.values()
            if values["login"] and values["login"][0]:
                try:
                    login_store.set_login(*values["login"])
                except OSError as error:
                    QMessageBox.warning(self, tr("Download properties", "QueueWidget"),
                                        tr("The login could not be saved: {error}", "QueueWidget").format(error=error))
                    return
            new_id = self.manager.edit_item(item_id, values["url"] or None, values["overrides"])
            if new_id is None:
                QMessageBox.information(self, tr("Download properties", "QueueWidget"),
                                        tr("This download is running or finished, so it can't be changed now. "
                                           "Pause or cancel it first.", "QueueWidget"))
        finally:
            dialog.deleteLater()

    def _restart_item(self, item_id: str) -> None:
        item = self.manager.get_item(item_id)
        if not item:
            return
        if item["status"] == "Done" and item.get("file_path") and os.path.isfile(item["file_path"]):
            reply = QMessageBox.question(
                self, tr("Restart download", "QueueWidget"),
                tr("Restarting will replace the existing downloaded file. Continue?", "QueueWidget"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if reply != QMessageBox.Yes or not self.manager.delete_downloaded_file(item_id):
                return
        self.manager.restart_item(item_id)

    def _cleanup_partials(self, item_id: str) -> None:
        """Ask the manager to sweep this item's leftover partial files.

        Delegates to QueueManager._clear_partial_download_files, which
        already resolves against the item's known file_path / outtmpl
        anchor, filters to partial suffixes, refuses wildcard-only
        patterns, and refuses anything outside the item's own folder.
        """
        item = self.manager.get_item(item_id)
        if not item:
            return
        if not _confirm_plain(
            self, tr("Clean Up Partial Files", "QueueWidget"),
            tr(
                "Delete leftover partial files for '{title}'? "
                "Any in-progress data from a previous attempt will be "
                "lost, so a future re-download will start from scratch.",
                "QueueWidget",
            ).format(title=item["title"]),
        ):
            return
        self.manager.cleanup_partial_files(item_id)
        self.manager.log.emit(f"Cleaned up partial files for {item['title']!r}")

    def _delete_item_file(self, item_id: str) -> None:
        item = self.manager.get_item(item_id)
        if not item or not item.get("file_path"):
            return
        if _confirm_plain(
            self, tr("Delete downloaded file", "QueueWidget"),
            tr("Permanently delete '{title}' from disk?", "QueueWidget").format(title=item["title"]),
        ):
            self.manager.delete_downloaded_file(item_id)

    def _copy_to_clipboard(self, text: str) -> None:
        QApplication.clipboard().setText(text)
        self.manager.log.emit(f"Copied to clipboard: {text[:60]}...")

    def _add_retry_with_menu(self, menu, item_id: str, item: dict) -> None:
        """"Retry with..." submenu: the same download with one thing changed."""
        options = item.get("options") or {}
        sub = menu.addMenu(tr("Retry with...", "QueueWidget"))
        sub.addAction(
            tr("Best available quality", "QueueWidget"),
            lambda: self._retry_with(item_id, "best_quality"),
        )
        sub.addAction(
            tr("Audio only", "QueueWidget"),
            lambda: self._retry_with(item_id, "audio_only"),
        )
        if options.get("proxy"):
            sub.addAction(
                tr("No proxy", "QueueWidget"),
                lambda: self._retry_with(item_id, "no_proxy"),
            )
        try:
            from core.base import load_cookie_profiles
            profiles = load_cookie_profiles()
        except Exception:  # noqa: BLE001
            profiles = []
        if profiles:
            cookie_menu = sub.addMenu(tr("Cookie profile", "QueueWidget"))
            for profile in profiles:
                cookie_menu.addAction(
                    str(profile.get("name") or tr("Unnamed", "QueueWidget")),
                    lambda p=profile: self._retry_with(item_id, "cookies", p),
                )

    def _retry_with(self, item_id: str, kind: str, cookie_profile: Optional[dict] = None):
        item = self.manager.get_item(item_id)
        if not item:
            return None
        overrides = retry_overrides(kind, item.get("options"), cookie_profile)
        if overrides is None:
            return None
        return self.manager.retry_item(item_id, option_overrides=overrides)

    def _show_error_details(self, item_id: str) -> None:
        item = self.manager.get_item(item_id)
        if not item:
            return
        error_msg = item.get("error") or "Unknown error"
        error_info = categorize_error(error_msg)
        title, suggestion = translated_error_text(error_info)
        box = QMessageBox(self)
        box.setWindowTitle(tr("Error Details", "QueueWidget"))
        box.setTextFormat(Qt.PlainText)
        box.setText(f"{error_info['icon']} {title}\n\n{suggestion}")
        box.setDetailedText(f"{error_msg}\n\nURL: {item.get('url', 'Unknown')}")
        fix_buttons = {}
        for action_id, label in fix_actions_for(error_info["category"]):
            fix_buttons[box.addButton(tr(label, "QueueWidget"), QMessageBox.ActionRole)] = action_id
        box.addButton(QMessageBox.Close)
        box.exec()
        action_id = fix_buttons.get(box.clickedButton())
        if action_id:
            self.fix_action_requested.emit(action_id, item_id)

# ============================================================================
# history_widget - Download history tab: cards view (default) plus a compact table view.
# ============================================================================

# 2.5: minimal extension sets used to relabel "Open File" as "Play".
# Kept local rather than importing media_tools.VIDEO_EXTENSIONS /
# AUDIO_EXTENSIONS because media_tools pulls in workers / subprocess
# plumbing that this widget has no need for at import time.
_VIDEO_EXTS = frozenset({
    ".mp4", ".mkv", ".webm", ".mov", ".avi", ".flv", ".m4v",
    ".ts", ".wmv", ".mpg", ".mpeg", ".3gp", ".ogv",
})
_AUDIO_EXTS = frozenset({
    ".mp3", ".m4a", ".aac", ".opus", ".ogg", ".oga",
    ".flac", ".wav", ".wma",
})


def _muted_plain(text: str = "") -> QLabel:
    lbl = QLabel(text)
    lbl.setTextFormat(Qt.PlainText)
    lbl.setProperty("role", "muted")
    return lbl


def _entry_status_display(entry: dict) -> str:
    """Translated text for a history entry's Status column. The stored
    "status" field stays a plain constant for filtering/comparison;
    this is the one place it's turned into what the user actually reads."""
    status = entry.get("status", "")
    if status == "Completed":
        return tr("Completed", "HistoryWidget")
    if status == "Canceled":
        return tr("Canceled", "HistoryWidget")
    if status == "Failed":
        category = entry.get("error_category")
        if category:
            from core.utils import translated_error_title
            title = translated_error_title(category)
            if not title:
                return tr("Failed", "HistoryWidget")
            return tr("Failed: {title}", "HistoryWidget").format(title=title)
        return tr("Failed", "HistoryWidget")
    return status or tr("Unknown", "HistoryWidget")


def _verification_display(entry: dict, reverifying: bool = False) -> tuple:
    """(text, color) for an entry's Verified column (table view).

    Colors come from the current theme's palette, not hard-coded hex -
    the previous "#49454F" muted grey was ~2:1 against the dark
    theme's surface and effectively invisible there, and the greens /
    reds / ambers were the *light* theme's - already at their most
    saturated on the theme where they needed to be brightest, and
    still legible on dark but not harmonised with it."""
    palette = ui_kit.palette()
    if reverifying:
        return tr("Verifying...", "HistoryWidget"), palette["muted"]
    status = entry.get("verification_status")
    if status == "passed":
        return "\u2713 " + tr("Verified", "HistoryWidget"), palette["success"]
    if status == "failed":
        return "\u26a0 " + tr("Failed", "HistoryWidget"), palette["danger"]
    if status == "unavailable":
        return "\u2013 " + tr("Could not run", "HistoryWidget"), palette["warning"]
    if status == "skipped":
        return "\u2013 " + tr("Skipped", "HistoryWidget"), palette["muted"]
    return "\u2014", palette["muted"]

def _verification_status_text(status: str) -> str:
    return {
        "passed": tr("Passed", "HistoryWidget"),
        "failed": tr("Failed", "HistoryWidget"),
        "unavailable": tr("Could not run", "HistoryWidget"),
        "skipped": tr("Skipped by rule", "HistoryWidget"),
    }.get(status, status or tr("Unknown", "HistoryWidget"))


def _reverify_paths(paths: list) -> list:
    """Worker-thread job: verify each file in turn, returning one result
    dict per path (same order)."""
    from core.media import verify_media_file
    return [verify_media_file(path) for path in paths]


class VerificationHistoryDialog(QDialog):
    """Every recorded verification check for one history entry, newest first."""

    def __init__(self, entry: dict, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Verification history", "HistoryWidget"))
        self.resize(760, 380)
        layout = QVBoxLayout(self)

        title = QLabel(str(entry.get("title", "")))
        title.setTextFormat(Qt.PlainText)
        title.setProperty("role", "title")
        title.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(_muted_plain(entry.get("file_path") or tr("No file path recorded.", "HistoryWidget")))

        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels([
            tr("Checked", "HistoryWidget"), tr("Result", "HistoryWidget"),
            tr("SHA-256", "HistoryWidget"), tr("Notes", "HistoryWidget"),
        ])
        self.tree.setRootIsDecorated(False)
        self.tree.setColumnWidth(0, 130)
        self.tree.setColumnWidth(1, 110)
        self.tree.setColumnWidth(2, 190)
        records = list(entry.get("verification_history") or [])
        for record in reversed(records):
            notes = record.get("error") or ""
            if record.get("changed"):
                notes = (tr("File contents changed since the previous check.", "HistoryWidget")
                         + (" " + notes if notes else ""))
            sha = record.get("sha256") or ""
            item = QTreeWidgetItem([
                record.get("checked_at", ""), _verification_status_text(record.get("status", "")),
                (sha[:16] + "...") if sha else "", notes,
            ])
            item.setToolTip(2, sha)
            item.setToolTip(3, notes)
            self.tree.addTopLevelItem(item)
        if not records:
            self.tree.addTopLevelItem(QTreeWidgetItem([
                "", tr("No checks recorded", "HistoryWidget"), "", "",
            ]))
        layout.addWidget(self.tree, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.copy_sha_btn = QPushButton(tr("Copy SHA-256", "HistoryWidget"))
        self.copy_sha_btn.setEnabled(bool(entry.get("file_sha256")))
        self.copy_sha_btn.clicked.connect(
            lambda: QApplication.clipboard().setText(entry.get("file_sha256") or "")
        )
        buttons.addWidget(self.copy_sha_btn)
        close_btn = QPushButton(tr("Close", "HistoryWidget"))
        close_btn.clicked.connect(self.accept)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)
        # L10: defer-free on close — this dialog is re-opened from the
        # history context menu repeatedly and would otherwise stay
        # parented to the main window forever.
        self.finished.connect(self.deleteLater)


class HistoryWidget(QWidget):
    redownload_requested = Signal(list)
    history_action_requested = Signal(str, dict)
    # Emitted after "Clear history" with the removed entries, so the
    # window can offer Undo (restore_history puts them back).
    history_cleared = Signal(list)

    VIEW_CARDS = "cards"
    VIEW_TABLE = "table"
    VIEW_GRID = "grid"
    GRID_ICON = QSize(176, 100)
    MAX_THUMB_JOBS = 3

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.history: List[dict] = load_history()
        # Entries written by older versions may lack an id (or share one);
        # every id-based action would then hit all of them at once.
        seen_ids = set()
        for _entry in self.history:
            _eid = _entry.get("id")
            if not isinstance(_eid, str) or not _eid or _eid in seen_ids:
                _eid = uuid.uuid4().hex[:12]
                _entry["id"] = _eid
            seen_ids.add(_eid)
        self._reverifying_ids: set = set()
        self._cards: Dict[str, HistoryCard] = {}
        self._selected_entry_id: Optional[str] = None
        self._view_mode: str = self.VIEW_CARDS
        self._build()
        self._refresh()

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    def _build(self) -> None:
        layout = QVBoxLayout(self)

        toolbar = QHBoxLayout()
        title = QLabel(tr("Download history", "HistoryWidget"))
        title.setProperty("role", "title")
        toolbar.addWidget(title)

        self.count_label = QLabel(tr("0 items", "HistoryWidget"))
        self.count_label.setProperty("role", "chip")
        self.count_label.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)   # natural height, so the pill is not stretched
        toolbar.addWidget(self.count_label, 0, Qt.AlignVCenter)
        toolbar.addStretch(1)

        # Cards / Table toggle.
        self.view_toggle = QWidget()
        self.view_toggle.setObjectName("historyViewToggle")
        toggle_layout = QHBoxLayout(self.view_toggle)
        toggle_layout.setContentsMargins(2, 2, 2, 2)
        toggle_layout.setSpacing(2)

        self.cards_view_btn = QToolButton()
        self.cards_view_btn.setText(tr("Cards", "HistoryWidget"))
        self.cards_view_btn.setCheckable(True)
        self.cards_view_btn.setChecked(True)
        toggle_layout.addWidget(self.cards_view_btn)

        self.table_view_btn = QToolButton()
        self.table_view_btn.setText(tr("Table", "HistoryWidget"))
        self.table_view_btn.setCheckable(True)
        toggle_layout.addWidget(self.table_view_btn)

        self.grid_view_btn = QToolButton()
        self.grid_view_btn.setText(tr("Library", "HistoryWidget"))
        self.grid_view_btn.setToolTip(tr("Browse downloads as a thumbnail grid", "HistoryWidget"))
        self.grid_view_btn.setCheckable(True)
        toggle_layout.addWidget(self.grid_view_btn)

        self._view_group = QButtonGroup(self)
        self._view_group.setExclusive(True)
        self._view_group.addButton(self.cards_view_btn)
        self._view_group.addButton(self.table_view_btn)
        self._view_group.addButton(self.grid_view_btn)
        self.grid_view_btn.clicked.connect(lambda: self._switch_view(self.VIEW_GRID))
        self.cards_view_btn.clicked.connect(lambda: self._switch_view(self.VIEW_CARDS))
        self.table_view_btn.clicked.connect(lambda: self._switch_view(self.VIEW_TABLE))
        toolbar.addWidget(self.view_toggle)
        layout.addLayout(toolbar)

        actions_row = QHBoxLayout()
        download_btn = QPushButton(tr("Download again", "HistoryWidget"))
        download_btn.setToolTip(tr("Download the selected entries again", "HistoryWidget"))
        download_btn.clicked.connect(self._redownload_selected)
        actions_row.addWidget(download_btn)

        more_btn = QToolButton()
        more_btn.setText(tr("More", "HistoryWidget"))
        more_btn.setPopupMode(QToolButton.InstantPopup)
        more_menu = QMenu(more_btn)
        more_menu.addAction(tr("Copy URL", "HistoryWidget"), self._copy_selected_url)
        more_menu.addAction(tr("Export CSV", "HistoryWidget"), self._export_csv)
        more_menu.addAction(tr("Export JSON...", "HistoryWidget"), self._export_json)
        more_menu.addAction(tr("Export HTML report...", "HistoryWidget"), self._export_html)
        more_menu.addAction(tr("Import history...", "HistoryWidget"), self._import_history)
        more_menu.addSeparator()
        more_menu.addAction(tr("Storage and clean-up...", "HistoryWidget"), self._show_storage)
        more_menu.addAction(tr("Check a folder for damaged files...", "HistoryWidget"), self._check_folder)
        more_menu.addSeparator()
        more_menu.addAction(tr("Verify files", "HistoryWidget"), self._verify_files)
        more_menu.addAction(tr("Re-verify selected", "HistoryWidget"), self._reverify_selected)
        more_menu.addAction(tr("Verification history...", "HistoryWidget"), self._show_verification_history)
        more_menu.addAction(tr("Export verification report...", "HistoryWidget"), self._export_verification_report)
        more_menu.addAction(tr("Refresh", "HistoryWidget"), self._refresh)
        more_menu.addSeparator()
        more_menu.addAction(tr("Clear history", "HistoryWidget"), self._clear_history)
        more_btn.setMenu(more_menu)
        actions_row.addWidget(more_btn)
        actions_row.addStretch(1)
        layout.addLayout(actions_row)

        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel(tr("Search:", "HistoryWidget")))
        self.search_edit = QLineEdit()
        self.search_edit.setAccessibleName(tr("Search history", "HistoryWidget"))
        self.search_edit.setPlaceholderText(tr("Search history...", "HistoryWidget"))
        # Restart the debounce window on every keystroke; only the last
        # one in a typing burst actually triggers the rebuild.
        self.search_edit.textChanged.connect(
            lambda _text: self._search_timer.start(HISTORY_SEARCH_DEBOUNCE_MS)
        )
        filter_row.addWidget(self.search_edit, 1)
        layout.addLayout(filter_row)

        filters_row = QHBoxLayout()
        status_label = QLabel(tr("Status", "HistoryWidget"))
        filters_row.addWidget(status_label)
        self.status_filter = QComboBox()
        self.status_filter.addItem(tr("All", "HistoryWidget"), None)
        self.status_filter.addItem(tr("Completed", "HistoryWidget"), "Completed")
        self.status_filter.addItem(tr("Failed", "HistoryWidget"), "Failed")
        self.status_filter.addItem(tr("Canceled", "HistoryWidget"), "Canceled")
        self.status_filter.currentIndexChanged.connect(self._refresh)
        status_label.setBuddy(self.status_filter)
        filters_row.addWidget(self.status_filter)

        site_label = QLabel(tr("Website", "HistoryWidget"))
        filters_row.addWidget(site_label)
        self.site_filter = QComboBox()
        self.site_filter.setMinimumWidth(130)
        self.site_filter.addItem(tr("All", "HistoryWidget"), None)
        self.site_filter.currentIndexChanged.connect(self._refresh)
        site_label.setBuddy(self.site_filter)
        filters_row.addWidget(self.site_filter)
        filters_row.addStretch(1)
        layout.addLayout(filters_row)

        library_row = QHBoxLayout()
        self.kind_filter = QComboBox()
        self.kind_filter.setAccessibleName(tr("Type", "HistoryWidget"))
        self.kind_filter.addItem(tr("Any type", "HistoryWidget"), None)
        self.kind_filter.addItem(tr("Video", "HistoryWidget"), "video")
        self.kind_filter.addItem(tr("Audio", "HistoryWidget"), "audio")
        self.kind_filter.addItem(tr("Other", "HistoryWidget"), "other")
        self.date_filter = QComboBox()
        self.date_filter.setAccessibleName(tr("Date", "HistoryWidget"))
        self.date_filter.addItem(tr("Any date", "HistoryWidget"), 0)
        for label, days in ((tr("Today", "HistoryWidget"), 1), (tr("Last 7 days", "HistoryWidget"), 7),
                            (tr("Last 30 days", "HistoryWidget"), 30), (tr("Last year", "HistoryWidget"), 365)):
            self.date_filter.addItem(label, days)
        self.length_filter = QComboBox()
        self.length_filter.setAccessibleName(tr("Length", "HistoryWidget"))
        self.length_filter.addItem(tr("Any length", "HistoryWidget"), None)
        self.length_filter.addItem(tr("Under 10 min", "HistoryWidget"), "short")
        self.length_filter.addItem(tr("10 to 60 min", "HistoryWidget"), "medium")
        self.length_filter.addItem(tr("Over 1 hour", "HistoryWidget"), "long")
        self.length_filter.setToolTip(tr("Length is filled in as the library scans your files.", "HistoryWidget"))
        self.tag_filter = QComboBox()
        self.tag_filter.setAccessibleName(tr("Tag", "HistoryWidget"))
        self.tag_filter.setMinimumWidth(110)
        self.tag_filter.addItem(tr("Any tag", "HistoryWidget"), None)
        self.favorites_btn = QToolButton()
        self.favorites_btn.setText(tr("Favourites", "HistoryWidget"))
        self.favorites_btn.setIcon(ui_kit.themed_icon("star", "fg", 16))
        self.favorites_btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.favorites_btn.setCheckable(True)
        self.watch_later_btn = QToolButton()
        self.watch_later_btn.setText(tr("Watch later", "HistoryWidget"))
        self.watch_later_btn.setIcon(ui_kit.themed_icon("bookmark", "fg", 16))
        self.watch_later_btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.watch_later_btn.setCheckable(True)
        for widget in (self.kind_filter, self.date_filter, self.length_filter, self.tag_filter):
            widget.currentIndexChanged.connect(self._refresh)
            library_row.addWidget(widget)
        for button in (self.favorites_btn, self.watch_later_btn):
            button.toggled.connect(lambda _c: self._refresh())
            library_row.addWidget(button)
        self.saved_btn = QToolButton()
        self.saved_btn.setText(tr("Saved searches", "HistoryWidget"))
        self.saved_btn.setPopupMode(QToolButton.InstantPopup)
        self.saved_btn.setAccessibleName(tr("Saved searches", "HistoryWidget"))
        self.saved_menu = QMenu(self.saved_btn)
        self.saved_menu.aboutToShow.connect(self._fill_saved_menu)
        self.saved_btn.setMenu(self.saved_menu)
        self._saved_path = None                              # tests point this at a temporary file
        library_row.addWidget(self.saved_btn)
        library_row.addStretch(1)
        layout.addLayout(library_row)

        # -- Content stack: empty / cards / tree -------------------------
        self.content_stack = QStackedWidget()

        self.empty_state = ui_kit.EmptyState(
            "history",
            tr("No downloads yet", "HistoryWidget"),
            tr("Completed and failed downloads will appear here.", "HistoryWidget"),
            tr("Clear filters", "HistoryWidget"),
            self._clear_filters,
        )
        self.empty_state.action_button.setVisible(False)
        self.empty_title = self.empty_state.title_label
        self.empty_description = self.empty_state.hint_label
        self.clear_filters_button = self.empty_state.action_button

        self.cards_scroll = QScrollArea()
        self.cards_scroll.setObjectName("historyCardsScroll")
        self.cards_scroll.setWidgetResizable(True)
        self.cards_scroll.setFrameShape(QScrollArea.NoFrame)
        self._cards_host = QWidget()
        self.cards_scroll.setWidget(self._cards_host)
        self._cards_layout = QVBoxLayout(self._cards_host)
        self._cards_layout.setContentsMargins(2, 2, 2, 2)
        self._cards_layout.setSpacing(8)
        self._cards_layout.addStretch(1)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(8)
        # L13b: header labels must go through tr() so a language change
        # after startup (or a loaded .qm translator) updates them.
        # Hardcoded English was frozen at widget-build time and never
        # re-translated.
        self.tree.setHeaderLabels([
            tr("Title", "HistoryWidget"), tr("Website", "HistoryWidget"),
            tr("Date/Time", "HistoryWidget"), tr("Size", "HistoryWidget"),
            tr("Format", "HistoryWidget"), tr("Status", "HistoryWidget"),
            tr("Verified", "HistoryWidget"), tr("Location", "HistoryWidget"),
        ])
        self.tree.setColumnWidth(0, 220)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setUniformRowHeights(True)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_context_menu)
        self.tree.itemDoubleClicked.connect(self._on_double_click)
        self.tree.itemSelectionChanged.connect(self._on_tree_selection_changed)

        self.grid = QListWidget()
        self.grid.setViewMode(QListView.IconMode)
        self.grid.setResizeMode(QListView.Adjust)
        self.grid.setMovement(QListView.Static)
        self.grid.setWrapping(True)
        self.grid.setWordWrap(True)
        self.grid.setUniformItemSizes(True)
        self.grid.setIconSize(self.GRID_ICON)
        self.grid.setGridSize(QSize(self.GRID_ICON.width() + 24, self.GRID_ICON.height() + 64))
        self.grid.setSpacing(6)
        self.grid.setSelectionMode(QAbstractItemView.SingleSelection)
        self.grid.setContextMenuPolicy(Qt.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._show_grid_menu)
        self.grid.itemDoubleClicked.connect(self._on_grid_double_click)
        self.grid.itemSelectionChanged.connect(self._on_grid_selection_changed)
        self._thumb_pending: list = []
        self._thumb_active = 0
        self._thumb_requested: set = set()
        self._placeholder_icon = None

        self.content_stack.addWidget(self.empty_state)
        self.content_stack.addWidget(self.cards_scroll)
        self.content_stack.addWidget(self.tree)
        self.content_stack.addWidget(self.grid)
        layout.addWidget(self.content_stack, 1)

        # Debounce the search field. Every keystroke used to fire
        # _refresh, which destroys and recreates every HistoryCard
        # (up to 1000 of them) and rebuilds the whole tree - visibly
        # laggy at any history size where you'd bother typing a search
        # in the first place. The status and site dropdowns don't need
        # this: they change on a discrete click, not per keystroke.
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.timeout.connect(self._refresh)

        # L17: debounce persistence. add_entry used to write the whole
        # history file (atomic write = 2 fsyncs) on every completion.
        # A 20-item burst meant 40 fsyncs in quick succession, and a
        # "paste and go" playlist finishing all at once froze the UI
        # for a second or more. A 500 ms coalesce window brings a
        # 300-video playlist down to one write at the end of the
        # burst. The window is short enough that a normal single
        # completion still hits disk before the user can react.
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(500)
        self._save_timer.timeout.connect(self._flush_save)
    # ------------------------------------------------------------------
    # View switching
    # ------------------------------------------------------------------

    def _switch_view(self, mode: str) -> None:
        if mode == self._view_mode:
            return
        self._view_mode = mode
        self.cards_view_btn.setChecked(mode == self.VIEW_CARDS)
        self.table_view_btn.setChecked(mode == self.VIEW_TABLE)
        self.grid_view_btn.setChecked(mode == self.VIEW_GRID)
        if mode == self.VIEW_GRID:
            self._populate_grid(self._visible_rows())
        elif mode == self.VIEW_CARDS:
            # Copy any tree selection across so the same entry stays
            # highlighted after switching.
            selected = self._selected_entries()
            if selected and self._selected_entry_id is None:
                self._set_selected_entry(selected[0].get("id"))
        else:
            # Sync tree selection from card selection.
            if self._selected_entry_id:
                for i in range(self.tree.topLevelItemCount()):
                    item = self.tree.topLevelItem(i)
                    if item.data(0, Qt.UserRole) == self._selected_entry_id:
                        self.tree.setCurrentItem(item)
                        break
        self._refresh_content_state()

    # ------------------------------------------------------------------
    # Data
    # ------------------------------------------------------------------

    def add_entry(self, entry_partial: dict) -> None:
        entry = dict(entry_partial)
        entry["id"] = uuid.uuid4().hex[:12]
        entry["date"] = time.strftime("%Y-%m-%d %H:%M")
        from core.media import seed_verification_history
        seed_verification_history(entry)
        self.history.append(entry)
        # L17: coalesce the save. _refresh stays synchronous so the
        # new card appears immediately; only the disk write is
        # deferred. main.closeEvent calls flush_pending_save() so a
        # clean shutdown always persists the last burst.
        self._save_timer.start()
        self._refresh()

    def _flush_save(self) -> None:
        """L17: actually write the history file. Called from the
        debounce timer and from flush_pending_save()."""
        if not save_history(self.history):
            QMessageBox.warning(
                self, tr("Save History", "HistoryWidget"),
                tr(
                    "Could not save the download history to disk "
                    "(disk full, permissions, or similar). Recent "
                    "entries may not survive the next launch.",
                    "HistoryWidget",
                ),
            )

    def flush_pending_save(self) -> None:
        """L17: force a save if a debounced one is still pending. Called
        from main.closeEvent so a clean shutdown always persists the
        last burst; the atomic write the debounce uses means a crash
        just leaves the previous version intact."""
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._flush_save()

    def save_now(self) -> None:
        """Item 44: force an immediate save and a UI refresh.

        Used by the StorageCleanupDialog after it mutates history
        entries in place (deleting files, clearing file_path) so the
        change is persisted now and the "Verified" chip / tree row
        update to reflect the deleted file, without waiting for the
        500ms debounce and without needing the widget to know who
        touched its list."""
        self._save_timer.stop()
        self._flush_save()
        self._refresh()

    def url_in_history(self, url: str) -> bool:
        from core.utils import normalize_url
        normalized = normalize_url(url)
        return any(normalize_url(h.get("url", "")) == normalized for h in self.history if h.get("url"))

    def _visible_rows(self) -> List[dict]:
        return library.filter_entries(
            self.history,
            query=self.search_edit.text(),
            status=self.status_filter.currentData(),
            site=self.site_filter.currentData(),
            kind=self.kind_filter.currentData(),
            days=self.date_filter.currentData() or 0,
            length=self.length_filter.currentData(),
            tag=self.tag_filter.currentData(),
            favorites_only=self.favorites_btn.isChecked(),
            watch_later_only=self.watch_later_btn.isChecked(),
        )

    def _refresh(self) -> None:
        # Rebuild the site filter without dropping the user's choice.
        sites = sorted({str(e.get("website") or "Unknown") for e in self.history})
        current_site = self.site_filter.currentData()
        self.site_filter.blockSignals(True)
        self.site_filter.clear()
        self.site_filter.addItem(tr("All", "HistoryWidget"), None)
        for site in sites:
            self.site_filter.addItem(site, site)
        restore_index = self.site_filter.findData(current_site)
        self.site_filter.setCurrentIndex(restore_index if restore_index >= 0 else 0)
        self.site_filter.blockSignals(False)

        current_tag = self.tag_filter.currentData()
        self.tag_filter.blockSignals(True)
        self.tag_filter.clear()
        self.tag_filter.addItem(tr("Any tag", "HistoryWidget"), None)
        for tag, count in library.all_tags(self.history):
            self.tag_filter.addItem(f"{tag} ({count})", tag)
        tag_index = self.tag_filter.findData(current_tag)
        self.tag_filter.setCurrentIndex(tag_index if tag_index >= 0 else 0)
        self.tag_filter.blockSignals(False)

        # Compute the filtered list once and hand it to every consumer.
        # The old code recomputed it inside _refresh_content_state,
        # which - combined with the search box firing _refresh on
        # every keystroke - meant three full filter passes over the
        # history per keystroke. One pass per refresh is enough; the
        # list can't change between the calls in the same method.
        rows = self._visible_rows()
        self._populate_tree(rows)
        self._rebuild_cards(rows)
        if self._view_mode == self.VIEW_GRID:
            self._populate_grid(rows)
        self._refresh_content_state(rows)

        total = len(self.history)
        shown = len(rows)
        self.count_label.setText(
            tr("{count} items", "HistoryWidget").format(count=total) if shown == total
            else tr("{shown} of {total}", "HistoryWidget").format(shown=shown, total=total)
        )

    def _refresh_content_state(self, rows: Optional[List[dict]] = None) -> None:
        """Switch the content stack between empty / cards / tree.

        `rows` is an optional pre-filtered result from _refresh; when
        omitted (the _switch_view call path, which doesn't have a
        freshly-computed list), it's recomputed here. Making the
        parameter optional rather than required keeps that other
        caller working unchanged."""
        if rows is None:
            rows = self._visible_rows()
        has_rows = bool(rows)
        if has_rows:
            if self._view_mode == self.VIEW_CARDS:
                self.content_stack.setCurrentWidget(self.cards_scroll)
            elif self._view_mode == self.VIEW_GRID:
                self.content_stack.setCurrentWidget(self.grid)
            else:
                self.content_stack.setCurrentWidget(self.tree)
            return
        # Empty (either nothing at all, or a filter that hides everything).
        self.content_stack.setCurrentWidget(self.empty_state)
        if self.history:
            self.empty_title.setText(tr("No matching downloads", "HistoryWidget"))
            self.empty_description.setText(
                tr("Try changing your search or filters.", "HistoryWidget")
            )
            self.clear_filters_button.setVisible(True)
        else:
            self.empty_title.setText(tr("No downloads yet", "HistoryWidget"))
            self.empty_description.setText(
                tr("Completed and failed downloads will appear here.", "HistoryWidget")
            )
            self.clear_filters_button.setVisible(False)

    def _populate_tree(self, rows: List[dict]) -> None:
        self.tree.clear()
        palette = ui_kit.palette()
        for entry in rows:
            status = entry.get("status", "")
            status_text = _entry_status_display(entry)
            if status == "Completed":
                status_text = "\u2713 " + status_text
                status_color = palette["success"]
            elif status == "Failed":
                status_text = "\u26a0 " + status_text
                status_color = palette["danger"]
            elif status == "Canceled":
                status_text = "\u2715 " + status_text
                status_color = palette["warning"]
            else:
                status_color = palette["muted"]
            verified_text, verified_color = _verification_display(
                entry, entry.get("id") in self._reverifying_ids,
            )
            from core.utils import format_date_localized
            item = QTreeWidgetItem([
                str(entry.get("title", "Unknown"))[:50],
                str(entry.get("website") or "Unknown"),
                format_date_localized(entry.get("date", "")),
                str(entry.get("size") or "Unknown"),
                str(entry.get("format") or "Unknown"),
                status_text,
                verified_text,
                str(entry.get("folder") or "Unknown")[:40],
            ])
            item.setSizeHint(0, QSize(0, 40))
            item.setForeground(5, QColor(status_color))
            font = item.font(5)
            font.setWeight(QFont.DemiBold)
            item.setFont(5, font)
            item.setToolTip(0, str(entry.get("url") or ""))
            item.setForeground(6, QColor(verified_color))
            verified_tip = entry.get("verification_error") or entry.get("file_sha256") or ""
            if entry.get("verification_checked_at"):
                verified_tip = (tr("Last checked {when}", "HistoryWidget").format(when=entry["verification_checked_at"])
                                + ("\n" + verified_tip if verified_tip else ""))
            item.setToolTip(6, verified_tip)
            item.setToolTip(7, str(entry.get("folder") or ""))
            item.setData(0, Qt.UserRole, entry.get("id", ""))
            self.tree.addTopLevelItem(item)

    def _rebuild_cards(self, rows: List[dict]) -> None:
        # Remove existing cards.
        for card in list(self._cards.values()):
            self._cards_layout.removeWidget(card)
            card.deleteLater()
        self._cards.clear()

        for entry in rows:
            entry_id = entry.get("id", "")
            card = HistoryCard(entry_id)
            card.update_from_entry(entry)
            card.clicked.connect(self._on_card_clicked)
            card.double_clicked.connect(self._on_card_double_clicked)
            card.redownload_clicked.connect(self._on_card_redownload)
            card.menu_requested.connect(self._on_card_menu_requested)
            card.action_clicked.connect(self._on_card_action)
            if entry_id == self._selected_entry_id:
                card.set_selected(True)
            self._cards[entry_id] = card
            self._cards_layout.insertWidget(self._cards_layout.count() - 1, card)

    def current_search(self, name: str = "") -> dict:
        return {"name": name, "query": self.search_edit.text(), "status": self.status_filter.currentData(),
                "site": self.site_filter.currentData(), "kind": self.kind_filter.currentData(),
                "days": self.date_filter.currentData() or 0, "length": self.length_filter.currentData(),
                "tag": self.tag_filter.currentData(), "favorites": self.favorites_btn.isChecked(),
                "watch_later": self.watch_later_btn.isChecked()}

    def apply_search(self, search: dict) -> None:
        """Set every History filter from a saved search (a site or tag that no longer exists is ignored)."""
        self.search_edit.blockSignals(True)
        self.search_edit.setText(str(search.get("query") or ""))
        self.search_edit.blockSignals(False)
        wanted = {self.status_filter: search.get("status") or None, self.site_filter: search.get("site") or None,
                  self.kind_filter: search.get("kind") or None, self.date_filter: int(search.get("days") or 0),
                  self.length_filter: search.get("length") or None, self.tag_filter: search.get("tag") or None}
        for combo, value in wanted.items():
            combo.blockSignals(True)
            index = combo.findData(value)
            combo.setCurrentIndex(index if index >= 0 else 0)
            combo.blockSignals(False)
        for button, key in ((self.favorites_btn, "favorites"), (self.watch_later_btn, "watch_later")):
            button.blockSignals(True)
            button.setChecked(bool(search.get(key)))
            button.blockSignals(False)
        self._refresh()

    def _fill_saved_menu(self) -> None:
        menu = self.saved_menu
        menu.clear()
        menu.addAction(tr("Save the current filters...", "HistoryWidget"), self._save_current_search)
        searches = library.load_saved_searches(self._saved_path)
        if searches:
            menu.addSeparator()
            for search in searches:
                menu.addAction(search["name"], lambda _=False, s=search: self.apply_search(s))
            remove = menu.addMenu(tr("Delete a saved search", "HistoryWidget"))
            for search in searches:
                remove.addAction(search["name"], lambda _=False, n=search["name"]: self._delete_saved_search(n))

    def _save_current_search(self, name: Optional[str] = None) -> None:
        if not name:
            name, accepted = QInputDialog.getText(self, tr("Save search", "HistoryWidget"),
                                                  tr("Name for these filters:", "HistoryWidget"))
            if not accepted:
                return
        if not str(name).strip():
            return
        library.save_saved_searches(
            library.upsert_saved_search(library.load_saved_searches(self._saved_path), self.current_search(str(name).strip())),
            self._saved_path)

    def _delete_saved_search(self, name: str) -> None:
        library.save_saved_searches([s for s in library.load_saved_searches(self._saved_path) if s["name"] != name],
                                    self._saved_path)

    def _clear_filters(self) -> None:
        self.search_edit.clear()
        self.status_filter.setCurrentIndex(0)
        self.site_filter.setCurrentIndex(0)
        for combo in (self.kind_filter, self.date_filter, self.length_filter, self.tag_filter):
            combo.blockSignals(True)
            combo.setCurrentIndex(0)
            combo.blockSignals(False)
        for button in (self.favorites_btn, self.watch_later_btn):
            button.blockSignals(True)
            button.setChecked(False)
            button.blockSignals(False)
        self._refresh()

    # ------------------------------------------------------------------
    # Selection helpers
    # ------------------------------------------------------------------

    def _entry_for_item(self, item: QTreeWidgetItem) -> Optional[dict]:
        entry_id = item.data(0, Qt.UserRole)
        return next((h for h in self.history if h.get("id") == entry_id), None)

    def _entry_by_id(self, entry_id: str) -> Optional[dict]:
        return next((h for h in self.history if h.get("id") == entry_id), None)

    def _set_selected_entry(self, entry_id: Optional[str]) -> None:
        self._selected_entry_id = entry_id
        for eid, card in self._cards.items():
            card.set_selected(eid == entry_id)

    def _selected_entries(self) -> List[dict]:
        if self._view_mode == self.VIEW_GRID:
            return [e for e in (self._entry_by_id(i.data(Qt.UserRole)) for i in self.grid.selectedItems()) if e]
        if self._view_mode == self.VIEW_CARDS:
            if not self._selected_entry_id:
                return []
            entry = self._entry_by_id(self._selected_entry_id)
            return [entry] if entry else []
        out = []
        for item in self.tree.selectedItems():
            entry = self._entry_for_item(item)
            if entry:
                out.append(entry)
        return out

    def _on_card_clicked(self, entry_id: str) -> None:
        self._set_selected_entry(entry_id)

    def _on_card_double_clicked(self, entry_id: str) -> None:
        entry = self._entry_by_id(entry_id)
        if not entry:
            return
        if entry.get("file_path") and os.path.isfile(entry["file_path"]):
            self._play_entry(entry)
        elif entry.get("folder") and os.path.isdir(entry["folder"]):
            open_folder(entry["folder"])

    def _on_card_redownload(self, entry_id: str) -> None:
        entry = self._entry_by_id(entry_id)
        if entry and entry.get("url"):
            self.redownload_requested.emit([entry["url"]])

    def _on_card_menu_requested(self, entry_id: str, global_pos: QPoint) -> None:
        entry = self._entry_by_id(entry_id)
        if entry is None:
            return
        self._set_selected_entry(entry_id)
        self._build_entry_menu(entry).exec(global_pos)

    def _on_tree_selection_changed(self) -> None:
        # Keep card selection in sync when the tree's selection changes.
        selected = self.tree.selectedItems()
        if selected:
            entry = self._entry_for_item(selected[0])
            if entry:
                self._set_selected_entry(entry.get("id"))

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _redownload_selected(self) -> None:
        entries = self._selected_entries()
        urls = [e["url"] for e in entries if e.get("url")]
        if not urls:
            QMessageBox.information(self, tr("Download Selected", "HistoryWidget"), tr("Select one or more history entries first.", "HistoryWidget"))
            return
        self.redownload_requested.emit(urls)

    def _copy_selected_url(self) -> None:
        entries = self._selected_entries()
        if not entries or not entries[0].get("url"):
            QMessageBox.information(self, tr("Copy URL", "HistoryWidget"), tr("Select a history entry first.", "HistoryWidget"))
            return
        QApplication.clipboard().setText(entries[0]["url"])

    def _export_csv(self) -> None:
        rows = self._visible_rows()
        if not rows:
            QMessageBox.information(self, tr("Export history", "HistoryWidget"), tr("There is nothing to export.", "HistoryWidget"))
            return
        path, _ = QFileDialog.getSaveFileName(self, tr("Export history", "HistoryWidget"), "download_history.csv", "CSV (*.csv)")
        if not path:
            return
        fields = ["date", "title", "website", "size", "format", "status", "folder", "url"]
        try:
            # L15: Excel on Windows defaults to the ANSI code page for
            # CSV unless the file starts with a UTF-8 BOM. Without the
            # BOM, Urdu/Arabic/accented titles come out as mojibake
            # ("Ä€" for "آ"). utf-8-sig writes the 3-byte BOM; Excel
            # (and LibreOffice) then decode the rest as UTF-8. Every
            # other reader (Python csv, pandas) handles the BOM
            # transparently.
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
                writer.writeheader()
                for entry in rows:
                    writer.writerow({k: _csv_safe_cell(entry.get(k, "")) for k in fields})
        except OSError as e:
            QMessageBox.critical(self, tr("Export history", "HistoryWidget"), str(e))

    def _clear_history(self) -> None:
        reply = QMessageBox.question(self, tr("Clear History", "HistoryWidget"), tr("Delete all download history?", "HistoryWidget"))
        if reply == QMessageBox.Yes:
            removed = self.history
            self.history = []
            if removed:
                self.history_cleared.emit(list(removed))
            if not save_history(self.history):
                QMessageBox.warning(
                    self, tr("Clear History", "HistoryWidget"),
                    tr(
                        "History was cleared in the app, but saving that change to disk failed "
                        "(disk full, permissions, or similar) - it may reappear next launch.",
                        "HistoryWidget",
                    ),
                )
            self._selected_entry_id = None
            self._refresh()

    def relocate_file(self, old_path: str, new_path: str) -> None:
        """A post-download rule moved or converted a finished file: point
        its history entries at the new location. The stored hash described
        the old bytes, so it is cleared rather than left to mismatch."""
        changed = False
        for entry in self.history:
            if entry.get("file_path") != old_path:
                continue
            entry["file_path"] = new_path
            entry["folder"] = os.path.dirname(new_path)
            entry["format"] = (os.path.splitext(new_path)[1].lstrip(".") or entry.get("format", "")).upper()
            try:
                entry["size"] = format_size(os.path.getsize(new_path))
            except OSError:
                pass
            entry["file_sha256"] = None
            entry["verification_status"] = "unavailable"
            entry["verification_error"] = None
            changed = True
        if changed:
            self._save_timer.start()
            self._refresh()

    def restore_history(self, entries: list) -> None:
        """Undo for "Clear history": put ``entries`` back. Entries added
        since the clear are kept (newest first), ids stay unique."""
        existing_ids = {e.get("id") for e in self.history}
        restored = [e for e in entries if e.get("id") not in existing_ids]
        self.history = list(self.history) + restored
        save_history(self.history)
        self._refresh()

    def _verify_files(self) -> None:
        checked = 0
        missing_ids = []
        missing_titles = []
        for entry in self.history:
            if entry.get("status") != "Completed":
                continue
            file_path = entry.get("file_path")
            if not file_path:
                continue
            checked += 1
            if not Path(file_path).exists():
                missing_ids.append(entry.get("id"))
                missing_titles.append(entry.get("title", "Unknown"))
        if not checked:
            QMessageBox.information(self, tr("Verify files", "HistoryWidget"), tr("No completed downloads with a recorded file path to check.", "HistoryWidget"))
            return
        if missing_ids:
            missing = len(missing_ids)
            preview = "\n".join(f"  \u2022 {t}" for t in missing_titles[:10])
            more = f"\n  \u2026 and {missing - 10} more" if missing > 10 else ""

            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning)
            box.setTextFormat(Qt.PlainText)
            box.setWindowTitle(tr("Verify files", "HistoryWidget"))
            box.setText(
                tr("{missing} of {checked} completed files are missing from disk:", "HistoryWidget")
                .format(missing=missing, checked=checked) + f"\n\n{preview}{more}"
            )
            redownload_btn = box.addButton(tr("Re-download missing", "HistoryWidget"), QMessageBox.AcceptRole)
            remove_btn = box.addButton(tr("Remove missing entries", "HistoryWidget"), QMessageBox.DestructiveRole)
            box.addButton(QMessageBox.Ok)
            box.exec()
            clicked = box.clickedButton()
            if clicked is redownload_btn:
                urls = [
                    h["url"] for h in self.history
                    if h.get("id") in set(missing_ids) and h.get("url")
                ]
                self._remove_entries(missing_ids)
                if urls:
                    self.redownload_requested.emit(urls)
            elif clicked is remove_btn:
                self._remove_entries(missing_ids)
        else:
            QMessageBox.information(self, tr("Verify files", "HistoryWidget"), tr("All {checked} completed files are still on disk.", "HistoryWidget").format(checked=checked))

    def _reverify_entries(self, entries: list) -> None:
        """Core reverify flow, callable from _reverify_selected (which
        uses whatever the user selected) and from a card's menu (which
        passes a specific entry)."""
        title = tr("Re-verify selected", "HistoryWidget")
        entries = [e for e in entries if e.get("status") == "Completed"]
        if not entries:
            QMessageBox.information(self, title, tr("Select one or more completed downloads first.", "HistoryWidget"))
            return
        runnable = [e for e in entries if e.get("file_path") and os.path.isfile(e["file_path"])]
        missing = len(entries) - len(runnable)
        if not runnable:
            QMessageBox.warning(self, title, tr("None of the selected files could be found on disk.", "HistoryWidget"))
            return
        if self._reverifying_ids:
            QMessageBox.information(self, title, tr("A verification run is already in progress.", "HistoryWidget"))
            return
        ids = [e["id"] for e in runnable]
        self._reverifying_ids = set(ids)
        self._refresh()
        try:
            run_in_background(
                _reverify_paths, [e["file_path"] for e in runnable],
                on_done=lambda results, ids=ids, missing=missing: self._on_reverified(ids, results, missing),
                on_error=lambda message: self._on_reverify_failed(message),
                pool=heavy_pool,
            )
        except Exception as error:  # noqa: BLE001
            # V7: a launch failure must not leave "Verifying..." stuck.
            self._on_reverify_failed(str(error))

    def _reverify_selected(self) -> None:
        self._reverify_entries(self._selected_entries())

    def _on_reverified(self, ids: list, results: list, missing: int) -> None:
        from core.media import apply_verification_result
        counts = {"passed": 0, "failed": 0, "unavailable": 0}
        changed = 0
        by_id = {e.get("id"): e for e in self.history}
        for entry_id, result in zip(ids, results):
            entry = by_id.get(entry_id)
            if entry is None:
                continue
            record = apply_verification_result(entry, result)
            counts[record["status"]] = counts.get(record["status"], 0) + 1
            changed += 1 if record["changed"] else 0
        self._reverifying_ids = set()
        if not save_history(self.history):
            QMessageBox.warning(
                self, tr("Re-verify selected", "HistoryWidget"),
                tr("Results were updated in the app but could not be saved to disk.", "HistoryWidget"),
            )
        self._refresh()
        lines = [tr("{passed} passed, {failed} failed, {unavailable} could not run.", "HistoryWidget").format(**counts)]
        if changed:
            lines.append(tr("{count} file(s) changed since their previous check.", "HistoryWidget").format(count=changed))
        if missing:
            lines.append(tr("{count} selected file(s) were missing from disk and skipped.", "HistoryWidget").format(count=missing))
        box = QMessageBox.Warning if counts["failed"] or changed else QMessageBox.Information
        QMessageBox(box, tr("Re-verify selected", "HistoryWidget"), "\n".join(lines), QMessageBox.Ok, self).exec()

    def _on_reverify_failed(self, message: str) -> None:
        self._reverifying_ids = set()
        self._refresh()
        QMessageBox.critical(self, tr("Re-verify selected", "HistoryWidget"), message)

    def _show_verification_history(self) -> None:
        entries = self._selected_entries()
        if not entries:
            QMessageBox.information(
                self, tr("Verification history", "HistoryWidget"),
                tr("Select a history entry first.", "HistoryWidget"),
            )
            return
        VerificationHistoryDialog(entries[0], self).exec()

    def _export_verification_report(self) -> None:
        from core.media import export_verification_report
        title = tr("Export verification report", "HistoryWidget")
        entries = self._selected_entries() or self._visible_rows()
        entries = [e for e in entries if e.get("status") == "Completed"]
        if not entries:
            QMessageBox.information(self, title, tr("There are no completed downloads to report on.", "HistoryWidget"))
            return
        path, chosen_filter = QFileDialog.getSaveFileName(
            self, title, "verification_report.csv",
            "CSV (*.csv);;JSON (*.json);;Text (*.txt)",
        )
        if not path:
            return
        if not Path(path).suffix:
            path += ".json" if "json" in chosen_filter.lower() else ".txt" if "txt" in chosen_filter.lower() else ".csv"
        try:
            export_verification_report(entries, path)
        except OSError as e:
            QMessageBox.critical(self, title, str(e))
            return
        QMessageBox.information(
            self, title,
            tr("Saved a report for {count} file(s) to {path}.", "HistoryWidget").format(count=len(entries), path=path),
        )

    def _remove_entries(self, entry_ids: list) -> None:
        ids = set(entry_ids)
        if not ids:
            return
        self.history = [h for h in self.history if h.get("id") not in ids]
        if not save_history(self.history):
            QMessageBox.warning(
                self, tr("Remove from History", "HistoryWidget"),
                tr(
                    "The entries were removed in the app, but saving that change to disk "
                    "failed (disk full, permissions, or similar) - they may reappear next launch.",
                    "HistoryWidget",
                ),
            )
        if self._selected_entry_id in ids:
            self._selected_entry_id = None
        self._refresh()

    # ------------------------------------------------------------------
    # Menus
    # ------------------------------------------------------------------

    def _build_entry_menu(self, entry: dict) -> QMenu:
        menu = QMenu(self)
        file_path = entry.get("file_path")
        folder = entry.get("folder")

        if file_path and os.path.isfile(file_path):
            # 2.5: label "Play" for audio/video so the intent is
            # obvious; "Open File" for anything else (PDF, image,
            # text). Both route through open_file's default-handler
            # path with its extension allow-list.
            _ext = Path(file_path).suffix.lower()
            _is_media = (
                _ext in _VIDEO_EXTS or _ext in _AUDIO_EXTS
            )
            _label = tr("Play", "HistoryWidget") if _is_media else tr("Open File", "HistoryWidget")
            menu.addAction(_label, lambda e=entry: self._play_entry(e))
            if _is_media and library_dialogs.preview_available():
                menu.addAction(tr("Preview here", "HistoryWidget"), lambda e=entry: self._preview_entry(e))
        if folder and os.path.isdir(folder):
            menu.addAction(tr("Open Folder", "HistoryWidget"), lambda p=folder: open_folder(p))
        if file_path:
            menu.addAction(tr("Copy File Path", "HistoryWidget"),
                           lambda p=file_path: QApplication.clipboard().setText(p))
        menu.addAction(tr("Copy URL", "HistoryWidget"),
                       lambda u=entry.get("url", ""): QApplication.clipboard().setText(u))

        menu.addSeparator()
        menu.addAction(
            tr("Remove from favourites", "HistoryWidget") if library.is_favorite(entry)
            else tr("Add to favourites", "HistoryWidget"),
            lambda e=entry: self._toggle_flag(e, "favorite"))
        menu.addAction(
            tr("Remove from Watch later", "HistoryWidget") if library.is_watch_later(entry)
            else tr("Add to Watch later", "HistoryWidget"),
            lambda e=entry: self._toggle_flag(e, "watch_later"))
        menu.addAction(tr("Edit tags...", "HistoryWidget"), lambda e=entry: self._edit_tags(e))

        if entry.get("url"):
            menu.addSeparator()
            menu.addAction(
                tr("Use Previous Settings", "HistoryWidget"),
                lambda e=dict(entry): self.history_action_requested.emit("use_settings", e),
            )
            if entry.get("download_options"):
                menu.addAction(
                    tr("Clone Previous Download", "HistoryWidget"),
                    lambda e=dict(entry): self.history_action_requested.emit("clone", e),
                )
                menu.addAction(
                    tr("Re-download Previous Download", "HistoryWidget"),
                    lambda e=dict(entry): self.history_action_requested.emit("redownload_previous", e),
                )
            menu.addAction(
                tr("Re-download with Current Settings", "HistoryWidget"),
                lambda e=dict(entry): self.history_action_requested.emit("redownload_current", e),
            )

        if entry.get("status") == "Completed":
            menu.addSeparator()
            menu.addAction(
                tr("Re-verify", "HistoryWidget"),
                lambda e=dict(entry): self._reverify_entries([e]),
            )
            menu.addAction(
                tr("Verification history...", "HistoryWidget"),
                lambda e=dict(entry): VerificationHistoryDialog(e, self).exec(),
            )

        menu.addSeparator()
        menu.addAction(
            tr("Remove from History", "HistoryWidget"),
            lambda eid=entry.get("id"): self._remove_entries([eid]),
        )
        return menu

    # ------------------------------------------------------------------
    # Library: quick actions, tags, grid, storage, integrity, import/export
    # ------------------------------------------------------------------

    def _changed(self, rebuild: bool = True) -> None:
        self._save_timer.start()
        if rebuild:
            self._refresh()

    def _on_card_action(self, entry_id: str, action: str) -> None:
        entry = self._entry_by_id(entry_id)
        if entry is None:
            return
        self._set_selected_entry(entry_id)
        path = entry.get("file_path")
        if action == "favorite":
            self._toggle_flag(entry, "favorite")
        elif action == "play":
            self._play_entry(entry)
        elif action == "folder":
            self._show_in_folder(entry)
        elif action == "copy" and path:
            QApplication.clipboard().setText(path)

    def _toggle_flag(self, entry: dict, key: str) -> None:
        if key == "favorite":
            library.set_favorite(entry, not library.is_favorite(entry))
        else:
            library.set_watch_later(entry, not library.is_watch_later(entry))
            if library.is_watch_later(entry):
                library.mark_watched(entry, False)
        self._changed()

    def _edit_tags(self, entry: dict) -> None:
        text, ok = QInputDialog.getText(
            self, tr("Edit tags", "HistoryWidget"),
            tr("Tags, separated by commas:", "HistoryWidget"), text=", ".join(library.entry_tags(entry)))
        if ok:
            library.set_tags(entry, text)
            self._changed()

    def _play_entry(self, entry: dict) -> None:
        path = entry.get("file_path")
        if not path or not os.path.isfile(path):
            QMessageBox.information(self, tr("Play", "HistoryWidget"),
                                    tr("The file is no longer at its saved location.", "HistoryWidget"))
            return
        open_file(path)
        # Playing something takes it off the Watch later list.
        if library.is_watch_later(entry):
            library.set_watch_later(entry, False)
            library.mark_watched(entry, True)
            self._changed()
        elif not entry.get("watched"):
            library.mark_watched(entry, True)
            self._save_timer.start()

    def _preview_entry(self, entry: dict) -> None:
        path = entry.get("file_path")
        if not path or not os.path.isfile(path):
            return
        try:
            dialog = library_dialogs.PreviewDialog(path, str(entry.get("title") or ""), self)
        except Exception:  # noqa: BLE001 - no multimedia backend: use the system player
            self._play_entry(entry)
            return
        dialog.setAttribute(Qt.WA_DeleteOnClose, True)
        dialog.show()
        dialog.player.play()

    def _show_in_folder(self, entry: dict) -> None:
        path = entry.get("file_path")
        folder = str(Path(path).parent) if path else entry.get("folder")
        if folder and os.path.isdir(folder):
            open_folder(folder)

    # ---- grid ("Library" view)
    def _grid_placeholder(self) -> QIcon:
        if self._placeholder_icon is None:
            pixmap = QPixmap(self.GRID_ICON)
            pixmap.fill(QColor(ui_kit.palette().get("surface", "#3a3a3a")))
            self._placeholder_icon = QIcon(pixmap)
        return self._placeholder_icon

    def _populate_grid(self, rows: List[dict]) -> None:
        self.grid.clear()
        selected = self._selected_entry_id
        for entry in rows:
            flags = ("\u2605 " if library.is_favorite(entry) else "") + ("\u2691 " if library.is_watch_later(entry) else "")
            item = QListWidgetItem(self._grid_placeholder(), flags + str(entry.get("title") or "Unknown")[:60])
            item.setData(Qt.UserRole, entry.get("id", ""))
            item.setToolTip("\n".join(x for x in (
                str(entry.get("title") or ""), str(entry.get("website") or ""),
                str(entry.get("date") or ""), str(entry.get("size") or ""),
                " ".join("#" + t for t in library.entry_tags(entry))) if x))
            item.setSizeHint(self.grid.gridSize())
            self.grid.addItem(item)
            if entry.get("id") == selected:
                item.setSelected(True)
            self._queue_thumbnail(entry)
        self._pump_thumbnails()

    def _queue_thumbnail(self, entry: dict) -> None:
        path = entry.get("file_path")
        if not path or entry.get("status") != "Completed":
            return
        key = (entry.get("id"), path)
        if key in self._thumb_requested:
            self._apply_cached_thumbnail(entry)
            return
        self._thumb_requested.add(key)
        self._thumb_pending.append(entry)

    def _apply_cached_thumbnail(self, entry: dict) -> None:
        dest = library_thumbs.thumb_path_for(entry.get("file_path") or "")
        if dest is not None and dest.is_file():
            self._set_grid_icon(entry.get("id"), str(dest))

    def _pump_thumbnails(self) -> None:
        while self._thumb_active < self.MAX_THUMB_JOBS and self._thumb_pending:
            entry = self._thumb_pending.pop(0)
            path = entry.get("file_path")
            if not path or not os.path.isfile(path):
                continue
            self._thumb_active += 1
            run_in_background(
                library_thumbs.ensure_thumbnail, path,
                on_done=lambda result, e=entry: self._on_thumbnail_ready(e, result),
                on_error=lambda _err, e=entry: self._on_thumbnail_ready(e, None),
                pool=heavy_pool,
            )

    def _on_thumbnail_ready(self, entry: dict, result: Optional[dict]) -> None:
        self._thumb_active = max(0, self._thumb_active - 1)
        if result:
            changed = False
            try:
                found = float(result.get("duration") or 0)
            except (TypeError, ValueError):
                found = 0.0
            if found > 0 and math.isfinite(found) and not entry.get("duration"):
                entry["duration"] = found
                changed = True
            if result.get("kind") and entry.get("kind") != result["kind"]:
                entry["kind"] = result["kind"]
                changed = True
            if changed:
                self._save_timer.start()
            if result.get("path"):
                self._set_grid_icon(entry.get("id"), result["path"])
        self._pump_thumbnails()

    def _set_grid_icon(self, entry_id: Optional[str], image_path: str) -> None:
        try:
            for index in range(self.grid.count()):
                item = self.grid.item(index)
                if item.data(Qt.UserRole) == entry_id:
                    pixmap = QPixmap(image_path)
                    if not pixmap.isNull():
                        item.setIcon(QIcon(pixmap.scaled(
                            self.GRID_ICON, Qt.KeepAspectRatio, Qt.SmoothTransformation)))
                    return
        except RuntimeError:
            pass                      # widget closed while a job was running

    def scan_library_facts(self) -> None:
        """Fill in missing length / type for entries that have a file, so the
        length filter works for older history. Runs a few at a time."""
        for entry in self.history:
            if entry.get("status") == "Completed" and entry.get("file_path") and entry.get("duration") is None:
                self._queue_thumbnail(entry)
        self._pump_thumbnails()

    def _show_grid_menu(self, pos) -> None:
        item = self.grid.itemAt(pos)
        if item is None:
            return
        entry = self._entry_by_id(item.data(Qt.UserRole))
        if entry:
            self._set_selected_entry(entry.get("id"))
            self._build_entry_menu(entry).exec(self.grid.viewport().mapToGlobal(pos))

    def _on_grid_double_click(self, item) -> None:
        self._on_card_double_clicked(item.data(Qt.UserRole))

    def _on_grid_selection_changed(self) -> None:
        items = self.grid.selectedItems()
        if items:
            self._selected_entry_id = items[0].data(Qt.UserRole)

    # ---- storage dashboard and integrity check
    def _show_storage(self) -> None:
        dialog = library_dialogs.StorageDashboardDialog(self.history, self)
        dialog.files_deleted.connect(self._on_files_deleted)
        dialog.exec()

    def _on_files_deleted(self, paths: list) -> None:
        gone = {os.path.normcase(p) for p in paths}
        for entry in self.history:
            path = entry.get("file_path")
            if path and os.path.normcase(path) in gone:
                entry["file_path"] = None
                entry["verification_status"] = "unavailable"
                entry.pop("file_sha256", None)
        self.save_now()

    def _check_folder(self) -> None:
        folder = ""
        for entry in reversed(self.history):
            if entry.get("folder") and os.path.isdir(entry["folder"]):
                folder = entry["folder"]
                break
        dialog = library_dialogs.FolderIntegrityDialog(folder, self)
        dialog.scan_finished.connect(self._on_folder_scan)
        dialog.exec()

    def _on_folder_scan(self, scan: dict) -> None:
        if library.apply_scan_to_history(self.history, scan):
            self.save_now()

    # ---- export / import
    def _export_json(self) -> None:
        self._export_with(tr("JSON (*.json)", "HistoryWidget"), "download_history.json", library.export_history_json)

    def _export_html(self) -> None:
        self._export_with(tr("HTML (*.html)", "HistoryWidget"), "download_history.html", library.export_history_html)

    def _export_with(self, file_filter: str, default_name: str, writer) -> None:
        rows = self._visible_rows()
        if not rows:
            QMessageBox.information(self, tr("Export history", "HistoryWidget"), tr("There is nothing to export.", "HistoryWidget"))
            return
        path, _ = QFileDialog.getSaveFileName(self, tr("Export history", "HistoryWidget"), default_name, file_filter)
        if not path:
            return
        try:
            count = writer(rows, path)
        except OSError as exc:
            QMessageBox.warning(self, tr("Export history", "HistoryWidget"), str(exc))
            return
        QMessageBox.information(self, tr("Export history", "HistoryWidget"),
                                tr("Exported {n} item(s).", "HistoryWidget").format(n=count))

    def _import_history(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Import history", "HistoryWidget"), "",
            tr("History files (*.json *.csv)", "HistoryWidget"))
        if path:
            self.import_history_file(path)

    def import_history_file(self, path: str) -> int:
        try:
            fresh, skipped = library.import_history(path, self.history)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, tr("Import history", "HistoryWidget"), str(exc))
            return 0
        if fresh:
            self.history = (self.history + fresh)[-library.HISTORY_LIMIT:]
            self._changed()
        QMessageBox.information(
            self, tr("Import history", "HistoryWidget"),
            tr("Added {added} item(s); skipped {skipped} already present or invalid.", "HistoryWidget")
            .format(added=len(fresh), skipped=skipped))
        return len(fresh)

    def _show_context_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is None:
            return
        self.tree.setCurrentItem(item)
        entry = self._entry_for_item(item)
        if not entry:
            return
        self._build_entry_menu(entry).exec(self.tree.viewport().mapToGlobal(pos))

    def _on_double_click(self, item: QTreeWidgetItem, _col: int) -> None:
        entry = self._entry_for_item(item)
        if not entry:
            return
        if entry.get("file_path") and os.path.isfile(entry["file_path"]):
            open_file(entry["file_path"])
        elif entry.get("folder") and os.path.isdir(entry["folder"]):
            open_folder(entry["folder"])

# ============================================================================
# history_card - History entry card: status + verification at a glance.
# ============================================================================

def _status_pill_colors(status: str) -> tuple:
    """(bg, fg) for the status pill and status dot, matched to the
    queue card's left-border colour coding so Completed is always green,
    Failed always red, Canceled always amber, across both themes."""
    dark = ui_kit.current_theme() == "dark"
    if status == "Completed":
        return ("#6DD58C", "#0A2818") if dark else ("#146C2E", "#FFFFFF")
    if status == "Failed":
        return ("#F2B8B5", "#3A0A07") if dark else ("#B3261E", "#FFFFFF")
    if status == "Canceled":
        return ("#F5BD6F", "#3A1F00") if dark else ("#8A5100", "#FFFFFF")
    return ("#CAC4D0", "#1D1B20") if dark else ("#49454F", "#FFFFFF")


def _verification_text_and_color(entry: dict) -> tuple:
    """(text, colour) for the verification chip. Empty text means the
    entry has no verification status recorded, so the chip is hidden."""
    status = entry.get("verification_status")
    dark = ui_kit.current_theme() == "dark"
    if status == "passed":
        return "\u2713 " + tr("Verified", "HistoryWidget"), ("#6DD58C" if dark else "#146C2E")
    if status == "failed":
        return "\u26a0 " + tr("Verification failed", "HistoryWidget"), ("#F2B8B5" if dark else "#B3261E")
    if status == "unavailable":
        return "\u2013 " + tr("Could not verify", "HistoryWidget"), ("#F5BD6F" if dark else "#8A5100")
    if status == "skipped":
        return "\u2013 " + tr("Skipped", "HistoryWidget"), "#CAC4D0" if dark else "#49454F"
    return "", ""


class HistoryCard(QFrame):
    """One history entry as a card.

    Layout: [status dot] [title + status pill + verification chip] [⋯]
                    [website · date · size · format]

    Signals:
      clicked(entry_id)              a click anywhere on the card
      double_clicked(entry_id)       opens the containing folder
      redownload_clicked(entry_id)   the quick "Download again" button
      menu_requested(entry_id, pos)  the ⋯ menu button, with the global
                                     screen position to open the menu at
    """

    clicked = Signal(str)
    double_clicked = Signal(str)
    redownload_clicked = Signal(str)
    menu_requested = Signal(str, QPoint)
    # (entry_id, action) with action one of play / folder / copy / favorite
    action_clicked = Signal(str, str)

    def __init__(self, entry_id: str, parent=None):
        super().__init__(parent)
        self.entry_id = entry_id
        self.setProperty("historyCard", True)
        self.setProperty("selected", False)
        self.setFrameShape(QFrame.NoFrame)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(72)
        # StrongFocus so the card is Tab-reachable and the
        #   QFrame[historyCard="true"]:focus
        # QSS rule renders. Same reasoning as QueueItemCard: the rule
        # existed but was never applied because focus was impossible.
        self.setFocusPolicy(Qt.StrongFocus)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 8, 10)
        layout.setSpacing(14)

        # Small colour-coded dot so status is readable before the pill.
        self.status_dot = QLabel()
        self.status_dot.setFixedSize(12, 12)
        layout.addWidget(self.status_dot, 0, Qt.AlignTop)

        # Middle: title row + meta row.
        middle = QVBoxLayout()
        middle.setContentsMargins(0, 0, 0, 0)
        middle.setSpacing(4)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(8)

        self.title_label = QLabel()
        self.title_label.setTextFormat(Qt.PlainText)
        self.title_label.setProperty("role", "title")
        self.title_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        top_row.addWidget(self.title_label, 1)

        self.status_chip = QLabel()
        self.status_chip.setTextFormat(Qt.PlainText)
        top_row.addWidget(self.status_chip, 0, Qt.AlignTop)

        self.verification_chip = QLabel()
        self.verification_chip.setVisible(False)
        top_row.addWidget(self.verification_chip, 0, Qt.AlignTop)

        middle.addLayout(top_row)

        self.meta_label = QLabel()
        self.meta_label.setTextFormat(Qt.PlainText)
        self.meta_label.setProperty("role", "muted")
        middle.addWidget(self.meta_label)

        layout.addLayout(middle, 1)

        # Quick actions. Play / folder / copy only make sense for a finished
        # download that has a file; they are hidden otherwise.
        self.quick_buttons = {}
        for action, icon, tip in (
            ("favorite", "star", tr("Favourite", "HistoryWidget")),
            ("play", "play", tr("Play", "HistoryWidget")),
            ("folder", "folder-open", tr("Show in folder", "HistoryWidget")),
            ("copy", "copy", tr("Copy path", "HistoryWidget")),
        ):
            button = ui_kit.icon_button(icon, tip)
            button.clicked.connect(lambda _c=False, a=action: self.action_clicked.emit(self.entry_id, a))
            layout.addWidget(button, 0, Qt.AlignTop)
            self.quick_buttons[action] = button

        # Right: download-again + menu.
        self.redownload_btn = ui_kit.icon_button(
            "rotate-ccw", tr("Download again", "HistoryWidget"),
        )
        self.redownload_btn.clicked.connect(
            lambda: self.redownload_clicked.emit(self.entry_id)
        )
        layout.addWidget(self.redownload_btn, 0, Qt.AlignTop)

        self.menu_btn = ui_kit.icon_button("ellipsis", tr("More actions", "HistoryWidget"))
        self.menu_btn.clicked.connect(self._on_menu_clicked)
        layout.addWidget(self.menu_btn, 0, Qt.AlignTop)

        # Remember the last entry we rendered so a theme change can
        # re-run update_from_entry and pick up the new palette. The
        # status pill and verification chip use the current theme's
        # light/dark variants of the success/danger/warning colors,
        # but they're computed once per update_from_entry call - the
        # inline stylesheets set on the labels don't re-evaluate on
        # their own. A bound-method connection is dropped when the
        # widget is destroyed, so no leak and no dangling signal.
        self._last_entry: Optional[dict] = None
        ui_kit.theme_changed().connect(self._on_theme_changed)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def _on_theme_changed(self, _name: str) -> None:
        """Re-render the card's inline stylesheets when the theme flips.

        The status pill and verification chip colors are looked up
        from the palette on every update_from_entry call, but the
        resulting hex strings are baked into per-label stylesheets -
        they don't reference the theme, so the only way to change them
        is to re-run the renderer. Without this, switching to dark
        mode left every existing card with its light-theme colors
        until the user closed and reopened the History page."""
        if self._last_entry is not None:
            self.update_from_entry(self._last_entry)

    def update_from_entry(self, entry: dict) -> None:
        self._last_entry = entry
        status = entry.get("status", "")
        bg, fg = _status_pill_colors(status)

        self.status_dot.setStyleSheet(f"background: {bg}; border-radius: 6px;")

        raw_title = str(entry.get("title") or "Unknown")
        display_title = raw_title if len(raw_title) <= 100 else raw_title[:97] + "\u2026"
        marks = ("\u2605 " if entry.get("favorite") else "") + ("\u2691 " if entry.get("watch_later") else "")
        self.title_label.setText(marks + display_title)
        has_file = status == "Completed" and bool(entry.get("file_path"))
        for action in ("play", "folder", "copy"):
            self.quick_buttons[action].setVisible(has_file)
        self.quick_buttons["favorite"].setToolTip(
            tr("Remove from favourites", "HistoryWidget") if entry.get("favorite")
            else tr("Add to favourites", "HistoryWidget"))
        self.title_label.setToolTip(raw_title)

        # Item 7: same colour-blind-safe rule as the queue card - glyph
        # plus text, not colour alone. Distinct shapes so greyscale
        # printing also works.
        self.status_chip.setText({
            "Completed": "\u2713 " + tr("Completed", "HistoryWidget"),
            "Failed": "\u2717 " + tr("Failed", "HistoryWidget"),
            "Canceled": "\u2715 " + tr("Canceled", "HistoryWidget"),
        }.get(status, status or "?"))
        self.status_chip.setStyleSheet(
            f"background: {bg}; color: {fg}; "
            "border-radius: 10px; padding: 3px 10px; font-weight: 600;"
        )

        vtext, vcolor = _verification_text_and_color(entry)
        if vtext:
            self.verification_chip.setText(vtext)
            self.verification_chip.setStyleSheet(
                f"color: {vcolor}; font-weight: 600; padding: 3px 6px;"
            )
            self.verification_chip.setVisible(True)
        else:
            self.verification_chip.setVisible(False)

        parts = []
        # Item 6: format-fallback warning goes first (most actionable).
        if entry.get("format_warning"):
            parts.append(f"\u26a0 {entry['format_warning']}")
        for key in ("website", "date", "size", "format"):
            value = entry.get(key)
            if value:
                if key == "date":
                    from core.utils import format_date_localized
                    value = format_date_localized(str(value))
                parts.append(str(value))
        from core.services import entry_tags
        tags = entry_tags(entry)
        if tags:
            parts.append(" ".join("#" + t.replace(" ", "_") for t in tags))
        self.meta_label.setText("  \u00b7  ".join(parts))

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", bool(selected))
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------

    def _on_menu_clicked(self) -> None:
        pos = self.menu_btn.mapToGlobal(QPoint(self.menu_btn.width(), self.menu_btn.height()))
        self.menu_requested.emit(self.entry_id, pos)

    def mouseReleaseEvent(self, event) -> None:
        if (event.button() == Qt.LeftButton
                and self.rect().contains(event.position().toPoint())):
            self.clicked.emit(self.entry_id)
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        # Enter/Return/Space activate the card, matching LinkCard,
        # QueueItemCard, and ui_kit.Card. The redownload and menu
        # buttons on the right of the card are themselves focusable,
        # so Tab within the card reaches them; this handler only runs
        # when the card itself is focused.
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit(self.entry_id)
            event.accept()
            return
        super().keyPressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.double_clicked.emit(self.entry_id)
        super().mouseDoubleClickEvent(event)

# ============================================================================
# link_card - One detected-link card: thumbnail + title + meta line + a compact
# ============================================================================

class LinkCard(QFrame):
    """One row in the link-cards list.

    Emits clicked(url) when the user clicks anywhere on the card, and
    change_format_requested(url) when they click the card's own "Change
    format" button. The two signals are deliberately distinct: Qt routes
    a click on a child button to the button, not the card, so the card's
    mouseReleaseEvent never fires for that case - no risk of the format
    button also selecting the card it was already on.
    """

    clicked = Signal(str)
    change_format_requested = Signal(str)
    more_info_requested = Signal(str)
    # (url, action id from core.utils) - a one-click fix for a failed check
    fix_requested = Signal(str, str)

    THUMB_WIDTH = 160
    THUMB_HEIGHT = 90

    def _device_pixel_ratio(self) -> float:
        """DPR the thumbnail should be rendered at.

        Reads the label's own devicePixelRatioF() rather than
        QApplication.primaryScreen()'s - on a multi-monitor setup
        where the card is on a 1x display, primaryScreen() might
        return 2x, and vice versa. The label knows which screen it's
        actually on. If the widget isn't yet parented (or has no
        screen), fall back to 1.0 and let Qt upscale - slightly soft
        rather than the wrong size.

        Extracted as a method (rather than inlined) so tests can
        monkey-patch it to force a specific DPR without needing a
        real 2x display."""
        try:
            dpr = float(self.thumbnail.devicePixelRatioF())
        except AttributeError:
            dpr = float(self.thumbnail.devicePixelRatio())
        return dpr if dpr > 0 else 1.0

    def __init__(self, url: str, parent=None):
        super().__init__(parent)
        self.url = url
        self.setProperty("card", True)
        self.setProperty("interactive", True)
        self.setProperty("selected", False)
        self.setFrameShape(QFrame.NoFrame)
        self.setCursor(Qt.PointingHandCursor)
        # StrongFocus so Tab lands on the card and a click also transfers
        # focus to it. This is what makes the QSS rule
        #   QFrame[card="true"][interactive="true"]:focus
        # actually fire - without it the card was mouse-only and the
        # focus ring never rendered, even though the rule existed.
        self.setFocusPolicy(Qt.StrongFocus)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(14)

        self.thumbnail = QLabel()
        self.thumbnail.setFixedSize(self.THUMB_WIDTH, self.THUMB_HEIGHT)
        self.thumbnail.setProperty("role", "linkThumb")
        self.thumbnail.setAlignment(Qt.AlignCenter)
        self._render_placeholder()
        layout.addWidget(self.thumbnail, 0, Qt.AlignVCenter)

        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(4)

        self.title_label = QLabel(tr("Checking link...", "LinkCard"))
        self.title_label.setTextFormat(Qt.PlainText)
        self.title_label.setProperty("role", "title")
        self.title_label.setWordWrap(True)
        text_column.addWidget(self.title_label)

        self.meta_label = QLabel(url)
        self.meta_label.setTextFormat(Qt.PlainText)
        self.meta_label.setProperty("role", "muted")
        self.meta_label.setWordWrap(True)
        text_column.addWidget(self.meta_label)

        self.format_label = QLabel("")
        self.format_label.setTextFormat(Qt.PlainText)
        self.format_label.setProperty("role", "chip")
        self.format_label.setVisible(False)
        text_column.addWidget(self.format_label, 0, Qt.AlignLeft)

        # C3 (from PART 2): warning chip row. Always constructed, so
        # set_result(..., warnings=...) can just set text + visibility;
        # no lazy widget creation.
        self.warning_label = QLabel("")
        self.warning_label.setTextFormat(Qt.PlainText)
        self.warning_label.setProperty("role", "chip")
        self.warning_label.setWordWrap(True)
        self.warning_label.setVisible(False)
        text_column.addWidget(self.warning_label, 0, Qt.AlignLeft)

        text_column.addStretch(1)
        layout.addLayout(text_column, 1)

        self.fix_btn = QPushButton("")
        self.fix_btn.setVisible(False)
        self._fix_action = ""
        self.fix_btn.clicked.connect(
            lambda: self.fix_requested.emit(self.url, self._fix_action)
        )
        layout.addWidget(self.fix_btn, 0, Qt.AlignVCenter)

        self.more_info_btn = QPushButton(tr("More info", "LinkCard"))
        self.more_info_btn.setProperty("variant", "text")
        self.more_info_btn.setVisible(False)
        self.more_info_btn.clicked.connect(
            lambda: self.more_info_requested.emit(self.url)
        )
        layout.addWidget(self.more_info_btn, 0, Qt.AlignVCenter)

        self.change_btn = QPushButton(tr("Change format", "LinkCard"))
        self.change_btn.setProperty("variant", "text")
        self.change_btn.setVisible(False)
        self.change_btn.clicked.connect(
            lambda: self.change_format_requested.emit(self.url)
        )
        layout.addWidget(self.change_btn, 0, Qt.AlignVCenter)

    # ------------------------------------------------------------------
    # State updates
    # ------------------------------------------------------------------

    def set_selected(self, selected: bool) -> None:
        """Re-polish after setting the property so QSS's
        [selected="true"] rule actually takes effect - setProperty alone
        doesn't trigger a stylesheet re-evaluation."""
        self.setProperty("selected", bool(selected))
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def _start_pulse(self) -> None:
        """Gentle fade on the title while the link is being checked, so a
        slow check reads as "working" rather than frozen. Skipped under
        reduced motion."""
        if motion.reduced() or getattr(self, "_pulse", None) is not None:
            return
        from PySide6.QtWidgets import QGraphicsOpacityEffect
        effect = QGraphicsOpacityEffect(self.title_label)
        self.title_label.setGraphicsEffect(effect)
        pulse = QPropertyAnimation(effect, b"opacity", self)
        pulse.setDuration(1000)
        pulse.setStartValue(1.0)
        pulse.setKeyValueAt(0.5, 0.45)
        pulse.setEndValue(1.0)
        pulse.setLoopCount(-1)
        pulse.start()
        self._pulse = pulse

    def _stop_pulse(self) -> None:
        pulse = getattr(self, "_pulse", None)
        if pulse is None:
            return
        pulse.stop()
        self._pulse = None
        self.title_label.setGraphicsEffect(None)

    def set_checking(self) -> None:
        self._start_pulse()
        self.title_label.setText(tr("Checking link...", "LinkCard"))
        self.meta_label.setText(self.url)
        self.format_label.setVisible(False)
        self.clear_warnings()
        self.change_btn.setVisible(False)
        self.more_info_btn.setVisible(False)
        self._set_fix(None)

    def _set_fix(self, action) -> None:
        """Show (or hide) the one-click fix button. ``action`` is an
        (id, English label) pair from core.utils, or None."""
        if action:
            self._fix_action = action[0]
            self.fix_btn.setText(tr(action[1], "LinkCard"))
            self.fix_btn.setVisible(True)
        else:
            self._fix_action = ""
            self.fix_btn.setVisible(False)

    def set_warnings(self, warnings: list) -> None:
        """Render or refresh the warning chip row (PART 2).

        Uses the self.warning_label created in __init__ - no lazy
        creation, no layout surgery. The label already sits in the
        text column immediately below the format chip, so this is
        purely a text-and-visibility update.
        """
        if not warnings:
            self.clear_warnings()
            return
        self.warning_label.setText("  ·  ".join(warnings))
        self.warning_label.setVisible(True)

    def clear_warnings(self) -> None:
        self.warning_label.setVisible(False)
        self.warning_label.setText("")

    def set_result(self, result: Optional[dict], format_summary: str = "",
                   warnings: Optional[list] = None) -> None:
        """Populates the card from a check_link_status() result.

        `warnings` (PART 2): a list of short warning strings rendered as
        a dedicated chip line — e.g. "Missing FFmpeg", "Format unavailable",
        "Region-blocked source". Empty/None hides the row entirely so the
        card's normal state is unchanged.
        """
        self._stop_pulse()
        if warnings:
            self.set_warnings(warnings)
        else:
            self.clear_warnings()
        if not result or not result.get("valid"):
            message = (result or {}).get("error", "") or tr("Unknown error", "LinkCard")
            info = categorize_error(message)
            title = tr("Could not read this link", "LinkCard")
            if info.get("category") not in ("unknown", None):
                # A specific reason ("Login Required", "Video Unavailable")
                # tells the user more than the generic headline.
                title = translated_error_text(info)[0] or title
            self.title_label.setText(title)
            self.meta_label.setText(message)
            fixes = fix_actions_for(info.get("category"))
            self._set_fix(fixes[0] if fixes else None)
            self.format_label.setVisible(False)
            self.clear_warnings()
            self.change_btn.setVisible(False)
            self.more_info_btn.setVisible(False)
            return

        self._set_fix(None)
        info = result.get("info") or {}
        self.title_label.setText(info.get("title") or self.url)
        parts = []
        if result.get("is_playlist"):
            count = result.get("playlist_count")
            parts.append(
                tr("Playlist · {count} videos", "LinkCard").format(
                    count=count if count is not None else "?",
                )
            )
        else:
            duration = info.get("duration_string") or format_duration(info.get("duration"))
            if duration and duration != "Unknown":
                parts.append(str(duration))
        if info.get("uploader"):
            parts.append(str(info["uploader"]))
        if result.get("website"):
            parts.append(str(result["website"]))
        # Per-video extras. Skipped for playlists - views/likes/upload
        # date belong to a specific video, not a playlist, and the
        # playlist path doesn't carry them anyway. Each is emitted only
        # when the extractor actually reported it, so a site that
        # doesn't publish view counts just gets a shorter row rather
        # than a row full of "Unknown".
        if not result.get("is_playlist"):
            view_count = info.get("view_count")
            if view_count is not None:
                parts.append(
                    tr("{count} views", "LinkCard").format(count=format_count(view_count))
                )
            like_count = result.get("like_count")
            if like_count is not None:
                parts.append(
                    tr("{count} likes", "LinkCard").format(count=format_count(like_count))
                )
            upload_date = result.get("upload_date")
            if upload_date:
                formatted_date = format_upload_date(upload_date)
                if formatted_date and formatted_date != "Unknown":
                    parts.append(formatted_date)
        self.meta_label.setText("  ·  ".join(parts))

        self.format_label.setText(format_summary or "")
        self.format_label.setVisible(bool(format_summary))
        # A plain file has no format to change: show its type icon, not a thumbnail.
        is_file = bool(result.get("direct"))
        self.change_btn.setVisible(not is_file)
        self.more_info_btn.setVisible(True)
        if is_file:
            self.set_kind_icon(str(result.get("file_kind") or "other"))

    def set_thumbnail(self, pixmap: QPixmap) -> None:
        """Renders pixmap into the fixed-size thumbnail slot at the
        display's device pixel ratio.

        The label is fixed at THUMB_WIDTH x THUMB_HEIGHT *logical*
        pixels. On a 2x display that's a 320x180 physical area - so we
        build a 320x180 physical canvas and tag it DPR=2. Qt paints it
        back into the 160x90 logical slot 1:1, no upscaling. Handing
        Qt a 160x90 DPR=1 pixmap instead would make it upscale 2x and
        look soft.

        Two things had to be coordinated for the offset math to work:

          * The incoming pixmap is re-tagged to DPR=1 first. It may
            have arrived carrying a DPR from somewhere else (main.py's
            old tagging, or a cache entry from a previous render on a
            different display) - if it did, its .width()/.height()
            would be physical but Qt would draw it at
            width/DPR logical, halving it. Normalizing to DPR=1 makes
            .width() authoritative.

          * After scaling, the scaled pixmap is tagged with the same
            DPR as the canvas, so drawPixmap draws it at exactly the
            physical size we asked scaled() to produce. Without this
            tag, drawPixmap would draw it at its *physical* size in
            the painter's logical coordinate system (which on a DPR=2
            canvas is only 160x90), and it would land outside the
            canvas.

        Both bugs and both fixes collapse to the same invariant: every
        pixmap that participates in the draw call must agree on what
        DPR it's being interpreted at.
        """
        if pixmap is None or pixmap.isNull():
            self._render_placeholder()
            return

        dpr = self._device_pixel_ratio()
        physical_w = int(round(self.THUMB_WIDTH * dpr))
        physical_h = int(round(self.THUMB_HEIGHT * dpr))

        # Normalize the source to DPR=1 so .width()/.height() mean
        # physical pixels.
        source = pixmap
        if source.devicePixelRatio() != 1.0:
            source = source.copy()
            source.setDevicePixelRatio(1.0)

        scaled = source.scaled(
            physical_w, physical_h, Qt.KeepAspectRatio, Qt.SmoothTransformation,
        )
        # Tag the scaled pixmap with the display DPR, so that on the
        # canvas below drawPixmap draws it at physical_w x physical_h
        # physical pixels (i.e. THUMB_WIDTH x THUMB_HEIGHT logical).
        scaled.setDevicePixelRatio(dpr)

        # Fixed-size canvas at the *physical* target size, tagged with
        # the display DPR. Its logical size is THUMB_WIDTH x
        # THUMB_HEIGHT, matching the label exactly.
        canvas = QPixmap(physical_w, physical_h)
        canvas.setDevicePixelRatio(dpr)
        canvas.fill(Qt.transparent)

        painter = QPainter(canvas)
        # Painter coordinates on this canvas are logical (physical_w
        # / dpr). scaled's logical size is scaled.width()/dpr, so
        # centering has to happen in logical units, not physical.
        scaled_logical_w = scaled.width() / dpr
        scaled_logical_h = scaled.height() / dpr
        x = int(round((self.THUMB_WIDTH - scaled_logical_w) / 2))
        y = int(round((self.THUMB_HEIGHT - scaled_logical_h) / 2))
        painter.drawPixmap(x, y, scaled)
        painter.end()
        self.thumbnail.setPixmap(canvas)

    def set_kind_icon(self, kind: str) -> None:
        """Shows a file-type icon (disc, zipped folder...) where a video's thumbnail would go."""
        self.thumbnail.setPixmap(
            ui_kit.file_kind_pixmap(kind, self.THUMB_WIDTH, self.THUMB_HEIGHT, self._device_pixel_ratio())
        )

    def _render_placeholder(self) -> None:
        # Same DPR-aware construction as set_thumbnail, minus the
        # source scaling: on a 2x display a DPR=1 pixmap would fill
        # only the top-left quarter of the slot, so the grey box
        # would look wrong every time a link was being checked.
        dpr = self._device_pixel_ratio()
        physical_w = int(round(self.THUMB_WIDTH * dpr))
        physical_h = int(round(self.THUMB_HEIGHT * dpr))
        pixmap = QPixmap(physical_w, physical_h)
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(QColor(0, 0, 0, 30))
        self.thumbnail.setPixmap(pixmap)

    # ------------------------------------------------------------------
    # Click handling
    # ------------------------------------------------------------------

    def mouseReleaseEvent(self, event) -> None:
        # Only treat a release as a click if it lands inside the card
        # rect - matches ui_kit.Card's behavior so a drag-away doesn't
        # spuriously select.
        if (event.button() == Qt.LeftButton
                and self.rect().contains(event.position().toPoint())):
            self.clicked.emit(self.url)
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        # Enter/Return/Space activate the card, matching ui_kit.Card
        # and the platform convention for a focusable "row". The same
        # clicked(url) signal the mouse handler emits is used here, so
        # callers don't have to distinguish mouse activation from
        # keyboard activation.
        #
        # Numpad Enter arrives as Key_Enter on some platforms and as
        # Key_Return on others - both are handled rather than guessing.
        if focus_sibling_card(self, event.key()):
            event.accept()
            return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit(self.url)
            event.accept()
            return
        super().keyPressEvent(event)

# ============================================================================
# library_dialogs - Library dialogs: storage dashboard + clean-up, folder integrity re-check, preview player.
# ============================================================================

def _table(headers: List[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setStretchLastSection(True)
    return table


def _cell(text: str, align_right: bool = False) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    if align_right:
        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    return item


class MonthlyBars(QWidget):
    """Bars of data downloaded per month, drawn with the app's own colours. Each bar has a text value too."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.rows: List[tuple] = []
        self.setMinimumHeight(200)
        self.setAccessibleName(tr("Downloaded per month", "Library"))

    def set_rows(self, rows: List[tuple]) -> None:
        self.rows = rows
        self.setAccessibleDescription("; ".join(f"{key}: {format_size(size)}, {count}" for key, size, count in rows))
        self.setToolTip(self.accessibleDescription())
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        from PySide6.QtGui import QPainter
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if not self.rows:
            return
        width, height = self.width(), self.height()
        top, bottom = 22, 36
        biggest = max((size for _k, size, _c in self.rows), default=0) or 1
        slot = width / len(self.rows)
        bar_w = max(6, min(46, slot * 0.6))
        text = self.palette().color(self.foregroundRole())
        accent = self.palette().color(self.palette().ColorRole.Highlight)
        muted = self.palette().color(self.palette().ColorRole.Mid)
        painter.setPen(muted)
        painter.drawLine(0, height - bottom, width, height - bottom)
        for i, (key, size, _count) in enumerate(self.rows):
            x = i * slot + (slot - bar_w) / 2
            bar_h = (height - top - bottom) * size / biggest
            if size:
                painter.setPen(Qt.NoPen)
                painter.setBrush(accent)
                painter.drawRoundedRect(int(x), int(height - bottom - bar_h), int(bar_w), max(2, int(bar_h)), 3, 3)
                painter.setPen(text)
                painter.drawText(int(x - 12), int(height - bottom - bar_h - 20), int(bar_w + 24), 18, Qt.AlignCenter, format_size(size))
            painter.setPen(text)
            painter.drawText(int(i * slot), height - bottom + 4, int(slot), 28, Qt.AlignHCenter | Qt.AlignTop, key[2:] if slot < 60 else key)


class StorageDashboardDialog(QDialog):
    """Where the disk space went, plus a clean-up wizard.

    ``files_deleted`` carries the paths removed so the history can mark
    them as gone."""

    files_deleted = Signal(list)

    def __init__(self, entries: List[dict], parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Storage", "Library"))
        self.resize(820, 560)
        self._entries = entries
        self._candidates: List[tuple] = []
        outer = QVBoxLayout(self)
        self.summary_label = QLabel("")
        self.summary_label.setProperty("role", "title")
        outer.addWidget(self.summary_label)
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs, 1)

        self.site_table = _table([tr("Website", "Library"), tr("Files", "Library"), tr("Size", "Library")])
        self.folder_table = _table([tr("Folder", "Library"), tr("Files", "Library"), tr("Size", "Library")])
        self.largest_table = _table([tr("Title", "Library"), tr("Website", "Library"), tr("Size", "Library")])
        self.tabs.addTab(self.site_table, tr("By website", "Library"))
        self.tabs.addTab(self.folder_table, tr("By folder", "Library"))
        self.tabs.addTab(self._build_largest_tab(), tr("Largest files", "Library"))
        self.trend_bars = MonthlyBars()
        self.tabs.addTab(self.trend_bars, tr("Per month", "Library"))
        self.tabs.addTab(self._build_cleanup_tab(), tr("Clean-up", "Library"))

        close = QPushButton(tr("Close", "Library"))
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        outer.addLayout(row)
        self.reload()

    def _build_largest_tab(self) -> QWidget:
        host = QWidget()
        layout = QVBoxLayout(host)
        layout.addWidget(self.largest_table, 1)
        button = QPushButton(tr("Show in folder", "Library"))
        button.clicked.connect(self._show_largest_in_folder)
        layout.addWidget(button, 0, Qt.AlignLeft)
        return host

    def _build_cleanup_tab(self) -> QWidget:
        host = QWidget()
        layout = QVBoxLayout(host)
        hint = QLabel(tr(
            "Find files you probably don't need. Nothing is deleted until you tick files and confirm. "
            "Favourites and Watch later items are kept unless you untick the box.", "Library"))
        hint.setWordWrap(True)
        hint.setProperty("role", "muted")
        layout.addWidget(hint)
        rules = QHBoxLayout()
        rules.addWidget(QLabel(tr("Older than", "Library")))
        self.age_spin = QSpinBox()
        self.age_spin.setRange(0, 3650)
        self.age_spin.setValue(90)
        self.age_spin.setSuffix(tr(" days", "Library"))
        self.age_spin.setSpecialValueText(tr("any age", "Library"))
        rules.addWidget(self.age_spin)
        rules.addWidget(QLabel(tr("Bigger than", "Library")))
        self.size_spin = QSpinBox()
        self.size_spin.setRange(0, 1_000_000)
        self.size_spin.setSuffix(" MB")
        self.size_spin.setSpecialValueText(tr("any size", "Library"))
        rules.addWidget(self.size_spin)
        self.keep_check = QCheckBox(tr("Keep favourites and Watch later", "Library"))
        self.keep_check.setChecked(True)
        rules.addWidget(self.keep_check)
        self.watched_check = QCheckBox(tr("Only already-watched", "Library"))
        rules.addWidget(self.watched_check)
        find = QPushButton(tr("Find files", "Library"))
        find.clicked.connect(self.find_candidates)
        rules.addWidget(find)
        dupes = QPushButton(tr("Find duplicate copies", "Library"))
        dupes.setToolTip(tr("Finds files with identical content. The oldest copy of each is kept; the others are listed.", "Library"))
        dupes.clicked.connect(self.find_duplicates)
        rules.addWidget(dupes)
        rules.addStretch(1)
        layout.addLayout(rules)
        self.cleanup_table = _table(["", tr("Title", "Library"), tr("Date", "Library"), tr("Size", "Library")])
        self.cleanup_table.setColumnWidth(0, 30)
        layout.addWidget(self.cleanup_table, 1)
        bottom = QHBoxLayout()
        self.cleanup_label = QLabel("")
        bottom.addWidget(self.cleanup_label, 1)
        self.delete_btn = QPushButton(tr("Delete ticked files", "Library"))
        self.delete_btn.setProperty("variant", "danger")
        self.delete_btn.clicked.connect(self.delete_ticked)
        bottom.addWidget(self.delete_btn)
        layout.addLayout(bottom)
        self.cleanup_table.itemChanged.connect(lambda _i: self._update_cleanup_label())
        self._update_cleanup_label()
        return host

    # ---- data
    def reload(self) -> None:
        info = library.storage_breakdown(self._entries)
        self.info = info
        text = tr("{size} in {files} file(s)", "Library").format(
            size=format_size(info["total_bytes"]) if info["total_bytes"] else "0 B", files=info["files"])
        if info["missing"]:
            text += "  ·  " + tr("{n} missing from disk", "Library").format(n=info["missing"])
        self.summary_label.setText(text)
        for table, rows in ((self.site_table, info["by_site"]), (self.folder_table, info["by_folder"])):
            table.setRowCount(len(rows))
            for r, (name, size, count) in enumerate(rows):
                table.setItem(r, 0, _cell(name))
                table.setItem(r, 1, _cell(str(count), True))
                table.setItem(r, 2, _cell(format_size(size), True))
        self.trend_bars.set_rows(library.monthly_totals(self._entries))
        self.largest_table.setRowCount(len(info["largest"]))
        for r, (entry, size) in enumerate(info["largest"]):
            self.largest_table.setItem(r, 0, _cell(str(entry.get("title") or "")))
            self.largest_table.setItem(r, 1, _cell(str(entry.get("website") or "")))
            self.largest_table.setItem(r, 2, _cell(format_size(size), True))

    def _show_largest_in_folder(self) -> None:
        row = self.largest_table.currentRow()
        if 0 <= row < len(self.info["largest"]):
            path = self.info["largest"][row][0].get("file_path")
            if path:
                open_folder(str(Path(path).parent))

    # ---- clean-up wizard
    def find_candidates(self) -> None:
        self._show_candidates(library.cleanup_candidates(
            self._entries, older_than_days=self.age_spin.value(),
            min_bytes=self.size_spin.value() * 1024 * 1024,
            only_watched=self.watched_check.isChecked(), keep_favorites=self.keep_check.isChecked()))

    def find_duplicates(self) -> None:
        """List every extra copy of a file that exists twice or more; the oldest copy is not listed."""
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            groups = library.find_duplicate_files(self._entries)
        finally:
            QApplication.restoreOverrideCursor()
        extras, kept_by = [], {}
        for group in groups:
            for entry, size in group[1:]:
                extras.append((entry, size))
                kept_by[id(entry)] = str(group[0][0].get("title") or "")
        self._show_candidates(extras, kept_by)

    def _show_candidates(self, candidates: list, same_as: Optional[dict] = None) -> None:
        self._candidates = candidates
        self.cleanup_table.blockSignals(True)
        self.cleanup_table.setRowCount(len(self._candidates))
        for r, (entry, size) in enumerate(self._candidates):
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            check.setCheckState(Qt.Unchecked)
            self.cleanup_table.setItem(r, 0, check)
            title_cell = _cell(str(entry.get("title") or ""))
            title_cell.setToolTip(str(entry.get("file_path") or ""))
            self.cleanup_table.setItem(r, 1, title_cell)
            if same_as and id(entry) in same_as:
                self.cleanup_table.setItem(r, 2, _cell(tr("Copy of: {title}", "Library").format(title=same_as[id(entry)])))
            else:
                self.cleanup_table.setItem(r, 2, _cell(str(entry.get("date") or "")))
            self.cleanup_table.setItem(r, 3, _cell(format_size(size), True))
        self.cleanup_table.blockSignals(False)
        self._update_cleanup_label()

    def _ticked_rows(self) -> List[int]:
        return [r for r in range(self.cleanup_table.rowCount())
                if self.cleanup_table.item(r, 0) and self.cleanup_table.item(r, 0).checkState() == Qt.Checked]

    def _update_cleanup_label(self) -> None:
        rows = self._ticked_rows()
        total = sum(self._candidates[r][1] for r in rows if r < len(self._candidates))
        self.cleanup_label.setText(
            tr("{n} file(s) ticked · {size} would be freed", "Library").format(n=len(rows), size=format_size(total))
            if rows else tr("{n} candidate(s) found", "Library").format(n=len(self._candidates)))
        self.delete_btn.setEnabled(bool(rows))

    def delete_ticked(self, confirm: bool = True) -> List[str]:
        rows = self._ticked_rows()
        if not rows:
            return []
        if confirm and not _confirm_plain(
                self, tr("Delete files", "Library"),
                tr("Permanently delete {n} file(s) from disk? This cannot be undone.", "Library").format(n=len(rows))
                + "\n\n" + "\n".join(str(self._candidates[r][0].get("file_path") or "") for r in rows[:8])
                + ("\n..." if len(rows) > 8 else "")):
            return []
        removed, failed = [], 0
        for r in rows:
            path = self._candidates[r][0].get("file_path")
            if not isinstance(path, str) or not path:
                failed += 1
                continue
            try:
                os.remove(path)
                removed.append(path)
            except OSError:
                failed += 1
        if removed:
            self.files_deleted.emit(removed)
            self.reload()
            self.find_candidates()
        if failed:
            QMessageBox.warning(self, tr("Delete files", "Library"),
                                tr("{n} file(s) could not be deleted.", "Library").format(n=failed))
        return removed


class _ScanBridge(QObject):
    progress = Signal(int, int, str)


class FolderIntegrityDialog(QDialog):
    """Re-run the decode check over every media file in a folder."""

    scan_finished = Signal(dict)

    def __init__(self, folder: str = "", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Check a folder for damaged files", "Library"))
        self.resize(760, 520)
        self._abort = threading.Event()
        self._running = False
        self.scan: Optional[dict] = None
        self._bridge = _ScanBridge(self)
        self._bridge.progress.connect(self._on_progress)
        layout = QVBoxLayout(self)
        intro = QLabel(tr(
            "Decodes every audio and video file in the folder to find corrupt or truncated downloads. "
            "Large folders take a while; you can stop at any time.", "Library"))
        intro.setWordWrap(True)
        intro.setProperty("role", "muted")
        layout.addWidget(intro)
        row = QHBoxLayout()
        self.folder_label = QLabel(folder or tr("No folder chosen", "Library"))
        self.folder_label.setTextFormat(Qt.PlainText)
        self.folder_label.setWordWrap(True)
        row.addWidget(self.folder_label, 1)
        self.choose_btn = QPushButton(tr("Choose folder...", "Library"))
        self.choose_btn.clicked.connect(self._choose)
        row.addWidget(self.choose_btn)
        layout.addLayout(row)
        self.recursive_check = QCheckBox(tr("Include subfolders", "Library"))
        self.recursive_check.setChecked(True)
        layout.addWidget(self.recursive_check)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        layout.addWidget(self.progress)
        self.status_label = QLabel("")
        self.status_label.setTextFormat(Qt.PlainText)
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        self.result_table = _table([tr("Result", "Library"), tr("File", "Library"), tr("Problem", "Library")])
        self.result_table.setColumnWidth(0, 90)
        self.result_table.setColumnWidth(1, 330)
        layout.addWidget(self.result_table, 1)
        buttons = QHBoxLayout()
        self.start_btn = QPushButton(tr("Start", "Library"))
        self.start_btn.setDefault(True)
        self.start_btn.clicked.connect(self.start)
        self.stop_btn = QPushButton(tr("Stop", "Library"))
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._abort.set)
        self.close_btn = QPushButton(tr("Close", "Library"))
        self.close_btn.clicked.connect(self.close)
        buttons.addWidget(self.start_btn)
        buttons.addWidget(self.stop_btn)
        buttons.addStretch(1)
        buttons.addWidget(self.close_btn)
        layout.addLayout(buttons)
        self._folder = folder
        self.start_btn.setEnabled(bool(folder))

    def _choose(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr("Choose folder", "Library"), self._folder)
        if folder:
            self._folder = folder
            self.folder_label.setText(folder)
            self.start_btn.setEnabled(not self._running)

    def start(self) -> None:
        if self._running or not self._folder or not os.path.isdir(self._folder):
            return
        self._running = True
        self._abort.clear()
        self.result_table.setRowCount(0)
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        self.status_label.setText(tr("Looking for files...", "Library"))
        for w in (self.start_btn, self.choose_btn, self.recursive_check):
            w.setEnabled(False)
        self.stop_btn.setEnabled(True)
        bridge = self._bridge
        run_in_background(
            library.scan_folder_integrity, self._folder, self.recursive_check.isChecked(), self._abort,
            lambda i, n, p: bridge.progress.emit(i, n, p),
            on_done=self._on_done,
            on_error=lambda err: self._on_done({"results": [], "partial": [], "checked": 0,
                                                "aborted": False, "error": str(err)}),
            pool=heavy_pool,
        )

    def _on_progress(self, index: int, total: int, path: str) -> None:
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(index)
        self.status_label.setText(tr("Checking {i} of {n}: {name}", "Library").format(
            i=index, n=total, name=os.path.basename(path)))

    def _on_done(self, scan: dict) -> None:
        self._running = False
        self.scan = scan
        self.progress.setVisible(False)
        for w in (self.start_btn, self.choose_btn, self.recursive_check):
            w.setEnabled(True)
        self.stop_btn.setEnabled(False)
        results = scan.get("results", [])
        bad = [r for r in results if r["status"] != "passed"]
        rows = [(r["status"], r["path"], r.get("error") or "") for r in bad]
        rows += [("partial", p, tr("Unfinished download left behind", "Library")) for p in scan.get("partial", [])]
        self.result_table.setRowCount(len(rows))
        labels = {"failed": tr("Damaged", "Library"), "unavailable": tr("Could not check", "Library"),
                  "partial": tr("Unfinished", "Library")}
        for r, (status, path, problem) in enumerate(rows):
            self.result_table.setItem(r, 0, _cell(labels.get(status, status)))
            self.result_table.setItem(r, 1, _cell(path))
            self.result_table.setItem(r, 2, _cell(problem))
        if scan.get("error"):
            summary = tr("The check could not run: {error}", "Library").format(error=scan["error"])
        else:
            summary = tr("Checked {n} file(s): {ok} fine, {bad} with problems.", "Library").format(
                n=len(results), ok=len(results) - len(bad), bad=len(bad))
            if scan.get("aborted"):
                summary += " " + tr("(stopped early)", "Library")
        self.status_label.setText(summary)
        self.scan_finished.emit(scan)

    def done(self, result: int) -> None:
        # Esc goes through reject(), which never raises closeEvent.
        self._abort.set()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._abort.set()
        super().closeEvent(event)


def preview_available() -> bool:
    try:
        import importlib.util
        return (importlib.util.find_spec("PySide6.QtMultimedia") is not None
                and importlib.util.find_spec("PySide6.QtMultimediaWidgets") is not None)
    except (ImportError, ValueError):
        return False


class PreviewDialog(QDialog):
    """Small built-in player. Only created when QtMultimedia loads."""

    def __init__(self, path: str, title: str = "", parent: Optional[QWidget] = None):
        super().__init__(parent)
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        from PySide6.QtMultimediaWidgets import QVideoWidget
        self.setWindowTitle(title or os.path.basename(path))
        self.resize(720, 460)
        layout = QVBoxLayout(self)
        self.video = QVideoWidget()
        self.video.setMinimumHeight(300)
        layout.addWidget(self.video, 1)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        self.player.setSource(QUrl.fromLocalFile(path))
        controls = QHBoxLayout()
        self.toggle_btn = QPushButton(tr("Play", "Library"))
        self.toggle_btn.clicked.connect(self._toggle)
        controls.addWidget(self.toggle_btn)
        self.position = QSlider(Qt.Horizontal)
        self.position.sliderMoved.connect(self.player.setPosition)
        controls.addWidget(self.position, 1)
        self.time_label = QLabel("0:00")
        controls.addWidget(self.time_label)
        layout.addLayout(controls)
        self.player.durationChanged.connect(lambda d: self.position.setRange(0, d))
        self.player.positionChanged.connect(self._on_position)
        self.player.playbackStateChanged.connect(self._on_state)

    def _toggle(self) -> None:
        from PySide6.QtMultimedia import QMediaPlayer
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def _on_state(self, _state) -> None:
        from PySide6.QtMultimedia import QMediaPlayer
        self.toggle_btn.setText(tr("Pause", "Library") if self.player.playbackState() == QMediaPlayer.PlayingState
                                else tr("Play", "Library"))

    def _on_position(self, ms: int) -> None:
        if not self.position.isSliderDown():
            self.position.setValue(ms)
        seconds = ms // 1000
        self.time_label.setText(f"{seconds // 60}:{seconds % 60:02d}")

    def closeEvent(self, event) -> None:
        self.player.stop()
        super().closeEvent(event)
