"""Keep dialogs fully on screen: shrink one that is taller or wider than the usable screen and move it inside.

Small laptops (1366x768) have little room once the taskbar is counted, and several dialogs ask for more than
that. Qt does not shrink them by itself, so their bottom buttons ended up behind the taskbar.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QDialog

MARGIN = 8


def fit_to_screen(widget) -> bool:
    """Resize/move ``widget`` so its frame lies inside the available screen area. Returns True if it changed."""
    screen = widget.screen() or QGuiApplication.primaryScreen()
    if screen is None:
        return False
    area = screen.availableGeometry().adjusted(MARGIN, MARGIN, -MARGIN, -MARGIN)
    frame = widget.frameGeometry()
    extra_w = frame.width() - widget.width()
    extra_h = frame.height() - widget.height()
    width = min(widget.width(), max(200, area.width() - extra_w))
    height = min(widget.height(), max(150, area.height() - extra_h))
    changed = (width, height) != (widget.width(), widget.height())
    if changed:
        widget.setMinimumSize(min(widget.minimumWidth(), width), min(widget.minimumHeight(), height))
        widget.resize(width, height)
    frame = widget.frameGeometry()
    x = min(max(frame.x(), area.left()), max(area.left(), area.right() - frame.width() + 1))
    y = min(max(frame.y(), area.top()), max(area.top(), area.bottom() - frame.height() + 1))
    if (x, y) != (frame.x(), frame.y()):
        widget.move(x, y)
        changed = True
    return changed


class _ScreenFit(QObject):
    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Show and isinstance(obj, QDialog) and obj.isWindow():
            # After the show completes the frame size (title bar) is known.
            QTimer.singleShot(0, lambda w=obj: fit_to_screen(w) if w.isVisible() else None)
        return False


def install_screen_fit(app: QApplication) -> _ScreenFit:
    fitter = _ScreenFit(app)
    app.installEventFilter(fitter)
    return fitter
