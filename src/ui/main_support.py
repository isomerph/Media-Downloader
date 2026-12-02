"""Helpers shared by the main window modules (icon lookup, muted label, size limits)."""
from pathlib import Path
from typing import Optional
from PySide6.QtWidgets import (
    QLabel,
)

from core.base import repair_lazy_imports
repair_lazy_imports()

from core.base import (
    APP_ICON_PATH,
)


_MAX_URL_FILE_BYTES = 8 * 1024 * 1024  # most text an imported links file is allowed to contribute


def _find_app_icon_path() -> Optional[Path]:
    """Return the app's icon file, or None if it's missing.

    Tries the exact canonical path (constants.APP_ICON_PATH), then
    falls back to a case-insensitive scan of the assets/ directory,
    so a file named `ICON.ICO` (uppercase extension on a case-
    sensitive Linux filesystem) is found when the intended name is
    `ICON.ico`. Any other `.ico` in the assets folder is also
    accepted, so the user doesn't have to rename their file.

    Returns None when no icon is present - the caller skips
    `setWindowIcon`, which is safe: Qt falls back to its default and
    the app runs unchanged.
    """
    candidate = APP_ICON_PATH
    try:
        if candidate.is_file():
            return candidate
    except OSError:
        return None
    assets_dir = candidate.parent
    try:
        if not assets_dir.is_dir():
            return None
        for entry in assets_dir.iterdir():
            if entry.is_file() and entry.suffix.lower() == ".ico":
                return entry
    except OSError:
        return None
    return None


def _muted(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setProperty("role", "muted")
    lbl.setWordWrap(True)
    return lbl



DEFAULT_WINDOW_SIZE = (1280, 820)
MIN_WINDOW_SIZE = (1024, 680)


def _clone_safe_options(raw: dict) -> dict:
    """Options from a history entry that may be safely replayed. A history file can be imported from elsewhere, so
    only the keys history itself writes are kept, and no post-processor may run a program."""
    from core.base import _HISTORY_SAFE_OPTION_KEYS
    options = {k: v for k, v in raw.items() if k in _HISTORY_SAFE_OPTION_KEYS}
    steps = options.get("postprocessors")
    if steps is not None:
        options["postprocessors"] = [
            step for step in steps if isinstance(step, dict)
            and not str(step.get("key", "")).lower().startswith("exec")
            and "exec_cmd" not in step and "exec_cmd" not in (step.get("args") or {})
        ] if isinstance(steps, list) else []
    return options

