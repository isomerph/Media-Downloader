import logging
import threading
from typing import Any, Callable, List


class Event:
    """Thread-safe multi-listener event. Listeners run on the thread
    that calls emit(). Exceptions from one listener don't stop the
    rest - a broken observer must never take down the download
    pipeline."""

    __slots__ = ("_callbacks", "_lock")

    def __init__(self) -> None:
        self._callbacks: List[Callable[..., Any]] = []
        self._lock = threading.Lock()

    def connect(self, fn: Callable[..., Any]) -> None:
        with self._lock:
            self._callbacks.append(fn)

    def disconnect(self, fn: Callable[..., Any]) -> None:
        with self._lock:
            try:
                self._callbacks.remove(fn)
            except ValueError:
                pass

    def emit(self, *args: Any) -> None:
        with self._lock:
            callbacks = tuple(self._callbacks)
        for fn in callbacks:
            try:
                fn(*args)
            except Exception:  # noqa: BLE001
                # A broken listener must not stop the others, but it
                # shouldn't be invisible either.
                logging.getLogger(__name__).exception("Event listener %r failed", fn)