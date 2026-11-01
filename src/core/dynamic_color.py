"""
Dynamic colour (Part 8). Qt-free.

Builds the app's palette dicts (the same keys as core.constants.THEMES) from a
single seed colour using Material You's colour science (`materialyoucolor`).

    palettes = build_palettes("#6750A4", variant="tonal_spot", contrast=0.0)
    palettes["light"]["accent"], palettes["dark"]["container"], ...

Seeds can come from a hex string, the Windows accent colour, or the desktop
wallpaper (`seed_from_pixels`). Semantic colours (success, warning) stay fixed
so "done" is always green and "paused" is always amber whatever the seed.

If `materialyoucolor` is not installed, `available()` is False and
`build_palettes` raises DynamicColorUnavailable; callers fall back to the
built-in palette.
"""

import colorsys
import functools
import re
import sys
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

DEFAULT_SEED = "#6750A4"

SEED_PRESETS: Tuple[Tuple[str, str], ...] = (
    ("Violet", "#6750A4"), ("Blue", "#1A73E8"), ("Teal", "#00796B"), ("Green", "#2E7D32"),
    ("Lime", "#7C8B00"), ("Amber", "#B26A00"), ("Orange", "#D2531F"), ("Rose", "#C2185B"),
    ("Red", "#C62828"), ("Slate", "#546E7A"),
)

VARIANTS: Tuple[Tuple[str, str], ...] = (
    ("tonal_spot", "Calm"), ("vibrant", "Vibrant"), ("expressive", "Expressive"),
    ("fruit_salad", "Playful"), ("neutral", "Neutral"), ("monochrome", "Mono"),
)
CONTRASTS: Tuple[Tuple[float, str], ...] = ((0.0, "Standard"), (0.5, "Medium"), (1.0, "High"))

_HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")


class DynamicColorUnavailable(RuntimeError):
    pass


def normalize_hex(value, default: Optional[str] = DEFAULT_SEED) -> Optional[str]:
    """'1a73e8' / '#1A73E8' -> '#1A73E8'; anything else -> default."""
    match = _HEX.match(str(value or "").strip())
    return "#" + match.group(1).upper() if match else default


def available() -> bool:
    try:
        import materialyoucolor  # noqa: F401
        return True
    except ImportError:
        return False


def _scheme_class(variant: str):
    import importlib
    modules = {
        "tonal_spot": ("scheme_tonal_spot", "SchemeTonalSpot"),
        "vibrant": ("scheme_vibrant", "SchemeVibrant"),
        "expressive": ("scheme_expressive", "SchemeExpressive"),
        "fruit_salad": ("scheme_fruit_salad", "SchemeFruitSalad"),
        "neutral": ("scheme_neutral", "SchemeNeutral"),
        "monochrome": ("scheme_monochrome", "SchemeMonochrome"),
    }
    module, name = modules.get(variant, modules["tonal_spot"])
    return getattr(importlib.import_module(f"materialyoucolor.scheme.{module}"), name)


def _hex(argb: int) -> str:
    return "#{:06X}".format(argb & 0xFFFFFF)


def _mix(a: str, b: str, t: float) -> str:
    ra, ga, ba = (int(a[i:i + 2], 16) for i in (1, 3, 5))
    rb, gb, bb = (int(b[i:i + 2], 16) for i in (1, 3, 5))
    return "#{:02X}{:02X}{:02X}".format(
        round(ra + (rb - ra) * t), round(ga + (gb - ga) * t), round(ba + (bb - ba) * t))


# THEMES key -> materialyoucolor role
_ROLE_MAP = {
    "bg": "surface", "surface": "surfaceContainerLow", "surface_high": "surfaceContainerHigh",
    "fg": "onSurface", "muted": "onSurfaceVariant", "border": "outlineVariant",
    "accent": "primary", "accent_fg": "onPrimary",
    "container": "primaryContainer", "on_container": "onPrimaryContainer",
    "secondary_container": "secondaryContainer", "on_secondary_container": "onSecondaryContainer",
    "tertiary": "tertiaryContainer", "on_tertiary": "onTertiaryContainer",
    "danger": "error", "select_fg": "onPrimary",
    "surface_container_lowest": "surfaceContainerLowest", "surface_container_low": "surfaceContainerLow",
    "surface_container": "surfaceContainer", "surface_container_high": "surfaceContainerHigh",
    "surface_container_highest": "surfaceContainerHighest", "surface_dim": "surfaceDim",
    "surface_bright": "surfaceBright", "on_surface": "onSurface", "on_surface_variant": "onSurfaceVariant",
    "outline": "outline", "outline_variant": "outlineVariant",
    "primary": "primary", "on_primary": "onPrimary",
    "primary_container": "primaryContainer", "on_primary_container": "onPrimaryContainer",
    "error": "error", "on_error": "onError", "error_container": "errorContainer",
    "on_error_container": "onErrorContainer",
    "inverse_surface": "inverseSurface", "inverse_on_surface": "inverseOnSurface",
    "inverse_primary": "inversePrimary", "scrim": "scrim", "shadow": "shadow",
}


