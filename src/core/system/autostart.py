"""Start at sign-in (current user, no admin). Windows: one value under HKCU\\...\\Run (the registry is injectable).
Linux: an XDG autostart ``.desktop`` file. macOS: a LaunchAgent plist. Qt-free."""
from __future__ import annotations

import plistlib
import shlex
import sys
from pathlib import Path
from typing import List, Optional

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "MediaDownloaderUltra"
BACKGROUND_FLAG = "--background"


DESKTOP_NAME = "media-downloader-ultra.desktop"
AGENT_LABEL = "io.github.isomerph.mediadownloaderultra"


def supported() -> bool:
    return sys.platform == "win32" or sys.platform == "darwin" or sys.platform.startswith("linux")


def file_target(platform: Optional[str] = None, home: Optional[Path] = None) -> Optional[Path]:
    """The autostart file on Linux / macOS (``None`` on Windows, which uses the registry)."""
    platform = sys.platform if platform is None else platform
    root = Path(home) if home is not None else Path.home()
    if platform == "darwin":
        return root / "Library" / "LaunchAgents" / f"{AGENT_LABEL}.plist"
    if platform.startswith("linux"):
        return root / ".config" / "autostart" / DESKTOP_NAME
    return None


def argv() -> List[str]:
    """The program and arguments run at sign-in (non-Windows): the app, minimised to the tray."""
    if getattr(sys, "frozen", False):
        return [sys.executable, BACKGROUND_FLAG]
    return [sys.executable, str(Path(__file__).resolve().parents[2] / "ui" / "main.py"), BACKGROUND_FLAG]


def file_text(platform: Optional[str] = None, args: Optional[List[str]] = None) -> str:
    platform = sys.platform if platform is None else platform
    args = args or argv()
    if platform == "darwin":
        return plistlib.dumps({"Label": AGENT_LABEL, "ProgramArguments": args, "RunAtLoad": True}).decode("utf-8")
    exec_line = " ".join(shlex.quote(a).replace("%", "%%") for a in args)
    return ("[Desktop Entry]\nType=Application\nName=Media Downloader Ultra\n"
            f"Exec={exec_line}\nTerminal=false\nX-GNOME-Autostart-enabled=true\n")


def command() -> str:
    """The command Windows runs at sign-in: the app, minimised to the tray."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" {BACKGROUND_FLAG}'
    from core.system.associations import _gui_python
    script = Path(__file__).resolve().parents[2] / "ui" / "main.py"
    return f'"{_gui_python()}" "{script}" {BACKGROUND_FLAG}'


def _registry(reg):
    if reg is not None:
        return reg
    if not supported():
        return None
    from core.system.associations import WinRegistry
    return WinRegistry()


def _use_file(reg) -> bool:
    return reg is None and sys.platform != "win32"


def is_enabled(reg=None, target: Optional[Path] = None) -> bool:
    if _use_file(reg):
        path = target or file_target()
        return bool(path and path.is_file())
    reg = _registry(reg)
    return bool(reg and (reg.get(RUN_KEY, VALUE_NAME) or "").strip())        # an empty value is not "enabled"


def is_current(reg=None, cmd: Optional[str] = None, target: Optional[Path] = None) -> bool:
    """Enabled and pointing at this copy of the app (a moved install leaves a dead command behind)."""
    if _use_file(reg):
        path = target or file_target()
        try:
            return bool(path and path.read_text(encoding="utf-8") == (cmd or file_text()))
        except OSError:
            return False
    reg = _registry(reg)
    stored = (reg.get(RUN_KEY, VALUE_NAME) or "") if reg else ""
    return bool(stored) and stored.strip().casefold() == (cmd or command()).strip().casefold()    # Windows paths ignore case


def set_enabled(enabled: bool, reg=None, cmd: Optional[str] = None, target: Optional[Path] = None) -> bool:
    if _use_file(reg):
        path = target or file_target()
        if path is None:
            raise OSError("Starting at sign-in is not available on this system.")
        if enabled:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(cmd or file_text(), encoding="utf-8")
        else:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
        return is_enabled(None, path)
    reg = _registry(reg)
    if reg is None:
        raise OSError("Starting with Windows is available on Windows, macOS and Linux only.")
    if enabled:
        reg.set(RUN_KEY, VALUE_NAME, cmd or command())
    else:
        reg.delete_value(RUN_KEY, VALUE_NAME)
    return is_enabled(reg)
