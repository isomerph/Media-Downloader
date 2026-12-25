"""Move a file to the system's Recycle Bin / Trash without a library.

Windows: ``SHFileOperationW`` with "allow undo". macOS: a move into ``~/.Trash``. Linux: the freedesktop.org Trash
specification for the home trash (``files/`` plus a ``.trashinfo`` record, so file managers can restore it). A file on
another disk than the home folder is refused on macOS/Linux (an error is raised, nothing is deleted): the caller then
keeps the file. Raises ``OSError`` on any failure."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from urllib.parse import quote


def _unique(folder: Path, name: str) -> Path:
    target = folder / name
    n = 1
    while target.exists() or target.is_symlink():
        stem, dot, ext = name.rpartition(".")
        target = folder / (f"{stem} ({n}).{ext}" if dot and stem else f"{name} ({n})")
        n += 1
    return target


def _linux_trash(path: Path, data_home: Path) -> Path:
    trash = data_home / "Trash"
    files, info = trash / "files", trash / "info"
    for d in (files, info):
        d.mkdir(parents=True, exist_ok=True)
        os.chmod(d, 0o700)
    if os.stat(path).st_dev != os.stat(files).st_dev:
        raise OSError(f"{path} is on another disk than the home Trash folder")
    # Reserve the name through the info file first, as the specification asks.
    n = 0
    while True:
        name = path.name if n == 0 else f"{path.name}.{n}"
        record = info / (name + ".trashinfo")
        try:
            fd = os.open(record, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            break
        except FileExistsError:
            n += 1
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(
                "[Trash Info]\nPath="
                + quote(str(path.absolute()), safe="/")
                + "\nDeletionDate="
                + time.strftime("%Y-%m-%dT%H:%M:%S")
                + "\n"
            )
        target = files / name
        os.rename(path, target)
    except OSError:
        record.unlink(missing_ok=True)
        raise
    return target


def _mac_trash(path: Path, home: Path) -> Path:
    trash = home / ".Trash"
    trash.mkdir(parents=True, exist_ok=True)
    if os.stat(path).st_dev != os.stat(trash).st_dev:
        raise OSError(f"{path} is on another disk than the Trash folder")
    target = _unique(trash, path.name)
    os.rename(path, target)
    return target


def _windows_trash(path: Path) -> None:
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_ushort),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    FO_DELETE, FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 3, 0x4, 0x10, 0x40, 0x400
    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = str(path.absolute()) + "\0"  # the API wants a double-null-terminated list
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_NOERRORUI | FOF_SILENT
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))  # type: ignore[attr-defined]
    if result != 0 or op.fAnyOperationsAborted:
        raise OSError(f"The Recycle Bin refused {path} (code {result})")


def move_to_trash(path: str | Path, *, platform: str | None = None, home: Path | None = None) -> None:
    """Send one regular file to the Recycle Bin / Trash. ``platform`` and ``home`` exist for tests."""
    p = Path(path)
    if not p.is_file() or p.is_symlink():
        raise OSError(f"{p} is not a regular file")
    system = platform or sys.platform
    home = home or Path.home()
    if system == "win32":
        _windows_trash(p)
    elif system == "darwin":
        _mac_trash(p, home)
    else:
        data_home = Path(os.environ.get("XDG_DATA_HOME") or (home / ".local" / "share"))
        _linux_trash(p, data_home)


__all__ = ["move_to_trash"]
