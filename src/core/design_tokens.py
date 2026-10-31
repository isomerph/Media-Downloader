"""
Design tokens: the single source of truth for spacing, shape, type, elevation,
motion and interaction states.

Everything here is plain data (no Qt widgets), so it can be imported from
theme.py, the component kit, painters and tests without side effects.

Values follow Material 3 / Material 3 Expressive conventions. Tune them here
and the whole app follows.
"""

from typing import Dict, Tuple

# --- Spacing: 4-pt grid ------------------------------------------------------
SPACE: Dict[str, int] = {
    "xxs": 2, "xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 24, "xxl": 32, "huge": 48,
}

# --- Shape: corner radii in px -----------------------------------------------
# Expressive uses larger, more varied shapes. "pill" is for buttons, chips,
# search bars and switches. The first four keys keep their old meaning
# (sm / md / lg / pill) so existing code that reads theme.RADIUS still works.
RADIUS: Dict[str, int] = {
    "xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 28, "pill": 999,
}

# Qt stylesheets do NOT clamp a huge radius to "half the height": border-radius
# 999px gives square corners. For QSS, use these per-control pill radii, which are
# slightly under half of each control's normal height (a radius above half the height renders square). (Custom painters can use h / 2.)
QSS_PILL: Dict[str, int] = {
    "button": 16, "icon": 14, "chip": 8, "tab": 14, "nav": 16,
}

# --- Type scale (points) -------------------------------------------------------
# The four legacy keys (caption / body / title / header) are kept because the
# font-size setting scales them and tests read them. "body" stays at 10.5.
FONT_PT: Dict[str, float] = {
    "caption": 9.0,
    "body": 10.5,
    "title": 12.0,
    "header": 22.0,
}

# Full Material 3 style: role -> (size pt, weight). Use for new components.
TYPE_SCALE: Dict[str, Tuple[float, int]] = {
    "display_small": (27.0, 400),
    "headline_medium": (21.0, 600),
    "title_large": (16.5, 600),
    "title_medium": (12.0, 600),
    "body_large": (11.5, 400),
    "body_medium": (10.5, 400),
    "label_large": (10.5, 600),
    "label_medium": (9.0, 600),
}

# --- Elevation ---------------------------------------------------------------
# level -> (blur radius px, y offset px, shadow alpha 0-255).
# Use with QGraphicsDropShadowEffect on containers (cards, dialogs, FAB), not on
# every row of a long list. In dark themes shadows are barely visible, so also
# lift the surface tone (see theme palette keys surface_container_*).
ELEVATION: Dict[int, Tuple[int, int, int]] = {
    0: (0, 0, 0),
    1: (6, 1, 46),
    2: (12, 3, 56),
    3: (24, 8, 66),
}

# --- Motion --------------------------------------------------------------------
# name -> duration in milliseconds. Easing names map to QEasingCurve.Type member
# names so this module stays free of Qt imports.
MOTION_MS: Dict[str, int] = {
    "instant": 0,
    "fast": 100,
    "standard": 200,
    "emphasized": 350,
    "spring": 450,
}
MOTION_EASING: Dict[str, str] = {
    "fast": "OutCubic",
    "standard": "InOutCubic",
    "emphasized": "OutQuint",
    "spring": "OutBack",
}

# --- State layers (Material 3) -------------------------------------------------
# Opacity of the content-colour overlay drawn on top of a surface.
STATE_OPACITY: Dict[str, float] = {
    "hover": 0.08,
    "focus": 0.10,
    "pressed": 0.10,
    "dragged": 0.16,
    "disabled_content": 0.38,
    "disabled_container": 0.12,
}


def motion_ms(name: str, reduced: bool = False) -> int:
    """Duration for a motion token. 0 when the user asked for reduced motion
    (pass accessibility.reduced_motion_enabled())."""
    if reduced:
        return 0
    return MOTION_MS.get(name, MOTION_MS["standard"])


def elevation(level: int) -> Tuple[int, int, int]:
    """(blur, y_offset, alpha) for an elevation level, clamped to 0-3."""
    return ELEVATION[max(0, min(3, int(level)))]


def with_alpha(hex_color: str, opacity: float) -> str:
    """'#RRGGBB' + 0-1 opacity -> 'rgba(r, g, b, a)' for use in a stylesheet."""
    value = hex_color.lstrip("#")
    if len(value) != 6:
        raise ValueError(f"expected #RRGGBB, got {hex_color!r}")
    r, g, b = (int(value[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r}, {g}, {b}, {max(0.0, min(1.0, opacity)):.2f})"