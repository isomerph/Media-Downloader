"""A global "add the copied link" hotkey (Windows). It works with the window closed or in the tray.

The key is registered with ``RegisterHotKey`` and heard through a Qt native event filter, so no keyboard hook or
background thread is involved and nothing can read other keystrokes. If another program already owns the key
combination, registering fails and the app says so instead of pretending it worked.
"""
from __future__ import annotations

import re
import sys
from typing import Callable, Optional, Tuple

from PySide6.QtCore import QAbstractNativeEventFilter

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x0001, 0x0002, 0x0004, 0x0008, 0x4000
WM_HOTKEY = 0x0312
DEFAULT_HOTKEY = "Ctrl+Alt+D"
_MODIFIERS = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "alt": MOD_ALT, "shift": MOD_SHIFT, "win": MOD_WIN}


def parse_hotkey(text: str) -> Optional[Tuple[int, int]]:
    """``"Ctrl+Alt+D"`` -> ``(modifiers, virtual key)``, or None when it is not a usable combination.

    A usable combination has at least one of Ctrl, Alt or Win, and exactly one key: a letter, a digit or F1-F12."""
    parts = [p.strip().lower() for p in (text or "").split("+") if p.strip()]
    if len(parts) < 2:
        return None
    key, mods = parts[-1], 0
    for part in parts[:-1]:
        if part not in _MODIFIERS:
            return None
        mods |= _MODIFIERS[part]
    if not mods & (MOD_CONTROL | MOD_ALT | MOD_WIN):
        return None                       # Shift alone would swallow ordinary typing
    if re.fullmatch(r"[a-z0-9]", key):
        return mods, ord(key.upper())
    match = re.fullmatch(r"f([1-9]|1[0-2])", key)
    if match:
        return mods, 0x6F + int(match.group(1))          # VK_F1 = 0x70
    return None


def normalize_hotkey(text: str, default: str = DEFAULT_HOTKEY) -> str:
    return text.strip() if parse_hotkey(text) else default


class _User32:
    """The two Win32 calls, behind an object so tests can replace them."""

    def register(self, hwnd, hotkey_id, modifiers, vk) -> bool:
        import ctypes
        return bool(ctypes.windll.user32.RegisterHotKey(hwnd, hotkey_id, modifiers, vk))

    def unregister(self, hwnd, hotkey_id) -> None:
        import ctypes
        ctypes.windll.user32.UnregisterHotKey(hwnd, hotkey_id)


class GlobalHotkey(QAbstractNativeEventFilter):
    HOTKEY_ID = 0x4D44          # "MD"

    def __init__(self, callback: Callable[[], None], api=None):
        super().__init__()
        self._callback = callback
        self._api = api or _User32()
        self.active = ""
        self.installed = False

    def register(self, text: str) -> str:
        """Start listening. Returns "" on success or a sentence saying why not."""
        self.unregister()
        if sys.platform != "win32" and isinstance(self._api, _User32):
            return "Global hotkeys are available on Windows only."
        parsed = parse_hotkey(text)
        if parsed is None:
            return "Use Ctrl, Alt or Win plus a letter, digit or F-key, for example Ctrl+Alt+D."
        modifiers, vk = parsed
        if not self._api.register(None, self.HOTKEY_ID, modifiers | MOD_NOREPEAT, vk):
            return f"{text} is already used by another program. Pick a different combination."
        from PySide6.QtCore import QCoreApplication
        QCoreApplication.instance().installNativeEventFilter(self)
        self.installed = True
        self.active = text
        return ""

    def unregister(self) -> None:
        if self.active:
            self._api.unregister(None, self.HOTKEY_ID)
        if self.installed:
            from PySide6.QtCore import QCoreApplication
            app = QCoreApplication.instance()
            if app is not None:
                app.removeNativeEventFilter(self)
        self.active, self.installed = "", False

    def handle_message(self, message_id: int, hotkey_id: int) -> bool:
        if message_id == WM_HOTKEY and hotkey_id == self.HOTKEY_ID:
            try:
                self._callback()
            except Exception:  # noqa: BLE001 - an error in the callback must not break the event loop
                import logging
                logging.getLogger(__name__).exception("Global hotkey action failed")
            return True
        return False

    def nativeEventFilter(self, event_type, message):  # noqa: N802
        if sys.platform != "win32" or bytes(event_type) != b"windows_generic_MSG":
            return False, 0
        import ctypes
        from ctypes import wintypes
        msg = ctypes.cast(int(message), ctypes.POINTER(wintypes.MSG)).contents
        return (self.handle_message(msg.message, msg.wParam), 0)
