"""Run a callable on the GUI thread for an API worker, with a deadline and a clean answer when the app is closing.

Before this, a worker waited on the GUI thread forever (a modal dialog, a long operation or a shutdown left the request
hanging). Now:

* the work is **posted**, and the worker waits up to ``deadline`` seconds;
* if the GUI thread has not **started** it by then, the work is abandoned (it will be skipped when its turn comes), so
  the caller can be told truthfully that **nothing was changed** and may retry;
* if it **has started**, it cannot be interrupted: the worker waits a further ``grace`` seconds, and only then says
  that the result is not known (check the queue before retrying);
* closing the invoker (app shutdown) releases every waiting worker at once and refuses new work.

The two errors are builtin subclasses so that ``integration.py`` (which also runs as a standalone script and must not
import ``core``) can catch them as ``TimeoutError`` and ``ConnectionAbortedError``."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any


class NotStarted(TimeoutError):
    """The GUI thread did not get to the work in time. The work was abandoned: nothing changed."""


class StillRunning(TimeoutError):
    """The work started but has not finished. Its outcome is not known yet."""


class Closing(ConnectionAbortedError):
    """The app is shutting down."""


class _Box:
    __slots__ = ("fn", "done", "started", "abandoned", "result", "error")

    def __init__(self, fn: Callable[[], Any]):
        self.fn = fn
        self.done = threading.Event()
        self.started = False
        self.abandoned = False
        self.result: Any = None
        self.error: BaseException | None = None


class DeadlineInvoker:
    def __init__(
        self,
        post: Callable[[Callable[[], None]], None],
        *,
        deadline: float = 15.0,
        grace: float = 15.0,
        is_gui_thread: Callable[[], bool] | None = None,
    ):
        self._post = post
        self.deadline = deadline
        self.grace = grace
        self._is_gui = is_gui_thread or (lambda: threading.current_thread() is threading.main_thread())
        self._lock = threading.Lock()
        self._pending: set[_Box] = set()
        self._closed = False

    def __call__(self, fn: Callable[[], Any]) -> Any:
        if self._is_gui():
            return fn()
        box = _Box(fn)
        with self._lock:
            if self._closed:
                raise Closing("The app is closing")
            self._pending.add(box)
        try:
            self._post(lambda: self._run(box))
            if not box.done.wait(self.deadline):
                with self._lock:
                    if not box.started:
                        box.abandoned = True
                        raise NotStarted("The app was busy; nothing was changed")
                if not box.done.wait(self.grace):
                    raise StillRunning("The app is still working on it; check the queue before retrying")
            if box.error is not None:
                raise box.error
            return box.result
        finally:
            with self._lock:
                self._pending.discard(box)

    def _run(self, box: _Box) -> None:
        with self._lock:
            if box.abandoned or self._closed:
                box.error = box.error or (Closing("The app is closing") if self._closed else None)
                box.done.set()
                return
            box.started = True
        try:
            box.result = box.fn()
        except BaseException as exc:  # noqa: BLE001 - handed back to the waiting worker
            box.error = exc
        finally:
            box.done.set()

    def close(self) -> None:
        """Refuse new work and release every worker that has not started (shutdown)."""
        with self._lock:
            self._closed = True
            waiting = [box for box in self._pending if not box.started]
        for box in waiting:
            box.error = Closing("The app is closing")
            box.done.set()
