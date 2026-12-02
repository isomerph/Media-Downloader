"""Queue tab: download cards (default) plus a compact table view, driven.

Split out of lists.py; everything here is still importable from lists."""

import math
import kit as theme
import kit as ui_kit
import os
from PySide6.QtCore import QEvent, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)
from kit import CardProgress, focus_sibling_card, StatusChip, tone_for_status
from pathlib import Path
from typing import Dict, List, Optional
from core.base import (
    MAX_CONCURRENT_DOWNLOADS_CAP,
    MIN_CONCURRENT_DOWNLOADS,
    PRIORITY_LEVELS,
    QUEUE_FILTER_DEBOUNCE_MS,
    SPEED_LIMIT_MAP,
    SPEED_LIMIT_OPTIONS,
    tr,
    UNDO_BAR_HIDE_MS,
)
from core.safe import clamp_pct
from core.queue_manager import QueueManager
from core.utils import (
    categorize_error,
    fix_actions_for,
    format_bytes_progress,
    format_duration,
    format_eta,
    format_size,
    format_speed,
    open_file,
    open_folder,
    parse_speed,
    retry_overrides,
    translated_error_text,
)

# Former module names. Call sites such as `icons.pixmap(...)` read the same as before the merge.
class _FacadeProxy:
    """Former module names (e.g. icons.pixmap) resolve through the facade at call time."""

    def __getattr__(self, name):
        import importlib
        return getattr(importlib.import_module("lists"), name)


library_dialogs = _FacadeProxy()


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

_safe_pct = clamp_pct      # shared helper in core/safe.py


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
