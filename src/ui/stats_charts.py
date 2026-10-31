"""
Custom-painted chart widgets for the statistics dashboard.

No matplotlib dependency: everything is drawn with QPainter so it stays
in the same visual language as the rest of the app (theme colours,
rounded corners, the app's font) and so the packaged executable stays
small.

Each chart reads its colours from ui_kit.palette() on every paint, which
means theme changes are picked up automatically without an explicit
refresh hook.
"""

import math
from typing import List, Tuple

from PySide6.QtCore import QRect, QSize, Qt, QPoint
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QWidget

import ui_kit
from core.i18n import tr


_MONTH_LABELS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                 "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _fmt_axis_bytes(value: float) -> str:
    from core.stats_analytics import format_bytes_short
    return format_bytes_short(value)

def _nice_axis(y_max: float, target_ticks: int = 6) -> Tuple[float, float]:
    """Return (step, top) for evenly-spaced y-axis ticks.

    `top` >= y_max and is an integer multiple of `step`; `step` is
    snapped to 1, 2, or 5 × 10^n so labels come out as round numbers.

    Replaces the previous "four fractions of y_max" loop, which used
    int(y_max * frac) for the label and produced truncated or
    duplicated ticks on small maxima - y_max=2 with fracs 0, 1/3, 2/3,
    1 rendered as "0, 0, 1, 2" because int() truncated 0.667 down to 0
    and rounded both middle ticks down to 1. Small count values (a
    handful of downloads per day, say) hit this case constantly.

    A step of 1 for small y_max gives integer tick labels; larger
    values get a nice power-of-ten-ish step. The 1/2/5 mantissa
    sequence is deliberate - 2.5 is not in it, because a 2.5 step
    produces fractional tick labels on what is almost always count
    data."""
    if y_max <= 0:
        return 1.0, 1.0
    if y_max <= 4:
        return 1.0, float(math.ceil(y_max))
    raw_step = y_max / (target_ticks - 1)
    exp = math.floor(math.log10(raw_step))
    base = 10 ** exp
    for mult in (1, 2, 5, 10):
        step = mult * base
        if step >= raw_step:
            break
    else:
        step = 10 * base
    top = math.ceil(y_max / step) * step
    return step, top


def _fmt_tick_label(value: float) -> str:
    """Format a y-axis tick label without trailing zeros - "0" and "2"
    rather than "0.0" and "2.0" for integer-valued ticks."""
    if value == int(value):
        return str(int(value))
    return f"{value:.2f}".rstrip("0").rstrip(".")

def _short_day_label(iso_date: str) -> str:
    # "2025-01-15" -> "1/15"
    try:
        y, m, d = iso_date.split("-")
        return f"{int(m)}/{int(d)}"
    except (ValueError, AttributeError):
        return iso_date


def _short_week_label(iso_date: str) -> str:
    # Monday ISO date -> "wk 1/13"
    try:
        y, m, d = iso_date.split("-")
        return f"wk {int(m)}/{int(d)}"
    except (ValueError, AttributeError):
        return iso_date


def _short_month_label(iso_month: str) -> str:
    # "2025-01" -> "Jan 25"
    try:
        y, m = iso_month.split("-")
        return f"{_MONTH_LABELS[int(m) - 1]} {y[2:]}"
    except (ValueError, IndexError, AttributeError):
        return iso_month


def _draw_chart_legend(painter: QPainter, palette: dict, items: list,
                        width: int, right_margin: int = 16,
                        top: int = 13) -> None:
    """Draw a compact legend in the top-right corner of the widget.

    `items` is a list of (text, palette_role) pairs; each item's text
    is drawn right-to-left from `width - right_margin` so the list
    reads left-to-right visually. Glyphs inside each `text` string
    (e.g. ✓ / ✗ / ● / ▰) are the colour-blind-safe signal; the
    palette_role chooses the text colour.

    Shared between every chart class so the visual style is identical
    across the Statistics page. Returns immediately when `items` is
    empty so single-series charts without a legend remain unchanged."""
    if not items:
        return
    legend_font = painter.font()
    legend_font.setPointSizeF(max(7.5, legend_font.pointSizeF() - 1.0))
    painter.setFont(legend_font)
    metrics = QFontMetrics(legend_font)
    x_cursor = width - right_margin
    gap = 10
    for text, role in reversed(items):
        text_w = metrics.horizontalAdvance(text)
        x_cursor -= text_w
        painter.setPen(QColor(palette[role]))
        painter.drawText(x_cursor, top, text)
        x_cursor -= gap


