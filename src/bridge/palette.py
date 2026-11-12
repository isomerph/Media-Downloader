"""Expressive colour roles for the Qt Quick interface (Qt-free except extract_accent).

One *seed* colour produces a whole tonal palette, the way LastWave recolours its
interface from album art. ``derive_roles`` is pure so it is easy to test;
``extract_accent`` reads an image and picks a seed from it.
"""

import colorsys
from typing import Dict, Iterable, Optional, Tuple

DEFAULT_SEED = "#A8503F"          # warm rose-brown, close to the reference's default palette
SUCCESS = {"dark": "#8FD98F", "light": "#1B6B2F"}
WARNING = {"dark": "#F2C14E", "light": "#7A5500"}
DANGER = {"dark": "#FFB4A8", "light": "#B3261E"}


def hex_to_rgb(value: str) -> Tuple[float, float, float]:
    value = value.lstrip("#")
    if len(value) == 3:
        value = "".join(c * 2 for c in value)
    return tuple(int(value[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def rgb_to_hex(rgb: Tuple[float, float, float]) -> str:
    return "#" + "".join(f"{max(0, min(255, round(c * 255))):02X}" for c in rgb)


def _hls(h: float, l: float, s: float) -> str:
    return rgb_to_hex(colorsys.hls_to_rgb(h % 1.0, max(0.0, min(1.0, l)), max(0.0, min(1.0, s))))


def seed_hue(seed: str) -> float:
    r, g, b = hex_to_rgb(seed)
    return colorsys.rgb_to_hls(r, g, b)[0]


def seed_saturation(seed: str) -> float:
    r, g, b = hex_to_rgb(seed)
    return colorsys.rgb_to_hls(r, g, b)[2]


def derive_roles(seed: str = DEFAULT_SEED, dark: bool = True) -> Dict[str, str]:
    """Tonal palette for ``seed``. Keys match what ``ui_qml/theme/Theme.qml`` reads."""
    try:
        h = seed_hue(seed)
        sat = max(0.25, min(0.75, seed_saturation(seed)))
    except (ValueError, IndexError):
        h, sat = seed_hue(DEFAULT_SEED), 0.5
    tert = h + 0.14                      # a neighbouring, olive-leaning hue like the reference's second accent
    if dark:
        roles = {
            "background": _hls(h, 0.050, 0.22 * sat + 0.08),
            "surface": _hls(h, 0.065, 0.25 * sat + 0.08),
            "surface_container": _hls(h, 0.115, 0.26 * sat + 0.08),
            "surface_high": _hls(h, 0.150, 0.26 * sat + 0.08),
            "surface_highest": _hls(h, 0.190, 0.26 * sat + 0.08),
            "primary": _hls(h, 0.86, 0.50 * sat + 0.15),
            "on_primary": _hls(h, 0.13, 0.40),
            "primary_container": _hls(h, 0.28, 0.52 * sat + 0.08),
            "on_primary_container": _hls(h, 0.92, 0.55),
            "secondary_container": _hls(h + 0.02, 0.24, 0.20 * sat + 0.08),
            "on_secondary_container": _hls(h, 0.88, 0.30),
            "tertiary_container": _hls(tert, 0.27, 0.30 * sat + 0.05),
            "on_tertiary_container": _hls(tert, 0.90, 0.35),
            "text": _hls(h, 0.93, 0.15),
            "text_muted": _hls(h, 0.74, 0.12),
            "outline": _hls(h, 0.52, 0.08),
            "outline_variant": _hls(h, 0.26, 0.10),
        }
    else:
        roles = {
            "background": _hls(h, 0.95, 0.30 * sat + 0.10),
            "surface": _hls(h, 0.975, 0.30 * sat + 0.10),
            "surface_container": _hls(h, 0.93, 0.28 * sat + 0.10),
            "surface_high": _hls(h, 0.90, 0.28 * sat + 0.10),
            "surface_highest": _hls(h, 0.87, 0.28 * sat + 0.10),
            "primary": _hls(h, 0.34, 0.55 * sat + 0.10),
            "on_primary": "#FFFFFF",
            "primary_container": _hls(h, 0.88, 0.60 * sat + 0.10),
            "on_primary_container": _hls(h, 0.16, 0.55),
            "secondary_container": _hls(h + 0.02, 0.87, 0.30 * sat + 0.10),
            "on_secondary_container": _hls(h, 0.18, 0.35),
            "tertiary_container": _hls(tert, 0.86, 0.35 * sat + 0.08),
            "on_tertiary_container": _hls(tert, 0.17, 0.40),
            "text": _hls(h, 0.10, 0.20),
            "text_muted": _hls(h, 0.32, 0.12),
            "outline": _hls(h, 0.45, 0.08),
            "outline_variant": _hls(h, 0.80, 0.10),
        }
    mode = "dark" if dark else "light"
    roles.update({"success": SUCCESS[mode], "warning": WARNING[mode], "danger": DANGER[mode]})
    return roles


def relative_luminance(rgb: Tuple[float, float, float]) -> float:
    def lin(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(a: str, b: str) -> float:
    la, lb = relative_luminance(hex_to_rgb(a)), relative_luminance(hex_to_rgb(b))
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def dominant_color(pixels: Iterable[Tuple[int, int, int]]) -> Optional[str]:
    """Most 'colourful and present' colour: buckets pixels by hue, weights by saturation,
    ignores near-black / near-white / grey pixels. Returns None for an image with no colour."""
    buckets: Dict[int, list] = {}
    for r, g, b in pixels:
        h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
        if l < 0.12 or l > 0.92 or s < 0.18:
            continue
        key = int(h * 24) % 24
        slot = buckets.setdefault(key, [0.0, 0.0, 0.0, 0.0])
        weight = s * (1 - abs(l - 0.5))
        slot[0] += weight
        slot[1] += r * weight
        slot[2] += g * weight
        slot[3] += b * weight
    if not buckets:
        return None
    total, r, g, b = max(buckets.values(), key=lambda v: v[0])
    if total <= 0:
        return None
    return rgb_to_hex((r / total / 255, g / total / 255, b / total / 255))


def extract_accent(path: str, sample: int = 48) -> Optional[str]:
    """Seed colour of an image file (None if unreadable or colourless)."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    image = QImage(path)
    if image.isNull():
        return None
    image = image.scaled(sample, sample, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).convertToFormat(QImage.Format_RGB32)
    pixels = []
    for y in range(image.height()):
        for x in range(image.width()):
            c = image.pixelColor(x, y)
            pixels.append((c.red(), c.green(), c.blue()))
    return dominant_color(pixels)
