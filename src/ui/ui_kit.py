"""
Reusable UI building blocks on top of theme.py's design tokens.

Everything here restyles itself when the theme changes: call set_theme(name)
(main.py does this whenever it applies a stylesheet) and icons are re-tinted.
"""

from typing import Callable, Optional

from PySide6.QtCore import QCoreApplication, QEasingCurve, QEvent, QObject, QPropertyAnimation, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

import ui.icons
from core.constants import THEMES
from core.i18n import tr


# ---------------------------------------------------------------------------
# Theme state
# ---------------------------------------------------------------------------

class _ThemeState(QObject):
    changed = Signal(str)


_theme_name = "light"
_state_object: Optional[_ThemeState] = None


def _state() -> _ThemeState:
    """Created on first use, parented to the QApplication. Making it at import
    time would build a QObject before the application exists, which can crash
    when the interpreter shuts down."""
    global _state_object
    if _state_object is None:
        _state_object = _ThemeState(QCoreApplication.instance())
    return _state_object


def set_theme(name: str) -> None:
    global _theme_name
    if name in THEMES and name != _theme_name:
        _theme_name = name
        _state().changed.emit(name)


def current_theme() -> str:
    return _theme_name


def theme_changed():
    return _state().changed


def palette() -> dict:
    return THEMES[_theme_name]


def themed_icon(name: str, role: str = "fg", size: int = 18) -> QIcon:
    """Icon tinted with a palette role ('fg', 'muted', 'accent', ...) or a raw #hex colour."""
    return ui.icons.icon(name, palette().get(role, role), size)


def repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def set_property(widget: QWidget, name: str, value) -> None:
    widget.setProperty(name, value)
    repolish(widget)


# ---------------------------------------------------------------------------
# Buttons
# ---------------------------------------------------------------------------

# Which palette role an icon takes so it stays legible on each button variant.
_VARIANT_ICON_ROLE = {
    "accent": "accent_fg", "tonal": "on_secondary_container", "text": "accent",
    "danger": "bg", "icon": "fg", None: "fg",
}


class IconPushButton(QPushButton):
    """A QPushButton whose icon follows the theme. Pass `text` for a labelled button."""

    def __init__(self, text: str = "", icon_name: Optional[str] = None, variant: Optional[str] = None,
                 icon_size: int = 18, parent: Optional[QWidget] = None):
        super().__init__(text, parent)
        self._icon_name = icon_name
        self._icon_size = icon_size
        self._icon_role: Optional[str] = None
        if variant:
            self.setProperty("variant", variant)
        self.setCursor(Qt.PointingHandCursor)
        self._apply_icon()
        # Bound-method connections are dropped automatically when the widget is
        # destroyed; a lambda would keep firing into a deleted C++ object.
        theme_changed().connect(self._on_theme_changed)

    def _on_theme_changed(self, _name: str) -> None:
        self._apply_icon()

    def set_icon_name(self, icon_name: Optional[str]) -> None:
        self._icon_name = icon_name
        self._apply_icon()

    def set_icon_role(self, role: str) -> None:
        self._icon_role = role
        self._apply_icon()

    def _apply_icon(self) -> None:
        if not self._icon_name:
            self.setIcon(QIcon())
            return
        role = self._icon_role or _VARIANT_ICON_ROLE.get(self.property("variant"), "fg")
        self.setIcon(themed_icon(self._icon_name, role, self._icon_size))
        self.setIconSize(QSize(self._icon_size, self._icon_size))


def icon_button(icon_name: str, tooltip: str, on_click: Optional[Callable] = None,
                variant: str = "icon", icon_size: int = 18) -> IconPushButton:
    """Icon-only button with the tooltip doubling as its accessible name."""
    button = IconPushButton("", icon_name, variant, icon_size)
    button.setToolTip(tooltip)
    button.setAccessibleName(tooltip)
    if on_click is not None:
        button.clicked.connect(lambda _checked=False: on_click())
    return button


# ---------------------------------------------------------------------------
# Surfaces
# ---------------------------------------------------------------------------

class Card(QFrame):
    """A bordered surface. Fill `.body` (a QVBoxLayout) with content.

    When `interactive=True`, the card is clickable AND focusable: Tab
    lands on it, Enter/Space activate it, and the stylesheet draws a
    focus ring. That's what makes an interactive card a real control
    rather than a mouse-only shortcut."""

    clicked = Signal()

    def __init__(self, interactive: bool = False, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setProperty("card", True)
        self.setProperty("interactive", interactive)
        self.setProperty("selected", False)
        self.setFrameShape(QFrame.NoFrame)
        if interactive:
            self.setCursor(Qt.PointingHandCursor)
            self.setFocusPolicy(Qt.StrongFocus)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(16, 14, 16, 14)
        self.body.setSpacing(8)

    def set_selected(self, selected: bool) -> None:
        set_property(self, "selected", bool(selected))

    def mouseReleaseEvent(self, event) -> None:
        if (self.property("interactive") and event.button() == Qt.LeftButton
                and self.rect().contains(event.position().toPoint())):
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        if (self.property("interactive")
                and event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space)):
            self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)

