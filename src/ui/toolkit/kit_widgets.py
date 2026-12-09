"""Component kit, part 2: custom-painted Material 3 (Expressive) controls (split out of kit.py)."""

import math
from collections.abc import Iterable, Sequence

from PySide6.QtCore import (
    QEvent,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QFontMetrics,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QLineEdit,
    QSizePolicy,
    QWidget,
)

from core.safe import clamp_pct

# Former module names. Call sites such as `icons.pixmap(...)` read the same as before the merge.
from ui.toolkit.icons import icons
from ui.toolkit.kit_base import STATE, color, hover_lift, pal, rounded
from ui.toolkit.kit_input import (  # noqa: F401  (re-exported: other modules use these through kit)
    FlowLayout,
    NavItemDelegate,
    UrlDropTextEdit,
    _extract_urls_from_mime,
    _read_text_file_safely,
)
from ui.toolkit.motion import Tween, reduced
from ui.toolkit.ui_kit import ui_kit

# ============================================================================
# kit_widgets - Component kit, part 2: custom-painted Material 3 (Expressive) controls.
# ============================================================================


def _icon_pixmap(name: str, role: str, size: int):
    return icons.pixmap(name, pal().get(role, role), size, 3)


def _focus_ring(painter: QPainter, rect: QRectF, radius: float) -> None:
    pen = QPen(color(pal()["accent"]), 2)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    # The 2px stroke must sit fully inside the widget: centred on the edge it was clipped on the sides.
    painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), max(0.0, radius - 0.5), max(0.0, radius - 0.5))


def _keyboard_focus(widget: QWidget) -> bool:
    return widget.hasFocus()


# =============================================================================
# Segmented
# =============================================================================


