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

    def query(self, text: str = "", filter_key: str = "all", filters: Optional[Dict[str, Any]] = None) -> List[dict]:
        kwargs: Dict[str, Any] = {"query": text}
        f = filters or {}
        for key in ("status", "site", "kind", "length", "tag"):
            if f.get(key):
                kwargs[key] = f[key]
        if f.get("days"):
            kwargs["days"] = int(f["days"])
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

    # ---- depth: sites / tags / bulk ---------------------------------------------------------------------
    def sites(self) -> List[str]:
        return sorted({str(e.get("website")) for e in self.entries
                       if e.get("website") and e.get("website") != "Unknown"}, key=str.lower)

    def tags(self) -> List[str]:
        return [t for t, _n in library.all_tags(self.entries)]

    def set_tags(self, entry_id: str, text: str) -> List[str]:
        e = self.get(entry_id)
        if e is None:
            return []
        result = library.set_tags(e, [t for t in (text or "").replace(";", ",").split(",")])
        self.dirty = True
        return result

    def remove_many(self, ids) -> List[dict]:
        ids = set(ids)
        removed = [e for e in self.entries if e.get("id") in ids]
        self.entries = [e for e in self.entries if e.get("id") not in ids]
        self.dirty = self.dirty or bool(removed)
        return removed

    def clear(self) -> List[dict]:
        removed, self.entries = list(self.entries), []
        self.dirty = self.dirty or bool(removed)
        return removed

    def restore(self, entries: List[dict]) -> int:
        have = {e.get("id") for e in self.entries}
        back = [e for e in entries if e.get("id") not in have]
        self.entries = list(self.entries) + back
        self.dirty = self.dirty or bool(back)
        return len(back)

    # ---- export / import ----------------------------------------------------------------------------------
    def export(self, path: str, fmt: str, entries: Optional[List[dict]] = None) -> int:
        rows = list(self.entries if entries is None else entries)
        if fmt == "json":
            return library.export_history_json(rows, path)
        if fmt == "html":
            return library.export_history_html(rows, path)
        import csv
        from core.queue_report import _csv_safe_cell
        cols = ("date", "title", "website", "size", "format", "status", "url", "file_path")
        with open(path, "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(cols + ("tags",))
            for e in rows:
                w.writerow([_csv_safe_cell(str(e.get(c, "") or "")) for c in cols]
                           + [_csv_safe_cell(", ".join(library.entry_tags(e)))])
        return len(rows)

    def import_file(self, path: str) -> Dict[str, int]:
        fresh, skipped = library.import_history(path, self.entries)
        for e in fresh:
            if not e.get("id"):
                e["id"] = uuid.uuid4().hex[:12]
        self.entries.extend(fresh)
        self.dirty = self.dirty or bool(fresh)
        return {"added": len(fresh), "skipped": skipped}

    # ---- verification -------------------------------------------------------------------------------------
    def missing(self) -> Dict[str, Any]:
        checked, missing = 0, []
        for e in self.entries:
            if e.get("status") != "Completed" or not e.get("file_path"):
                continue
            checked += 1
            if not os.path.exists(e["file_path"]):
                missing.append(e)
        return {"checked": checked, "missing": missing}

    @staticmethod
    def verify_paths(paths: list) -> list:
        from core.media_verify import verify_media_file
        return [verify_media_file(p) for p in paths]

    def apply_verification(self, ids: list, results: list) -> Dict[str, int]:
        from core.media_verify import apply_verification_result
        counts = {"passed": 0, "failed": 0, "unavailable": 0, "changed": 0}
        for eid, result in zip(ids, results):
            e = self.get(eid)
            if e is None:
                continue
            rec = apply_verification_result(e, result)
            counts[rec["status"]] += 1
            counts["changed"] += 1 if rec["changed"] else 0
        self.dirty = True
        return counts

    def verification_records(self, entry_id: str) -> List[Dict[str, Any]]:
        e = self.get(entry_id) or {}
        out = []
        for r in reversed(e.get("verification_history") or []):
            sha = r.get("sha256") or ""
            out.append({"checkedAt": r.get("checked_at", ""), "status": r.get("status", ""),
                        "sha": (sha[:16] + "...") if sha else "", "changed": bool(r.get("changed")),
                        "error": r.get("error") or ""})
        return out

    def verification_report(self, path: str, ids=None) -> str:
        from core.media_verify import export_verification_report
        entries = [e for e in self.entries if (not ids or e.get("id") in ids)]
        return export_verification_report(entries, path)

    def save(self) -> bool:
        ok = self._save(self.entries)
        if ok:
            self.dirty = False
        return ok
