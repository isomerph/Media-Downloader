"""Building blocks shared by the component kit: (split out of kit.py)."""

import math
from typing import Optional

from PySide6.QtCore import (
    QEvent,
    QObject,
    QPointF,
    QRectF,
    Qt,
)
from PySide6.QtGui import (
    QColor,
    QPainter,
    QPainterPath,
)
from PySide6.QtWidgets import (
    QGraphicsDropShadowEffect,
    QPushButton,
    QTabBar,
    QToolButton,
    QWidget,
)

import core.base
from ui.toolkit.kit_input import (  # noqa: F401  (re-exported: other modules use these through kit)
    FlowLayout,
    NavItemDelegate,
    UrlDropTextEdit,
    _extract_urls_from_mime,
    _read_text_file_safely,
)

# Former module names. Call sites such as `icons.pixmap(...)` read the same as before the merge.
from ui.toolkit.motion import Tween, reduced

# ============================================================================
# kit_base - Building blocks shared by the component kit:
# ============================================================================

STATE = core.base.STATE_OPACITY


# --- palette helpers ------------------------------------------------------------


def pal() -> dict:
    """Current theme palette (lazy import avoids a cycle with ui_kit)."""
    from ui.toolkit import kit as ui_kit

    return ui_kit.palette()


def theme_signal():
    from ui.toolkit import kit as ui_kit

    return ui_kit.theme_changed()


def color(hex_value: str, alpha: float = 1.0) -> QColor:
    c = QColor(hex_value)
    c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


def rounded(rect: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


# Which palette role is the *content* colour on each button variant; the state
# layer and ripple use it, so they stay visible on light and dark surfaces.
_CONTENT_ROLE = {
    "accent": "accent_fg",
    "tonal": "on_secondary_container",
    "text": "accent",
    "danger": "bg",
    "icon": "fg",
}


# --- state layer + ripple -------------------------------------------------------


def _app_closing() -> bool:
    from PySide6.QtCore import QCoreApplication

    return QCoreApplication.closingDown()


class StateLayerOverlay(QWidget):
    """Transparent child widget painted on top of a button."""

    def __init__(self, button: QWidget):
        super().__init__(button)
        self._button = button
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.NoFocus)

        self._hover = Tween(self, 0.0, self.update, "fast")
        self._press = Tween(self, 0.0, self.update, "fast")
        self._focus = Tween(self, 0.0, self.update, "fast")
        self._ripple_size = Tween(self, 0.0, self.update, "emphasized")
        self._ripple_alpha = Tween(self, 0.0, self.update, "standard")
        self._ripple_center = QPointF()

        button.installEventFilter(self)
        self.setGeometry(button.rect())
        self.raise_()
        self.show()

    # -- event handling (events of the *button*) ----------------------------------

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        # Events can still arrive while the app is closing or after this
        # overlay was half torn down; never raise out of an event filter.
        button = getattr(self, "_button", None)
        if button is None or obj is not button or _app_closing():
            return False
        kind = event.type()
        if kind == QEvent.Resize or kind == QEvent.Show:
            self.setGeometry(self._button.rect())
            self.raise_()
        elif kind == QEvent.Enter:
            self._hover.to(1.0)
        elif kind == QEvent.Leave:
            self._hover.to(0.0)
            self._press.to(0.0)
        elif kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            if self._button.isEnabled():
                self._press.to(1.0)
                self._start_ripple(event.position())
        elif kind == QEvent.MouseButtonRelease:
            self._press.to(0.0)
            self._ripple_alpha.to(0.0, "emphasized")
        elif kind == QEvent.FocusIn:
            if event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason):
                self._focus.to(1.0)
        elif kind == QEvent.FocusOut:
            self._focus.to(0.0)
        elif kind == QEvent.EnabledChange:
            self.update()
        return False

    def _start_ripple(self, pos: QPointF) -> None:
        if reduced():
            return
        self._ripple_center = QPointF(pos)
        self._ripple_size.jump(0.0)
        self._ripple_alpha.jump(1.0)
        self._ripple_size.to(1.0)

    # -- painting -------------------------------------------------------------------

    def _content_color(self) -> str:
        palette = pal()
        role = _CONTENT_ROLE.get(self._button.property("variant"), "fg")
        return palette.get(role, palette["fg"])

    def _radius(self) -> float:
        key = "icon" if self._button.property("variant") == "icon" else "button"
        return min(float(core.base.QSS_PILL.get(key, 16)), self.height() / 2.0)

    def paintEvent(self, _event) -> None:  # noqa: N802
        if not self._button.isEnabled():
            return
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        base = self._content_color()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        # Fill rounded shapes directly instead of clipping a rectangle: a clip can come out square on some
        # platforms and window materials, which showed as a rectangular tint around a rounded button.
        shape = rounded(rect, self._radius())
        layers = (
            (self._hover.value, STATE["hover"]),
            (self._focus.value, STATE["focus"]),
            (self._press.value, STATE["pressed"]),
        )
        for amount, opacity in layers:
            if amount > 0.001:
                painter.setBrush(color(base, opacity * min(1.0, amount)))
                painter.drawPath(shape)
        if self._ripple_alpha.value > 0.001 and self._ripple_size.value > 0.001:
            far = max(
                math.hypot(self._ripple_center.x() - x, self._ripple_center.y() - y)
                for x in (0, self.width())
                for y in (0, self.height())
            )
            radius = far * min(1.0, self._ripple_size.value)
            circle = QPainterPath()
            circle.addEllipse(self._ripple_center, radius, radius)
            painter.setBrush(color(base, 0.14 * min(1.0, self._ripple_alpha.value)))
            painter.drawPath(shape.intersected(circle))
        painter.end()