class Segmented(QWidget):
    """A pill-shaped single-choice control.

        seg = Segmented([("mp4", "MP4"), ("mkv", "MKV"), ("webm", "WebM")], value="mp4")
        seg.valueChanged.connect(print)

    Options are (value, label) or (value, label, icon_name).
    """

    valueChanged = Signal(object)

    HEIGHT = 40
    MIN_SEGMENT = 72

    def __init__(self, options: Sequence[tuple] = (), value=None, parent: QWidget | None = None):
        super().__init__(parent)
        self._options: list[tuple] = []
        self._value = None
        self._hover = -1
        self._pressed = -1
        self._disabled = set()
        self._seg_w = self.MIN_SEGMENT
        self._laid_out_w = None
        self._x = Tween(self, 0.0, self.update, "emphasized")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        ui_kit.theme_changed().connect(self.update)
        self.setOptions(options, value)

    # -- API ---------------------------------------------------------------------

    def setOptions(self, options: Sequence[tuple], value=None) -> None:  # noqa: N802
        self._options = [tuple(o) for o in options]
        values = [o[0] for o in self._options]
        if value in values:
            self._value = value
        elif self._value in values:
            pass
        else:
            self._value = values[0] if values else None
        self._disabled = {v for v in self._disabled if v in values}
        self._measure()
        self._x.jump(self._target_x())
        self.updateGeometry()
        self.update()

    def options(self) -> list[tuple]:
        return list(self._options)

    def value(self):
        return self._value

    def setValue(self, value, emit: bool = True) -> None:  # noqa: N802
        if value == self._value or value not in [o[0] for o in self._options]:
            return
        self._value = value
        self._x.to(self._target_x())
        self.update()
        if emit:
            self.valueChanged.emit(value)

    def setValueEnabled(self, value, enabled: bool) -> None:  # noqa: N802
        (self._disabled.discard if enabled else self._disabled.add)(value)
        self.update()

    def isValueEnabled(self, value) -> bool:  # noqa: N802
        return value not in self._disabled

    # -- geometry ---------------------------------------------------------------

    def _measure(self) -> None:
        metrics = QFontMetrics(self.font())
        widest = 0
        for option in self._options:
            width = metrics.horizontalAdvance(str(option[1])) + 40
            if len(option) > 2 and option[2]:
                width += 26
            widest = max(widest, width)
        self._seg_w = max(self.MIN_SEGMENT, widest + 14)  # +14 leaves room for the check

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(max(1, len(self._options)) * self._seg_w + 2, self.HEIGHT)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def _index_of(self, value) -> int:
        for i, option in enumerate(self._options):
            if option[0] == value:
                return i
        return -1

    def _seg_width(self) -> float:
        return (self.width() - 2) / max(1, len(self._options))

    def _target_x(self) -> float:
        return 1 + max(0, self._index_of(self._value)) * self._seg_width()

    def resizeEvent(self, event) -> None:  # noqa: N802
        if self._laid_out_w != self.width():
            self._laid_out_w = self.width()
            self._x.jump(self._target_x())
        super().resizeEvent(event)

    def changeEvent(self, event) -> None:  # noqa: N802
        if event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._measure()
            self.updateGeometry()
        super().changeEvent(event)

    def _segment_at(self, pos) -> int:
        if not self._options:
            return -1
        index = int((pos.x() - 1) // max(1.0, self._seg_width()))
        return index if 0 <= index < len(self._options) else -1

    # -- input ------------------------------------------------------------------

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        index = self._segment_at(event.position())
        if index != self._hover:
            self._hover = index
            self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = -1
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._pressed = self._segment_at(event.position())
            self.setFocus(Qt.MouseFocusReason)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            index = self._segment_at(event.position())
            if index >= 0 and index == self._pressed and self._options[index][0] not in self._disabled:
                self.setValue(self._options[index][0])
            self._pressed = -1

    def keyPressEvent(self, event) -> None:  # noqa: N802
        step = 0
        key = event.key()
        if key in (Qt.Key_Right, Qt.Key_Down):
            step = -1 if self.layoutDirection() == Qt.RightToLeft and key == Qt.Key_Right else 1
        elif key in (Qt.Key_Left, Qt.Key_Up):
            step = 1 if self.layoutDirection() == Qt.RightToLeft and key == Qt.Key_Left else -1
        elif key in (Qt.Key_Home, Qt.Key_End):
            self._move_to_edge(first=(key == Qt.Key_Home))
            event.accept()
            return
        if step:
            self._move(step)
            event.accept()
            return
        super().keyPressEvent(event)

    def _enabled_indices(self) -> list[int]:
        return [i for i, o in enumerate(self._options) if o[0] not in self._disabled]

    def _move(self, step: int) -> None:
        indices = self._enabled_indices()
        if not indices:
            return
        current = self._index_of(self._value)
        candidates = [i for i in indices if (i - current) * step > 0]
        if candidates:
            pick = min(candidates, key=lambda i: abs(i - current))
            self.setValue(self._options[pick][0])

    def _move_to_edge(self, first: bool) -> None:
        indices = self._enabled_indices()
        if indices:
            self.setValue(self._options[indices[0] if first else indices[-1]][0])

    # -- painting ---------------------------------------------------------------

    def paintEvent(self, _event) -> None:  # noqa: N802
        if not self._options:
            return
        palette = pal()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        outer = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = outer.height() / 2
        painter.setPen(QPen(color(palette["outline"] if "outline" in palette else palette["border"]), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(outer, radius, radius)

        seg_w = self._seg_width()
        # Sliding highlight.
        inner = QRectF(self._x.value + 3, 4, seg_w - 6, self.height() - 8)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color(palette["secondary_container"]))
        painter.drawRoundedRect(inner, inner.height() / 2, inner.height() / 2)

        font = self.font()
        font.setWeight(font.Weight.DemiBold)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        selected_index = self._index_of(self._value)
        for i, option in enumerate(self._options):
            value, label = option[0], str(option[1])
            icon_name = option[2] if len(option) > 2 else None
            cell = QRectF(1 + i * seg_w, 0, seg_w, self.height())
            disabled = value in self._disabled
            is_selected = i == selected_index
            if i == self._hover and not is_selected and not disabled:
                painter.setPen(Qt.NoPen)
                painter.setBrush(color(palette["fg"], STATE["hover"]))
                hover_rect = cell.adjusted(3, 4, -3, -4)
                painter.drawRoundedRect(hover_rect, hover_rect.height() / 2, hover_rect.height() / 2)
            text_color = palette["on_secondary_container"] if is_selected else palette["fg"]
            alpha = STATE["disabled_content"] if disabled else 1.0
            painter.setPen(color(text_color, alpha))
            glyph = "check" if is_selected else icon_name
            glyph_w = 22 if glyph else 0
            text_w = min(metrics.horizontalAdvance(label), cell.width() - 24 - glyph_w)
            start = cell.center().x() - (text_w + glyph_w) / 2
            if glyph:
                pm = icons.pixmap(glyph, text_color, 16, 3)
                painter.setOpacity(alpha)
                painter.drawPixmap(QPointF(start, cell.center().y() - 8), pm)
                painter.setOpacity(1.0)
            text_rect = QRectF(start + glyph_w, 0, text_w + 2, self.height())
            elided = metrics.elidedText(label, Qt.ElideRight, int(text_w) + 1)
            painter.drawText(text_rect.translated(0, 0), Qt.AlignVCenter | Qt.AlignLeft, elided)
        if _keyboard_focus(self):
            _focus_ring(painter, outer, radius)
        painter.end()


# =============================================================================
# FilterChip / ChipGroup
# =============================================================================


class FilterChip(QAbstractButton):
    """Toggle chip. `caption` adds a small second line (e.g. an estimated size)."""

    CHECK_SLOT = 18  # width reserved for the check mark that slides in when selected

    def __init__(self, text: str = "", caption: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.setText(text)
        self._caption = caption
        self.setCheckable(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._hover = Tween(self, 0.0, self.update, "fast")
        self._check = Tween(self, 0.0, self.update, "spring")
        self.toggled.connect(lambda on: self._check.to(1.0 if on else 0.0))
        ui_kit.theme_changed().connect(self.update)

    def caption(self) -> str:
        return self._caption

    def setCaption(self, caption: str) -> None:  # noqa: N802
        self._caption = caption
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        metrics = QFontMetrics(self.font())
        widest = metrics.horizontalAdvance(self.text())
        if self._caption:
            widest = max(widest, int(metrics.horizontalAdvance(self._caption) * 0.85))
        return QSize(widest + self.CHECK_SLOT + 28, 52 if self._caption else 34)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover.to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover.to(0.0)
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = pal()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = min(rect.height() / 2, 18.0)
        checked = self.isChecked()
        enabled = self.isEnabled()
        fill = palette["secondary_container"] if checked else None
        content = palette["on_secondary_container"] if checked else palette["fg"]
        alpha = 1.0 if enabled else STATE["disabled_content"]
        path = rounded(rect, radius)
        if fill:
            painter.fillPath(path, color(fill, alpha))
        else:
            painter.setPen(QPen(color(palette.get("outline", palette["border"]), alpha), 1))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)
        if enabled and self._hover.value > 0.001:
            painter.fillPath(path, color(content, STATE["hover"] * self._hover.value))
        if self.isDown() and enabled:
            painter.fillPath(path, color(content, STATE["pressed"]))

        font = self.font()
        font.setWeight(font.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(color(content, alpha))
        t = max(0.0, min(1.0, self._check.value))
        # Content is centred; when selected, a check slides in on the left and
        # the text makes room for it.
        small = self.font()
        small.setPointSizeF(max(7.0, (small.pointSizeF() or 10.5) * 0.85))
        label_w = QFontMetrics(font).horizontalAdvance(self.text())
        caption_w = QFontMetrics(small).horizontalAdvance(self._caption) if self._caption else 0
        block_w = max(label_w, caption_w)
        start = rect.center().x() - (block_w + self.CHECK_SLOT * t) / 2
        text_x = start + self.CHECK_SLOT * t
        if self._caption:
            top = QRectF(text_x, rect.y() + 6, block_w + 4, 22)
            painter.drawText(top, Qt.AlignVCenter | Qt.AlignLeft, self.text())
            painter.setFont(small)
            painter.setPen(color(palette["on_secondary_container"] if checked else palette["muted"], alpha))
            bottom = QRectF(text_x, rect.y() + 26, block_w + 4, 18)
            painter.drawText(bottom, Qt.AlignVCenter | Qt.AlignLeft, self._caption)
        else:
            painter.drawText(
                QRectF(text_x, rect.y(), block_w + 4, rect.height()), Qt.AlignVCenter | Qt.AlignLeft, self.text()
            )
        if t > 0.01:
            painter.setOpacity(min(1.0, t))
            pm = icons.pixmap("check", content, 14, 3)
            painter.drawPixmap(QPointF(start, rect.center().y() - 7), pm)
            painter.setOpacity(1.0)
        if _keyboard_focus(self):
            _focus_ring(painter, rect, radius)
        painter.end()


class ChipGroup(QWidget):
    """A wrapping row of FilterChips.

    group = ChipGroup(exclusive=True)
    group.addChip("1080", "1080p", caption="~148 MB")
    group.valueChanged.connect(...)          # exclusive: the chosen value
    group.valuesChanged.connect(...)         # multiple: list of chosen values
    """

    valueChanged = Signal(object)
    valuesChanged = Signal(list)

    SPACING = 8

    def __init__(self, exclusive: bool = True, parent: QWidget | None = None):
        super().__init__(parent)
        self._exclusive = exclusive
        self._chips = {}
        self._order: list = []
        policy = QSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    # Chips are positioned by hand (no QLayout subclass), which keeps wrapping
    # simple and avoids Python-subclassed layouts, which are fragile in PySide.
    def _reflow(self, width: int, apply: bool) -> int:
        x = y = row_h = 0
        for value in self._order:
            chip = self._chips[value]
            hint = chip.sizeHint()
            if x + hint.width() > width and row_h > 0:
                x = 0
                y += row_h + self.SPACING
                row_h = 0
            if apply:
                chip.setGeometry(x, y, hint.width(), hint.height())
            x += hint.width() + self.SPACING
            row_h = max(row_h, hint.height())
        return y + row_h

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._reflow(self.width(), True)
        super().resizeEvent(event)

    def _changed(self) -> None:
        self._reflow(self.width(), True)
        self.updateGeometry()

    def addChip(self, value, text: str, caption: str = "", checked: bool = False) -> FilterChip:  # noqa: N802
        chip = FilterChip(text, caption)
        chip.setParent(self)
        chip.setAccessibleName(text)
        self._chips[value] = chip
        self._order.append(value)
        chip.toggled.connect(lambda on, v=value: self._on_toggled(v, on))
        chip.show()
        if checked:
            chip.setChecked(True)
        self._changed()
        return chip

    def clear(self) -> None:
        for chip in self._chips.values():
            chip.hide()
            chip.setParent(None)
            chip.deleteLater()
        self._chips.clear()
        self._order.clear()
        self._changed()

    def chip(self, value) -> FilterChip | None:
        return self._chips.get(value)

    def values(self) -> list:
        return [v for v in self._order if self._chips[v].isChecked()]

    def value(self):
        chosen = self.values()
        return chosen[0] if chosen else None

    def setValues(self, values: Iterable) -> None:  # noqa: N802
        wanted = set(values)
        for value, chip in self._chips.items():
            chip.setChecked(value in wanted)

    def setValue(self, value) -> None:  # noqa: N802
        self.setValues([value])

    def _on_toggled(self, value, on: bool) -> None:
        if self._exclusive:
            if on:
                for other, chip in self._chips.items():
                    if other != value and chip.isChecked():
                        chip.blockSignals(True)
                        chip.setChecked(False)
                        chip.blockSignals(False)
                        chip._check.to(0.0)
                        chip.update()
                self.valueChanged.emit(value)
            elif not self.values():
                # A single-choice group never ends up empty: re-check the chip.
                self._chips[value].blockSignals(True)
                self._chips[value].setChecked(True)
                self._chips[value].blockSignals(False)
                # N7: the chip's own toggled handler already animated the
                # check mark away; bring it back.
                self._chips[value]._check.to(1.0)
                self._chips[value].update()
            return
        self.valuesChanged.emit(self.values())

    def sizeHint(self) -> QSize:  # noqa: N802
        width = max(200, self.width())
        return QSize(width, self._reflow(width, False))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        widest = max((c.sizeHint().width() for c in self._chips.values()), default=0)
        return QSize(widest, self._reflow(max(widest, 1), False))

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._reflow(max(1, width), False)


# =============================================================================
# Switch
# =============================================================================


class Switch(QAbstractButton):
    """52x32 Material switch. Use like a checkbox: isChecked(), toggled(bool)."""

    def __init__(self, checked: bool = False, parent: QWidget | None = None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._pos = Tween(self, 1.0 if checked else 0.0, self.update, "spring")
        self._hover = Tween(self, 0.0, self.update, "fast")
        if checked:
            self.setChecked(True)
        self.toggled.connect(lambda on: self._pos.to(1.0 if on else 0.0))
        ui_kit.theme_changed().connect(self.update)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(52, 32)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover.to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover.to(0.0)
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = pal()
        p = max(0.0, min(1.0, self._pos.value))
        alpha = 1.0 if self.isEnabled() else STATE["disabled_content"]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        track = QRectF(2, 4, 48, 24)
        on = self.isChecked()
        track_on = palette["accent"]
        track_off = (
            palette["surface_container_highest"] if "surface_container_highest" in palette else palette["surface_high"]
        )
        painter.setBrush(color(track_on if on else track_off, alpha))
        if on:
            painter.setPen(Qt.NoPen)
        else:
            painter.setPen(QPen(color(palette.get("outline", palette["border"]), alpha), 2))
        painter.drawRoundedRect(track, 12, 12)
        # Thumb grows from 16 (off) to 24 (on) and slides.
        diameter = 16 + 8 * p + (2 if self.isDown() else 0)
        cx = track.left() + 12 + (track.width() - 24) * p
        cy = track.center().y()
        if self._hover.value > 0.01 and self.isEnabled():
            halo = color(palette["accent"] if on else palette["fg"], STATE["hover"] * self._hover.value)
            painter.setPen(Qt.NoPen)
            painter.setBrush(halo)
            painter.drawEllipse(QPointF(cx, cy), 20, 20)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color(palette["accent_fg"] if on else palette.get("outline", palette["muted"]), alpha))
        painter.drawEllipse(QPointF(cx, cy), diameter / 2, diameter / 2)
        if p > 0.5:
            painter.setOpacity((p - 0.5) * 2)
            painter.drawPixmap(QPointF(cx - 7, cy - 7), icons.pixmap("check", palette["accent"], 14, 3))
            painter.setOpacity(1.0)
        if _keyboard_focus(self):
            _focus_ring(painter, QRectF(0, 1, 52, 30), 15)
        painter.end()


# =============================================================================
# TextField
# =============================================================================


class TextField(QWidget):
    """Filled text field with a floating label.

    field = TextField("Download folder", icon="folder", clearable=True)
    field.set_error("Folder doesn't exist")   # red outline + message
    field.set_helper("Where files are saved") # shown when there's no error
    """

    textChanged = Signal(str)
    returnPressed = Signal()

    FIELD_H = 56

    def __init__(
        self,
        label: str = "",
        text: str = "",
        placeholder: str = "",
        icon: str | None = None,
        clearable: bool = False,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._label = label
        self._icon = icon
        self._clearable = clearable
        self._helper = ""
        self._error = ""
        self._focused = False
        self._clear_hover = False
        self.edit = QLineEdit(self)
        self.edit.setStyleSheet("QLineEdit { background: transparent; border: none; padding: 0; }")
        self.edit.setPlaceholderText(placeholder)
        self.edit.setFrame(False)
        self.edit.setText(text)
        self.edit.textChanged.connect(self._on_text)
        self.edit.returnPressed.connect(self.returnPressed.emit)
        self.edit.installEventFilter(self)
        self.setFocusProxy(self.edit)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._float = Tween(self, 1.0 if text else 0.0, self.update, "standard")
        self._line = Tween(self, 0.0, self.update, "standard")
        if label:
            self.edit.setAccessibleName(label)
        ui_kit.theme_changed().connect(self.update)
        self._place()

    # -- API ---------------------------------------------------------------------

    def text(self) -> str:
        return self.edit.text()

    def setText(self, text: str) -> None:  # noqa: N802
        self.edit.setText(text)

    def set_error(self, message: str) -> None:
        self._error = message
        self.updateGeometry()
        self.update()

    def set_helper(self, message: str) -> None:
        self._helper = message
        self.updateGeometry()
        self.update()

    def error(self) -> str:
        return self._error

    def floated(self) -> bool:
        return self._float.target >= 0.5

    # -- internals ---------------------------------------------------------------

    def _support_text(self) -> str:
        return self._error or self._helper

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(260, self.FIELD_H + (22 if self._support_text() else 0))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(120, self.sizeHint().height())

    def _left_pad(self) -> int:
        return 16 + (36 if self._icon else 0)

    def _right_pad(self) -> int:
        return 16 + (28 if self._clearable and self.edit.text() else 0)

    def _place(self) -> None:
        top = 22 if self._label else 16
        self.edit.setGeometry(
            self._left_pad(),
            top,
            max(10, self.width() - self._left_pad() - self._right_pad()),
            self.FIELD_H - top - 6,
        )

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._place()
        super().resizeEvent(event)

    def _on_text(self, text: str) -> None:
        self._float.to(1.0 if (text or self._focused) else 0.0)
        self._place()
        self.update()
        self.textChanged.emit(text)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.edit:
            if event.type() == QEvent.FocusIn:
                self._focused = True
                self._float.to(1.0)
                self._line.to(1.0)
            elif event.type() == QEvent.FocusOut:
                self._focused = False
                self._float.to(1.0 if self.edit.text() else 0.0)
                self._line.to(0.0)
        return False

    def _clear_rect(self) -> QRectF:
        return QRectF(self.width() - 40, (self.FIELD_H - 24) / 2, 24, 24)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        over = bool(self._clearable and self.edit.text() and self._clear_rect().contains(event.position()))
        if over != self._clear_hover:
            self._clear_hover = over
            self.setCursor(Qt.PointingHandCursor if over else Qt.IBeamCursor)
            self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if (
            event.button() == Qt.LeftButton
            and self._clearable
            and self.edit.text()
            and self._clear_rect().contains(event.position())
        ):
            self.edit.clear()
        self.edit.setFocus(Qt.MouseFocusReason)

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = pal()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        box = QRectF(0, 0, self.width(), self.FIELD_H)
        enabled = self.isEnabled()
        fill = palette.get("surface_container_highest", palette["surface_high"])
        painter.setPen(Qt.NoPen)
        painter.setBrush(color(fill, 1.0 if enabled else STATE["disabled_container"] * 4))
        painter.drawRoundedRect(box, 12, 12)

        error = bool(self._error)
        accent = palette.get("error", palette["danger"]) if error else palette["accent"]
        line_color = accent if (self._focused or error) else palette.get("outline", palette["muted"])
        # Bottom indicator: a thin line along the bottom edge (clipped to the
        # rounded box); when focused a thicker accent line grows from the centre.
        painter.save()
        painter.setClipPath(rounded(box, 12))
        painter.setPen(Qt.NoPen)
        painter.setBrush(color(line_color))
        painter.drawRect(QRectF(0, self.FIELD_H - 1, self.width(), 1))
        grow = 1.0 if error else max(0.0, min(1.0, self._line.value))
        if grow > 0.001:
            half = self.width() / 2 * grow
            painter.setBrush(color(accent))
            painter.drawRect(QRectF(self.width() / 2 - half, self.FIELD_H - 2, half * 2, 2))
        painter.restore()

        if self._icon:
            painter.drawPixmap(QPointF(16, (self.FIELD_H - 20) / 2), icons.pixmap(self._icon, palette["muted"], 20, 3))

        if self._label:
            t = max(0.0, min(1.0, self._float.value))
            font = self.font()
            big = font.pointSizeF() if font.pointSizeF() > 0 else 10.5
            font.setPointSizeF(big - (big * 0.25) * t)
            painter.setFont(font)
            painter.setPen(color(accent if (self._focused or error) else palette["muted"]))
            y_rest = (self.FIELD_H - QFontMetrics(font).height()) / 2
            y_float = 6
            y = y_rest + (y_float - y_rest) * t
            painter.drawText(QPointF(self._left_pad(), y + QFontMetrics(font).ascent()), self._label)

        if self._clearable and self.edit.text():
            rect = self._clear_rect()
            if self._clear_hover:
                painter.setPen(Qt.NoPen)
                painter.setBrush(color(palette["fg"], STATE["hover"]))
                painter.drawEllipse(rect)
            painter.drawPixmap(QPointF(rect.x() + 4, rect.y() + 4), icons.pixmap("x", palette["muted"], 16, 3))

        support = self._support_text()
        if support:
            small = self.font()
            small.setPointSizeF(max(7.5, (small.pointSizeF() or 10.5) * 0.85))
            painter.setFont(small)
            painter.setPen(color(palette.get("error", palette["danger"]) if error else palette["muted"]))
            painter.drawText(QPointF(16, self.FIELD_H + 16), support)
        painter.end()


# =============================================================================
# WavyProgress
# =============================================================================


class WavyProgress(QWidget):
    """Progress bar with a wavy active segment while work is running.

    value is 0-100. Set indeterminate=True when the amount is unknown. When
    value reaches 100 the wave flattens. With reduced motion the wave is static.
    """

    def __init__(self, value: float = 0.0, indeterminate: bool = False, parent: QWidget | None = None):
        super().__init__(parent)
        self._value = clamp_pct(value)
        self._indeterminate = indeterminate
        self._phase = 0.0
        self._amp = Tween(self, 1.0, self.update, "standard")
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._advance)
        self.setMinimumHeight(16)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        ui_kit.theme_changed().connect(self.update)
        self._sync_timer()

    def value(self) -> float:
        return self._value

    def setValue(self, value: float) -> None:  # noqa: N802
        self._value = clamp_pct(value)
        self._amp.to(0.0 if self._value >= 100.0 else 1.0)
        self._sync_timer()
        self.update()

    def setIndeterminate(self, flag: bool) -> None:  # noqa: N802
        self._indeterminate = bool(flag)
        self._sync_timer()
        self.update()

    def isIndeterminate(self) -> bool:  # noqa: N802
        return self._indeterminate

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(200, 16)

    def _animating(self) -> bool:
        return (self._indeterminate or self._value < 100.0) and not reduced()

    def _sync_timer(self) -> None:
        if self._animating() and self.isVisible():
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def showEvent(self, event) -> None:  # noqa: N802
        self._sync_timer()
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def _advance(self) -> None:
        self._phase = (self._phase + 0.22) % (math.tau * 100)
        self.update()

    def _wave(self, x0: float, x1: float, cy: float, amp: float) -> QPainterPath:
        path = QPainterPath()
        step = 2.0
        x = x0
        path.moveTo(x0, cy + amp * math.sin(x0 / 7.0 - self._phase))
        while x < x1:
            x = min(x1, x + step)
            path.lineTo(x, cy + amp * math.sin(x / 7.0 - self._phase))
        return path

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = pal()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w, cy = float(self.width()), self.height() / 2.0
        pad = 3.0
        track = color(palette["secondary_container"])
        active = color(palette["accent"])
        painter.setBrush(Qt.NoBrush)
        pen = QPen(track, 4)
        pen.setCapStyle(Qt.RoundCap)
        amp = 3.0 * max(0.0, min(1.0, self._amp.value))
        if reduced():
            amp = min(amp, 2.0)

        if self._indeterminate:
            painter.setPen(pen)
            painter.drawLine(QPointF(pad, cy), QPointF(w - pad, cy))
            seg = (w - 2 * pad) * 0.35
            travel = (w - 2 * pad) + seg
            head = (self._phase * 14) % travel - seg + pad
            x0, x1 = max(pad, head), min(w - pad, head + seg)
            if x1 > x0:
                pen.setColor(active)
                painter.setPen(pen)
                painter.drawPath(self._wave(x0, x1, cy, amp))
            painter.end()
            return

        end = pad + (w - 2 * pad) * (self._value / 100.0)
        gap = 5.0
        if self._value < 100.0:
            painter.setPen(pen)
            painter.drawLine(QPointF(min(w - pad, end + gap), cy), QPointF(w - pad, cy))
        if end > pad + 0.5:
            pen.setColor(active)
            painter.setPen(pen)
            painter.drawPath(self._wave(pad, end, cy, amp))
        painter.end()


# =============================================================================
# Skeleton
# =============================================================================


class Skeleton(QWidget):
    """Rounded placeholder block with a moving shimmer. Show these while a
    playlist or preview is loading, then swap in the real widgets."""

    def __init__(self, width: int | None = None, height: int = 16, radius: int = 8, parent: QWidget | None = None):
        super().__init__(parent)
        self._radius = radius
        self._phase = 0.0
        if width:
            self.setFixedWidth(width)
        self.setFixedHeight(height)
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._advance)
        ui_kit.theme_changed().connect(self.update)

    def _advance(self) -> None:
        self._phase = (self._phase + 0.025) % 1.0
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802
        if not reduced():
            self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        from PySide6.QtGui import QLinearGradient

        palette = pal()
        base = palette.get("surface_container_high", palette["surface_high"])
        light = palette.get("surface_container_highest", palette["border"])
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect())
        path = rounded(rect, min(self._radius, rect.height() / 2))
        painter.fillPath(path, color(base))
        if not reduced():
            w = max(1.0, rect.width())
            x = -w * 0.5 + self._phase * w * 2.0
            gradient = QLinearGradient(x, 0, x + w * 0.6, 0)
            gradient.setColorAt(0.0, color(light, 0.0))
            gradient.setColorAt(0.5, color(light, 0.9))
            gradient.setColorAt(1.0, color(light, 0.0))
            painter.setClipPath(path)
            painter.fillRect(rect, gradient)
        painter.end()


# =============================================================================
# ElevatedCard
# =============================================================================


class ElevatedCard(ui_kit.Card):
    """ui.toolkit.kit.Card with a drop shadow that rises while the pointer is over it."""

    def __init__(self, interactive: bool = False, rest: int = 1, hover: int = 2, parent: QWidget | None = None):
        super().__init__(interactive=interactive, parent=parent)
        self.setProperty("elevated", True)
        hover_lift(self, rest, hover)
