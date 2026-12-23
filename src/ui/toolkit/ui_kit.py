"""Reusable UI building blocks on top of theme.py's design tokens (split out of kit.py)."""

import re
import sys as _sys
from collections.abc import Callable

from PySide6.QtCore import (
    QCoreApplication,
    QEasingCurve,
    QEvent,
    QObject,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSlider,
    QAbstractSpinBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QGraphicsOpacityEffect,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollBar,
    QTableWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

# Former module names. Call sites such as `icons.pixmap(...)` read the same as before the merge.
import ui.toolkit.icons as icons
from core.base import THEMES, tr
from core.system import suppressed
from ui.toolkit.kit_input import (  # noqa: F401  (re-exported: other modules use these through kit)
    FlowLayout,
    NavItemDelegate,
    UrlDropTextEdit,
    _extract_urls_from_mime,
    _read_text_file_safely,
)


def more_button(text: str, accessible_name: str | None = None, parent=None):
    """The "More" overflow button every page toolbar uses: a text tool button that opens its menu on one click.
    Returns ``(button, menu)``; add entries to the menu."""
    from PySide6.QtWidgets import QMenu, QToolButton

    button = QToolButton(parent)
    button.setText(text)
    button.setPopupMode(QToolButton.InstantPopup)
    if accessible_name:
        button.setAccessibleName(accessible_name)
    menu = QMenu(button)
    button.setMenu(menu)
    return button, menu


ui_kit = _sys.modules[__name__]
from ui.toolkit.icons import pixmap

# ============================================================================
# ui_kit - Reusable UI building blocks on top of theme.py's design tokens.
# ============================================================================

# ---------------------------------------------------------------------------
# Theme state
# ---------------------------------------------------------------------------


class _ThemeState(QObject):
    changed = Signal(str)


_theme_name = "light"
_state_object: _ThemeState | None = None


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
    return icons.icon(name, palette().get(role, role), size)


_KIND_ICON_NAMES = {
    "installer": "package",
    "document": "file-text",
    "torrent": "share-2",
    "video": "film",
    "audio": "music",
    "image": "image",
    "other": "files",
}


def file_kind_pixmap(kind: str, width: int, height: int, dpr: float = 1.0) -> QPixmap:
    """An icon tile standing in for a thumbnail when a link is a plain file rather than a video.

    A disc for ISO images, a zipped folder for archives, and a stock icon for the rest.
    The pixmap is width x height logical pixels, drawn at `dpr`.
    """
    pal = palette()
    color = QColor(pal.get("accent", "#7a8cff"))
    pm = QPixmap(max(1, int(round(width * dpr))), max(1, int(round(height * dpr))))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    try:
        painter.setRenderHint(QPainter.Antialiasing)
        tile = QColor(color)
        tile.setAlpha(30)
        painter.setPen(Qt.NoPen)
        painter.setBrush(tile)
        painter.drawRoundedRect(QRectF(0, 0, width, height), 8, 8)
        side = min(width, height) * 0.56
        box = QRectF((width - side) / 2, (height - side) / 2, side, side)
        pen = QPen(color, max(2.0, side / 13))
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        if kind == "disc":
            centre, radius = box.center(), side / 2
            painter.drawEllipse(centre, radius, radius)
            painter.drawEllipse(centre, radius * 0.26, radius * 0.26)
            shine = QRectF(centre.x() - radius * 0.66, centre.y() - radius * 0.66, radius * 1.32, radius * 1.32)
            painter.drawArc(shine, 95 * 16, 55 * 16)
        elif kind == "archive":
            x, w = box.x(), side
            top, bottom = box.y() + side * 0.12, box.bottom() - side * 0.06
            h = bottom - top
            path = QPainterPath()
            path.moveTo(x, bottom)
            path.lineTo(x, top)
            path.lineTo(x + w * 0.38, top)
            path.lineTo(x + w * 0.48, top + h * 0.17)
            path.lineTo(x + w, top + h * 0.17)
            path.lineTo(x + w, bottom)
            path.closeSubpath()
            painter.drawPath(path)
            cx = x + w / 2
            for i in range(4):  # the zipper: alternating teeth down the middle
                y = top + h * (0.34 + i * 0.15)
                dx = w * 0.07
                painter.drawLine(QPointF(cx - dx if i % 2 == 0 else cx, y), QPointF(cx if i % 2 == 0 else cx + dx, y))
        else:
            glyph = pixmap(_KIND_ICON_NAMES.get(kind, "files"), color.name(), max(8, int(side)))
            painter.drawPixmap(box.toRect(), glyph)
    finally:
        painter.end()
    return pm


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
    "accent": "accent_fg",
    "tonal": "on_secondary_container",
    "text": "accent",
    "danger": "bg",
    "icon": "fg",
    None: "fg",
}


