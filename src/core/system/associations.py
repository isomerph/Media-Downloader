"""Make the app the handler for magnet links, .torrent files and mdu:// links (Windows, current user, no admin).

Qt-free. Everything is written under ``HKEY_CURRENT_USER\\Software``, so no administrator rights are needed and
``unregister`` removes exactly what ``register`` added.

Windows 10 and 11 do not let a program take over a link or file type by itself: whatever the user last picked in
*Settings > Default apps* wins, and the app may not overwrite that choice. ``register`` therefore does the two things
a program is allowed to do: it makes the app a choice that appears in the Default apps list (the ProgIDs and the
"Capabilities" key), and it claims the type when nobody has chosen yet. ``status`` then tells the truth about who
currently owns each type, and ``default_apps_uri`` opens the Settings page where the user makes the final pick.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Dict, List, Optional

APP_KEY = "MediaDownloaderUltra"
APP_NAME = "Media Downloader Ultra"
PROG_TORRENT = f"{APP_KEY}.Torrent"
PROG_URL = f"{APP_KEY}.Url"
CAPABILITIES = rf"Software\{APP_KEY}\Capabilities"
REGISTERED_APPS = r"Software\RegisteredApplications"
CLASSES = r"Software\Classes"
_ASSOC_ROOT = r"Software\Microsoft\Windows\Shell\Associations"
_FILEEXTS = r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts"

# What the app handles: (key shown to the user, label, kind, registry name)
ASSOCIATIONS = (
    ("magnet", "Magnet links", "url", "magnet"),
    ("mdu", "mdu:// links", "url", "mdu"),
    ("torrent", ".torrent files", "file", ".torrent"),
)


class WinRegistry:
    """The few HKEY_CURRENT_USER operations used here. Tests pass a fake with the same three methods."""

    def set(self, path: str, name: str, value: str) -> None:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)

    def get(self, path: str, name: str) -> Optional[str]:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                value, _ = winreg.QueryValueEx(key, name)
                return value if isinstance(value, str) else None
        except OSError:
            return None

    def get_merged(self, path: str, name: str) -> Optional[str]:
        """Like ``get`` but through HKEY_CLASSES_ROOT, which merges the machine-wide and the per-user handlers.
        ``path`` is written as under ``Software\\Classes``."""
        import winreg
        sub = path[len(CLASSES) + 1:] if path.lower().startswith(CLASSES.lower() + "\\") else path
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, sub) as key:
                value, _ = winreg.QueryValueEx(key, name)
                return value if isinstance(value, str) else None
        except OSError:
            return None

    def delete_value(self, path: str, name: str) -> None:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, name)
        except OSError:
            pass

    def delete_tree(self, path: str) -> None:
        import winreg

        def walk(sub: str) -> None:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, sub, 0, winreg.KEY_ALL_ACCESS) as key:
                    children = []
                    index = 0
                    while True:
                        try:
                            children.append(winreg.EnumKey(key, index))
                            index += 1
                        except OSError:
                            break
                for child in children:
                    walk(sub + "\\" + child)
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
            except OSError:
                pass
        walk(path)


def supported() -> bool:
    return sys.platform == "win32"


def _gui_python() -> str:
    """``pythonw.exe`` beside ``python.exe`` when running from source, so a link click opens no console window."""
    exe = Path(sys.executable)
    candidate = exe.with_name("pythonw.exe")
    return str(candidate if candidate.exists() else exe)


def open_command(main_script: Optional[Path] = None) -> str:
    """The command Windows runs for one link or file; ``%1`` is the link or file path."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" "%1"'
    script = main_script or Path(__file__).resolve().parents[2] / "ui" / "main.py"
    return f'"{_gui_python()}" "{script}" "%1"'


def _icon_path() -> str:
    if getattr(sys, "frozen", False):
        return f"{sys.executable},0"
    try:
        from core.base import APP_ICON_PATH
        return str(APP_ICON_PATH) if APP_ICON_PATH else ""
    except Exception:  # noqa: BLE001 - an icon is cosmetic
        return ""


