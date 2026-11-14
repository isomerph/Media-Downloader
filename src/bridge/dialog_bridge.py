"""Message boxes for QML: Python asks, a QML host shows it, the answer comes back through a callback.

Replaces QMessageBox / QInputDialog across the app. Thread-safe: ``ask`` may be called from any thread.
"""
import itertools
from typing import Callable, Dict, List, Optional

from PySide6.QtCore import QObject, Qt, Signal, Slot


class DialogBridge(QObject):
    requested = Signal("QVariantMap")           # {token, title, text, kind, buttons, input, value, destructive}
    result = Signal(str, str, str)               # tag, button label, input value (for dialogs opened from QML)
    _post = Signal("QVariantMap", object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tokens = itertools.count(1)
        self._callbacks: Dict[int, Callable] = {}
        self._post.connect(self._show, Qt.ConnectionType.QueuedConnection)

    # ---- Python API
    def ask(self, title: str, text: str, buttons: Optional[List[str]] = None, callback: Optional[Callable] = None,
            kind: str = "question", destructive: bool = False, input_label: str = "", value: str = "",
            choices: Optional[List[dict]] = None) -> int:
        """Show a dialog. ``callback(button, value)``; button is the label clicked ("" if dismissed)."""
        token = next(self._tokens)
        spec = {"token": token, "title": title, "text": text, "kind": kind, "destructive": destructive,
                "buttons": list(buttons or ["Cancel", "OK"]), "inputLabel": input_label, "value": value,
                "choices": list(choices or [])}
        self._post.emit(spec, callback)
        return token

    def info(self, title: str, text: str, kind: str = "info") -> int:
        return self.ask(title, text, ["OK"], kind=kind)

    def confirm(self, title: str, text: str, on_yes: Callable, yes: str = "OK", destructive: bool = False) -> int:
        return self.ask(title, text, ["Cancel", yes], lambda b, _v: on_yes() if b == yes else None, destructive=destructive)

    def prompt(self, title: str, label: str, on_value: Callable[[str], None], value: str = "", ok: str = "OK") -> int:
        return self.ask(title, "", ["Cancel", ok], lambda b, v: on_value(v) if b == ok else None,
                        kind="input", input_label=label, value=value)

    # ---- plumbing
    @Slot("QVariantMap", object)
    def _show(self, spec, callback) -> None:
        if callback is not None:
            self._callbacks[int(spec["token"])] = callback
        self.requested.emit(spec)

    @Slot(int, str, str)
    def answer(self, token: int, button: str, value: str) -> None:
        cb = self._callbacks.pop(int(token), None)
        if cb is not None:
            cb(button, value)

    @Slot(str, str, "QStringList", str, bool)
    @Slot(str, str, "QStringList", str)
    def show(self, title: str, text: str, buttons, tag: str, destructive: bool = False) -> None:
        """QML entry point: the answer comes back through ``result(tag, button, value)``."""
        self.ask(title, text, list(buttons), lambda b, v: self.result.emit(tag, b, v), destructive=destructive)

    @Slot(str, str, str, str, str)
    def showInput(self, title: str, label: str, value: str, ok: str, tag: str) -> None:  # noqa: N802
        self.ask(title, "", ["Cancel", ok], lambda b, v: self.result.emit(tag, b, v), kind="input",
                 input_label=label, value=value)
