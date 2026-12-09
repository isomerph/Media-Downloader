"""Per-client limits for the local API: how fast a client may call it, how many links it may submit, how much work it
may leave in the queue, and how often it may start an expensive operation.

A client is identified by its token (the main API token, or one paired device), never by its address, so a phone behind
NAT and a script on the same PC are counted separately. The main token is trusted more than a paired device: the
defaults for ``device`` are much lower. Every number can be changed in the settings (``api_limits``); 0 turns that limit
off, which is what a fully trusted local setup may want."""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, replace
from typing import Any

WINDOW_SECONDS = 60.0
MAX_CLIENTS_TRACKED = 256  # a flood of new tokens must not grow the table without bound


@dataclass(frozen=True)
class Limits:
    requests_per_minute: int
    urls_per_minute: int
    expensive_per_minute: int  # torrent adds, torrent settings, history searches: work beyond a plain queue call
    max_queued: int  # items this API may leave waiting or running in the queue at once

    def as_dict(self) -> dict[str, int]:
        return {
            "requests_per_minute": self.requests_per_minute,
            "urls_per_minute": self.urls_per_minute,
            "expensive_per_minute": self.expensive_per_minute,
            "max_queued": self.max_queued,
        }


DEFAULTS: dict[str, Limits] = {
    "full": Limits(requests_per_minute=1200, urls_per_minute=4000, expensive_per_minute=120, max_queued=10000),
    "device": Limits(requests_per_minute=120, urls_per_minute=300, expensive_per_minute=20, max_queued=500),
}
_FIELDS = tuple(DEFAULTS["full"].as_dict())
_CEILING = 1_000_000


def clean_limits(raw: Any) -> dict[str, Limits]:
    """The two limit sets from a settings value; anything missing or invalid keeps its default."""
    out = dict(DEFAULTS)
    if not isinstance(raw, dict):
        return out
    for scope in ("full", "device"):
        given = raw.get(scope)
        if not isinstance(given, dict):
            continue
        changes: dict[str, int] = {}
        for name in _FIELDS:
            value = given.get(name)
            if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= _CEILING:
                changes[name] = value
        out[scope] = replace(DEFAULTS[scope], **changes)
    return out


def limits_as_settings(limits: dict[str, Limits]) -> dict[str, dict[str, int]]:
    return {scope: value.as_dict() for scope, value in limits.items()}


class RateLimiter:
    """Sliding one-minute counters per client and kind. Thread-safe; ``clock`` can be replaced in tests."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._events: dict[tuple[str, str], deque[tuple[float, int]]] = {}
        self._last_seen: dict[str, float] = {}

    def take(self, client: str, kind: str, amount: int, limit: int) -> float:
        """Count ``amount`` against ``limit`` for this client; 0.0 if allowed, else the seconds until it would be.
        A refused call is not counted. ``limit`` 0 means unlimited. An ``amount`` larger than the whole limit can
        never succeed, so that is refused for a full window rather than made to wait for ever."""
        if limit <= 0 or amount <= 0:
            return 0.0
        now = self._clock()
        with self._lock:
            self._forget_idle(now, client)
            events = self._events.setdefault((client, kind), deque())
            while events and now - events[0][0] >= WINDOW_SECONDS:
                events.popleft()
            used = sum(n for _, n in events)
            if used + amount <= limit:
                events.append((now, amount))
                return 0.0
            if amount > limit:
                return WINDOW_SECONDS
            # wait until enough of the oldest events have aged out
            freed, wait = 0, WINDOW_SECONDS
            for stamp, n in events:
                freed += n
                if used - freed + amount <= limit:
                    wait = max(0.0, WINDOW_SECONDS - (now - stamp))
                    break
            return max(wait, 0.001)

    def _forget_idle(self, now: float, client: str) -> None:
        self._last_seen[client] = now
        if len(self._last_seen) <= MAX_CLIENTS_TRACKED:
            return
        oldest = sorted(self._last_seen, key=lambda name: self._last_seen[name])[
            : len(self._last_seen) - MAX_CLIENTS_TRACKED
        ]
        for name in oldest:
            if name == client:
                continue
            self._last_seen.pop(name, None)
            for key in [k for k in self._events if k[0] == name]:
                del self._events[key]
