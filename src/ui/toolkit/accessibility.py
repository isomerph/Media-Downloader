"""Phase 7: OS accessibility settings detection + WCAG contrast helpers (split out of kit.py)."""

import ctypes
import os
import platform
import subprocess

from ui.toolkit.kit_input import (  # noqa: F401  (re-exported: other modules use these through kit)
    FlowLayout,
    NavItemDelegate,
    UrlDropTextEdit,
    _extract_urls_from_mime,
    _read_text_file_safely,
)

# Former module names. Call sites such as `icons.pixmap(...)` read the same as before the merge.


# ============================================================================
# accessibility - Phase 7: OS accessibility settings detection + WCAG contrast helpers.
# ============================================================================


def reduced_motion_enabled() -> bool:
    """True if the OS requests that the app minimise animation.

    Test override: set MD_REDUCED_MOTION=1 or =0 in the environment.
    Anything else (or unset) falls through to real detection."""
    override = os.environ.get("MD_REDUCED_MOTION")
    if override == "1":
        return True
    if override == "0":
        return False

    # Qt's own hint, when available. try/except + hasattr because
    # PySide6 older than 6.5 doesn't expose it.
    try:
        from PySide6.QtGui import QGuiApplication

        hints = QGuiApplication.styleHints()
        if hasattr(hints, "reduceMotion"):
            return bool(hints.reduceMotion())
    except Exception:  # noqa: BLE001
        pass

    system = platform.system()
    try:
        if system == "Windows":
            return _windows_reduced_motion()
        if system == "Darwin":
            return _macos_reduced_motion()
        if system == "Linux":
            return _linux_reduced_motion()
    except Exception:  # noqa: BLE001
        pass
    return False


def high_contrast_enabled() -> bool:
    """True if the OS is running a high-contrast theme.

    Windows: SPI_GETHIGHCONTRAST (authoritative).
    Linux: gsettings high-contrast flag + GTK theme name lookup.
    macOS: no reliable query — returns False."""
    system = platform.system()
    if system == "Windows":
        try:
            return _windows_high_contrast()
        except Exception:  # noqa: BLE001
            return False
    if system == "Linux":
        return _linux_high_contrast()
    return False


def _linux_high_contrast() -> bool:
    import subprocess

    for cmd, needle in (
        (["gsettings", "get", "org.gnome.desktop.a11y.interface", "high-contrast"], "true"),
        (["gsettings", "get", "org.gnome.desktop.interface", "gtk-theme"], "highcontrast"),
    ):
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=2,
            )
            if needle in (result.stdout or "").lower():
                return True
        except (OSError, subprocess.TimeoutExpired):
            continue
    return False


# ----------------------------------------------------------------------
# WCAG contrast helpers
# ----------------------------------------------------------------------


def contrast_ratio(foreground: str, background: str) -> float:
    """WCAG 2.1 contrast ratio between two #RRGGBB hex colours. Range
    1.0 (identical) to 21.0 (black on white)."""
    lf = _relative_luminance(foreground)
    lb = _relative_luminance(background)
    lighter, darker = max(lf, lb), min(lf, lb)
    return (lighter + 0.05) / (darker + 0.05)


def meets_wcag_aa(foreground: str, background: str, large_text: bool = False) -> bool:
    """WCAG AA: 4.5:1 for body text, 3:1 for large text (>= 18pt, or
    14pt bold) and for non-text UI such as borders and icons. The 3:1
    threshold is what we use to verify that an accent-coloured border
    is visible against the surface behind it."""
    return contrast_ratio(foreground, background) >= (3.0 if large_text else 4.5)


def _relative_luminance(color: str) -> float:
    color = color.lstrip("#")
    r, g, b = (int(color[i : i + 2], 16) / 255.0 for i in (0, 2, 4))

    def channel(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


# ----------------------------------------------------------------------
# Platform-specific queries
# ----------------------------------------------------------------------


def _windows_reduced_motion() -> bool:
    # SPI_GETCLIENTAREAANIMATION = 0x1042 - "animate controls and
    # elements inside windows". Returns 1 if animation is on, so
    # reduced motion means 0.
    SPI_GETCLIENTAREAANIMATION = 0x1042
    enabled = ctypes.c_int()
    ctypes.windll.user32.SystemParametersInfoW(
        SPI_GETCLIENTAREAANIMATION,
        0,
        ctypes.byref(enabled),
        0,
    )
    return not bool(enabled.value)


def _macos_reduced_motion() -> bool:
    try:
        result = subprocess.run(
            ["defaults", "read", "-g", "com.apple.Accessibility", "ReduceMotionEnabled"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return (result.stdout or "").strip() == "1"


def _gnome_animations_disabled(gsettings_output: str) -> bool:
    """GNOME's "reduce motion" switch is `enable-animations` turned *off*.
    An empty or unexpected answer (key missing, no gsettings) means not reduced."""
    return (gsettings_output or "").strip().lower() == "false"


def _linux_reduced_motion() -> bool:
    """Linux reduced-motion check via gsettings.

    Works on GNOME-based desktops (Ubuntu, Fedora Workstation, Pop!).
    Returns False on non-GNOME systems, which is the same degraded
    behaviour as the Windows-only path had before this fix — better
    than crashing."""
    import subprocess

    try:
        result = subprocess.run(
            ["gsettings", "get", "org.gnome.desktop.interface", "enable-animations"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2,
        )
        return _gnome_animations_disabled(result.stdout)
    except (OSError, subprocess.TimeoutExpired):
        return False


def _windows_high_contrast() -> bool:
    class HIGHCONTRASTW(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_uint),
            ("dwFlags", ctypes.c_uint),
            ("lpszDefaultScheme", ctypes.c_wchar_p),
        ]

    hc = HIGHCONTRASTW()
    hc.cbSize = ctypes.sizeof(HIGHCONTRASTW)
    SPI_GETHIGHCONTRAST = 0x0042
    HCF_HIGHCONTRASTON = 0x00000001
    ctypes.windll.user32.SystemParametersInfoW(
        SPI_GETHIGHCONTRAST,
        hc.cbSize,
        ctypes.byref(hc),
        0,
    )
    return bool(hc.dwFlags & HCF_HIGHCONTRASTON)
