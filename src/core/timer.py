import threading
from typing import Callable

from core.scheduler import Scheduler


class PeriodicTimer:
    def __init__(self, interval_seconds: float, fn: Callable[[], None],
                 scheduler: Scheduler) -> None:
        self._interval = interval_seconds
        self._fn = fn
        self._scheduler = scheduler
        self._stop = threading.Event()
        self._thread: "threading.Thread | None" = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None

    def is_active(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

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

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self._scheduler.post(self._fn)
            except Exception:  # noqa: BLE001
                pass


class OneShotTimer:
    def __init__(self, delay_seconds: float, fn: Callable[[], None],
                 scheduler: Scheduler) -> None:
        self._delay = delay_seconds
        self._fn = fn
        self._scheduler = scheduler
        self._stop = threading.Event()
        self._thread: "threading.Thread | None" = None

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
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

    def _run(self) -> None:
        if self._stop.wait(self._delay):
            return
        try:
            self._scheduler.post(self._fn)
        except Exception:  # noqa: BLE001
            pass