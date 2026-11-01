"""
Sidebar navigation.

  * NavItemDelegate  - paints the pill badge on the right edge of a nav row.
                       Unchanged API; kept so it can be unit-tested against a
                       bare QListWidget with no DownloaderWindow.
  * NavRailDelegate  - paints a whole nav row (hover layer, icon, label, badge)
                       in the Material 3 style.
  * NavRailList      - a QListWidget that draws one selection pill *under* the
                       rows and slides it (with a small spring and stretch) when
                       the current row changes.

The rail is still an ordinary QListWidget, so everything that talks to the old
nav list (setCurrentRow, item(), setIcon, currentRowChanged, set_badge) keeps
working unchanged.
"""

import math
from typing import Dict

from PySide6.QtCore import QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath
from PySide6.QtWidgets import QListWidget, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from kit_base import color, pal
from motion import Tween


class NavItemDelegate(QStyledItemDelegate):
    """Painter for the Queue nav row's live badge.

    Why a delegate rather than a QLabel overlay or setItemWidget:
      - An overlay needs manual positioning that drifts when QSS padding
        changes or a future phase adds a scroll area.
      - setItemWidget puts a child widget on top of the row, which stops
        QListWidget::item:selected from painting (the container fill
        disappears behind the child widget).
      - A QStyledItemDelegate is the standard Qt mechanism for exactly
        this: it participates in the widget's own repaint cycle, has the
        row rect handed to it, and needs no positioning state.
    """

    BADGE_MARGIN_RIGHT = 10
    BADGE_HEIGHT = 18
    BADGE_MIN_WIDTH = 22
    BADGE_TEXT_PADDING = 8
    BADGE_MAX_DISPLAY = 99

    def __init__(self, parent=None):
        super().__init__(parent)
        self._badges: Dict[int, int] = {}
        self._badge_bg = "#6750A4"
        self._badge_fg = "#FFFFFF"

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_badge(self, row: int, count: int) -> None:
        """Show a badge on `row`. count <= 0 removes it."""
        if count and count > 0:
            self._badges[row] = int(count)
        else:
            self._badges.pop(row, None)

    def set_colors(self, background: str, foreground: str) -> None:
        """Called from the theme-change handler. QSS can't target an
        arbitrary per-item badge, so the palette is pushed here in
        Python where the delegate has row context."""
        self._badge_bg = background
        self._badge_fg = foreground

    def badge_count(self, row: int) -> int:
        """Read the current count for a row (0 when no badge)."""
        return self._badges.get(row, 0)

    # ------------------------------------------------------------------
    # QStyledItemDelegate
    # ------------------------------------------------------------------

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        super().paint(painter, option, index)
        self._paint_badge(painter, option, index)

    def _paint_badge(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        count = self._badges.get(index.row())
        if not count:
            return

        text = (
            f"{self.BADGE_MAX_DISPLAY}+"
            if count > self.BADGE_MAX_DISPLAY else str(count)
        )

        # Derived from the item's own font so a user with a scaled system
        # font gets a proportional badge, not one clipped inside a
        # hardcoded pill.
        font = QFont(option.font)
        font.setBold(True)
        font.setPointSizeF(max(7.5, font.pointSizeF() - 1.5))

        painter.save()
        painter.setFont(font)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        metrics = painter.fontMetrics()
        text_width = metrics.horizontalAdvance(text)
        badge_width = max(self.BADGE_MIN_WIDTH, text_width + self.BADGE_TEXT_PADDING)
        badge_rect = QRect(
            option.rect.right() - badge_width - self.BADGE_MARGIN_RIGHT,
            option.rect.top() + (option.rect.height() - self.BADGE_HEIGHT) // 2,
            badge_width,
            self.BADGE_HEIGHT,
        )

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(self._badge_bg))
        radius = self.BADGE_HEIGHT // 2
        painter.drawRoundedRect(badge_rect, radius, radius)

        painter.setPen(QColor(self._badge_fg))
        painter.drawText(badge_rect, Qt.AlignCenter, text)

        painter.restore()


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
        return QSize(size.width(), max(self.ROW_MIN_HEIGHT, size.height()))

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        palette = pal()
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        view = option.widget
        rail = isinstance(view, NavRailList)

        row = QRectF(option.rect).adjusted(2, 1, -2, -1)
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
        if icon is not None and not icon.isNull():
            size = view.iconSize() if view is not None else QSize(18, 18)
            dpr = view.devicePixelRatioF() if view is not None else 1.0
            mode = icon.Mode.Selected if selected else icon.Mode.Normal
            pixmap = icon.pixmap(size, dpr, mode)
            painter.drawPixmap(
                QRectF(left, row.top() + (row.height() - size.height()) / 2.0,
                       size.width(), size.height()),
                pixmap, QRectF(pixmap.rect()),
            )
            left += size.width() + self.ICON_GAP

        font = QFont(option.font)
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(content))
        right = row.right() - self.BADGE_MARGIN_RIGHT
        if self._badges.get(index.row()):
            right -= self.BADGE_MIN_WIDTH + 6
        text_rect = QRectF(left, row.top(), max(0.0, right - left), row.height())
        text = painter.fontMetrics().elidedText(
            str(index.data(Qt.DisplayRole) or ""), Qt.ElideRight, int(text_rect.width()),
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
            Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason,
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
        height = (first.height() - 2) * stretch
        centre = first.top() + first.height() / 2.0 + position * step
        return QRectF(first.left() + 2, centre - height / 2.0, first.width() - 4, height)

    def paintEvent(self, event) -> None:  # noqa: N802
        rect = self._pill_rect()
        if rect is not None:
            palette = pal()
            painter = QPainter(self.viewport())
            painter.setRenderHint(QPainter.Antialiasing, True)
            path = QPainterPath()
            path.addRoundedRect(rect, rect.height() / 2.0, rect.height() / 2.0)
            painter.fillPath(path, QColor(palette["container"]))
            if self._keyboard_focus and self.hasFocus():
                painter.setPen(QColor(palette["accent"]))
                painter.setBrush(Qt.NoBrush)
                painter.drawRoundedRect(
                    rect.adjusted(1, 1, -1, -1), rect.height() / 2.0, rect.height() / 2.0,
                )
            painter.end()
        super().paintEvent(event)