class IconPushButton(QPushButton):
    """A QPushButton whose icon follows the theme. Pass `text` for a labelled button."""

    def __init__(
        self,
        text: str = "",
        icon_name: str | None = None,
        variant: str | None = None,
        icon_size: int = 18,
        parent: QWidget | None = None,
    ):
        super().__init__(text, parent)
        self._icon_name = icon_name
        self._icon_size = icon_size
        self._icon_role: str | None = None
        if variant:
            self.setProperty("variant", variant)
        self.setCursor(Qt.PointingHandCursor)
        self._apply_icon()
        # Bound-method connections are dropped automatically when the widget is
        # destroyed; a lambda would keep firing into a deleted C++ object.
        theme_changed().connect(self._on_theme_changed)

    def _on_theme_changed(self, _name: str) -> None:
        self._apply_icon()

    def set_icon_name(self, icon_name: str | None) -> None:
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


def icon_button(
    icon_name: str, tooltip: str, on_click: Callable | None = None, variant: str = "icon", icon_size: int = 18
) -> IconPushButton:
    """Icon-only button with the tooltip doubling as its accessible name."""
    button = IconPushButton("", icon_name, variant, icon_size)
    button.setToolTip(tooltip)
    button.setAccessibleName(tooltip)
    if on_click is not None:
        button.clicked.connect(lambda _checked=False: on_click())
    return button


def help_button(topic: str) -> IconPushButton:
    """A "?" that opens the matching section of the user guide; its tooltip is the one-line explanation."""
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    from core import help_topics

    def open_guide() -> None:
        QDesktopServices.openUrl(QUrl(help_topics.url(topic)))

    button = icon_button(
        "circle-help", tr("Help: {text}", "UiKit").format(text=help_topics.explanation(topic)), open_guide, icon_size=16
    )
    button.setObjectName("helpButton_" + topic)
    return button


# ---------------------------------------------------------------------------
# Accessibility: every control a screen reader can land on gets a name
# ---------------------------------------------------------------------------


def _form_layout_label(widget) -> str:
    """The label a QFormLayout shows beside this control, looking through nested layouts and wrapper rows."""
    node = widget
    while node is not None:
        parent = node.parentWidget()
        layout = parent.layout() if parent is not None else None
        stack = [layout] if layout is not None else []
        while stack:
            lay = stack.pop()
            if isinstance(lay, QFormLayout):
                label = lay.labelForField(node)
                if isinstance(label, QLabel) and label.text().strip():
                    return re.sub(r"<[^>]+>", "", label.text()).replace("&", "").strip(" :")
            for i in range(lay.count()):
                child = lay.itemAt(i).layout()
                if child is not None:
                    stack.append(child)
        node = parent
        if node is not None and node.isWindow():
            break
    return ""


def _accessible_label_for(widget) -> str:
    """Best available name for a control: its buddy label, placeholder, tooltip or status tip, in that order."""
    parent = widget.window() if widget.window() is not None else widget.parentWidget()
    if parent is not None:
        for label in parent.findChildren(QLabel):
            if label.buddy() is widget and label.text().strip():
                return re.sub(r"<[^>]+>", "", label.text()).replace("&", "").strip(" :")
    form_label = _form_layout_label(widget)
    if form_label:
        return form_label
    for getter in ("placeholderText", "toolTip", "statusTip"):
        value = getattr(widget, getter, lambda: "")()
        if value and value.strip():
            return re.sub(r"<[^>]+>", "", value).strip().splitlines()[0][:80]
    group = widget.parentWidget()
    while group is not None and not isinstance(group, QGroupBox):
        group = group.parentWidget()
    if isinstance(group, QGroupBox) and group.title().strip():
        return group.title().replace("&", "").strip()
    if widget.objectName() and not widget.objectName().startswith("qt_"):
        return re.sub(r"(?<!^)(?=[A-Z])", " ", widget.objectName().replace("_", " ")).strip().capitalize()
    return ""


