"""Qt adapter: turns core.events.Event into Qt Signals, marshals
callbacks onto the GUI thread, and provides a scheduler-aware
run_in_background."""

from typing import Callable, Optional

from PySide6.QtCore import QObject, Qt, Signal

from core.queue_manager import QueueManager
from core.scheduler import Scheduler
from core import workers as core_workers


class QtScheduler(QObject, Scheduler):
    """Marshals a callable onto the thread that owns this object
    (always the GUI thread, since the app creates it there)."""

    _post = Signal(object)

    def __init__(self, parent=None) -> None:
        QObject.__init__(self, parent)
        self._post.connect(self._run, Qt.QueuedConnection)

    def post(self, fn: Callable, *args) -> None:
        self._post.emit((fn, args))

    def _run(self, payload) -> None:
        fn, args = payload
        fn(*args)


class QueueManagerAdapter(QObject):
    """Re-exposes core.events.Events as Qt Signals so existing widget
    code needs no changes."""

    item_added = Signal(str)
    item_changed = Signal(str)
    item_removed = Signal(str)
    group_added = Signal(str)
    group_changed = Signal(str)
    group_removed = Signal(str)
    queue_reordered = Signal()
    log = Signal(str)
    summary_changed = Signal()
    overall_progress_changed = Signal()
    queue_paused_changed = Signal(bool)
    notify = Signal(str, str, bool)
    queue_complete = Signal()
    webhook_event = Signal(str, str, bool)
    storage_warning = Signal(str, int)
    history_entry = Signal(dict)

    def __init__(self, manager: QueueManager, parent=None) -> None:
        super().__init__(parent)
        self._manager = manager
        for name in (
            "item_added", "item_changed", "item_removed",
            "group_added", "group_changed", "group_removed",
            "queue_reordered", "log", "summary_changed",
            "overall_progress_changed", "queue_paused_changed",
            "notify", "queue_complete", "webhook_event",
            "storage_warning", "history_entry",
        ):
            getattr(manager, name).connect(
                getattr(self, name).emit,
            )

    def __getattr__(self, name):
        return getattr(self._manager, name)


# ---- global scheduler + run_in_background -----------------------------

_scheduler: Optional[QtScheduler] = None


def init_scheduler(parent=None) -> QtScheduler:
    """Call once from the GUI thread (DownloaderWindow.__init__)."""
    global _scheduler
    if _scheduler is None:
        _scheduler = QtScheduler(parent)
    return _scheduler


def run_in_background(fn, *args, on_done=None, on_error=None,
                      pool=None, **kwargs):
    if _scheduler is None:
        raise RuntimeError("qt_bridge.init_scheduler() must be called first")
    return core_workers.run_in_background(
        fn, *args,
        on_done=on_done, on_error=on_error,
        pool=pool, scheduler=_scheduler, **kwargs,
    )