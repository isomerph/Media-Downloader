"""Status widgets for the Queue, History and Statistics pages (Part 7) (split out of kit.py)."""

import re

from PySide6.QtCore import (
    QRectF,
    QSize,
    Qt,
    QVariantAnimation,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QPainter,
    QPainterPath,
)
from PySide6.QtWidgets import (
    QLabel,
    QSizePolicy,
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
from ui.toolkit.kit_widgets import WavyProgress
from ui.toolkit.motion import motion

# ============================================================================
# status_widgets - Status widgets for the Queue, History and Statistics pages (Part 7).
# ============================================================================

_TONES = {
    "downloading": "active",
    "verifying": "active",
    "active": "active",
    "done": "success",
    "completed": "success",
    "success": "success",
    "failed": "error",
    "error": "error",
    "paused": "warning",
    "canceled": "warning",
    "cancelled": "warning",
}


def tone_for_status(status: str) -> str:
    """Map a queue/history status ('Downloading', 'done', 'Failed'...) to a tone."""
    return _TONES.get(str(status or "").strip().lower(), "neutral")


def tone_colors(tone: str) -> tuple[QColor, QColor]:
    """(background, text) colours for a tone in the current theme."""
    p = pal()
    if tone == "active":
        return QColor(p["container"]), QColor(p["on_container"])
    if tone == "success":
        return color(p["success"], 0.18), QColor(p["success"])
    if tone == "error":
        return QColor(p["error_container"]), QColor(p["on_error_container"])
    if tone == "warning":
        return color(p["warning"], 0.20), QColor(p["warning"])
    return QColor(p["secondary_container"]), QColor(p["on_secondary_container"])


class StatusChip(QLabel):
    """A QLabel (so text()/setText() keep working) painted as a rounded pill."""

    def __init__(self, text: str = "", tone: str = "neutral", parent=None):
        super().__init__(text, parent)
        self._tone = tone
        self.setProperty("role", "chip")
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setStyleSheet("QLabel { background: transparent; border: none; padding: 0; }")
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.setAlignment(Qt.AlignCenter)

    def tone(self) -> str:
        return self._tone

    def set_tone(self, tone: str) -> None:
        if tone != self._tone:
            self._tone = tone
            self.update()

    def _font(self) -> QFont:
        font = QFont(self.font())
        font.setWeight(QFont.DemiBold)
        font.setPointSizeF(max(8.0, font.pointSizeF() - 1))
        return font

    def sizeHint(self) -> QSize:  # noqa: N802
        metrics = QFontMetrics(self._font())
        return QSize(metrics.horizontalAdvance(self.text()) + 24, metrics.height() + 10)

    minimumSizeHint = sizeHint  # noqa: N815

    def paintEvent(self, _event) -> None:  # noqa: N802
        if not self.text():
            return
        background, foreground = tone_colors(self._tone)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, rect.height() / 2.0, rect.height() / 2.0)
        painter.fillPath(path, background)
        painter.setFont(self._font())
        painter.setPen(foreground)
        text = painter.fontMetrics().elidedText(self.text(), Qt.ElideRight, int(rect.width() - 16))
        painter.drawText(rect, Qt.AlignCenter, text)
        painter.end()


class CardProgress(WavyProgress):
    """WavyProgress that also answers the QProgressBar calls the cards make."""

    def __init__(self, parent=None):
        super().__init__(0.0, False, parent)
        self.setMinimumHeight(12)
        self.setFixedHeight(14)

    _waving = True

    def set_waving(self, flag: bool) -> None:
        """Wave only while data is flowing; paused / finished bars sit flat."""
        self._waving = bool(flag)
        self.setValue(self.value())

    def setValue(self, value: float) -> None:  # noqa: N802
        super().setValue(value)
        if not self._waving:
            self._amp.to(0.0)
            self._sync_timer()

    def _animating(self) -> bool:
        return self._waving and super()._animating()

    def setRange(self, _low: int, _high: int) -> None:  # noqa: N802
        pass  # always 0-100

    def setTextVisible(self, _flag: bool) -> None:  # noqa: N802
        pass

    def minimum(self) -> int:
        return 0

    def maximum(self) -> int:
        return 100


# ---------------------------------------------------------------------------
# Count-up numbers
# ---------------------------------------------------------------------------

_NUMBER = re.compile(r"^(?P<prefix>[^\d\-]*)(?P<num>-?\d[\d,]*(?:\.\d+)?)(?P<suffix>.*)$", re.S)


def parse_number(text: str) -> tuple[str, float, int, str] | None:
    """'3.4 GB' -> ('', 3.4, 1, ' GB'); '1,204' -> ('', 1204.0, 0, '') (comma kept
    via the grouped flag in format_number); '-' -> None."""
    match = _NUMBER.match(text or "")
    if not match:
        return None
    raw = match.group("num")
    decimals = len(raw.split(".")[1]) if "." in raw else 0
    number = float(raw.replace(",", ""))
    if number != number or number in (float("inf"), float("-inf")):
        return None  # a huge digit string overflows to infinity; show it as plain text
    return match.group("prefix"), number, decimals, match.group("suffix")


def format_number(value: float, decimals: int, grouped: bool) -> str:
    return f"{value:,.{decimals}f}" if grouped else f"{value:.{decimals}f}"


class CountUpLabel(QLabel):
    """setText() still shows text at once when there is nothing to animate;
    use animate_to(text) to count from the last number to the new one."""

    DURATION = "emphasized"

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._tick)
        self._anim.finished.connect(self._finish)
        self._target = text
        self._parts: tuple[str, float, int, str] | None = None
        self._grouped = False
        self._shown = parse_number(text)

    def animate_to(self, text: str) -> None:
        self._anim.stop()
        self._target = text
        new = parse_number(text)
        old = self._shown
        ms = motion.duration(self.DURATION)
        if (
            new is None
            or old is None
            or ms <= 0
            or not self.isVisible()
            or new[0] != old[0]
            or new[3] != old[3]
            or abs(new[1] - old[1]) < 1e-9
        ):
            self._set_final(text)
            return
        self._parts = new
        self._grouped = "," in text
        self._anim.setStartValue(float(old[1]))
        self._anim.setEndValue(float(new[1]))
        self._anim.setDuration(ms)
        self._anim.setEasingCurve(motion.easing(self.DURATION))
        self._anim.start()

    def _tick(self, value) -> None:
        prefix, _num, decimals, suffix = self._parts
        shown = float(value)
        if decimals == 0:
            shown = round(shown)
        self.setText(prefix + format_number(shown, decimals, self._grouped) + suffix)

    def _finish(self) -> None:
        self._set_final(self._target)

    def _set_final(self, text: str) -> None:
        self.setText(text)
        self._shown = parse_number(text)

    def finish_now(self) -> None:
        """Jump to the final text (used when the window closes or in tests)."""
        self._anim.stop()
        self._set_final(self._target)
