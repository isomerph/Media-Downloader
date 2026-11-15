"""Qt-free services behind the Tools page: statistics, supported sites, storage cleanup, duplicates."""
import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from core import stats_analytics as sa

RANGES = (("7", "Last 7 days", 7), ("30", "Last 30 days", 30), ("90", "Last 90 days", 90), ("all", "All time", None))


def stats_report(entries: list, range_key: str = "30") -> Dict[str, Any]:
    days = next((d for k, _l, d in RANGES if k == range_key), 30)
    window = sa.entries_in_range(entries, days)
    k = sa.kpis(window)
    gran, series = sa.auto_series(window, days)
    peak = max([s["count"] for _l, s in series] + [1])
    return {
        "range": range_key,
        "kpis": [
            {"label": "Downloads", "value": str(k["total"])},
            {"label": "Succeeded", "value": str(k["successful"])},
            {"label": "Failed", "value": str(k["failed"])},
            {"label": "Success rate", "value": f"{k['success_rate']:.0f}%"},
            {"label": "Data", "value": sa.format_bytes_short(k["total_bytes"])},
            {"label": "Avg speed", "value": sa.format_speed_short(k["avg_speed"])},
            {"label": "Avg size", "value": sa.format_bytes_short(k["avg_size"])},
            {"label": "Avg time", "value": sa.format_duration_short(k["avg_duration"])},
        ],
        "granularity": gran,
        "series": [{"label": lbl, "count": s["count"], "success": s["success"], "failed": s["failed"],
                    "bytes": s["bytes"], "ratio": s["count"] / peak} for lbl, s in series],
        "sites": [{"name": r["website"], "count": r["count"], "data": sa.format_bytes_short(r["bytes"]),
                   "speed": sa.format_speed_short(r["avg_speed"])} for r in sa.website_stats(window, 10)],
        "formats": [{"name": n, "count": c} for n, c in sa.by_format(window, 10)],
    }


def filter_extractors(rows: List[dict], needle: str, limit: int = 300) -> Dict[str, Any]:
    needle = (needle or "").strip().lower()
    hit = [r for r in rows if not needle or needle in r["name"].lower() or needle in r["description"].lower()
           or needle in r["hostname"].lower() or needle in r["url_pattern"].lower()]
    return {"total": len(rows), "matches": len(hit),
            "rows": [{"name": r["name"], "description": r["description"], "hostname": r["hostname"],
                      "pattern": r["url_pattern"]} for r in hit[:limit]]}


def partial_files(folder: str) -> List[Path]:
    found: List[Path] = []
    for pat in ("*.part", "*.ytdl", "*.aria2", "*.part-Frag*"):
        try:
            found.extend(Path(folder).glob(pat))
        except (OSError, ValueError):
            continue
    return [p for p in found if p.is_file()]


def completed_in_folder(entries: list, folder: str) -> list:
    """[(mtime, path, entry)] oldest first, completed entries whose file is still inside ``folder``."""
    root = Path(folder).resolve()
    rows = []
    for e in entries:
        fp = e.get("file_path")
        if e.get("status") != "Completed" or not fp:
            continue
        try:
            p = Path(fp)
            if not p.is_file():
                continue
            rp = p.resolve()
            if root not in rp.parents and rp != root:
                continue
            rows.append((rp.stat().st_mtime, rp, e))
        except OSError:
            continue
    rows.sort(key=lambda r: r[0])
    return rows


def cleanup_summary(entries: list, folder: str, format_size: Callable, free_bytes: Callable) -> Dict[str, Any]:
    free = free_bytes(folder) if folder else None
    partials = partial_files(folder) if folder else []
    done = completed_in_folder(entries, folder) if folder else []

    def total(paths):
        n = 0
        for p in paths:
            try:
                n += p.stat().st_size
            except OSError:
                pass
        return n
    return {"folder": folder, "free": format_size(free) if free is not None else "unknown",
            "partials": len(partials), "partialSize": format_size(total(partials)),
            "completed": len(done), "completedSize": format_size(total([p for _m, p, _e in done])),
            "oldest": done[0][1].name if done else ""}


def delete_oldest(entries: list, folder: str, count: int) -> Dict[str, Any]:
    """Delete the oldest completed files; history entries stay but no longer claim a file."""
    deleted, errors = 0, []
    for _m, path, entry in completed_in_folder(entries, folder)[:max(0, count)]:
        try:
            path.unlink()
        except OSError as exc:
            errors.append(str(exc))
            continue
        deleted += 1
        entry["file_path"] = ""
        entry["verification_status"] = "unavailable"
        entry["verification_error"] = "File deleted to free space."
        entry["file_sha256"] = None
    return {"deleted": deleted, "errors": errors}


def duplicate_rows(result: dict) -> List[Dict[str, Any]]:
    from core.media_duplicates import _suggest_keeper
    rows = []
    for g in result.get("groups", []):
        keeper = None
        try:
            keeper = _suggest_keeper(g)
        except Exception:  # noqa: BLE001 - suggestion is advisory
            pass
        sizes = []
        for f in g["files"]:
            try:
                sizes.append(os.path.getsize(f))
            except OSError:
                sizes.append(0)
        rows.append({"kind": g["kind"], "files": g["files"], "sizes": sizes, "keeper": keeper or "",
                     "sha": (g.get("sha256") or "")[:16]})
    return rows


def whats_new_notes(version: str) -> str:
    try:
        from ui.onboarding import _WHATS_NEW_NOTES
        return _WHATS_NEW_NOTES.get(version, "")
    except Exception:  # noqa: BLE001
        return ""
