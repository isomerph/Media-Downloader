"""Qt-free implementations of the Tools page: storage, export/import, integrity, subscriptions."""
import csv
import os
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from core import library, subscriptions


def human_size(n) -> str:
    value = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return ""


def storage_summary(entries: Iterable[dict]) -> Dict[str, Any]:
    data = library.storage_breakdown(list(entries), largest=8)
    return {
        "total": human_size(data["total_bytes"]), "files": data["files"], "missing": data["missing"],
        "sites": [{"name": n, "size": human_size(b), "count": c, "bytes": b} for n, b, c in data["by_site"][:8]],
        "folders": [{"name": n, "size": human_size(b), "count": c, "bytes": b} for n, b, c in data["by_folder"][:6]],
        "largest": [{"name": e.get("title") or os.path.basename(e.get("file_path") or ""), "size": human_size(b)}
                    for e, b in data["largest"]],
    }


CSV_COLUMNS = ["date", "title", "website", "status", "format", "size", "url", "file_path"]


def export_history(entries: Iterable[dict], path: str) -> int:
    rows = list(entries)
    low = path.lower()
    if low.endswith(".json"):
        return library.export_history_json(rows, path)
    if low.endswith((".html", ".htm")):
        return library.export_history_html(rows, path)
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for e in rows:
            writer.writerow({k: e.get(k, "") for k in CSV_COLUMNS})
    return len(rows)


def import_history(path: str, existing: Iterable[dict]) -> Tuple[List[dict], int]:
    return library.import_history(path, list(existing))


def run_integrity(folder: str, abort_event=None, progress: Optional[Callable] = None,
                  scan: Callable = library.scan_folder_integrity) -> Dict[str, Any]:
    result = scan(folder, True, abort_event, progress)
    failed = [r for r in result.get("results", []) if r["status"] == "failed"]
    return {"scan": result, "checked": result.get("checked", 0), "failed": len(failed),
            "partial": len(result.get("partial", [])), "aborted": bool(result.get("aborted")),
            "failedFiles": [{"name": os.path.basename(r["path"]), "path": r["path"], "error": r.get("error") or ""}
                            for r in failed[:50]]}


def sub_row(sub: dict) -> Dict[str, Any]:
    import time
    last = float(sub.get("last_checked") or 0)
    return {"id": sub["id"], "name": sub.get("name") or sub.get("url"), "url": sub.get("url"),
            "enabled": bool(sub.get("enabled")), "pending": len(sub.get("pending") or []),
            "error": sub.get("last_error") or "",
            "lastChecked": time.strftime("%d %b %H:%M", time.localtime(last)) if last else "never",
            "mode": sub.get("mode", "notify")}