def _handler(reg, path: str, name: str = "") -> str:
    """What is registered at ``path`` for any handler of this computer: the merged view when the registry offers it
    (another program installed for all users is a handler too), otherwise the per-user value."""
    getter = getattr(reg, "get_merged", None) or reg.get
    return getter(path, name) or ""


def _write_progid(reg, prog_id: str, label: str, command: str, url_protocol: bool) -> None:
    base = f"{CLASSES}\\{prog_id}"
    reg.set(base, "", label)
    if url_protocol:
        reg.set(base, "URL Protocol", "")
    icon = _icon_path()
    if icon:
        reg.set(base + r"\DefaultIcon", "", icon)
    reg.set(base + r"\shell\open\command", "", command)


def register(reg=None, command: Optional[str] = None, claim_unowned: bool = True) -> Dict[str, bool]:
    """Add the app to the Default apps list and claim every type nobody owns yet. Returns what ``status`` would."""
    if reg is None:
        if not supported():
            raise OSError("Link and file handling is set up for Windows only.")
        reg = WinRegistry()
    command = command or open_command()
    _write_progid(reg, PROG_URL, f"URL: {APP_NAME}", command, True)
    _write_progid(reg, PROG_TORRENT, f"{APP_NAME} torrent", command, False)

    reg.set(CAPABILITIES, "ApplicationName", APP_NAME)
    reg.set(CAPABILITIES, "ApplicationDescription", "Downloads videos, files and torrents.")
    for _key, _label, kind, name in ASSOCIATIONS:
        if kind == "url":
            reg.set(CAPABILITIES + r"\UrlAssociations", name, PROG_URL)
        else:
            reg.set(CAPABILITIES + r"\FileAssociations", name, PROG_TORRENT)
    reg.set(REGISTERED_APPS, APP_KEY, CAPABILITIES)

    if claim_unowned:
        for _key, _label, kind, name in ASSOCIATIONS:
            if kind == "url":
                # The URL protocol key is the per-user handler: claim it unless another program's command is there.
                existing = _handler(reg, f"{CLASSES}\\{name}\\shell\\open\\command")
                picked = user_choice(reg, kind, name)
                if (not existing or _is_ours(existing)) and not (picked and picked != PROG_URL):
                    _write_url_protocol(reg, name, command)
            elif not _handler(reg, f"{CLASSES}\\{name}") and not user_choice(reg, kind, name):
                reg.set(f"{CLASSES}\\{name}", "", PROG_TORRENT)
    _notify_shell()
    return status(reg)


def registered(reg=None) -> bool:
    """True when the app was added to Default apps by ``register`` (and not removed since)."""
    if reg is None:
        if not supported():
            return False
        reg = WinRegistry()
    return bool(reg.get(REGISTERED_APPS, APP_KEY))


def repair(reg=None, command: Optional[str] = None) -> bool:
    """After the app was moved or reinstalled, point what ``register`` wrote at the current program.

    Only touches entries that are ours; a type another program owns stays with that program. Returns True when
    something was rewritten. Does nothing if the app was never registered."""
    if reg is None:
        if not supported():
            return False
        reg = WinRegistry()
    if not registered(reg):
        return False
    command = command or open_command()
    changed = False
    if reg.get(f"{CLASSES}\\{PROG_URL}\\shell\\open\\command", "") != command:
        _write_progid(reg, PROG_URL, f"URL: {APP_NAME}", command, True)
        _write_progid(reg, PROG_TORRENT, f"{APP_NAME} torrent", command, False)
        changed = True
    for _key, _label, kind, name in ASSOCIATIONS:
        if kind != "url":
            continue
        existing = reg.get(f"{CLASSES}\\{name}\\shell\\open\\command", "")      # only what we wrote ourselves
        if existing and _is_ours(existing) and existing != command:
            _write_url_protocol(reg, name, command)
            changed = True
    if changed:
        _notify_shell()
    return changed


