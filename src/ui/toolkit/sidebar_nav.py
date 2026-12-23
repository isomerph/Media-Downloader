"""Sidebar navigation (split out of kit.py)."""

import math

from PySide6.QtCore import (
    QRectF,
    QSize,
    Qt,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QListWidget,
    QStyle,
    QStyleOptionViewItem,
)

# Former module names. Call sites such as `icons.pixmap(...)` read the same as before the merge.
from ui.toolkit.kit_base import color, pal
from ui.toolkit.kit_input import (  # noqa: F401  (re-exported: other modules use these through kit)
    FlowLayout,
    NavItemDelegate,
    UrlDropTextEdit,
    _extract_urls_from_mime,
    _read_text_file_safely,
)
from ui.toolkit.motion import Tween

# ============================================================================
# sidebar_nav - Sidebar navigation.
# ============================================================================


# ---------------------------------------------------------------------------
# Navigation rail
# ---------------------------------------------------------------------------


class NavRailDelegate(NavItemDelegate):
    """Paints a full nav row: hover layer, icon, label, badge.

    The selection pill is *not* drawn here: NavRailList draws one pill that
    slides between rows. On a plain QListWidget (no NavRailList) the delegate
    falls back to filling the selected row itself.
    """

    ROW_MIN_HEIGHT = 44
    PAD_LEFT = 16
    ICON_GAP = 12

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        size = super().sizeHint(option, index)
        view = option.widget
        if view is not None and view.property("collapsed"):
            return QSize(40, max(self.ROW_MIN_HEIGHT, size.height()))  # icon only: the row may be narrow
        return QSize(size.width(), max(self.ROW_MIN_HEIGHT, size.height()))

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        palette = pal()
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        view = option.widget
        rail = isinstance(view, NavRailList)

        row = QRectF(option.rect).adjusted(2, 1, -2, -1)
        if view is not None and view.property("collapsed"):  # a circle around the icon, like the selection
            side = min(row.width(), row.height())
            row = QRectF(row.center().x() - side / 2.0, row.center().y() - side / 2.0, side, side)
        radius = row.height() / 2.0

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        if selected and not rail:
            path = QPainterPath()
            path.addRoundedRect(row, radius, radius)
            painter.fillPath(path, QColor(palette["container"]))
        elif hover and not selected:
            path = QPainterPath()
            path.addRoundedRect(row, radius, radius)
            painter.fillPath(path, color(palette["fg"], 0.08))

        content = palette["on_container"] if selected else palette["muted"]

        icon = index.data(Qt.DecorationRole)
        left = row.left() + self.PAD_LEFT
        collapsed = bool(view is not None and view.property("collapsed"))  # icons only, centred
        if icon is not None and not icon.isNull():
            size = view.iconSize() if view is not None else QSize(18, 18)
            if collapsed:
                left = row.center().x() - size.width() / 2.0
            dpr = view.devicePixelRatioF() if view is not None else 1.0
            mode = icon.Mode.Selected if selected else icon.Mode.Normal
            pixmap = icon.pixmap(size, dpr, mode)
            painter.drawPixmap(
                QRectF(left, row.top() + (row.height() - size.height()) / 2.0, size.width(), size.height()),
                pixmap,
                QRectF(pixmap.rect()),
            )
            left += size.width() + self.ICON_GAP

        if collapsed:
            painter.restore()
            self._paint_badge(painter, option, index)
            return
        font = QFont(option.font)
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(content))
        right = row.right() - self.BADGE_MARGIN_RIGHT
        if self._badges.get(index.row()):
            right -= self.BADGE_MIN_WIDTH + 6
        text_rect = QRectF(left, row.top(), max(0.0, right - left), row.height())
        text = painter.fontMetrics().elidedText(
            str(index.data(Qt.DisplayRole) or ""),
            Qt.ElideRight,
            int(text_rect.width()),
        )
        painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, text)
        painter.restore()

        self._paint_badge(painter, option, index)