class ButtonEffects(QObject):
    """Application-wide filter: attaches a StateLayerOverlay to every QPushButton
    and QToolButton the first time it is shown.

    Opt a button out with `button.setProperty("fx", False)`.
    """

    _instance: Optional["ButtonEffects"] = None

    @classmethod
    def install(cls, app) -> "ButtonEffects":
        if cls._instance is None:
            cls._instance = cls(app)
            app.installEventFilter(cls._instance)
        return cls._instance

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        try:
            if event.type() == QEvent.Show and isinstance(obj, (QPushButton, QToolButton)) and not _app_closing():
                self._attach(obj)
        except RuntimeError:
            pass  # widget deleted underneath us
        return False

    @staticmethod
    def _attach(button: QWidget) -> None:
        if button.property("fx") is False:
            return
        if button.findChild(StateLayerOverlay, options=Qt.FindDirectChildrenOnly) is not None:
            return
        if isinstance(button.parent(), QTabBar):
            return  # tab scroll arrows
        if button.width() < 20 or button.height() < 20:
            return
        StateLayerOverlay(button)


# --- hover lift -------------------------------------------------------------------


class _HoverLift(QObject):
    def __init__(self, widget: QWidget, rest: int, hover: int):
        super().__init__(widget)
        self._widget = widget
        self._rest = core.base.elevation(rest)
        self._hover = core.base.elevation(hover)
        self._effect = QGraphicsDropShadowEffect(widget)
        widget.setGraphicsEffect(self._effect)
        self._t = Tween(self, 0.0, self._apply, "standard")
        widget.installEventFilter(self)
        theme_signal().connect(self._apply)
        self._apply()

    def _apply(self, *_args) -> None:
        t = max(0.0, min(1.0, self._t.value))
        blur = self._rest[0] + (self._hover[0] - self._rest[0]) * t
        yoff = self._rest[1] + (self._hover[1] - self._rest[1]) * t
        alpha = self._rest[2] + (self._hover[2] - self._rest[2]) * t
        shadow = pal().get("shadow", "#000000")
        self._effect.setBlurRadius(blur)
        self._effect.setOffset(0, yoff)
        self._effect.setColor(color(shadow, alpha / 255.0))

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        kind = event.type()
        if kind == QEvent.Enter:
            self._t.to(1.0)
        elif kind == QEvent.Leave:
            self._t.to(0.0)
        return False


def hover_lift(widget: QWidget, rest: int = 1, hover: int = 2) -> None:
    """Give `widget` a drop shadow that grows from elevation `rest` to `hover`
    while the pointer is over it. Use on containers (cards), not list rows."""
    _HoverLift(widget, rest, hover)
