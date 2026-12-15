"""Data behind the speed graph and the connection map in the queue's detail panel (no Qt)."""

import math

from core.downloads.queue_item import QueueItem

SPEED_HISTORY_MAX = 120  # samples kept per download (one a second: the last two minutes)
SPEED_SAMPLE_SECONDS = 1.0
MAX_SEGMENTS = 256


def _number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def push_speed(item: QueueItem, speed, now: float) -> bool:
    """Add a speed sample (bytes/s) to ``item["speed_history"]`` at most once a second. True when one was added.

    Junk (None, NaN, negative, not a number) is stored as 0 rather than dropped, so the graph keeps its time axis."""
    last = item.get("_speed_last")
    if isinstance(last, (int, float)) and 0 <= now - last < SPEED_SAMPLE_SECONDS:
        return False
    value = _number(speed)
    history = item.setdefault("speed_history", [])
    history.append(max(0.0, value) if value is not None else 0.0)
    if len(history) > SPEED_HISTORY_MAX:
        del history[: len(history) - SPEED_HISTORY_MAX]
    item["_speed_last"] = now
    return True


def clean_segments(segments, total) -> list[list[int]]:
    """``[[start, pos, end], ...]`` with junk removed: whole numbers, start <= pos <= end <= total, sorted by start."""
    size = _number(total)
    if not isinstance(segments, (list, tuple)) or size is None or size <= 0:
        return []
    size = int(size)
    clean: list[list[int]] = []
    for seg in segments[:MAX_SEGMENTS]:
        if not isinstance(seg, (list, tuple)) or len(seg) != 3:
            continue
        nums = [_number(v) for v in seg]
        if any(n is None for n in nums):
            continue
        start, pos, end = (int(n) for n in nums if n is not None)
        start, end = max(0, start), min(size, end)
        if end <= start:
            continue
        clean.append([start, min(max(pos, start), end), end])
    clean.sort(key=lambda s: s[0])
    return clean


def segment_cells(segments, total, cells: int = 96) -> list[float]:
    """The file as ``cells`` equal slices, each with the fraction of it that is already downloaded (0.0 to 1.0)."""
    cells = max(1, min(int(cells), 2000))
    segs = clean_segments(segments, total)
    if not segs:
        return []
    size = int(total)
    out = [0.0] * cells
    for start, pos, _end in segs:
        if pos <= start:
            continue
        first, last = start * cells // size, (pos - 1) * cells // size
        for cell in range(first, min(last, cells - 1) + 1):
            lo, hi = cell * size / cells, (cell + 1) * size / cells
            out[cell] += max(0.0, min(pos, hi) - max(start, lo)) / (hi - lo)
    return [min(1.0, v) for v in out]


def segment_rows(segments, total) -> list[dict]:
    """One row per part of the file: where it starts and ends, how much is done and whether it is still running."""
    rows = []
    for index, (start, pos, end) in enumerate(clean_segments(segments, total), 1):
        length = end - start
        done = (pos - start) / length
        rows.append(
            {
                "index": index,
                "start": start,
                "end": end,
                "done": done,
                "state": "done" if pos >= end else ("active" if pos > start else "waiting"),
            }
        )
    return rows


def speed_summary(history) -> dict:
    """Latest, peak and average of a speed history; zeros when it is empty or holds junk."""
    values = [v for v in (_number(x) for x in (history or [])) if v is not None and v >= 0]
    if not values:
        return {"now": 0.0, "peak": 0.0, "average": 0.0, "seconds": 0}
    return {"now": values[-1], "peak": max(values), "average": sum(values) / len(values), "seconds": len(values)}


class TotalSpeed:
    """The combined speed of every running download over the last two minutes, one sample a second."""

    def __init__(self) -> None:
        self.history: list[float] = []
        self._last = -1e9

    def sample(self, items, now: float) -> bool:
        """Add the current total (bytes/s of the items that are downloading). True when a sample was added."""
        if 0 <= now - self._last < SPEED_SAMPLE_SECONDS:
            return False
        total = 0.0
        for item in items:
            if item.get("status") == "Downloading":
                value = _number(item.get("speed"))
                if value is not None and value > 0:
                    total += value
        self.history.append(total)
        if len(self.history) > SPEED_HISTORY_MAX:
            del self.history[: len(self.history) - SPEED_HISTORY_MAX]
        self._last = now
        return True

    def has_activity(self) -> bool:
        return any(v > 0 for v in self.history)
