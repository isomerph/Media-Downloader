"""Qt-free history/library service shared by user interfaces.

Wraps the history list (``core.persistence`` file) with the library helpers in ``core.library``.
Saving is left to the caller (a debounce timer in the bridge) via ``dirty`` / ``save()``.
"""
import os
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

from core import library


def _size_text(entry: dict) -> str:
    n = library.entry_size_bytes(entry, check_file=False)
    if n <= 0:
        return ""
    value = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return ""


def row_for(entry: dict, thumb: Optional[str] = None) -> Dict[str, Any]:
    status = str(entry.get("status") or "")
    failed = status.startswith("Failed")
    path = entry.get("file_path") or ""
    bits = [b for b in (entry.get("website") if entry.get("website") not in (None, "Unknown") else "",
                        _size_text(entry), str(entry.get("date") or "")[:10]) if b]
    return {
        "entryId": str(entry.get("id") or ""),
        "title": entry.get("title") or entry.get("url") or "Untitled",
        "subtitle": "  ·  ".join(bits),
        "kind": library.entry_kind(entry),
        "failed": failed,
        "favorite": library.is_favorite(entry),
        "watchLater": library.is_watch_later(entry),
        "tags": ", ".join(library.entry_tags(entry)),
        "filePath": path,
        "fileMissing": bool(path) and not os.path.isfile(path),
        "thumb": thumb or "",
        "url": entry.get("url") or "",
    }


class HistoryService:
    def __init__(self, load: Callable[[], list], save: Callable[[list], bool]):
        self._load, self._save = load, save
        self.entries: List[dict] = load()
        self.dirty = False

    def add_entry(self, partial: dict) -> dict:
        entry = dict(partial)
        entry["id"] = uuid.uuid4().hex[:12]
        entry["date"] = time.strftime("%Y-%m-%d %H:%M")
        try:
            from core.media_verify import seed_verification_history
            seed_verification_history(entry)
        except Exception:  # noqa: BLE001 - verification history is optional
            pass
        self.entries.append(entry)
        self.dirty = True
        return entry

    def get(self, entry_id: str) -> Optional[dict]:
        return next((e for e in self.entries if e.get("id") == entry_id), None)

    def query(self, text: str = "", filter_key: str = "all") -> List[dict]:
        kwargs: Dict[str, Any] = {"query": text}
        if filter_key in ("video", "audio"):
            kwargs["kind"] = filter_key
        elif filter_key == "favorites":
            kwargs["favorites_only"] = True
        elif filter_key == "watch_later":
            kwargs["watch_later_only"] = True
        elif filter_key == "failed":
            kwargs["status"] = "Failed"
        return library.filter_entries(self.entries, **kwargs)

    def counts(self) -> Dict[str, int]:
        return {
            "all": len(self.entries),
            "favorites": sum(1 for e in self.entries if library.is_favorite(e)),
            "watch_later": sum(1 for e in self.entries if library.is_watch_later(e)),
            "failed": sum(1 for e in self.entries if str(e.get("status") or "").startswith("Failed")),
        }

    def toggle_favorite(self, entry_id: str) -> bool:
        e = self.get(entry_id)
        if e is None:
            return False
        library.set_favorite(e, not library.is_favorite(e))
        self.dirty = True
        return library.is_favorite(e)

    def toggle_watch_later(self, entry_id: str) -> bool:
        e = self.get(entry_id)
        if e is None:
            return False
        library.set_watch_later(e, not library.is_watch_later(e))
        if library.is_watch_later(e):
            library.mark_watched(e, False)
        self.dirty = True
        return library.is_watch_later(e)

    def remove(self, entry_id: str) -> bool:
        before = len(self.entries)
        self.entries = [e for e in self.entries if e.get("id") != entry_id]
        changed = len(self.entries) != before
        self.dirty = self.dirty or changed
        return changed

    def save(self) -> bool:
        ok = self._save(self.entries)
        if ok:
            self.dirty = False
        return ok