class _ChartBase(QWidget):
    """Shared scaffolding: palette cache, axis-margin constants, and a
    stub paintEvent so subclasses only implement _paint_chart."""

    LEFT_MARGIN = 56
    RIGHT_MARGIN = 16
    TOP_MARGIN = 16
    BOTTOM_MARGIN = 34

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(200)

    def paintEvent(self, event) -> None:
        palette = ui_kit.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        self._paint_chart(painter, palette)
        painter.end()

    def _paint_chart(self, painter: QPainter, palette: dict) -> None:
        raise NotImplementedError

    def _plot_rect(self) -> QRect:
        return QRect(
            self.LEFT_MARGIN,
            self.TOP_MARGIN,
            max(10, self.width() - self.LEFT_MARGIN - self.RIGHT_MARGIN),
            max(10, self.height() - self.TOP_MARGIN - self.BOTTOM_MARGIN),
        )

    def _legend_items(self) -> list:
        """Colour-blind-safe legend (text, palette_role) pairs.

        Override in subclasses that want a legend. Default is empty,
        which makes `_draw_legend` a no-op - matching the existing
        single-series charts that don't need one."""
        return []

    def _draw_legend(self, painter: QPainter, palette: dict) -> None:
        _draw_chart_legend(
            painter, palette, self._legend_items(),
            self.width(), self.RIGHT_MARGIN,
        )

    def _draw_empty(self, painter: QPainter, palette: dict, message: str = "No data yet") -> None:
        painter.setPen(QColor(palette["muted"]))
        painter.drawText(self.rect(), Qt.AlignCenter, message)


# ----------------------------------------------------------------------
# Line chart (downloads over time)
# ----------------------------------------------------------------------

