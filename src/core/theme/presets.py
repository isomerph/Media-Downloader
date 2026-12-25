"""Ready-made colour presets: full palettes in the same shape as ``core.base.THEMES``.

Qt-free. A preset defines one mode ("dark" or "light"); applying it replaces
that theme's palette, so every key the app reads (including the Material 3
roles) is present. The colours come from the design brief; the Material roles
are derived from them so nothing else in the app needs to know about presets.
"""

from __future__ import annotations

import re

DEFAULT_PRESET = "expressive"


_HEX = re.compile(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})")


def _rgb(value: str):
    """``#RRGGBB`` (or ``#RGB``) as three numbers; anything else is an error instead of a wrong colour."""
    if not isinstance(value, str) or not _HEX.fullmatch(value):
        raise ValueError(f"not a colour: {value!r}")
    if len(value) == 4:
        value = "#" + "".join(ch * 2 for ch in value[1:])
    return tuple(int(value[i : i + 2], 16) for i in (1, 3, 5))


def _hex(rgb) -> str:
    return "#{:02X}{:02X}{:02X}".format(*(max(0, min(255, round(c))) for c in rgb))


def mix(a: str, b: str, amount: float) -> str:
    """``amount`` of ``b`` mixed into ``a`` (0 gives a, 1 gives b)."""
    ra, rb = _rgb(a), _rgb(b)
    return _hex(tuple(x + (y - x) * amount for x, y in zip(ra, rb, strict=False)))


def _luminance(value: str) -> float:
    def channel(c: int) -> float:
        v = c / 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(c) for c in _rgb(value))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def readable_on(background: str, dark: str, light: str) -> str:
    """Whichever of two text colours has more contrast on ``background``."""
    return dark if contrast(background, dark) >= contrast(background, light) else light


# (id, label, mode, bg, sidebar, surface, elevated, accent, accent2, text, muted, success, warning, error)
_SOURCES = (
    (
        "obsidian",
        "Obsidian + Electric Indigo",
        "dark",
        "#0D0F1A",
        "#151937",
        "#1E2342",
        "#242A4A",
        "#7C8CFF",
        "#4DC3FF",
        "#E8EAF2",
        "#9BA3B4",
        "#48C78E",
        "#F4B860",
        "#F27878",
    ),
    (
        "graphite",
        "Graphite + Teal",
        "dark",
        "#0C1514",
        "#122220",
        "#1A2F2C",
        "#203530",
        "#2FE3C0",
        "#62C7E6",
        "#E5ECE8",
        "#9BAAA4",
        "#57D5BB",
        "#E9B56B",
        "#F07878",
    ),
    (
        "midnight",
        "Midnight Blue + Cyan",
        "dark",
        "#081027",
        "#0E1A38",
        "#16254A",
        "#1F315C",
        "#3DA5FF",
        "#4FE3EE",
        "#E7F0FF",
        "#98A9C5",
        "#58D6A0",
        "#FFCA75",
        "#FF7B8B",
    ),
    (
        "stone",
        "Warm Stone + Orange",
        "dark",
        "#1A120C",
        "#241912",
        "#302117",
        "#3C2A1E",
        "#FF8A2B",
        "#FFC27A",
        "#F4EEE8",
        "#B0A49A",
        "#81C89C",
        "#E9C46A",
        "#E98279",
    ),
    (
        "expressive",
        "Material 3 Expressive",
        "dark",
        "#141218",
        "#1C1822",
        "#27212F",
        "#332A3E",
        "#C2A5F9",
        "#F2B8D5",
        "#F2EDF7",
        "#B4A9BD",
        "#8DD5B0",
        "#F5C577",
        "#F48B9A",
    ),
    (
        "porcelain",
        "Porcelain + Indigo",
        "light",
        # accent, success, warning and error are darker than the first brief so they reach 4.5:1 on the light background
        "#F5F6FA",
        "#ECEEF5",
        "#FFFFFF",
        "#FFFFFF",
        "#5565B8",
        "#4A9EC6",
        "#202332",
        "#5F6779",
        "#217856",
        "#8E6426",
        "#B74452",
    ),
)


