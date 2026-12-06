"""Glass surfaces: translucent, bordered, highlighted layers for floating UI.

Qt cannot blur what is behind a widget, so "glass" here is a painted look: a
tinted vertical gradient, a hairline border that is brighter at the top, and an
inner top highlight. The real blur comes from the window material (Mica or
Acrylic) that AppearanceManager already sets. Put glass on floating or
top-level layers (rail, top bar, dialogs, toasts, menus) and keep content on
solid tonal surfaces so lists stay readable.

"Reduce transparency" swaps every glass surface for a solid tonal fill.
"""
from __future__ import annotations

import time
from typing import Dict, Optional

from PySide6.QtCore import QRectF, Qt, Signal, QObject
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFrame, QGraphicsDropShadowEffect, QWidget

from ui.toolkit import kit

# Strength levels. "bold" is the default: the translucency is plainly visible.
STRENGTHS: Dict[str, Dict[str, float]] = {
    "subtle": {"tint_top": 0.80, "tint_bottom": 0.72, "border": 0.10, "highlight": 0.06, "shadow": 0.18},
    "balanced": {"tint_top": 0.66, "tint_bottom": 0.54, "border": 0.16, "highlight": 0.10, "shadow": 0.26},
    "bold": {"tint_top": 0.52, "tint_bottom": 0.38, "border": 0.24, "highlight": 0.16, "shadow": 0.34},
}
DEFAULT_STRENGTH = "bold"


class _Options(QObject):
    changed = Signal()


_options: Optional[_Options] = None
_strength = DEFAULT_STRENGTH
_reduced = False
_HC_SECONDS = 2.0                                   # how long the OS answer for "high contrast" is reused
_hc = {"at": 0.0, "value": False, "known": False}


def _opts() -> _Options:
    global _options
    if _options is None:
        _options = _Options()
    return _options


def options_changed() -> Signal:
    return _opts().changed


def set_strength(name: str) -> None:
    global _strength
    if name in STRENGTHS and name != _strength:
        _strength = name
        _opts().changed.emit()


def strength() -> str:
    return _strength


def set_reduce_transparency(value: bool) -> None:
    global _reduced
    if bool(value) != _reduced:
        _reduced = bool(value)
        _opts().changed.emit()


def _high_contrast() -> bool:
    """The OS high-contrast flag, asked at most every couple of seconds (on Linux the question starts a process,
    and glass is painted many times a second). A change is announced through ``options_changed``."""
    now = time.monotonic()
    if _hc["known"] and now - _hc["at"] < _HC_SECONDS:
        return _hc["value"]
    value = bool(kit.high_contrast_enabled())
    changed = _hc["known"] and value != _hc["value"]
    _hc.update(at=now, value=value, known=True)
    if changed:
        _opts().changed.emit()
    return value


def reduce_transparency() -> bool:
    """True when the user turned transparency off, or the system is in high contrast."""
    return _reduced or _high_contrast()


def _alpha(color: QColor, value: float) -> QColor:
    color.setAlphaF(max(0.0, min(1.0, value)))      # an out-of-range value would only make Qt print a warning
    return color


def tokens(palette: Optional[dict] = None, name: Optional[str] = None) -> Dict[str, object]:
    """Glass colours for a palette: tint, border, highlight and shadow, with alpha applied."""
    p = palette or kit.pal()
    s = STRENGTHS[name or _strength]
    dark = QColor(p["bg"]).lightness() < 128
    base_top = QColor(p["surface_container_high"])
    base_bottom = QColor(p["surface_container_low"])
    light = QColor("#FFFFFF") if dark else QColor(p["fg"])
    tint_top, tint_bottom = _alpha(QColor(base_top), s["tint_top"]), _alpha(QColor(base_bottom), s["tint_bottom"])
    border_hi = _alpha(QColor("#FFFFFF"), s["border"] * (1.6 if dark else 3.0))
    # On a light surface a white edge hardly shows, so the rest of the edge is a little stronger there.
    border_lo = _alpha(QColor(light), s["border"] * (0.35 if dark else 0.45))
    highlight = _alpha(QColor("#FFFFFF"), s["highlight"] * (1.0 if dark else 3.0))
    shadow = _alpha(QColor(p["shadow"]), s["shadow"])
    return {"tint_top": tint_top, "tint_bottom": tint_bottom, "border_hi": border_hi, "border_lo": border_lo,
            "highlight": highlight, "shadow": shadow, "solid": QColor(p["surface_container_high"]),
            "solid_border": QColor(p["outline_variant"])}


def paint_glass(painter: QPainter, rect: QRectF, radius: float, palette: Optional[dict] = None,
                solid: Optional[bool] = None, floor: float = 0.0) -> None:
    """Draw one glass panel into ``rect``. ``solid`` forces the reduced-transparency look.

    ``floor`` is the least opacity the tint may have: dialogs pass about 0.85 so
    form text stays readable over whatever is behind them."""
    inner = rect.adjusted(0.5, 0.5, -0.5, -0.5)
    path = QPainterPath()
    path.addRoundedRect(inner, radius, radius)
    paint_glass_path(painter, path, inner, palette, solid, floor)


