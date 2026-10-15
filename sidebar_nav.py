"""
Sidebar navigation delegate: paints a pill badge on the right edge of a
nav row. Kept out of main.py so it can be unit-tested against a bare
QListWidget with no DownloaderWindow.
"""

from typing import Dict

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QStyledItemDelegate, QStyleOptionViewItem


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