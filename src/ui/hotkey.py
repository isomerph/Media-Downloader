"""A global "add the copied link" hotkey (Windows). It works with the window closed or in the tray.

The key is registered with ``RegisterHotKey`` and heard through a Qt native event filter, so no keyboard hook or
background thread is involved and nothing can read other keystrokes. If another program already owns the key
combination, registering fails and the app says so instead of pretending it worked.
"""
from __future__ import annotations

import ctypes
import logging
import re
import sys
from ctypes import wintypes
from typing import Callable, Optional, Tuple

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QTimer

_MSG_POINTER = ctypes.POINTER(wintypes.MSG)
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


def altgr_risk(text: str) -> bool:
    """True for Ctrl+Alt plus a letter or digit. On many keyboard layouts Ctrl+Alt is AltGr, so registering it
    stops that character from being typed anywhere (for example AltGr+D = \u0111 on Croatian and Czech layouts)."""
    parsed = parse_hotkey(text)
    if parsed is None:
        return False
    mods, vk = parsed
    both = MOD_CONTROL | MOD_ALT
    return mods & both == both and not mods & MOD_WIN and not 0x70 <= vk <= 0x7B


def normalize_hotkey(text: str, default: str = DEFAULT_HOTKEY) -> str:
    return text.strip() if parse_hotkey(text) else default


class _User32:
    """The two Win32 calls, behind an object so tests can replace them."""

    def register(self, hwnd, hotkey_id, modifiers, vk) -> bool:
        call = ctypes.windll.user32.RegisterHotKey
        call.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        call.restype = wintypes.BOOL
        return bool(call(hwnd, hotkey_id, modifiers, vk))

    def unregister(self, hwnd, hotkey_id) -> None:
        call = ctypes.windll.user32.UnregisterHotKey
        call.argtypes = [wintypes.HWND, ctypes.c_int]
        call.restype = wintypes.BOOL
        call(hwnd, hotkey_id)


class GlobalHotkey(QAbstractNativeEventFilter):
    HOTKEY_ID = 0x4D44          # "MD"

    def __init__(self, callback: Callable[[], None], api=None):
        super().__init__()
        self._callback = callback
        self._api = api or _User32()
        self.active = ""
        self.installed = False
        self._window = None             # hidden native window the hotkey is tied to (real Windows API only)
        self._hwnd = None

    def _make_window(self):
        """A hidden window to receive WM_HOTKEY. Tied to no window at all, Windows drops the message while it runs
        a modal loop (moving a window, an open menu); a window procedure still gets it. None if it cannot be made."""
        if sys.platform != "win32" or not isinstance(self._api, _User32):
            return None
        try:
            from PySide6.QtCore import Qt
            from PySide6.QtWidgets import QWidget
            window = QWidget()
            window.setAttribute(Qt.WA_NativeWindow, True)
            hwnd = int(window.winId())              # creates the handle; the widget is never shown
        except Exception:  # noqa: BLE001 - fall back to the thread queue
            return None
        self._window = window
        return hwnd

    def register(self, text: str) -> str:
        """Start listening. Returns "" on success or a sentence saying why not. A combination that cannot be taken
        leaves the previous hotkey working."""
        if sys.platform != "win32" and isinstance(self._api, _User32):
            self.unregister()
            return "Global hotkeys are available on Windows only."
        parsed = parse_hotkey(text)
        if parsed is None:
            self.unregister()
            return "Use Ctrl, Alt or Win plus a letter, digit or F-key, for example Ctrl+Alt+D."
        app = QCoreApplication.instance()
        if app is None:
            self.unregister()
            return "The application is not running yet."
        modifiers, vk = parsed
        previous = self.active
        self.unregister()
        hwnd = self._make_window()
        if not self._api.register(hwnd, self.HOTKEY_ID, modifiers | MOD_NOREPEAT, vk):
            if self._window is not None:
                self._window.deleteLater()          # the helper window is not needed when nothing was registered
            self._window = None
            self._hwnd = None
            if previous and previous != text:
                self.register(previous)             # keep what worked before
            return f"{text} is already used by another program. Pick a different combination."
        app.installNativeEventFilter(self)
        self.installed = True
        self.active = text
        self._hwnd = hwnd
        return ""

    def unregister(self) -> None:
        if self.active:
            self._api.unregister(self._hwnd, self.HOTKEY_ID)
        if self.installed:
            app = QCoreApplication.instance()
            if app is not None:
                app.removeNativeEventFilter(self)
        self.active, self.installed, self._hwnd = "", False, None
        if self._window is not None:
            self._window.deleteLater()
            self._window = None

    @staticmethod
    def _is_hotkey(message_id: int, hotkey_id: int) -> bool:
        return message_id == WM_HOTKEY and hotkey_id == GlobalHotkey.HOTKEY_ID

    def _fire(self) -> None:
        try:
            self._callback()
        except Exception:  # noqa: BLE001 - an error in the callback must not break the event loop
            logging.getLogger(__name__).exception("Global hotkey action failed")

    def handle_message(self, message_id: int, hotkey_id: int) -> bool:
        """True when the message is our hotkey. The action runs at once (see ``nativeEventFilter`` for the queued path)."""
        if not self._is_hotkey(message_id, hotkey_id):
            return False
        self._fire()
        return True

    def nativeEventFilter(self, event_type, message):  # noqa: N802
        if sys.platform != "win32" or bytes(event_type) != b"windows_generic_MSG":
            return False, 0
        msg = ctypes.cast(int(message), _MSG_POINTER).contents
        if msg.message != WM_HOTKEY:                    # almost every message: leave quickly
            return False, 0
        if self._is_hotkey(msg.message, msg.wParam):
            QTimer.singleShot(0, self._fire)            # never run the action inside the native filter
            return True, 0
        return False, 0
