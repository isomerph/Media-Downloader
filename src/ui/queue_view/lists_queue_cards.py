"""Queue item card, group header and status text helpers.

Split out of lists_queue.py; everything here is still importable from lists_queue."""

from PySide6.QtCore import QMimeData, QPoint, Qt, Signal
from PySide6.QtGui import QColor, QDrag, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QSizePolicy,
    QVBoxLayout,
)

from core.base import (
    tr,
)
from core.downloads.queue_item import QueueItem
from core.safe import clamp_pct
from core.utils import (
    format_bytes_progress,
    format_eta,
    format_size,
    format_speed,
)
from ui.queue_view.facade import FacadeProxy
from ui.toolkit import kit as ui_kit
from ui.toolkit.kit import CardProgress, StatusChip, focus_sibling_card, tone_for_status

# Former module names resolve through the facade at call time.
library_dialogs = FacadeProxy()


# 2.5: relabel "Open File" → "Play" for audio/video. Same local sets
# as history_widget, for the same reason (avoid pulling media_tools
# into the widget module).
_VIDEO_EXTS = frozenset(
    {
        ".mp4",
        ".mkv",
        ".webm",
        ".mov",
        ".avi",
        ".flv",
        ".m4v",
        ".ts",
        ".wmv",
        ".mpg",
        ".mpeg",
        ".3gp",
        ".ogv",
    }
)
_AUDIO_EXTS = frozenset(
    {
        ".mp3",
        ".m4a",
        ".aac",
        ".opus",
        ".ogg",
        ".oga",
        ".flac",
        ".wav",
        ".wma",
    }
)

_safe_pct = clamp_pct  # shared helper in core/safe.py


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


def _status_display(item: QueueItem) -> str:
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
    cloud = {"uploading": tr("Uploading to cloud...", "QueueWidget"), "uploaded": tr("Uploaded", "QueueWidget")}
    cloud["failed"] = tr("Upload failed", "QueueWidget")
    if item.get("status") == "Done" and item.get("cloud_state") in cloud:
        glyph = "\u2713 " if item.get("cloud_state") != "failed" else "\u26a0 "
        return glyph + tr("Done", "QueueWidget") + " \u00b7 " + cloud[item["cloud_state"]]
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


QUEUE_DRAG_MIME = "application/x-mdu-queue-item"


class QueueItemCard(QFrame):
    """One download in the cards view.

    Layout: [thumbnail] [title + status chip / meta / progress bar] [quick action] [menu]
    Colour-coded via a `status` dynamic property that the QSS rules
    in theme.py match against (`[status="downloading"]`, etc.)."""

    clicked = Signal(str)
    double_clicked = Signal(str)
    primary_action = Signal(str, str)  # (item_id, action)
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

    def update_from_item(self, item: QueueItem) -> None:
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
            downloaded = item.get("downloaded_bytes") or item.get("final_downloaded_bytes")
            total = item.get("total_bytes") or item.get("file_size_bytes")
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
        self.progress_bar.setVisible(status in ("Downloading", "Verifying", "Paused") or pct > 0)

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

    def set_thumbnail(self, pixmap: QPixmap | None) -> None:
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
            physical_w,
            physical_h,
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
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
            "Queued": "queued",
            "Downloading": "downloading",
            "Verifying": "downloading",
            "Done": "done",
            "Failed": "failed",
            "Canceled": "canceled",
            "Paused": "paused",
        }.get(status, "queued")

    @staticmethod
    def _primary_action_for_status(status: str) -> str | None:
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
            "pause": "pause",
            "resume": "play",
            "retry": "rotate-ccw",
            "remove": "x",
        }.get(action, "play")

    def set_kind_icon(self, kind: str) -> None:
        """A file-type icon in the thumbnail slot, for downloads that are plain files."""
        self.thumbnail.setPixmap(ui_kit.file_kind_pixmap(kind, self.THUMB_W, self.THUMB_H, self._device_pixel_ratio()))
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

    def mousePressEvent(self, event) -> None:
        self._drag_start = event.position().toPoint() if event.button() == Qt.LeftButton else None
        self._dragged = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        start = getattr(self, "_drag_start", None)
        if (
            start is not None
            and self._status == "Queued"
            and (event.position().toPoint() - start).manhattanLength() >= QApplication.startDragDistance()
        ):
            # Only waiting items can be reordered. The drop is handled by the queue page.
            self._drag_start = None
            self._dragged = True
            mime = QMimeData()
            mime.setData(QUEUE_DRAG_MIME, self.item_id.encode())
            drag = QDrag(self)
            drag.setMimeData(mime)
            drag.setPixmap(self.grab().scaledToWidth(min(self.width(), 360), Qt.SmoothTransformation))
            drag.setHotSpot(start)
            drag.exec(Qt.MoveAction)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if (
            event.button() == Qt.LeftButton
            and not getattr(self, "_dragged", False)
            and self.rect().contains(event.position().toPoint())
        ):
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

        self.menu_btn = ui_kit.icon_button("ellipsis", tr("Group actions", "QueueWidget"))
        self.menu_btn.clicked.connect(self._on_menu_clicked)
        layout.addWidget(self.menu_btn)

    def update_from_summary(self, summary: dict) -> None:
        self.title_label.setText(summary.get("title") or "Playlist")
        self.progress_bar.setValue(int(_safe_pct(summary.get("pct"))))
        self.summary_label.setText(
            tr("{done}/{total} done", "QueueWidget").format(
                done=summary.get("done", 0),
                total=summary.get("total", 0),
            )
        )

    def _apply_header_icon(self, *_args) -> None:
        """Re-render the group icon against the current palette.
        Called once at construction and again on every theme change;
        the *_args catch-all absorbs the theme_changed(str) signal so
        the same method can serve as a connection target and a plain
        call site."""
        self._icon_label.setPixmap(
            ui_kit.icons.pixmap(
                self._icon_name,
                ui_kit.palette()["on_secondary_container"],
                18,
                2,
            )
        )

    def _on_menu_clicked(self) -> None:
        pos = self.menu_btn.mapToGlobal(QPoint(self.menu_btn.width(), self.menu_btn.height()))
        self.menu_requested.emit(self.group_id, pos)


# ---------------------------------------------------------------------------
# Main queue widget
# ---------------------------------------------------------------------------