def _cell_or_view_name(widget) -> str:
    """A list or table is named after its window; a widget inside a table cell after its column and row."""
    if isinstance(widget, QAbstractItemView):
        title = widget.window().windowTitle().strip() if widget.window() is not None else ""
        return f"{title} list" if title else "List"
    view = widget.parentWidget()
    while view is not None and not isinstance(view, QAbstractItemView):
        view = view.parentWidget()
    if isinstance(view, QTableWidget):
        index = view.indexAt(view.viewport().mapFromGlobal(widget.mapToGlobal(widget.rect().center())))
        if index.isValid():
            column = view.horizontalHeaderItem(index.column())
            first = view.item(index.row(), 0)
            parts = [first.text() if first and index.column() else "", column.text() if column else ""]
            return (
                " - ".join(p for p in (parts[0], parts[1]) if p)
                or f"Row {index.row() + 1}, column {index.column() + 1}"
            )
    return ""


def audit_accessibility(root, fix: bool = True) -> list:
    """Give every unnamed interactive widget under ``root`` an accessible name.

    Buttons use their text or tooltip; inputs use their buddy label, placeholder or tooltip; lists and tables
    use their tooltip. Returns the widgets that still have no name, so a test (or a developer) can see what is left.
    """
    interactive = (
        QAbstractButton,
        QLineEdit,
        QTextEdit,
        QPlainTextEdit,
        QComboBox,
        QAbstractSpinBox,
        QAbstractSlider,
        QAbstractItemView,
    )
    unnamed = []
    for widget in [root, *root.findChildren(QWidget)]:
        if not isinstance(widget, interactive) or widget.accessibleName():
            continue
        # Line edits inside combo boxes and spin boxes are part of their parent, not separate controls.
        if isinstance(widget, QLineEdit) and isinstance(widget.parentWidget(), (QComboBox, QAbstractSpinBox)):
            continue
        if (
            isinstance(widget, (QScrollBar, QHeaderView))
            or widget.objectName().startswith("qt_")
            or isinstance(widget, QAbstractButton)
            and isinstance(widget.parentWidget(), QAbstractItemView)
        ):
            continue  # Qt's own parts of a list or table: the view carries the name
        name = ""
        if isinstance(widget, QAbstractButton):
            name = re.sub(r"\s+", " ", widget.text().replace("&", "")).strip()
        if not name and isinstance(widget, QAbstractButton) and isinstance(widget.parentWidget(), QLineEdit):
            # The clear / action button a QLineEdit draws inside itself.
            field = widget.parentWidget()
            owner = field.accessibleName() or _accessible_label_for(field)
            name = f"Clear {owner}" if owner and widget.toolTip() == "" else (widget.toolTip() or "Clear")
        name = name or _accessible_label_for(widget) or _cell_or_view_name(widget)
        if name and fix:
            widget.setAccessibleName(name)
        elif not name:
            unnamed.append(widget)
    return unnamed


class _AccessibilityNamer(QObject):
    """Application-wide filter: names the controls of every window the first time it is shown."""

    def eventFilter(self, obj, event):  # noqa: N802 - Qt API
        if (
            event.type() == QEvent.Show
            and isinstance(obj, QWidget)
            and obj.isWindow()
            and not obj.property("_a11y_done")
        ):
            obj.setProperty("_a11y_done", True)
            try:
                audit_accessibility(obj)
            except Exception:  # noqa: BLE001 - naming controls must never stop a window from opening
                suppressed.note()
        return False


def install_accessibility_namer(app) -> None:
    """Install the filter once per application."""
    if getattr(app, "_a11y_namer", None) is None:
        app._a11y_namer = _AccessibilityNamer(app)
        app.installEventFilter(app._a11y_namer)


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

    def __init__(self, interactive: bool = False, parent: QWidget | None = None):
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
        if (
            self.property("interactive")
            and event.button() == Qt.LeftButton
            and self.rect().contains(event.position().toPoint())
        ):
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        if self.property("interactive") and event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class Chip(QLabel):
    def __init__(self, text: str = "", parent: QWidget | None = None):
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

    def __init__(
        self,
        icon_name: str,
        title: str,
        hint: str = "",
        action_text: str = "",
        on_action: Callable | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._icon_name = icon_name
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignCenter)
        layout.setSpacing(8)

        self.icon_label = QLabel()
        self.icon_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.icon_label)

        self.title_label = QLabel(title)
        self.title_label.setTextFormat(Qt.PlainText)
        self.title_label.setProperty("role", "emptyTitle")
        self.title_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.title_label)

        self.hint_label = QLabel(hint)
        self.hint_label.setTextFormat(Qt.PlainText)
        self.hint_label.setProperty("role", "subtitle")
        self.hint_label.setAlignment(Qt.AlignCenter)
        self.hint_label.setWordWrap(True)
        self.hint_label.setVisible(bool(hint))
        layout.addWidget(self.hint_label)

        self.action_button: IconPushButton | None = None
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
        self.icon_label.setPixmap(icons.pixmap(self._icon_name, palette()["muted"], 44, 3))


