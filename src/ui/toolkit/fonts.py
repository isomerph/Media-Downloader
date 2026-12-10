"""Bundled fonts (split out of kit.py)."""

import sys as _sys
from pathlib import Path

from core.base import APP_ICON_PATH
from ui.toolkit.kit_input import (  # noqa: F401  (re-exported: other modules use these through kit)
    FlowLayout,
    NavItemDelegate,
    UrlDropTextEdit,
    _extract_urls_from_mime,
    _read_text_file_safely,
)

# Former module names. Call sites such as `icons.pixmap(...)` read the same as before the merge.


fonts = _sys.modules[__name__]


# ============================================================================
# fonts - Bundled fonts.
# ============================================================================

FONTS_DIR: Path = APP_ICON_PATH.parent / "fonts"

_SYSTEM_FALLBACK = '"Segoe UI Variable Text", "Segoe UI", "SF Pro Text", "Noto Sans", sans-serif'
_MONO_FALLBACK = '"Cascadia Mono", Consolas, "SF Mono", Menlo, monospace'

_loaded_families: list[str] = []
_loaded = False


def load_bundled_fonts(fonts_dir: Path | None = None) -> list[str]:
    """Register every font file in `fonts_dir` with Qt. Safe to call more than
    once and safe when the folder doesn't exist. Needs a QApplication."""
    global _loaded
    folder = fonts_dir or FONTS_DIR
    families: list[str] = []
    try:
        from PySide6.QtGui import QFontDatabase, QGuiApplication

        if QGuiApplication.instance() is None:
            # Fonts can only be registered once the application object exists.
            # Don't mark as loaded, so a later call still does the work.
            return []
        if folder.is_dir():
            for path in sorted(folder.iterdir()):
                if path.suffix.lower() not in (".ttf", ".otf"):
                    continue
                font_id = QFontDatabase.addApplicationFont(str(path))
                if font_id >= 0:
                    for family in QFontDatabase.applicationFontFamilies(font_id):
                        if family not in families:
                            families.append(family)
    except Exception:  # noqa: BLE001 - fonts are cosmetic; never block start-up
        families = []
    _loaded_families[:] = families
    _loaded = True
    return list(families)


def ensure_loaded() -> None:
    """Load the bundled fonts the first time they're needed."""
    if not _loaded:
        load_bundled_fonts()


def has_family(name: str) -> bool:
    ensure_loaded()
    return name in _loaded_families


def ui_font_stack() -> str:
    """CSS font-family list for the stylesheet."""
    if has_family("Inter"):
        return f"Inter, {_SYSTEM_FALLBACK}"
    return '"Segoe UI Variable Text", "Segoe UI", "SF Pro Text", Inter, "Noto Sans", sans-serif'


def mono_font_stack() -> str:
    if has_family("JetBrains Mono"):
        return f'"JetBrains Mono", {_MONO_FALLBACK}'
    return _MONO_FALLBACK
