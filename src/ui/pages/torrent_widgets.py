"""Torrent page pieces: number formats, piece map, progress bar delegate, table columns (split out of torrents.py)."""

from __future__ import annotations

from PySide6.QtCore import QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidgetItem,
    QWidget,
)

from core.base import tr
from core.formatting import format_timestamp_localized
from core.utils import format_eta, format_size
from ui.toolkit import kit as ui_kit

SORT_ROLE = Qt.UserRole + 5
ID_ROLE = Qt.UserRole + 6

STATE_FILTERS = ("All", "Downloading", "Seeding", "Completed", "Paused", "Queued", "Checking", "Error")
FILTER_STATES = {"Downloading": ("Downloading", "Stalled"), "Checking": ("Checking", "Getting info", "Allocating")}
PRIORITY_CHOICES = ("skip", "low", "normal", "high", "max")


def rate_text(value: float) -> str:
    return "" if value <= 0 else format_size(value) + "/s"


def clock_text(seconds: int) -> str:
    if seconds is None or seconds < 0:
        return "∞"
    return format_eta(seconds)


def when_text(stamp: int) -> str:
    return format_timestamp_localized(stamp, with_time=True)


def bytes_text(value) -> str:
    """Like format_size, but 0 is "0 B" (format_size says "Unknown" for it, which is wrong for a transfer count)."""
    return "0 B" if not value else format_size(value)


class PieceMap(QWidget):
    """A strip showing which parts of the torrent have been downloaded: darker is more complete."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._buckets: list[float] = []
        self.setMinimumHeight(18)
        self.setMaximumHeight(18)
        self.setAccessibleName(tr("Piece map", "Torrents"))

    def set_buckets(self, buckets: list[float]) -> None:
        self._buckets = [max(0.0, min(1.0, float(v))) for v in buckets or []]
        done = sum(self._buckets) / len(self._buckets) if self._buckets else 0.0
        self.setAccessibleDescription(f"{done * 100:.0f}%")
        self.update()

    def paintEvent(self, _event) -> None:
        pal = ui_kit.palette()
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing)
            rect = QRect(0, 0, self.width(), self.height())
            track = QColor(pal.get("border", "#888"))
            track.setAlpha(70)
            painter.setPen(Qt.NoPen)
            painter.setBrush(track)
            painter.drawRoundedRect(rect, 4, 4)
            count = len(self._buckets)
            if not count:
                return
            accent = QColor(pal.get("accent", "#6a5af9"))
            clip = QPainterPath()
            clip.addRoundedRect(QRectF(rect), 4, 4)  # the pieces follow the track's rounded ends
            painter.setClipPath(clip)
            width = rect.width() / count
            for index, value in enumerate(self._buckets):
                if value <= 0:
                    continue
                shade = QColor(accent)
                shade.setAlpha(int(70 + 185 * value))
                left = int(index * width)
                painter.setBrush(shade)
                painter.drawRect(QRect(left, 0, max(1, int(width + 1)), rect.height()))
        finally:
            painter.end()


class ProgressDelegate(QStyledItemDelegate):
    """Draws a thin bar behind the percentage text."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        value = index.data(SORT_ROLE)
        if not isinstance(value, (int, float)):
            return super().paint(painter, option, index)
        palette = ui_kit.palette()
        painter.save()
        try:
            rect = option.rect.adjusted(4, 5, -4, -5)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(palette["border"]))
            painter.drawRoundedRect(rect, 4, 4)
            fill = QRect(
                rect.left(), rect.top(), int(rect.width() * max(0.0, min(100.0, value)) / 100.0), rect.height()
            )
            painter.setBrush(QColor(palette["accent"]))
            painter.drawRoundedRect(fill, 4, 4)
            painter.setPen(QColor(palette["fg"]))
            painter.drawText(rect, Qt.AlignCenter, f"{value:.1f}%")
        finally:
            painter.restore()

    def sizeHint(self, option, index) -> QSize:
        return QSize(120, 26)


class _SortItem(QTableWidgetItem):
    def __lt__(self, other) -> bool:  # numbers sort as numbers, text as text
        a, b = self.data(SORT_ROLE), other.data(SORT_ROLE)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return a < b
        return str(a if a is not None else self.text()).lower() < str(b if b is not None else other.text()).lower()


COLUMNS = (
    ("#", "queue_position", 40),
    ("Name", "name", 280),
    ("Size", "size", 80),
    ("Progress", "progress", 130),
    ("Status", "state", 90),
    ("Seeds", "seeds", 60),
    ("Peers", "peers", 60),
    ("Down", "down_rate", 85),
    ("Up", "up_rate", 85),
    ("ETA", "eta", 70),
    ("Ratio", "ratio", 60),
    ("Label", "label", 90),
    ("Added", "added_on", 125),
)
