"""
Surfaces: the containers that hold content, and the motion between them.

  * FadeStack         QStackedWidget that cross-fades when the page changes
  * ExpressiveDialog  frameless, rounded, shadowed dialog base (header, body, footer)
  * BottomSheet       in-window sheet that slides up over a scrim
  * install_menu_style()  rounds every QMenu in the app (frameless + translucent)

Everything animates through motion.py, so "reduce motion" turns it all off.
"""

from typing import Callable, Optional

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QApplication, QDialog, QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QMenu,
    QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

import core.design_tokens
import motion
from kit_base import color, pal

RADIUS_XL = core.design_tokens.RADIUS["xl"]  # 28 px: dialogs and sheets


def _animate(owner: QObject, start: float, end: float, token: str,
             on_value: Callable[[float], None],
             on_finished: Optional[Callable[[], None]] = None) -> Optional[QVariantAnimation]:
    """Run a one-shot tween. With reduced motion it jumps and finishes at once.
    Returns the animation (keep a reference) or None when it finished instantly."""
    ms = motion.duration(token)
    if ms <= 0:
        on_value(end)
        if on_finished is not None:
            on_finished()
        return None
    anim = QVariantAnimation(owner)
    anim.setStartValue(float(start))
    anim.setEndValue(float(end))
    anim.setDuration(ms)
    anim.setEasingCurve(motion.easing(token))
    anim.valueChanged.connect(lambda value: on_value(float(value)))
    if on_finished is not None:
        anim.finished.connect(on_finished)
    anim.start()
    return anim


# ---------------------------------------------------------------------------
# Page transitions
# ---------------------------------------------------------------------------

class _Veil(QWidget):
    """Paints a snapshot of the page that was just left, fading and drifting away."""

    RISE = 10  # px the old page drifts upward while it fades

    def __init__(self, parent: QWidget, snapshot):
        super().__init__(parent)
        self._snapshot = snapshot
        self.progress = 0.0
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setGeometry(parent.rect())
        self.raise_()
        self.show()

    def set_progress(self, value: float) -> None:
        self.progress = value
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setOpacity(max(0.0, 1.0 - self.progress))
        painter.drawPixmap(QPointF(0, -self.RISE * self.progress), self._snapshot)
        painter.end()


class FadeStack(QStackedWidget):
    """A QStackedWidget that cross-fades between pages.

    The new page is shown immediately; a snapshot of the old one fades out on
    top of it. No effect is ever put on a real page, so heavy pages stay fast.
    Skips the fade when motion is reduced, the stack is hidden, or it has no size.
    """

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._veil: Optional[_Veil] = None
        self._anim: Optional[QVariantAnimation] = None

    def setCurrentIndex(self, index: int) -> None:  # noqa: N802
        self._switch(index)

    def setCurrentWidget(self, widget: QWidget) -> None:  # noqa: N802
        self._switch(self.indexOf(widget))

    @property
    def transitioning(self) -> bool:
        return self._veil is not None

    def _switch(self, index: int) -> None:
        old = self.currentWidget()
        if (index == self.currentIndex() or old is None or not self.isVisible()
                or motion.reduced() or self.width() < 8 or self.height() < 8):
            self._finish()
            QStackedWidget.setCurrentIndex(self, index)
            return
        self._finish()
        snapshot = old.grab()
        QStackedWidget.setCurrentIndex(self, index)
        self._veil = _Veil(self, snapshot)
        self._anim = _animate(self, 0.0, 1.0, "standard", self._veil.set_progress, self._finish)

    def _finish(self) -> None:
        if self._anim is not None:
            anim, self._anim = self._anim, None
            anim.stop()
            anim.deleteLater()
        if self._veil is not None:
            veil, self._veil = self._veil, None
            veil.hide()
            veil.deleteLater()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._veil is not None:
            self._veil.setGeometry(self.rect())


# ---------------------------------------------------------------------------
# Dialog base
# ---------------------------------------------------------------------------

class _Surface(QFrame):
    """The rounded card of a dialog; paints itself from the live palette."""

    def __init__(self, parent: QWidget, radius: int = RADIUS_XL):
        super().__init__(parent)
        self._radius = radius
        self.setObjectName("expSurface")

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = pal()
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, self._radius, self._radius)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.fillPath(path, QColor(palette.get("surface_container_high", palette["surface_high"])))
        painter.setPen(QColor(palette.get("outline_variant", palette["border"])))
        painter.drawPath(path)
        painter.end()


class _Header(QWidget):
    """Title row. Dragging it moves the (frameless) dialog."""

    def __init__(self, dialog: QDialog):
        super().__init__(dialog)
        self._dialog = dialog

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            handle = self._dialog.windowHandle()
            if handle is not None and handle.startSystemMove():
                return
        super().mousePressEvent(event)