def _one(seed: str, dark: bool, variant: str, contrast: float) -> Dict[str, str]:
    from materialyoucolor.dynamiccolor.material_dynamic_colors import MaterialDynamicColors
    from materialyoucolor.hct import Hct
    scheme = _scheme_class(variant)(Hct.from_int(0xFF000000 | int(seed[1:], 16)), dark, float(contrast))
    out = {key: _hex(getattr(MaterialDynamicColors, role).get_argb(scheme))
           for key, role in _ROLE_MAP.items()}
    # Hover shade of the accent: a step toward the text colour.
    out["accent_hover"] = _mix(out["accent"], out["fg"], 0.12)
    out["danger_hover"] = _mix(out["danger"], out["fg"], 0.15)
    return out


def build_palettes(seed: str = DEFAULT_SEED, variant: str = "tonal_spot",
                   contrast: float = 0.0) -> Dict[str, Dict[str, str]]:
    """{'light': {...}, 'dark': {...}} keyed like core.constants.THEMES (partial:
    semantic colours such as success / warning are not included)."""
    if not available():
        raise DynamicColorUnavailable("Install the 'materialyoucolor' package to use dynamic colour.")
    seed = normalize_hex(seed)
    contrast = max(-1.0, min(1.0, float(contrast)))
    cached = _cached(seed, variant, contrast)
    return {name: dict(palette) for name, palette in cached.items()}


@functools.lru_cache(maxsize=32)
def _cached(seed: str, variant: str, contrast: float) -> Dict[str, Dict[str, str]]:
    """Generating a palette takes ~0.1 s; theme switches and dialog previews repeat the same inputs."""
    return {"light": _one(seed, False, variant, contrast), "dark": _one(seed, True, variant, contrast)}


def overlay(base: Dict[str, Dict[str, str]], seed: str, variant: str = "tonal_spot",
            contrast: float = 0.0) -> Dict[str, Dict[str, str]]:
    """New themes dict: `base` with the generated colours laid over it."""
    generated = build_palettes(seed, variant, contrast)
    return {name: {**palette, **generated.get(name, {})} for name, palette in base.items()}


# ---------------------------------------------------------------------------
# Seeds from the system
# ---------------------------------------------------------------------------

def windows_accent(read: Optional[Callable[[str, str], Optional[int]]] = None) -> Optional[str]:
    """The Windows accent colour as '#RRGGBB', or None (not Windows / unreadable).
    `read(key_path, value_name)` returns the DWORD or None; injected in tests."""
    if read is None:
        if not sys.platform.startswith("win"):
            return None
        read = _read_hkcu_dword
    for path, name in (("Software\\Microsoft\\Windows\\DWM", "AccentColor"),
                       ("Software\\Microsoft\\Windows\\DWM", "ColorizationColor")):
        value = read(path, name)
        if value is None:
            continue
        # AccentColor is ABGR, ColorizationColor is ARGB.
        value = int(value) & 0xFFFFFFFF
        if name == "AccentColor":
            r, g, b = value & 0xFF, (value >> 8) & 0xFF, (value >> 16) & 0xFF
        else:
            r, g, b = (value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF
        return "#{:02X}{:02X}{:02X}".format(r, g, b)
    return None


def _read_hkcu_dword(path: str, name: str) -> Optional[int]:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            value, kind = winreg.QueryValueEx(key, name)
            return int(value) if kind == winreg.REG_DWORD else None
    except Exception:  # noqa: BLE001 - registry missing / blocked
        return None


def wallpaper_path(read_string: Optional[Callable[[str, str], Optional[str]]] = None) -> Optional[str]:
    if read_string is None:
        if not sys.platform.startswith("win"):
            return None
        read_string = _read_hkcu_string
    value = read_string("Control Panel\\Desktop", "WallPaper")
    return value or None


def _read_hkcu_string(path: str, name: str) -> Optional[str]:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            value, _kind = winreg.QueryValueEx(key, name)
            return str(value)
    except Exception:  # noqa: BLE001
        return None


def seed_from_pixels(pixels: Iterable[Sequence[int]]) -> Optional[str]:
    """Pick a pleasant seed from image pixels (r, g, b): colours are bucketed and
    scored by population x saturation, ignoring near-grey, near-black and
    near-white pixels. None when the image has no usable colour."""
    buckets: Dict[Tuple[int, int, int], List[float]] = {}
    for pixel in pixels:
        r, g, b = pixel[0], pixel[1], pixel[2]
        h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
        if s < 0.18 or v < 0.15 or v > 0.97:
            continue
        key = (int(h * 24) % 24, int(s * 4), int(v * 4))
        entry = buckets.setdefault(key, [0.0, 0.0, 0.0, 0.0])
        entry[0] += 1
        entry[1] += r
        entry[2] += g
        entry[3] += b
    if not buckets:
        return None
    best = max(buckets.values(), key=lambda e: e[0] * (0.4 + _bucket_saturation(e)))
    n = best[0]
    return "#{:02X}{:02X}{:02X}".format(round(best[1] / n), round(best[2] / n), round(best[3] / n))


def _bucket_saturation(entry) -> float:
    n = entry[0]
    return colorsys.rgb_to_hsv(entry[1] / n / 255.0, entry[2] / n / 255.0, entry[3] / n / 255.0)[1]


def contrast_ratio(foreground: str, background: str) -> float:
    def lum(hex_value: str) -> float:
        def channel(c):
            c /= 255.0
            return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
        r, g, b = (int(hex_value[i:i + 2], 16) for i in (1, 3, 5))
        return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)
    a, b = lum(foreground), lum(background)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)