def _build(mode, bg, side, surface, elevated, accent, accent2, text, muted, success, warning, error) -> dict[str, str]:
    dark = mode == "dark"
    on_accent = readable_on(accent, bg if dark else text, "#FFFFFF")  # the darker or the lighter of two real choices
    if dark:
        lowest = mix(bg, "#000000", 0.35)
        highest = mix(elevated, text, 0.07)
        bright = mix(elevated, text, 0.12)
        border = mix(surface, text, 0.16)
        outline = mix(muted, bg, 0.35)
        container = mix(accent, bg, 0.62)
        secondary_container = mix(accent2, bg, 0.72)
        tertiary = mix(accent2, bg, 0.62)
        error_container = mix(error, bg, 0.65)
    else:
        lowest = "#FFFFFF"
        highest = mix(side, text, 0.05)
        bright = bg
        border = mix(bg, text, 0.12)
        outline = mix(muted, bg, 0.2)
        container = mix(accent, "#FFFFFF", 0.78)
        secondary_container = mix(accent2, "#FFFFFF", 0.78)
        tertiary = mix(accent2, "#FFFFFF", 0.7)
        error_container = mix(error, "#FFFFFF", 0.8)
    on_container = readable_on(container, bg if dark else text, "#FFFFFF" if dark else bg)
    on_secondary = readable_on(secondary_container, bg if dark else text, "#FFFFFF" if dark else bg)
    on_tertiary = readable_on(tertiary, bg if dark else text, "#FFFFFF" if dark else bg)
    on_error_container = readable_on(error_container, bg if dark else text, "#FFFFFF" if dark else bg)
    return dict(
        bg=bg,
        surface=side,
        surface_high=elevated,
        fg=text,
        muted=muted,
        border=border,
        accent=accent,
        accent_hover=mix(accent, text, 0.12),
        accent_fg=on_accent,
        container=container,
        on_container=on_container,
        secondary_container=secondary_container,
        on_secondary_container=on_secondary,
        tertiary=tertiary,
        on_tertiary=on_tertiary,
        success=success,
        danger=error,
        danger_hover=mix(error, text, 0.15),
        warning=warning,
        select_fg=on_accent,
        surface_container_lowest=lowest,
        surface_container_low=side,
        surface_container=surface,
        surface_container_high=elevated,
        surface_container_highest=highest,
        surface_dim=bg,
        surface_bright=bright,
        on_surface=text,
        on_surface_variant=muted,
        outline=outline,
        outline_variant=border,
        primary=accent,
        on_primary=on_accent,
        primary_container=container,
        on_primary_container=on_container,
        error=error,
        on_error=readable_on(error, bg if dark else text, "#FFFFFF"),
        error_container=error_container,
        on_error_container=on_error_container,
        inverse_surface=text,
        inverse_on_surface=bg,
        inverse_primary=mix(accent, bg, 0.45),
        scrim="#000000",
        shadow="#000000",
    )


PRESETS: dict[str, dict] = {
    ident: {"label": label, "mode": mode, "palette": _build(mode, *colours)}
    for ident, label, mode, *colours in _SOURCES
}


def preset_ids() -> list[str]:
    return list(PRESETS)


def get_preset(ident: str | None) -> dict | None:
    return PRESETS.get(ident or "")


def apply_preset(themes: dict[str, dict[str, str]], ident: str | None) -> dict[str, dict[str, str]]:
    """A copy of ``themes`` with the preset laid over the theme its mode names.
    An unknown id returns the themes unchanged."""
    preset = get_preset(ident)
    out = {name: dict(palette) for name, palette in themes.items()}
    if preset is not None:
        out[preset["mode"]] = {**out.get(preset["mode"], {}), **preset["palette"]}  # a missing theme is created
    return out
