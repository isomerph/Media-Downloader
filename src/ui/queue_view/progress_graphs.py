"""Small drawings for the queue's detail panel: a speed graph and a map of the file's downloaded parts."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from core.base import tr
from core.downloads.progress_view import segment_cells, segment_rows, speed_summary
from core.utils import format_speed


def _colors(widget):
    palette = widget.palette()
    text = palette.color(palette.ColorRole.WindowText)
    return palette.color(palette.ColorRole.Highlight), text


class SpeedGraph(QWidget):
    """Speed over the last two minutes: a filled line with the peak marked."""

    def __init__(self, parent=None, name: str = "", compact: bool = False):
        super().__init__(parent)
        self._history: list = []
        self.setMinimumHeight(44 if compact else 64)
        self.setMaximumHeight(64 if compact else 96)
        self.setAccessibleName(name or tr("Speed graph", "QueueWidget"))

    def set_data(self, history) -> None:
        self._history = [float(v) for v in (history or []) if isinstance(v, (int, float)) and v == v and v >= 0]
        summary = speed_summary(self._history)
        self.setAccessibleDescription(
            tr("Speed over the last {s} seconds: now {now}, peak {peak}.", "QueueWidget").format(
                s=summary["seconds"], now=format_speed(summary["now"]), peak=format_speed(summary["peak"])
            )
        )
        self.setToolTip(self.accessibleDescription())
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        accent, text = _colors(self)
        area = QRectF(self.rect()).adjusted(2, 4, -2, -4)
        grid = QColor(text.red(), text.green(), text.blue(), 40)
        painter.setPen(QPen(grid, 1))
        for fraction in (0.0, 0.5, 1.0):
            y = area.bottom() - area.height() * fraction
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
        values = self._history
        if len(values) < 2:
            return
        peak = max(max(values), 1.0)
        step = area.width() / (len(values) - 1)
        points = [
            QPointF(area.left() + i * step, area.bottom() - area.height() * (v / peak)) for i, v in enumerate(values)
        ]
        line = QPainterPath(points[0])
        for point in points[1:]:
            line.lineTo(point)
        fill = QPainterPath(line)
        fill.lineTo(QPointF(points[-1].x(), area.bottom()))
        fill.lineTo(QPointF(points[0].x(), area.bottom()))
        fill.closeSubpath()
        shade = QColor(accent)
        shade.setAlpha(60)
        painter.fillPath(fill, shade)
        painter.setPen(QPen(accent, 1.6))
        painter.drawPath(line)
        painter.setPen(QColor(text.red(), text.green(), text.blue(), 170))
        painter.drawText(
            QRectF(area.left() + 4, area.top(), area.width() - 8, 14),
            Qt.AlignLeft | Qt.AlignTop,
            tr("Peak {speed}", "QueueWidget").format(speed=format_speed(peak)),
        )


class SegmentMap(QWidget):
    """The file as one bar, with each part (a connection's share) drawn below it."""

    MAX_ROWS = 16

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cells: list = []
        self._rows: list = []
        self.setAccessibleName(tr("Connection map", "QueueWidget"))
        self.setMinimumHeight(24)

    def set_data(self, segments, total) -> None:
        self._cells = segment_cells(segments, total)
        self._rows = segment_rows(segments, total)[: self.MAX_ROWS]
        height = 18 + 10 * len(self._rows)
        self.setMinimumHeight(height)
        self.setMaximumHeight(height)
        running = sum(1 for r in self._rows if r["state"] == "active")
        self.setAccessibleDescription(tr("{n} parts, {r} running.", "QueueWidget").format(n=len(self._rows), r=running))
        self.setToolTip(self.accessibleDescription())
        self.updateGeometry()
        self.update()

    def paintEvent(self, _event) -> None:
        if not self._cells:
            return
        painter = QPainter(self)
        accent, text = _colors(self)
        empty = QColor(text.red(), text.green(), text.blue(), 35)
        width = self.width() - 4
        cell_width = width / len(self._cells)
        painter.setRenderHint(QPainter.Antialiasing, True)
        top = QRectF(2, 1, width, 12)
        outline = QPainterPath()
        outline.addRoundedRect(top, 6, 6)
        painter.fillPath(outline, empty)
        painter.save()
        painter.setClipPath(outline)
        for i, fraction in enumerate(self._cells):
            if fraction > 0:
                shade = QColor(accent)
                shade.setAlphaF(0.35 + 0.65 * fraction)
                painter.fillRect(QRectF(2 + i * cell_width, 1, max(1.0, cell_width), 12), shade)
        painter.restore()
        painter.setPen(QPen(QColor(text.red(), text.green(), text.blue(), 90), 1))
        painter.drawPath(outline)
        total = self._rows[-1]["end"] if self._rows else 0
        for n, row in enumerate(self._rows):
            y = 17 + n * 10
            if not total:
                break
            left = 2 + width * row["start"] / total
            span = max(1.0, width * (row["end"] - row["start"]) / total)
            track = QPainterPath()
            track.addRoundedRect(QRectF(left, y, span, 6), 3, 3)
            painter.fillPath(track, empty)
            color = QColor(accent) if row["state"] == "active" else QColor(text.red(), text.green(), text.blue(), 120)
            painter.save()
            painter.setClipPath(track)
            painter.fillRect(QRectF(left, y, span * row["done"], 6), color)
            painter.restore()
