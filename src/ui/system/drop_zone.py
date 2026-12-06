"""The drop zone: a small always-on-top target to drop links, magnets and link files onto from anywhere."""
from typing import List, Optional

from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QMenu, QWidget

from core.base import tr
from core.downloads.dropped import items_from_dropped

ZONE_SIZE = (176, 132)


def mime_parts(mime) -> tuple:
    """(remote links, local files, text) from dropped data, ready for core.downloads.dropped.items_from_dropped."""
    remote: List[str] = []
    local: List[str] = []
    if mime.hasUrls():
        for qurl in mime.urls():
            if qurl.isLocalFile():
                local.append(qurl.toLocalFile())
            else:
                remote.append(qurl.toString())
    return remote, local, mime.text() if mime.hasText() else ""


def visible_position(pos, size=ZONE_SIZE) -> Optional[QPoint]:
    """``pos`` (x, y) if the zone would be on a connected screen, otherwise None (a screen may have been unplugged)."""
    try:
        x, y = int(pos[0]), int(pos[1])
    except (TypeError, ValueError, IndexError):
        return None
    for screen in QGuiApplication.screens():
        area = screen.availableGeometry()
        if area.adjusted(-size[0] + 40, 0, -40, -size[1] + 40).contains(x, y):
            return QPoint(x, y)
    return None


class DropZone(QWidget):
    items_dropped = Signal(list)       # links, magnets and file paths (see core.downloads.dropped)
    download_requested = Signal()      # "Download added links" from the menu
    open_requested = Signal()          # double click or "Open Media Downloader"
    moved = Signal(QPoint)
    hidden_by_user = Signal()

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setObjectName("DropZone")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAcceptDrops(True)
        self.setFixedSize(*ZONE_SIZE)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setWindowTitle(tr("Drop zone", "DropZone"))
        self.setAccessibleName(tr("Drop zone", "DropZone"))
        self.setAccessibleDescription(tr("Drop links here to add them to Media Downloader.", "DropZone"))
        self.setToolTip(tr("Drop links, magnets or link files here. Right-click for options. Drag to move.",
                           "DropZone"))
        self._hover = False
        self._added = 0
        self._last = ""
        self._drag_from: Optional[QPoint] = None

    # -- state shown on the card -------------------------------------------------------------------
    def note_added(self, count: int, message: str = "") -> None:
        self._added += max(0, int(count))
        self._last = message
        self.update()

    def reset_count(self) -> None:
        self._added, self._last = 0, ""
        self.update()

    # -- drag and drop ---------------------------------------------------------------------------
    def dragEnterEvent(self, event) -> None:
        mime = event.mimeData()
        if mime.hasUrls() or mime.hasText():
            self._hover = True
            event.acceptProposedAction()
            self.update()
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._hover = False
        self.update()

    def dropEvent(self, event) -> None:
        self._hover = False
        items = items_from_dropped(*mime_parts(event.mimeData()))
        event.acceptProposedAction()
        if items:
            self.items_dropped.emit(items)
        else:
            self._last = tr("No links found", "DropZone")
        self.update()

    # -- moving, menu, keyboard ------------------------------------------------------------------
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._drag_from = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_from is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_from)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_from is not None:
            self._drag_from = None
            self.moved.emit(self.pos())
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        self.open_requested.emit()

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        menu.addAction(tr("Download added links", "DropZone"), self.download_requested.emit)
        menu.addAction(tr("Open Media Downloader", "DropZone"), self.open_requested.emit)
        menu.addAction(tr("Reset counter", "DropZone"), self.reset_count)
        menu.addSeparator()
        menu.addAction(tr("Hide drop zone", "DropZone"), self.hide_by_user)
        menu.exec(event.globalPos())

    def hide_by_user(self) -> None:
        self.hide()
        self.hidden_by_user.emit()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self.hide_by_user()
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.download_requested.emit()
        else:
            super().keyPressEvent(event)

    # -- drawing ---------------------------------------------------------------------------------
    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        palette = self.palette()
        base = palette.color(palette.ColorRole.Window)
        accent = palette.color(palette.ColorRole.Highlight)
        text = palette.color(palette.ColorRole.WindowText)
        card = QColor(base)
        card.setAlpha(235)
        painter.setBrush(card)
        painter.setPen(Qt.NoPen)
        rect = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        painter.drawRoundedRect(rect, 16, 16)
        pen = QPen(accent if (self._hover or self.hasFocus()) else QColor(text.red(), text.green(), text.blue(), 110))
        pen.setWidthF(2.0)
        pen.setStyle(Qt.SolidLine if self._hover else Qt.DashLine)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(rect.adjusted(8, 8, -8, -8), 12, 12)
        painter.setPen(accent if self._hover else text)
        font = QFont(self.font())
        font.setPointSizeF(font.pointSizeF() + 12)
        painter.setFont(font)
        painter.drawText(QRectF(0, 18, self.width(), 44), Qt.AlignCenter, "⤓")
        font = QFont(self.font())
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(QRectF(0, 62, self.width(), 22), Qt.AlignCenter,
                         tr("Drop links here", "DropZone") if not self._hover else tr("Release to add", "DropZone"))
        font.setBold(False)
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1))
        painter.setFont(font)
        sub = self._last or (tr("{n} added", "DropZone").format(n=self._added) if self._added else "")
        painter.setPen(QColor(text.red(), text.green(), text.blue(), 170))
        painter.drawText(QRectF(10, 86, self.width() - 20, 26), Qt.AlignCenter | Qt.TextWordWrap, sub)