class ExpressiveDialog(QDialog):
    """Frameless dialog with a 28 px rounded surface, shadow, title row, a body
    layout and a right-aligned button row.

        dialog = ExpressiveDialog(self, "Rename file", width=440)
        dialog.body_layout.addWidget(QLabel("..."))
        dialog.add_button("Cancel", role="reject")
        dialog.add_button("Rename", "accent", role="accept", default=True)
        if dialog.exec(): ...
    """

    SHADOW = 28  # transparent margin that holds the drop shadow

    def __init__(self, parent: Optional[QWidget] = None, title: str = "", *, width: int = 460,
                 icon: Optional[str] = None, closable: bool = True, modal: bool = True):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setModal(modal)
        self.setWindowTitle(title)
        self.setMinimumWidth(width + 2 * self.SHADOW)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(self.SHADOW, self.SHADOW, self.SHADOW, self.SHADOW)
        self.surface = _Surface(self)
        outer.addWidget(self.surface)
        shadow = QGraphicsDropShadowEffect(self.surface)
        blur, y_offset, alpha = core.design_tokens.elevation(3)
        shadow.setBlurRadius(blur + 12)
        shadow.setOffset(0, y_offset)
        shadow.setColor(QColor(0, 0, 0, alpha + 24))
        self.surface.setGraphicsEffect(shadow)

        column = QVBoxLayout(self.surface)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)

        self.header = _Header(self)
        head = QHBoxLayout(self.header)
        head.setContentsMargins(24, 22, 14, 6)
        head.setSpacing(12)
        self._icon_label = QLabel()
        self._icon_label.setVisible(False)
        head.addWidget(self._icon_label)
        self.title_label = QLabel(title)
        self.title_label.setProperty("role", "title")
        self.title_label.setWordWrap(True)
        head.addWidget(self.title_label, 1)
        self.close_button = None
        if closable:
            import ui_kit
            self.close_button = ui_kit.icon_button("x", "Close", self.reject)
            head.addWidget(self.close_button, 0, Qt.AlignTop)
        column.addWidget(self.header)
        if icon:
            self.set_icon(icon)

        self.body = QWidget()
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(24, 6, 24, 8)
        self.body_layout.setSpacing(10)
        column.addWidget(self.body, 1)

        self.footer = QWidget()
        self.footer_layout = QHBoxLayout(self.footer)
        self.footer_layout.setContentsMargins(24, 12, 24, 20)
        self.footer_layout.setSpacing(8)
        self.footer_layout.addStretch(1)
        column.addWidget(self.footer)

        self._opacity_anim: Optional[QVariantAnimation] = None
        self._closing = False
        self._shown_once = False

    # -- content ------------------------------------------------------------------

    def set_title(self, text: str) -> None:
        self.setWindowTitle(text)
        self.title_label.setText(text)

    def set_icon(self, icon_name: str) -> None:
        import icons
        self._icon_label.setPixmap(icons.pixmap(icon_name, pal()["accent"], 24, 2))
        self._icon_label.setVisible(True)

    def set_message(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setProperty("role", "muted")
        self.body_layout.addWidget(label)
        return label

    def add_button(self, text: str, variant: str = "text", *, role: Optional[str] = None,
                   default: bool = False, on_click: Optional[Callable[[], None]] = None) -> QPushButton:
        """role: 'accept' / 'reject' wire the button to accept() / reject()."""
        button = QPushButton(text)
        button.setProperty("variant", variant)
        if role == "accept":
            button.clicked.connect(self.accept)
        elif role == "reject":
            button.clicked.connect(self.reject)
        if on_click is not None:
            button.clicked.connect(lambda _checked=False: on_click())
        if default:
            button.setDefault(True)
            button.setAutoDefault(True)
        self.footer_layout.addWidget(button)
        return button

    @staticmethod
    def confirm(parent: Optional[QWidget], title: str, message: str, accept_text: str = "OK",
                reject_text: str = "Cancel", destructive: bool = False) -> bool:
        dialog = ExpressiveDialog(parent, title, width=420)
        dialog.set_message(message)
        dialog.add_button(reject_text, "text", role="reject")
        dialog.add_button(accept_text, "danger" if destructive else "accent", role="accept", default=True)
        return dialog.exec() == QDialog.Accepted

    # -- show / hide with a short fade ---------------------------------------------

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._shown_once:
            return
        self._shown_once = True
        parent = self.parentWidget()
        if parent is not None:
            centre = parent.window().frameGeometry().center()
            self.move(centre.x() - self.width() // 2, centre.y() - self.height() // 2)
        if motion.reduced():
            return
        self.setWindowOpacity(0.0)
        base = self.pos()
        self.move(base.x(), base.y() + 12)

        def step(value: float) -> None:
            self.setWindowOpacity(value)
            self.move(base.x(), int(base.y() + 12 * (1.0 - value)))

        self._opacity_anim = _animate(self, 0.0, 1.0, "emphasized", step)

    def done(self, result: int) -> None:  # noqa: N802
        if self._closing or not self.isVisible() or motion.reduced():
            super().done(result)
            return
        self._closing = True
        if self._opacity_anim is not None:
            self._opacity_anim.stop()
        start = self.windowOpacity()
        self._opacity_anim = _animate(
            self, start, 0.0, "fast", self.setWindowOpacity,
            lambda: (QDialog.done(self, result), setattr(self, "_closing", False)),
        )


# ---------------------------------------------------------------------------
# Bottom sheet
# ---------------------------------------------------------------------------

class _SheetPanel(QFrame):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("expSheetPanel")

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = pal()
        rect = QRectF(self.rect())
        r = float(RADIUS_XL)
        path = QPainterPath()
        path.moveTo(rect.left(), rect.bottom())
        path.lineTo(rect.left(), rect.top() + r)
        path.quadTo(rect.left(), rect.top(), rect.left() + r, rect.top())
        path.lineTo(rect.right() - r, rect.top())
        path.quadTo(rect.right(), rect.top(), rect.right(), rect.top() + r)
        path.lineTo(rect.right(), rect.bottom())
        path.closeSubpath()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.fillPath(path, QColor(palette.get("surface_container_low", palette["surface"])))
        painter.setPen(Qt.NoPen)
        painter.setBrush(color(palette.get("outline", palette["muted"]), 0.45))
        painter.drawRoundedRect(QRectF(rect.center().x() - 16, rect.top() + 9, 32, 4), 2, 2)
        painter.end()


class BottomSheet(QWidget):
    """A panel that slides up from the bottom of `host` over a dimmed scrim.

        sheet = BottomSheet(self, "Advanced options")
        sheet.body_layout.addWidget(...)
        sheet.open()

    Esc or a click on the scrim closes it. `closed` is emitted when it is gone.
    """

    closed = Signal()

    def __init__(self, host: QWidget, title: str = "", *, max_width: int = 680,
                 height_ratio: float = 0.62, dismissable: bool = True):
        super().__init__(host)
        self._host = host
        self._max_width = max_width
        self._height_ratio = height_ratio
        self._dismissable = dismissable
        self._progress = 0.0
        self._anim: Optional[QVariantAnimation] = None
        self.hide()
        self.setFocusPolicy(Qt.StrongFocus)

        self.panel = _SheetPanel(self)
        column = QVBoxLayout(self.panel)
        column.setContentsMargins(24, 26, 24, 20)
        column.setSpacing(10)
        self.title_label = QLabel(title)
        self.title_label.setProperty("role", "title")
        self.title_label.setVisible(bool(title))
        column.addWidget(self.title_label)
        self.body_layout = QVBoxLayout()
        self.body_layout.setSpacing(10)
        column.addLayout(self.body_layout)
        column.addStretch(1)
        host.installEventFilter(self)

    @property
    def is_open(self) -> bool:
        return self.isVisible() and self._progress > 0.0

    # -- geometry -------------------------------------------------------------------

    def _layout_panel(self) -> None:
        host = self._host.rect()
        self.setGeometry(host)
        width = min(self._max_width, host.width() - 24)
        wanted = max(self.panel.sizeHint().height(), int(host.height() * self._height_ratio))
        height = min(wanted, host.height() - 24)
        left = (host.width() - width) // 2
        top = host.height() - int(height * self._progress)
        self.panel.setGeometry(left, top, width, height)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self._host and event.type() == QEvent.Resize and self.isVisible():
            self._layout_panel()
        return False

    # -- open / close ---------------------------------------------------------------

    def _set_progress(self, value: float) -> None:
        self._progress = value
        self._layout_panel()
        self.update()

    def open(self) -> None:
        if self.is_open and self._anim is None:
            return
        if self._anim is not None:
            self._anim.stop()
        self.setGeometry(self._host.rect())
        self.raise_()
        self.show()
        self.setFocus()
        self._anim = _animate(self, self._progress, 1.0, "emphasized", self._set_progress,
                              lambda: setattr(self, "_anim", None))

    def close_sheet(self) -> None:
        if not self.isVisible():
            return
        if self._anim is not None:
            self._anim.stop()

        def finished() -> None:
            self._anim = None
            self.hide()
            self.closed.emit()

        self._anim = _animate(self, self._progress, 0.0, "standard", self._set_progress, finished)

    # -- input + painting -----------------------------------------------------------

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Escape and self._dismissable:
            self.close_sheet()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self._dismissable and not self.panel.geometry().contains(event.position().toPoint()):
            self.close_sheet()
            return
        event.accept()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), color(pal().get("scrim", "#000000"), 0.32 * self._progress))
        painter.end()


# ---------------------------------------------------------------------------
# Menus
# ---------------------------------------------------------------------------

class _MenuStyler(QObject):
    """Makes every QMenu frameless + translucent before its first show, so the
    stylesheet's border-radius actually rounds the corners."""

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Polish and isinstance(obj, QMenu):
            from PySide6.QtCore import QCoreApplication
            if QCoreApplication.closingDown():
                return False
            if not obj.property("_expStyled") and not obj.isVisible():
                obj.setProperty("_expStyled", True)
                obj.setWindowFlags(obj.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
                obj.setAttribute(Qt.WA_TranslucentBackground, True)
        return False


_menu_styler: Optional[_MenuStyler] = None


def install_menu_style(app: QApplication) -> None:
    """Round the corners of every menu (menu bar, context menus, combo popups
    that use QMenu). Safe to call more than once."""
    global _menu_styler
    if _menu_styler is None:
        _menu_styler = _MenuStyler(app)
        app.installEventFilter(_menu_styler)