class LineChart(_ChartBase):
    """A time-series line chart. Values are the y-axis; labels are the
    x-axis strings. Used for "downloads per day" and similar."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._labels: List[str] = []
        self._values: List[float] = []
        self._label_formatter = lambda s: s

    @staticmethod
    def _legend_items() -> list:
        # 2.3: matches the dot glyph the chart actually draws at each
        # data point, so the legend reads as "the line is downloads".
        return [("\u25cf  " + tr("Downloads", "StatsDashboard"), "accent")]

    def set_data(self, series: List[Tuple[str, float]], label_formatter=None) -> None:
        self._labels = [k for k, _ in series]
        self._values = [v for _, v in series]
        if label_formatter is not None:
            self._label_formatter = label_formatter
        self.update()

    def _paint_chart(self, painter: QPainter, palette: dict) -> None:
        if not self._values:
            self._draw_empty(painter, palette)
            return

        plot = self._plot_rect()
        max_val = max(self._values) if self._values else 0
        step, y_top = _nice_axis(max_val)

        # --- grid lines + y-axis labels ---------------------------------
        grid_pen = QPen(QColor(palette["border"]))
        grid_pen.setWidth(1)
        muted = QColor(palette["muted"])
        font = painter.font()
        font.setPointSizeF(max(7.5, font.pointSizeF() - 1.5))
        painter.setFont(font)

        tick_count = int(round(y_top / step)) + 1
        for i in range(tick_count):
            value = i * step
            y = plot.bottom() - int((value / y_top) * plot.height())
            painter.setPen(grid_pen)
            painter.drawLine(plot.left(), y, plot.right(), y)
            painter.setPen(muted)
            painter.drawText(
                QRect(0, y - 8, self.LEFT_MARGIN - 8, 16),
                Qt.AlignRight | Qt.AlignVCenter,
                _fmt_tick_label(value),
            )

        # --- line + dots -------------------------------------------------
        if len(self._values) == 1:
            xs = [plot.left() + plot.width() // 2]
        else:
            step = plot.width() / (len(self._values) - 1)
            xs = [plot.left() + int(i * step) for i in range(len(self._values))]
        ys = [
            plot.bottom() - int((v / y_top) * plot.height())
            for v in self._values
        ]

        line_pen = QPen(QColor(palette["accent"]))
        line_pen.setWidth(2)
        painter.setPen(line_pen)
        for i in range(len(xs) - 1):
            painter.drawLine(xs[i], ys[i], xs[i + 1], ys[i + 1])

        # Dots: show every point when there are few, sample when many.
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(palette["accent"]))
        show_dots = len(xs) <= 40
        for i, (x, y) in enumerate(zip(xs, ys)):
            if show_dots or i % max(1, len(xs) // 20) == 0:
                painter.drawEllipse(QPoint(x, y), 3, 3)

        # --- x-axis labels (sampled so they never overlap) --------------
        painter.setPen(muted)
        painter.setBrush(Qt.NoBrush)
        max_labels = max(3, plot.width() // 60)
        step_labels = max(1, len(self._labels) // max_labels)
        for i, label in enumerate(self._labels):
            if i % step_labels != 0 and i != len(self._labels) - 1:
                continue
            text = self._label_formatter(label)
            metrics = QFontMetrics(font)
            w = metrics.horizontalAdvance(text)
            painter.drawText(
                QRect(xs[i] - w // 2, plot.bottom() + 6, w, 16),
                Qt.AlignCenter, text,
            )

        # 2.3: colour-blind-safe legend in the top-right corner.
        self._draw_legend(painter, palette)


# ----------------------------------------------------------------------
# Bar chart (data downloaded per period)
# ----------------------------------------------------------------------

class BarChart(_ChartBase):
    """Vertical bar chart. Values are aggregated bytes; labels are the
    x-axis strings (day / week / month)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._labels: List[str] = []
        self._values: List[float] = []
        self._label_formatter = lambda s: s
        self._bar_color = "accent"

    @staticmethod
    def _legend_items() -> list:
        # 2.3: glyph + label so the metric is unambiguous without
        # relying on colour, and a user glancing at the legend can
        # tell "bytes" from "count" (LineChart's legend).
        return [("\u25b0  " + tr("Bytes", "StatsDashboard"), "accent")]

    def set_data(self, series: List[Tuple[str, float]],
                 label_formatter=None, bar_color: str = "accent") -> None:
        self._labels = [k for k, _ in series]
        self._values = [v for _, v in series]
        if label_formatter is not None:
            self._label_formatter = label_formatter
        self._bar_color = bar_color
        self.update()

    def _paint_chart(self, painter: QPainter, palette: dict) -> None:
        if not self._values:
            self._draw_empty(painter, palette)
            return

        plot = self._plot_rect()
        max_val = max(self._values) if self._values else 0
        step, y_top = _nice_axis(max_val)

        # --- grid lines + y-axis labels ---------------------------------
        grid_pen = QPen(QColor(palette["border"]))
        grid_pen.setWidth(1)
        muted = QColor(palette["muted"])
        font = painter.font()
        font.setPointSizeF(max(7.5, font.pointSizeF() - 1.5))
        painter.setFont(font)

        tick_count = int(round(y_top / step)) + 1
        for i in range(tick_count):
            value = i * step
            y = plot.bottom() - int((value / y_top) * plot.height())
            painter.setPen(grid_pen)
            painter.drawLine(plot.left(), y, plot.right(), y)
            painter.setPen(muted)
            painter.drawText(
                QRect(0, y - 8, self.LEFT_MARGIN - 8, 16),
                Qt.AlignRight | Qt.AlignVCenter,
                _fmt_axis_bytes(value),
            )

        # --- bars --------------------------------------------------------
        n = len(self._values)
        if n == 0:
            return
        bar_gap = 2
        total_width = plot.width()
        bar_width = max(3, (total_width - (n - 1) * bar_gap) // n)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(palette[self._bar_color]))

        for i, value in enumerate(self._values):
            height = int((value / y_top) * plot.height()) if y_top else 0
            x = plot.left() + i * (bar_width + bar_gap)
            y = plot.bottom() - height
            painter.drawRoundedRect(x, y, bar_width, max(1, height), 2, 2)

        # --- x-axis labels ----------------------------------------------
        painter.setPen(muted)
        max_labels = max(3, plot.width() // 60)
        step_labels = max(1, n // max_labels)
        for i, label in enumerate(self._labels):
            if i % step_labels != 0 and i != n - 1:
                continue
            text = self._label_formatter(label)
            metrics = QFontMetrics(font)
            w = metrics.horizontalAdvance(text)
            x_center = plot.left() + i * (bar_width + bar_gap) + bar_width // 2
            painter.drawText(
                QRect(x_center - w // 2, plot.bottom() + 6, w, 16),
                Qt.AlignCenter, text,
            )

        # 2.3: colour-blind-safe legend in the top-right corner.
        self._draw_legend(painter, palette)


# ----------------------------------------------------------------------
# Stacked bar chart (success vs failure over time)
# ----------------------------------------------------------------------

class StackedBarChart(_ChartBase):
    """Two-series vertical bar chart: successes stacked under failures
    (or vice versa). Used for the success/failure trend."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._labels: List[str] = []
        self._success: List[float] = []
        self._failed: List[float] = []
        self._label_formatter = lambda s: s

    @staticmethod
    def _legend_items():
        """(text, palette_role) pairs for the chart legend.

        Extracted as a static method so the legend contents can be
        unit-tested without pixel-inspecting the rendered image.
        Glyphs are deliberately included in the text so a user who
        can't distinguish red from green can still tell the two
        series apart."""
        return [
            ("\u2713 " + tr("Success", "StatsDashboard"), "success"),
            ("\u2717 " + tr("Failed", "StatsDashboard"), "danger"),
        ]

    def set_data(self, series: List[Tuple[str, dict]], label_formatter=None) -> None:
        self._labels = [k for k, _ in series]
        self._success = [d.get("success", 0) for _, d in series]
        self._failed = [d.get("failed", 0) for _, d in series]
        if label_formatter is not None:
            self._label_formatter = label_formatter
        self.update()

    def _paint_chart(self, painter: QPainter, palette: dict) -> None:
        if not self._labels:
            self._draw_empty(painter, palette)
            return

        plot = self._plot_rect()
        totals = [s + f for s, f in zip(self._success, self._failed)]
        max_val = max(totals) if totals else 0
        step, y_top = _nice_axis(max_val)

        # --- grid lines + y-axis labels ---------------------------------
        grid_pen = QPen(QColor(palette["border"]))
        muted = QColor(palette["muted"])
        font = painter.font()
        font.setPointSizeF(max(7.5, font.pointSizeF() - 1.5))
        painter.setFont(font)

        tick_count = int(round(y_top / step)) + 1
        for i in range(tick_count):
            value = i * step
            y = plot.bottom() - int((value / y_top) * plot.height())
            painter.setPen(grid_pen)
            painter.drawLine(plot.left(), y, plot.right(), y)
            painter.setPen(muted)
            painter.drawText(
                QRect(0, y - 8, self.LEFT_MARGIN - 8, 16),
                Qt.AlignRight | Qt.AlignVCenter,
                _fmt_tick_label(value),
            )

        # --- stacked bars ------------------------------------------------
        n = len(self._labels)
        bar_gap = 2
        bar_width = max(3, (plot.width() - (n - 1) * bar_gap) // n)
        painter.setPen(Qt.NoPen)

        success_color = QColor(palette["success"])
        fail_color = QColor(palette["danger"])

        for i in range(n):
            x = plot.left() + i * (bar_width + bar_gap)
            s = self._success[i]
            f = self._failed[i]
            s_height = int((s / y_top) * plot.height()) if y_top else 0
            f_height = int((f / y_top) * plot.height()) if y_top else 0

            # Success at bottom, failure on top.
            if s_height:
                painter.setBrush(success_color)
                painter.drawRoundedRect(x, plot.bottom() - s_height,
                                        bar_width, s_height, 2, 2)
            if f_height:
                painter.setBrush(fail_color)
                painter.drawRoundedRect(x, plot.bottom() - s_height - f_height,
                                        bar_width, f_height, 2, 2)

        # --- x-axis labels ----------------------------------------------
        painter.setPen(muted)
        max_labels = max(3, plot.width() // 60)
        step_labels = max(1, n // max_labels)
        for i, label in enumerate(self._labels):
            if i % step_labels != 0 and i != n - 1:
                continue
            text = self._label_formatter(label)
            metrics = QFontMetrics(font)
            w = metrics.horizontalAdvance(text)
            x_center = plot.left() + i * (bar_width + bar_gap) + bar_width // 2
            painter.drawText(
                QRect(x_center - w // 2, plot.bottom() + 6, w, 16),
                Qt.AlignCenter, text,
            )

        # 2.3: shared legend helper; contents come from
        # `_legend_items` above (the ✓/✗ glyphs make the two series
        # distinguishable without relying on red/green alone).
        self._draw_legend(painter, palette)


# ----------------------------------------------------------------------
# Horizontal bar list (website / format breakdowns)
# ----------------------------------------------------------------------

class HorizontalBarList(QWidget):
    """A list of (label, value) rows drawn as horizontal bars. Unlike
    the other charts, this sizes itself to fit its content, so a list
    of 10 websites isn't forced into a fixed height."""

    ROW_HEIGHT = 28
    LABEL_WIDTH = 140
    VALUE_WIDTH = 90
    PADDING = 4

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: List[Tuple[str, float]] = []
        self._value_formatter = lambda v: f"{int(v)}"
        self._bar_color = "accent"
        self._empty_message = "No data yet"
        # 2.3: legend support (empty by default - a horizontal bar
        # list is usually self-labelling, but a caller can set one
        # when the metric isn't obvious from context).
        self._legend: list = []

    def set_legend(self, items: list) -> None:
        """Set the (text, palette_role) pairs drawn in the top-right
        corner. An empty list (the default) hides the legend."""
        self._legend = list(items or [])
        self.update()

    def _legend_items(self) -> list:
        return self._legend

    def set_data(self, rows: List[Tuple[str, float]],
                 value_formatter=None, bar_color: str = "accent",
                 empty_message: str = "No data yet") -> None:
        self._rows = list(rows)
        if value_formatter is not None:
            self._value_formatter = value_formatter
        self._bar_color = bar_color
        self._empty_message = empty_message
        self.setMinimumHeight(
            max(60, len(self._rows) * self.ROW_HEIGHT + 2 * self.PADDING)
        )
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(400, max(60, len(self._rows) * self.ROW_HEIGHT + 2 * self.PADDING))

    def paintEvent(self, event) -> None:
        palette = ui_kit.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        font = painter.font()
        font.setPointSizeF(max(8, font.pointSizeF() - 0.5))
        painter.setFont(font)

        if not self._rows:
            painter.setPen(QColor(palette["muted"]))
            painter.drawText(self.rect(), Qt.AlignCenter, self._empty_message)
            painter.end()
            return

        max_val = max((v for _, v in self._rows), default=1) or 1
        muted = QColor(palette["muted"])
        fg = QColor(palette["fg"])
        bar_color = QColor(palette[self._bar_color])
        track_color = QColor(palette["surface_high"])

        y = self.PADDING
        for label, value in self._rows:
            # Label
            painter.setPen(fg)
            label_rect = QRect(0, y, self.LABEL_WIDTH - 8, self.ROW_HEIGHT)
            metrics = QFontMetrics(font)
            elided = metrics.elidedText(label, Qt.ElideRight, label_rect.width())
            painter.drawText(
                label_rect,
                Qt.AlignLeft | Qt.AlignVCenter, elided,
            )

            # Bar track + fill
            bar_left = self.LABEL_WIDTH
            bar_width = max(10, self.width() - self.LABEL_WIDTH - self.VALUE_WIDTH)
            bar_height = 12
            bar_y = y + (self.ROW_HEIGHT - bar_height) // 2
            painter.setPen(Qt.NoPen)
            painter.setBrush(track_color)
            painter.drawRoundedRect(bar_left, bar_y, bar_width, bar_height, 6, 6)
            fill_width = max(1, int((value / max_val) * bar_width))
            painter.setBrush(bar_color)
            painter.drawRoundedRect(bar_left, bar_y, fill_width, bar_height, 6, 6)

            # Value
            painter.setPen(muted)
            value_rect = QRect(self.width() - self.VALUE_WIDTH, y,
                               self.VALUE_WIDTH - 4, self.ROW_HEIGHT)
            painter.drawText(
                value_rect,
                Qt.AlignRight | Qt.AlignVCenter,
                self._value_formatter(value),
            )

            y += self.ROW_HEIGHT

        # 2.3: draw the legend (if any) in the top-right corner.
        _draw_chart_legend(
            painter, palette, self._legend_items(),
            self.width(), right_margin=self.PADDING,
        )
        painter.end()