class Chip(QLabel):
    def __init__(self, text: str = "", parent: Optional[QWidget] = None):
        super().__init__(text, parent)
        self.setProperty("role", "chip")


def page_header(title: str, subtitle: str = "") -> QWidget:
    host = QWidget()
    layout = QVBoxLayout(host)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(2)
    heading = QLabel(title)
    heading.setProperty("role", "header")
    layout.addWidget(heading)
    if subtitle:
        sub = QLabel(subtitle)
        sub.setProperty("role", "subtitle")
        sub.setWordWrap(True)
        layout.addWidget(sub)
    return host


class EmptyState(QWidget):
    """Centered icon + title + hint, with an optional call-to-action."""

    def __init__(self, icon_name: str, title: str, hint: str = "", action_text: str = "",
                 on_action: Optional[Callable] = None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._icon_name = icon_name
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignCenter)
        layout.setSpacing(8)

        self.icon_label = QLabel()
        self.icon_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.icon_label)

        self.title_label = QLabel(title)
        self.title_label.setProperty("role", "emptyTitle")
        self.title_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.title_label)

        self.hint_label = QLabel(hint)
        self.hint_label.setProperty("role", "subtitle")
        self.hint_label.setAlignment(Qt.AlignCenter)
        self.hint_label.setWordWrap(True)
        self.hint_label.setVisible(bool(hint))
        layout.addWidget(self.hint_label)

        self.action_button: Optional[IconPushButton] = None
        if action_text:
            self.action_button = IconPushButton(action_text, variant="accent")
            if on_action is not None:
                self.action_button.clicked.connect(lambda _c=False: on_action())
            layout.addSpacing(6)
            layout.addWidget(self.action_button, 0, Qt.AlignCenter)

        self._tint()
        theme_changed().connect(self._on_theme_changed)

    def _on_theme_changed(self, _name: str) -> None:
        self._tint()

    def _tint(self) -> None:
        self.icon_label.setPixmap(ui.icons.pixmap(self._icon_name, palette()["muted"], 44, 3))


# ---------------------------------------------------------------------------
# Inline and transient messages
# ---------------------------------------------------------------------------

_LEVEL_ICON = {"info": "info", "success": "circle-check", "warning": "triangle-alert", "error": "circle-alert"}


class _Message(QFrame):
    """Shared layout for Banner and Toast: icon, wrapped text, optional action, close."""

    action_clicked = Signal()
    dismissed = Signal()

    def __init__(self, kind: str, message: str, level: str = "info", action_text: str = "",
                 closable: bool = True, parent: Optional[QWidget] = None,
                 with_level_chip: bool = False):
        super().__init__(parent)
        level = level if level in _LEVEL_ICON else "info"
        self.level = level
        self.setProperty(kind, True)
        self.setProperty("level", level)
        self.setFrameShape(QFrame.NoFrame)

        row = QHBoxLayout(self)
        row.setContentsMargins(14, 10, 8, 10)
        row.setSpacing(10)

        self.icon_label = QLabel()
        row.addWidget(self.icon_label, 0, Qt.AlignTop)

        # 2.4: colour-blind-safe level marker. The icon already carries
        # a distinct shape per level, but a text chip spelling the
        # level name makes it unmistakable without relying on colour
        # OR on recognizing the icon glyph. Only Banner opts in
        # (toasts are transient and short, so the chip is noise there).
        self.level_chip: Optional[QLabel] = None
        if with_level_chip:
            self.level_chip = QLabel()
            self.level_chip.setProperty("role", "chip")
            self.level_chip.setVisible(level != "info")
            if level != "info":
                self.level_chip.setText(tr(level.capitalize(), "UiKit"))
            row.addWidget(self.level_chip, 0, Qt.AlignVCenter)

        self.text_label = QLabel(message)
        self.text_label.setWordWrap(True)
        self.text_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        row.addWidget(self.text_label, 1)

        self.action_button: Optional[IconPushButton] = None
        if action_text:
            self.action_button = IconPushButton(action_text, variant="text")
            self.action_button.clicked.connect(lambda _c=False: self.action_clicked.emit())
            row.addWidget(self.action_button, 0, Qt.AlignVCenter)

        self.close_button: Optional[IconPushButton] = None
        if closable:
            self.close_button = icon_button("x", tr("Dismiss", "UiKit"), self.dismiss, icon_size=16)
            row.addWidget(self.close_button, 0, Qt.AlignTop)

        self._tint()
        theme_changed().connect(self._on_theme_changed)

    def _on_theme_changed(self, _name: str) -> None:
        self._tint()

    def _tint(self) -> None:
        from theme import level_colors
        accent = level_colors(current_theme())[self.level][1]
        self.icon_label.setPixmap(ui.icons.pixmap(_LEVEL_ICON[self.level], accent, 20, 3))

    def dismiss(self) -> None:
        self.dismissed.emit()


