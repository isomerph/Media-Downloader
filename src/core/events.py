"""Event, Scheduler and Timer: Qt-free signalling and a single-thread task queue (split out of core.base)."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

# ============================================================================
# constants - Constants, enums, and static configuration for Media Downloader Ultra.


class Event:
    """Thread-safe multi-listener event. Listeners run on the thread
    that calls emit(). Exceptions from one listener don't stop the
    rest - a broken observer must never take down the download
    pipeline."""

    __slots__ = ("_callbacks", "_lock")

    def __init__(self) -> None:
        self._callbacks: list[Callable[..., Any]] = []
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


class Scheduler:
    def post(self, fn: Callable[..., Any], *args: Any) -> None:
        raise NotImplementedError


class SynchronousScheduler(Scheduler):
    """Runs on the caller's thread. Default in core; use it in tests
    and CLI mode."""

    def post(self, fn, *args):
        fn(*args)


class PeriodicTimer:
    def __init__(self, interval_seconds: float, fn: Callable[[], None], scheduler: Scheduler) -> None:
        self._interval = interval_seconds
        self._fn = fn
        self._scheduler = scheduler
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive() and not self._stop.is_set():
            return
        # Each run gets its own stop event, so a thread that outlived a stop() (its callback was still
        # running when the join timed out) can never be revived by a later start().
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, args=(self._stop,), daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread  # another thread may be stopping the timer too: work on one reference
        if thread is not None:
            # BUG-28: stop() is called from the timer's own callback under the
            # synchronous scheduler; a thread cannot join itself.
            if thread is not threading.current_thread():
                thread.join(timeout=1.0)
            if not thread.is_alive() and self._thread is thread:
                self._thread = None

    def is_active(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._stop.is_set()

    # camelCase alias for callers that follow Qt naming (queue_manager.py
    # uses `isActive()`; the rest of the code uses snake_case). Keeping
    # both names means the caller doesn't have to be touched and there's
    # no ambiguity about which spelling the timer supports.
    isActive = is_active

    # Compatibility with the old QTimer API: queue_manager still calls
    # timer.deleteLater() after stopping or firing a timer. There is no
    # Qt object to delete any more, so this just makes sure it is stopped.
    def deleteLater(self) -> None:  # noqa: N802
        self.stop()

    def _loop(self, stop: threading.Event) -> None:
        while not stop.wait(self._interval):
            try:
                self._scheduler.post(self._fn)
            except Exception:  # noqa: BLE001
                # V6: a failing callback must not stop the timer, but it
                # must not vanish either.
                logging.getLogger(__name__).exception("Periodic timer callback failed")


class OneShotTimer:
    def __init__(self, delay_seconds: float, fn: Callable[[], None], scheduler: Scheduler) -> None:
        self._delay = delay_seconds
        self._fn = fn
        self._scheduler = scheduler
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        # V5: each run gets its own stop event. Re-using one shared event
        # let start(); stop(); start() re-arm a thread that was still
        # waiting, so the callback fired twice. Starting again now cancels
        # any run still pending (QTimer-style restart).
        self._stop.set()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(self._stop,), daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def is_active(self) -> bool:
        """True while the timer thread is still running (i.e. the
        delay hasn't elapsed yet and stop() hasn't been called).

        Note: a single-shot timer that has fired returns False here -
        the thread function returned, so `thread.is_alive()` is False.
        That is the correct contract for callers doing
        "if not timer.isActive(): timer.start()" - the guard means
        "don't start a second timer while one is pending", and a
        fired timer should be restartable."""
        return self._thread is not None and self._thread.is_alive()

    # camelCase alias for queue_manager.py (see PeriodicTimer.isActive).
    isActive = is_active

    # Compatibility with the old QTimer API: queue_manager still calls
    # timer.deleteLater() after stopping or firing a timer. There is no
    # Qt object to delete any more, so this just makes sure it is stopped.
    def deleteLater(self) -> None:  # noqa: N802
        self.stop()

    def _run(self, stop: threading.Event) -> None:
        if stop.wait(self._delay):
            return
        try:
            self._scheduler.post(self._fn)
        except Exception:  # noqa: BLE001
            logging.getLogger(__name__).exception("One-shot timer callback failed")
