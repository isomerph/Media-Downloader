"""Start with Windows (current user, no admin): one value under HKCU\\...\\Run. Qt-free; the registry is injectable."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "MediaDownloaderUltra"
BACKGROUND_FLAG = "--background"


def supported() -> bool:
    return sys.platform == "win32"


def command() -> str:
    """The command Windows runs at sign-in: the app, minimised to the tray."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" {BACKGROUND_FLAG}'
    from core.associations import _gui_python
    script = Path(__file__).resolve().parents[1] / "ui" / "main.py"
    return f'"{_gui_python()}" "{script}" {BACKGROUND_FLAG}'


def _registry(reg):
    if reg is not None:
        return reg
    if not supported():
        return None
    from core.associations import WinRegistry
    return WinRegistry()


def is_enabled(reg=None) -> bool:
    reg = _registry(reg)
    return bool(reg and (reg.get(RUN_KEY, VALUE_NAME) or "").strip())        # an empty value is not "enabled"


def is_current(reg=None, cmd: Optional[str] = None) -> bool:
    """Enabled and pointing at this copy of the app (a moved install leaves a dead command behind)."""
    reg = _registry(reg)
    stored = (reg.get(RUN_KEY, VALUE_NAME) or "") if reg else ""
    return bool(stored) and stored.strip().casefold() == (cmd or command()).strip().casefold()    # Windows paths ignore case


def set_enabled(enabled: bool, reg=None, cmd: Optional[str] = None) -> bool:
    reg = _registry(reg)
    if reg is None:
        raise OSError("Starting with Windows is available on Windows only.")
    if enabled:
        reg.set(RUN_KEY, VALUE_NAME, cmd or command())
    else:
        reg.delete_value(RUN_KEY, VALUE_NAME)
    return is_enabled(reg)
