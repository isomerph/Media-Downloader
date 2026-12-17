"""Limit how many tray balloons / OS notifications fire in a short window.

A queue that finishes dozens of files while the window is hidden would otherwise flood the desktop.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable


class NotifyThrottle:
    def __init__(self, max_events: int = 3, window_seconds: float = 10.0, clock: Callable[[], float] = time.monotonic):
        self.max_events = max_events
        self.window_seconds = window_seconds
        self._clock = clock
        self._stamps: deque[float] = deque()
        self.suppressed = 0

    def allow(self) -> bool:
        """True when another notification may be shown now; counts the ones held back."""
        now = self._clock()
        while self._stamps and now - self._stamps[0] >= self.window_seconds:
            self._stamps.popleft()
        if len(self._stamps) >= self.max_events:
            self.suppressed += 1
            return False
        self._stamps.append(now)
        return True

    def take_suppressed(self) -> int:
        count, self.suppressed = self.suppressed, 0
        return count