def paint_glass_path(painter: QPainter, path: QPainterPath, inner: QRectF, palette: Optional[dict] = None,
                     solid: Optional[bool] = None, floor: float = 0.0) -> None:
    """Glass fill, top highlight and hairline border for any closed ``path`` inside ``inner``."""
    t = tokens(palette)
    for key in ("tint_top", "tint_bottom"):
        if t[key].alphaF() < floor:
            t[key].setAlphaF(floor)
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    if solid if solid is not None else reduce_transparency():
        painter.fillPath(path, t["solid"])
        painter.setPen(QPen(t["solid_border"], 1))
        painter.drawPath(path)
        painter.restore()
        return
    fill = QLinearGradient(inner.topLeft(), inner.bottomLeft())
    fill.setColorAt(0.0, t["tint_top"])
    fill.setColorAt(1.0, t["tint_bottom"])
    painter.fillPath(path, fill)
    # Inner highlight: a soft light band along the top edge, clipped to the shape.
    painter.save()
    painter.setClipPath(path)
    band = QLinearGradient(inner.topLeft(), QRectF(inner).translated(0, inner.height() * 0.45).topLeft())
    top = QColor(t["highlight"])
    clear = QColor(top)
    clear.setAlpha(0)
    band.setColorAt(0.0, top)
    band.setColorAt(1.0, clear)
    painter.fillRect(QRectF(inner.left(), inner.top(), inner.width(), inner.height() * 0.45), band)
    painter.restore()
    # Hairline border, brighter at the top-left like light catching an edge.
    edge = QLinearGradient(inner.topLeft(), inner.bottomRight())
    edge.setColorAt(0.0, t["border_hi"])
    edge.setColorAt(0.5, t["border_lo"])
    edge.setColorAt(1.0, t["border_lo"])
    painter.setPen(QPen(edge, 1))
    painter.setBrush(Qt.NoBrush)
    painter.drawPath(path)
    painter.restore()


class GlassFrame(QFrame):
    """A frame that paints itself as glass. Children are normal widgets; leave their backgrounds transparent."""

    def __init__(self, parent: Optional[QWidget] = None, radius: float = 20.0, shadow: bool = False) -> None:
        super().__init__(parent)
        self._radius = float(radius)
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setAutoFillBackground(False)
        self._shadow: Optional[QGraphicsDropShadowEffect] = None
        if shadow:
            self.set_shadow(True)
        # Bound methods of this widget: Qt drops the connections when it is deleted (a lambda would outlive it).
        kit.theme_changed().connect(self._refresh)
        options_changed().connect(self._refresh)

    def radius(self) -> float:
        return self._radius

    def set_radius(self, radius: float) -> None:
        self._radius = float(radius)
        self.update()

    def set_shadow(self, enabled: bool) -> None:
        if enabled and self._shadow is None:
            self._shadow = QGraphicsDropShadowEffect(self)
            self._shadow.setBlurRadius(32)
            self._shadow.setOffset(0, 8)
            self.setGraphicsEffect(self._shadow)
            self._refresh()
        elif not enabled and self._shadow is not None:
            self.setGraphicsEffect(None)
            self._shadow = None

    def _refresh(self, *_ignored) -> None:
        if self._shadow is not None:
            self._shadow.setColor(tokens()["shadow"])
            self._shadow.setEnabled(not reduce_transparency())
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        paint_glass(painter, QRectF(self.rect()), self._radius)


def glass_qss(palette: dict, material_on: bool) -> str:
    """Stylesheet to append after the app stylesheet: translucent rail and top bar.

    Without a window material (Windows 10, Linux) the backdrop is the plain
    window colour, so the glass falls back to a lightly tinted solid.
    """
    from core.base import with_alpha
    if reduce_transparency():
        return (f"#sidebar, #topBar {{ background: {palette['surface_container_high']}; }}\n"
                f"QGroupBox#addBox, QTabWidget#torrentTabs::pane {{ background: {palette['surface_container_high']}; }}")
    s = STRENGTHS[_strength]
    alpha = s["tint_top"] if material_on else max(s["tint_top"], 0.9)
    edge = with_alpha("#FFFFFF" if QColor(palette["bg"]).lightness() < 128 else palette["fg"], s["border"] * 0.8)
    return f"""
    /* ---- glass layers ---- */
    #sidebar, #topBar {{ background: {with_alpha(palette['surface_container_high'], alpha)}; }}
    #sidebar {{ border-right: 1px solid {edge}; }}
    #topBar {{ border-bottom: 1px solid {edge}; }}
    QGroupBox#addBox {{
        background: {with_alpha(palette['surface_container_high'], alpha)};
        border: 1px solid {edge};
        border-radius: 24px;
        margin-top: 14px;
        padding-top: 10px;
    }}
    QMenu {{ background: {with_alpha(palette['surface_container'], max(alpha, 0.9))}; border: 1px solid {edge}; }}
    QFrame[toast="true"] {{
        background: {with_alpha(palette['surface_container_highest'], max(alpha, 0.9))};
        border: 1px solid {edge};
        border-radius: 20px;
    }}
    QFrame[toast="true"][level="success"] {{ border-left: 3px solid {palette['success']}; }}
    QFrame[toast="true"][level="warning"] {{ border-left: 3px solid {palette['warning']}; }}
    QFrame[toast="true"][level="error"] {{ border-left: 3px solid {palette['danger']}; }}
    QFrame[toast="true"][level="info"] {{ border-left: 3px solid {palette['accent']}; }}
    QTabWidget#settingsTabs QGroupBox {{
        background: {with_alpha(palette['surface_container'], max(alpha, 0.85))};
        border: 1px solid {edge};
        border-radius: 20px;
        margin-top: 16px;
        padding: 14px 10px 10px 10px;
    }}
    QTabWidget#settingsTabs QGroupBox::title {{ subcontrol-origin: margin; left: 16px; padding: 0 8px; font-weight: 600; }}
    QTabWidget#torrentTabs::pane {{
        background: {with_alpha(palette['surface_container_high'], alpha)};
        border: 1px solid {edge};
        border-radius: 20px;
        top: 8px;
    }}
    QGroupBox#addBox::title {{ subcontrol-origin: margin; left: 18px; padding: 0 8px; }}
    """