def _write_url_protocol(reg, scheme: str, command: str) -> None:
    base = f"{CLASSES}\\{scheme}"
    reg.set(base, "", f"URL: {scheme}")
    reg.set(base, "URL Protocol", "")
    reg.set(base + r"\shell\open\command", "", command)


def unregister(reg=None) -> None:
    """Remove everything ``register`` added. Another program's choice for a type is not touched."""
    if reg is None:
        if not supported():
            return
        reg = WinRegistry()
    for _key, _label, kind, name in ASSOCIATIONS:
        path = f"{CLASSES}\\{name}"
        if kind == "url":
            if _is_ours(reg.get(path + r"\shell\open\command", "")):
                reg.delete_tree(path)
        elif reg.get(path, "") == PROG_TORRENT:
            _delete_value(reg, path, "")
    for prog in (PROG_URL, PROG_TORRENT):
        reg.delete_tree(f"{CLASSES}\\{prog}")
    reg.delete_tree(rf"Software\{APP_KEY}")
    _delete_value(reg, REGISTERED_APPS, APP_KEY)
    _notify_shell()


def _delete_value(reg, path: str, name: str) -> None:
    if hasattr(reg, "delete_value"):
        reg.delete_value(path, name)
        return
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, name)
        except OSError:
            pass


def _is_ours(command: Optional[str]) -> bool:
    """True when ``command`` starts this app: its own executable, or the exact ui/main.py of this source tree."""
    if not command:
        return False
    lowered = command.lower()
    if "mediadownloaderultra" in lowered.replace(" ", ""):
        return True
    if getattr(sys, "frozen", False) and sys.executable.lower() in lowered:
        return True                               # a renamed or portable copy of the program
    script = str(Path(__file__).resolve().parents[2] / "ui" / "main.py").lower()
    return script in lowered


def user_choice(reg, kind: str, name: str) -> str:
    """The ProgID the user picked in Settings > Default apps for this type ('' when they never picked).
    Windows 10 and 11 honour this over everything under Software\\Classes."""
    path = (f"{_ASSOC_ROOT}\\UrlAssociations\\{name}\\UserChoice" if kind == "url"
            else f"{_FILEEXTS}\\{name}\\UserChoice")
    # Recent Windows 11 builds keep the pick under UserChoiceLatest as well.
    return reg.get(path, "ProgId") or reg.get(path + "Latest", "ProgId") or ""


def status(reg=None) -> Dict[str, bool]:
    """``{key: True}`` for each type whose current handler is this app (the user's own pick wins when there is one)."""
    if reg is None:
        if not supported():
            return {key: False for key, *_ in ASSOCIATIONS}
        reg = WinRegistry()
    out: Dict[str, bool] = {}
    for key, _label, kind, name in ASSOCIATIONS:
        chosen = user_choice(reg, kind, name)
        if chosen:
            out[key] = chosen == (PROG_URL if kind == "url" else PROG_TORRENT)
        elif kind == "url":
            out[key] = _is_ours(_handler(reg, f"{CLASSES}\\{name}\\shell\\open\\command"))
        else:
            out[key] = _handler(reg, f"{CLASSES}\\{name}") == PROG_TORRENT
    return out


def labels() -> List[tuple]:
    return [(key, label) for key, label, *_ in ASSOCIATIONS]


def default_apps_uri() -> str:
    """The Settings page where the user confirms the app as the default for the types it registered."""
    return f"ms-settings:defaultapps?registeredAppUser={APP_KEY}"


def open_default_apps() -> bool:
    if not supported():
        return False
    try:
        os.startfile(default_apps_uri())  # type: ignore[attr-defined]  # noqa: S606
        return True
    except OSError:
        try:
            os.startfile("ms-settings:defaultapps")  # type: ignore[attr-defined]  # noqa: S606
            return True
        except OSError:
            return False


def _notify_shell() -> None:
    """Tell Explorer the associations changed so icons and handlers refresh without a sign-out."""
    if not supported():
        return
    try:
        import ctypes
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x3000, None, None)   # SHCNE_ASSOCCHANGED, SHCNF_FLUSHNOWAIT: never waits for Explorer
    except (AttributeError, OSError):
        pass
