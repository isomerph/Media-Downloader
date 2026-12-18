"""One search over the live queue and the History. Qt-free.

Matches title, URL, destination folder and website; case-insensitive; every word of the query must appear.
Results are capped so the palette stays quick even with a 50,000-entry History.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping


def _haystack(record: Mapping) -> str:
    parts = (
        record.get("title"),
        record.get("url"),
        record.get("folder"),
        record.get("website"),
        record.get("file_path"),
    )
    return " ".join(str(p) for p in parts if p).casefold()


def search(
    query: str,
    queue_items: Mapping[str, Mapping],
    history: Iterable[Mapping],
    limit: int = 8,
    min_chars: int = 2,
) -> list[dict]:
    """``[{"source": "queue" | "history", "id": ..., "title": ..., "detail": ...}]``, queue first, newest history first."""
    words = [w for w in (query or "").casefold().split() if w]
    if not words or len("".join(words)) < min_chars:
        return []
    results: list[dict] = []
    for item_id, item in queue_items.items():
        if all(w in _haystack(item) for w in words):
            results.append(
                {
                    "source": "queue",
                    "id": str(item_id),
                    "title": str(item.get("title") or item.get("url") or ""),
                    "detail": str(item.get("status") or ""),
                }
            )
            if len(results) >= limit:
                return results
    for entry in reversed(list(history)) if not isinstance(history, list) else reversed(history):
        if all(w in _haystack(entry) for w in words):
            results.append(
                {
                    "source": "history",
                    "id": str(entry.get("url") or ""),
                    "title": str(entry.get("title") or entry.get("url") or ""),
                    "detail": str(entry.get("website") or ""),
                }
            )
            if len(results) >= limit:
                break
    return results