class NavRailList(QListWidget):
    """QListWidget with a sliding selection pill.

    The pill's position is a float in "rows"; a spring tween moves it, and its
    height stretches a little mid-flight so it feels like it travels instead of
    teleporting. With reduced motion it jumps.
    """

    STRETCH = 0.16

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self._pill = Tween(self, 0.0, self.viewport().update, "spring")
        self._keyboard_focus = False
        self.currentRowChanged.connect(self._on_row_changed)

    @property
    def pill_position(self) -> float:
        return self._pill.value

    def _on_row_changed(self, row: int) -> None:
        if row < 0:
            return
        if not self.isVisible():
            self._pill.jump(row)
        else:
            self._pill.to(row)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._pill.jump(max(0, self.currentRow()))

    def focusInEvent(self, event) -> None:  # noqa: N802
        super().focusInEvent(event)
        # Show the focus ring for keyboard navigation only, not after a click.
        self._keyboard_focus = event.reason() in (
            Qt.TabFocusReason,
            Qt.BacktabFocusReason,
            Qt.ShortcutFocusReason,
        )
        self.viewport().update()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self._keyboard_focus = False
        self.viewport().update()

    def _pill_rect(self):
        if self.count() == 0 or self.currentRow() < 0:
            return None
        first = self.visualRect(self.model().index(0, 0))
        if first.isNull() or first.height() <= 0:
            return None
        if self.count() > 1:
            step = self.visualRect(self.model().index(1, 0)).top() - first.top()
        else:
            step = first.height()
        position = self._pill.value
        fraction = position - math.floor(position)
        stretch = 1.0 + self.STRETCH * 4.0 * fraction * (1.0 - fraction)
        width = first.width() - 4
        base = first.height() - 2
        if self.property("collapsed"):
            base = width = float(min(width, base))  # icons only: the pill is a circle, not an oval
        height = base * stretch
        centre = first.top() + first.height() / 2.0 + position * step
        left = first.left() + (first.width() - width) / 2.0
        return QRectF(left, centre - height / 2.0, width, height)

    @staticmethod
    def _paint_pill(painter: QPainter, path: QPainterPath, rect: QRectF, palette: dict) -> None:
        """Glass pill: tinted gradient, a light band on top and an accent hairline.
        Solid container colour when transparency is reduced."""
        from ui.toolkit import glass

        if glass.reduce_transparency():
            painter.fillPath(path, QColor(palette["container"]))
            return
        strength = glass.STRENGTHS[glass.strength()]
        top = QColor(palette["container"])
        bottom = QColor(palette["container"])
        top.setAlphaF(min(1.0, strength["tint_top"] + 0.30))
        bottom.setAlphaF(min(1.0, strength["tint_bottom"] + 0.25))
        fill = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        fill.setColorAt(0.0, top)
        fill.setColorAt(1.0, bottom)
        painter.fillPath(path, fill)
        painter.save()
        painter.setClipPath(path)
        band = QLinearGradient(rect.topLeft(), rect.center())
        light = QColor("#FFFFFF")
        light.setAlphaF(strength["highlight"] * 1.4)
        clear = QColor(light)
        clear.setAlpha(0)
        band.setColorAt(0.0, light)
        band.setColorAt(1.0, clear)
        painter.fillRect(QRectF(rect.left(), rect.top(), rect.width(), rect.height() * 0.55), band)
        painter.restore()
        edge = QColor(palette["accent"])
        edge.setAlphaF(0.55)
        painter.setPen(QPen(edge, 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)

    def paintEvent(self, event) -> None:  # noqa: N802
        rect = self._pill_rect()
        if rect is not None:
            palette = pal()
            painter = QPainter(self.viewport())
            painter.setRenderHint(QPainter.Antialiasing, True)
            path = QPainterPath()
            path.addRoundedRect(rect, rect.height() / 2.0, rect.height() / 2.0)
            self._paint_pill(painter, path, rect, palette)
            if self._keyboard_focus and self.hasFocus():
                painter.setPen(QColor(palette["accent"]))
                painter.setBrush(Qt.NoBrush)
                painter.drawRoundedRect(
                    rect.adjusted(1, 1, -1, -1),
                    rect.height() / 2.0,
                    rect.height() / 2.0,
                )
            painter.end()
        super().paintEvent(event)
