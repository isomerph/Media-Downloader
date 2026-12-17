"""A short timeline for each download: queued, started, paused, resumed, retried, failed, finished.

Kept in memory (the last entries of each of the most recent downloads) and read by the API and the details view.
Private downloads record the step but never any text, so nothing about them can leak through it."""

from __future__ import annotations

import threading
import time
from collections import OrderedDict

MAX_EVENTS_PER_ITEM = 60
MAX_ITEMS = 500
MAX_TEXT = 300

# The event kinds, in the order a download normally passes through them. Anything else is stored as "note",
# so the timeline only ever holds names the API and the views know about.
KINDS = (
    "queued",
    "started",
    "paused",
    "resumed",
    "retry",
    "redirect",
    "mirror",
    "verifying",
    "finished",
    "failed",
    "canceled",
    "note",
)


class ActivityLog:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: OrderedDict[str, list[dict]] = OrderedDict()

    def note(
        self,
        item_id: str,
        kind: str,
        text: str = "",
        *,
        private: bool = False,
        now: float | None = None,
        category: str | None = None,
    ) -> None:
        if not private and text:
            from core.system.diagnostics_bundle import redact_log_text

            text = redact_log_text(str(text))  # error text can quote addresses, headers and user folders
        entry = {
            "time": time.time() if now is None else now,
            "kind": kind if kind in KINDS else "note",
            "text": "" if private else str(text)[:MAX_TEXT],
        }
        if category and not private:
            entry["category"] = str(category)[:40]  # a stable code such as "network"; never free text
        with self._lock:
            events = self._items.setdefault(item_id, [])
            self._items.move_to_end(item_id)
            events.append(entry)
            del events[:-MAX_EVENTS_PER_ITEM]
            while len(self._items) > MAX_ITEMS:
                self._items.popitem(last=False)

    def events(self, item_id: str) -> list[dict]:
        with self._lock:
            return [dict(e) for e in self._items.get(item_id, [])]

    def forget(self, item_id: str) -> None:
        with self._lock:
            self._items.pop(item_id, None)
