"""Phase 7: OS accessibility settings detection + WCAG contrast helpers (split out of kit.py)."""

import ctypes
import os
import platform
import subprocess

from core.system import suppressed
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
        suppressed.note()

    system = platform.system()
    try:
        if system == "Windows":
            return _windows_reduced_motion()
        if system == "Darwin":
            return _macos_reduced_motion()
        if system == "Linux":
            return _linux_reduced_motion()
    except Exception:  # noqa: BLE001
        suppressed.note()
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


def name_controls_from_labels(root) -> int:
    """Give form controls that have no accessible name the text of the label beside them.

    Screen readers announce a field by its accessible name; a QLabel in the next grid cell does not provide one unless
    it is the control's buddy. For every grid layout under ``root`` this takes the label to the left of a nameless
    input (same row), sets it as the label's buddy, and uses its text (without the trailing colon) as the name.
    Controls that already have a name are left alone. Returns how many were named."""
    from PySide6.QtWidgets import (
        QAbstractSpinBox,
        QComboBox,
        QGridLayout,
        QLabel,
        QLineEdit,
        QPlainTextEdit,
        QSlider,
        QTextEdit,
    )

    inputs = (QLineEdit, QComboBox, QAbstractSpinBox, QPlainTextEdit, QTextEdit, QSlider)
    named = 0
    layouts = [root.layout(), *root.findChildren(QGridLayout)]
    for grid in {id(g): g for g in layouts if isinstance(g, QGridLayout)}.values():
        label_for_row: dict[int, tuple] = {}
        for index in range(grid.count()):
            item = grid.itemAt(index)
            widget = item.widget() if item else None
            if widget is None:
                continue
            row, column, _rows, _cols = grid.getItemPosition(index)
            if isinstance(widget, QLabel):
                text = widget.text().replace("&", "").strip().rstrip(":").strip()
                if text:
                    label_for_row[row] = (column, widget, text)
                continue
            if isinstance(widget, inputs) and not (widget.accessibleName() or "").strip():
                entry = label_for_row.get(row)
                if entry and entry[0] < column:
                    entry[1].setBuddy(widget)
                    widget.setAccessibleName(entry[2])
                    named += 1
    for edit in root.findChildren(QLineEdit):
        if (edit.accessibleName() or "").strip() or edit.parent() is None or edit.objectName() == "qt_spinbox_lineedit":
            continue
        if isinstance(edit.parent(), QAbstractSpinBox | QComboBox):
            continue
        if edit.placeholderText().strip():  # last resort: the hint text says what the field is for
            edit.setAccessibleName(edit.placeholderText().strip())
            named += 1
    return named
