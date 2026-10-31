"""
Bundled fonts.

Loads the .ttf/.otf files in assets/fonts/ once at start-up so the app looks the
same on every OS, and builds the font stack used by the stylesheet.

Bundled (both SIL Open Font License 1.1):
    Inter           UI text (Regular, Medium, SemiBold, Bold)
    JetBrains Mono  logs, URLs, code

If the folder is missing, or a file can't be loaded, the stack falls back to the
system fonts the app used before, so nothing breaks.
"""

from pathlib import Path
from typing import List, Optional

from core.constants import APP_ICON_PATH

FONTS_DIR: Path = APP_ICON_PATH.parent / "fonts"

_SYSTEM_FALLBACK = '"Segoe UI Variable Text", "Segoe UI", "SF Pro Text", "Noto Sans", sans-serif'
_MONO_FALLBACK = '"Cascadia Mono", Consolas, "SF Mono", Menlo, monospace'

_loaded_families: List[str] = []
_loaded = False


def load_bundled_fonts(fonts_dir: Optional[Path] = None) -> List[str]:
    """Register every font file in `fonts_dir` with Qt. Safe to call more than
    once and safe when the folder doesn't exist. Needs a QApplication."""
    global _loaded
    folder = fonts_dir or FONTS_DIR
    families: List[str] = []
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