class Banner(_Message):
    """Persistent inline message (e.g. 'FFmpeg not found'). Hides itself when dismissed."""

    def __init__(self, message: str, level: str = "info", action_text: str = "",
                 closable: bool = True, parent: Optional[QWidget] = None):
        super().__init__("banner", message, level, action_text, closable, parent,
                         with_level_chip=True)
        self.dismissed.connect(self.hide)

    def set_message(self, message: str, level: Optional[str] = None) -> None:
        self.text_label.setText(message)
        if level and level in _LEVEL_ICON:
            self.level = level
            set_property(self, "level", level)
            self._tint()
            # 2.4: keep the level chip in sync (it may be hidden for
            # "info", or shown with an updated label for other levels).
            if self.level_chip is not None:
                self.level_chip.setVisible(level != "info")
                if level != "info":
                    self.level_chip.setText(tr(level.capitalize(), "UiKit"))
        self.show()


class Toast(_Message):
    def __init__(self, message: str, level: str, action_text: str, parent: QWidget):
        super().__init__("toast", message, level, action_text, True, parent)
        effect = QGraphicsOpacityEffect(self)
        effect.setOpacity(0.0)
        self.setGraphicsEffect(effect)
        self._effect = effect
        self._fade = QPropertyAnimation(effect, b"opacity", self)
        self._fade.setEasingCurve(QEasingCurve.OutCubic)
        self.auto_timer: Optional[QTimer] = None

    def fade_to(self, opacity: float, then: Optional[Callable] = None) -> None:
        """Phase 7: honours the OS reduced-motion preference. When it's
        on, the toast snaps to its target opacity instead of animating -
        the fade is decorative, and users who have asked their OS to
        minimise animation are the ones most likely to be hurt by it."""
        from accessibility import reduced_motion_enabled
        if reduced_motion_enabled():
            self._fade.stop()
            self._effect.setOpacity(opacity)
            if then is not None:
                then()
            return

        self._fade.stop()
        self._fade.setDuration(160)
        self._fade.setStartValue(self._effect.opacity())
        self._fade.setEndValue(opacity)
        if then is not None:
            self._fade.finished.connect(then)
        self._fade.start()


class ToastManager(QObject):
    """Stacks short-lived messages in the bottom-right corner of a window."""

    MAX_VISIBLE = 4
    TOAST_WIDTH = 380
    DEFAULT_MS = {"info": 4000, "success": 3500, "warning": 6500, "error": 8000}

    def __init__(self, window: QWidget):
        super().__init__(window)
        self._window = window
        self.toasts: list = []
        window.installEventFilter(self)

    def show(self, message: str, level: str = "info", action_text: str = "",
             on_action: Optional[Callable] = None, duration_ms: Optional[int] = None) -> Toast:
        while len(self.toasts) >= self.MAX_VISIBLE:
            self.dismiss(self.toasts[0], animate=False)
        toast = Toast(message, level, action_text, self._window)
        toast.dismissed.connect(lambda t=toast: self.dismiss(t))
        if on_action is not None:
            toast.action_clicked.connect(lambda t=toast, cb=on_action: (cb(), self.dismiss(t)))
        self.toasts.append(toast)
        toast.show()
        toast.raise_()
        self._reposition()
        toast.fade_to(1.0)
        timer = QTimer(toast)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda t=toast: self.dismiss(t))
        toast.auto_timer = timer
        timer.start(duration_ms if duration_ms is not None else self.DEFAULT_MS.get(toast.level, 4000))
        return toast

    def dismiss(self, toast: Toast, animate: bool = True) -> None:
        if toast not in self.toasts:
            return
        self.toasts.remove(toast)
        if toast.auto_timer is not None:
            toast.auto_timer.stop()
        self._reposition()
        if animate:
            toast.fade_to(0.0, toast.deleteLater)
        else:
            toast.hide()
            toast.deleteLater()

    def dismiss_all(self) -> None:
        for toast in list(self.toasts):
            self.dismiss(toast, animate=False)

    def _reposition(self) -> None:
        margin = 18
        bottom = self._window.height() - margin
        status_bar = getattr(self._window, "statusBar", None)
        if callable(status_bar):
            bar = status_bar()
            if bar is not None and bar.isVisible():
                bottom -= bar.height()
        width = max(260, min(self.TOAST_WIDTH, self._window.width() - 2 * margin))
        for toast in reversed(self.toasts):
            layout = toast.layout()
            height = max(layout.heightForWidth(width), layout.minimumSize().height())
            toast.setFixedSize(width, height)
            toast.move(max(margin, self._window.width() - width - margin), max(margin, bottom - height))
            bottom -= height + 10

    def eventFilter(self, obj, event) -> bool:
        if obj is self._window and event.type() == QEvent.Resize:
            self._reposition()
        return False