# ---------------------------------------------------------------------------
# Inline and transient messages
# ---------------------------------------------------------------------------

_LEVEL_ICON = {"info": "info", "success": "circle-check", "warning": "triangle-alert", "error": "circle-alert"}


class _Message(QFrame):
    """Shared layout for Banner and Toast: icon, wrapped text, optional action, close."""

    action_clicked = Signal()
    dismissed = Signal()

    def __init__(
        self,
        kind: str,
        message: str,
        level: str = "info",
        action_text: str = "",
        closable: bool = True,
        parent: QWidget | None = None,
        with_level_chip: bool = False,
    ):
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
        self.level_chip: QLabel | None = None
        if with_level_chip:
            self.level_chip = QLabel()
            self.level_chip.setProperty("role", "chip")
            self.level_chip.setVisible(level != "info")
            if level != "info":
                self.level_chip.setText(tr(level.capitalize(), "UiKit"))
            row.addWidget(self.level_chip, 0, Qt.AlignVCenter)

        self.text_label = QLabel(message)
        self.text_label.setWordWrap(True)
        self.text_label.setTextFormat(Qt.PlainText)
        self.text_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        row.addWidget(self.text_label, 1)

        self._row = row
        self.extra_button: IconPushButton | None = None
        self.action_button: IconPushButton | None = None
        if action_text:
            self.action_button = IconPushButton(action_text, variant="text")
            self.action_button.clicked.connect(lambda _c=False: self.action_clicked.emit())
            row.addWidget(self.action_button, 0, Qt.AlignVCenter)

        self.close_button: IconPushButton | None = None
        if closable:
            self.close_button = icon_button("x", tr("Dismiss", "UiKit"), self.dismiss, icon_size=16)
            row.addWidget(self.close_button, 0, Qt.AlignTop)

        self._tint()
        theme_changed().connect(self._on_theme_changed)

    def add_extra_action(self, text: str, callback: Callable) -> None:
        """A second text button next to the main action (e.g. "Open file" beside "Show in folder")."""
        button = IconPushButton(text, variant="text")
        button.clicked.connect(lambda _c=False: callback())
        self._row.insertWidget(
            self._row.indexOf(self.action_button) if self.action_button else self._row.count() - 1,
            button,
            0,
            Qt.AlignVCenter,
        )
        self.extra_button = button

    def _on_theme_changed(self, _name: str) -> None:
        self._tint()

    def _tint(self) -> None:
        from ui.toolkit.kit import level_colors

        accent = level_colors(current_theme())[self.level][1]
        self.icon_label.setPixmap(icons.pixmap(_LEVEL_ICON[self.level], accent, 20, 3))

    def dismiss(self) -> None:
        self.dismissed.emit()


class Banner(_Message):
    """Persistent inline message (e.g. 'FFmpeg not found'). Hides itself when dismissed."""

    def __init__(
        self,
        message: str,
        level: str = "info",
        action_text: str = "",
        closable: bool = True,
        parent: QWidget | None = None,
    ):
        super().__init__("banner", message, level, action_text, closable, parent, with_level_chip=True)
        self.dismissed.connect(self.hide)

    def set_message(self, message: str, level: str | None = None) -> None:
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
        self.auto_timer: QTimer | None = None

    def fade_to(self, opacity: float, then: Callable | None = None) -> None:
        """Phase 7: honours the OS reduced-motion preference. When it's
        on, the toast snaps to its target opacity instead of animating -
        the fade is decorative, and users who have asked their OS to
        minimise animation are the ones most likely to be hurt by it."""
        from ui.toolkit.kit import reduced_motion_enabled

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

    def show(
        self,
        message: str,
        level: str = "info",
        action_text: str = "",
        on_action: Callable | None = None,
        duration_ms: int | None = None,
        extra_text: str = "",
        on_extra: Callable | None = None,
    ) -> Toast:
        while len(self.toasts) >= self.MAX_VISIBLE:
            self.dismiss(self.toasts[0], animate=False)
        toast = Toast(message, level, action_text, self._window)
        toast.dismissed.connect(lambda t=toast: self.dismiss(t))
        if on_action is not None:
            toast.action_clicked.connect(lambda t=toast, cb=on_action: (cb(), self.dismiss(t)))
        if extra_text and on_extra is not None:
            toast.add_extra_action(extra_text, lambda t=toast, cb=on_extra: (cb(), self.dismiss(t)))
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
