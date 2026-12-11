"""Library logic over download-history entries (Qt-free) (split out of services.py)."""

import csv
import hashlib
import html
import json
import os
import re
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from core.base import (
    APP_DATA_DIR,
    _atomic_write_json,
)
from core.downloads.direct_download import LOG
from core.processing.media import AMBIGUOUS_EXTENSIONS, AUDIO_EXTENSIONS, VIDEO_EXTENSIONS

# ============================================================================
# library - Library logic over download-history entries (Qt-free).
# ============================================================================

MAX_TAGS_PER_ENTRY = 12
MAX_TAG_LENGTH = 32
EXPORT_FORMAT = "mdu-history"
EXPORT_VERSION = 1
MAX_IMPORT_ENTRIES = 5000
MAX_IMPORT_BYTES = 50 * 1024 * 1024
HISTORY_LIMIT = 1000  # save_history keeps the last N

KINDS = ("video", "audio", "other")
DATE_FILTERS = (("today", 1), ("week", 7), ("month", 30), ("year", 365))
LENGTH_BUCKETS = {  # name -> (min_minutes, max_minutes); 0 = open ended
    "short": (0, 10),
    "medium": (10, 60),
    "long": (60, 0),
}

# Keys an imported entry may keep. download_options / download_settings are
# deliberately left out: a hand-made file must not be able to feed arbitrary
# yt-dlp options into "re-download previous".
IMPORT_KEYS = (
    "title",
    "website",
    "size",
    "size_bytes",
    "format",
    "status",
    "folder",
    "file_path",
    "url",
    "video_id",
    "date",
    "description",
    "duration",
    "tags",
    "favorite",
    "watch_later",
    "file_sha256",
    "verification_status",
    "kind",
    "watched",
)
EXPORT_KEYS = IMPORT_KEYS


# ---------------------------------------------------------------- tags & flags
def normalize_tags(value) -> list[str]:
    """Accept 'a, b' or ['a', 'b']; trimmed, lower-cased, unique, capped."""
    if isinstance(value, str):
        parts = re.split(r"[,\n;]", value)
    elif isinstance(value, (list, tuple, set)):
        parts = [str(p) for p in value]
    else:
        parts = []
    out: list[str] = []
    for part in parts:
        tag = " ".join(part.replace("#", " ").split()).lower()[:MAX_TAG_LENGTH]
        if tag and tag not in out:
            out.append(tag)
        if len(out) >= MAX_TAGS_PER_ENTRY:
            break
    return out


def entry_tags(entry: Mapping[str, Any]) -> list[str]:
    return normalize_tags(entry.get("tags") or [])


def set_tags(entry: dict, tags) -> list[str]:
    cleaned = normalize_tags(tags)
    if cleaned:
        entry["tags"] = cleaned
    else:
        entry.pop("tags", None)
    return cleaned


def _set_flag(entry: dict, key: str, value: bool) -> bool:
    if value:
        entry[key] = True
    else:
        entry.pop(key, None)
    return bool(value)


def is_favorite(entry: dict) -> bool:
    return bool(entry.get("favorite"))


def is_watch_later(entry: dict) -> bool:
    return bool(entry.get("watch_later"))


def mark_watched(entry: dict, value: bool = True) -> bool:
    return _set_flag(entry, "watched", value)


def set_favorite(entry: dict, value: bool) -> bool:
    return _set_flag(entry, "favorite", value)


def set_watch_later(entry: dict, value: bool) -> bool:
    return _set_flag(entry, "watch_later", value)


def all_tags(entries: Iterable[dict]) -> list[tuple[str, int]]:
    """(tag, how many entries) sorted by count then name."""
    counts: dict[str, int] = {}
    for entry in entries:
        for tag in entry_tags(entry):
            counts[tag] = counts.get(tag, 0) + 1
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))


# ----------------------------------------------------------------- entry facts
def entry_kind(entry: dict) -> str:
    if entry.get("kind") in ("video", "audio"):  # set once the file has been probed
        return entry["kind"]
    ext = Path(str(entry.get("file_path") or "")).suffix.lower()
    if not ext:
        ext = "." + str(entry.get("format") or "").strip().lower().lstrip(".")
    if ext in AMBIGUOUS_EXTENSIONS:
        return "video"
    if ext in VIDEO_EXTENSIONS:
        return "video"
    if ext in AUDIO_EXTENSIONS:
        return "audio"
    return "other"


def entry_datetime(entry: dict) -> datetime | None:
    text = str(entry.get("date") or "").strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[: len(time.strftime(fmt))], fmt)
        except ValueError:
            continue
    return None


_SIZE_RE = re.compile(r"^\s*([\d.,]+)\s*(B|KB|MB|GB|TB)\s*$", re.IGNORECASE)


def parse_size_text(text) -> int:
    match = _SIZE_RE.match(str(text or ""))
    if not match:
        return 0
    units = {"B": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3, "TB": 1024**4}
    try:
        number = match.group(1)
        if "," in number:  # "1,5" is a decimal comma, "1,234.5" has thousands commas
            number = number.replace(",", "") if "." in number else number.replace(",", ".")
        return int(float(number) * units[match.group(2).upper()])
    except (ValueError, KeyError):
        return 0


def entry_size_bytes(entry: dict, check_file: bool = True) -> int:
    """Real size on disk when the file is there, else what history recorded."""
    path = entry.get("file_path")
    if check_file and path:
        try:
            return os.path.getsize(path)
        except OSError:
            pass
    try:
        recorded = int(entry.get("size_bytes") or 0)
    except (TypeError, ValueError):
        recorded = 0
    return recorded or parse_size_text(entry.get("size"))


def entry_minutes(entry: dict) -> float | None:
    try:
        seconds = float(entry.get("duration") or 0) if entry.get("duration") is not None else None
        if seconds is None:
            return None
    except (TypeError, ValueError):
        return None
    return seconds / 60 if seconds >= 0 else None


# -------------------------------------------------------------------- filtering
def filter_entries(
    entries: Iterable[dict],
    *,
    query: str = "",
    status: str | None = None,
    site: str | None = None,
    kind: str | None = None,
    days: int = 0,
    length: str | None = None,
    tag: str | None = None,
    favorites_only: bool = False,
    watch_later_only: bool = False,
    now: datetime | None = None,
) -> list[dict]:
    """Newest first. Every criterion is optional; all given ones must match."""
    query = query.strip().lower()
    now = now or datetime.now()
    cutoff = now - timedelta(days=days) if days else None
    if length and length not in LENGTH_BUCKETS:
        return []  # an unknown length bucket matches nothing (not everything)
    low, high = LENGTH_BUCKETS.get(length or "", (0, 0))
    wanted_tag = (tag or "").strip().lower()
    rows = []
    for entry in reversed(list(entries)):
        if status is not None:
            entry_status = str(entry.get("status") or "")
            if not (entry_status == status or (status == "Failed" and entry_status.startswith("Failed:"))):
                continue
        if site is not None and str(entry.get("website") or "Unknown") != site:
            continue
        if kind and entry_kind(entry) != kind:
            continue
        if cutoff is not None:
            moment = entry_datetime(entry)
            if moment is None or moment < cutoff:
                continue
        if length:
            minutes = entry_minutes(entry)
            if minutes is None or (low and minutes < low) or (high and minutes >= high):
                continue
        if wanted_tag and wanted_tag not in entry_tags(entry):
            continue
        if favorites_only and not is_favorite(entry):
            continue
        if watch_later_only and not is_watch_later(entry):
            continue
        if query:
            haystack = " ".join(
                [str(entry.get(k, "")) for k in ("title", "description", "website", "url", "format", "folder")]
                + entry_tags(entry)
            ).lower()
            if query not in haystack:
                continue
        rows.append(entry)
    return rows


# ------------------------------------------------------------- storage dashboard
# ---------------------------------------------------------------- saved searches
SAVED_SEARCHES_PATH = APP_DATA_DIR / ".mdu_saved_searches.json"
MAX_SAVED_SEARCHES = 40
_SEARCH_TEXT_KEYS = ("query", "status", "site", "kind", "length", "tag")


def clean_saved_search(raw) -> dict | None:
    """A named set of History filters, or None when it is not one."""
    if not isinstance(raw, dict):
        return None
    name = str(raw.get("name") or "").strip()[:60]
    if not name:
        return None
    out: dict[str, Any] = {"name": name}
    for key in _SEARCH_TEXT_KEYS:
        value = raw.get(key)
        out[key] = str(value)[:200] if isinstance(value, (str, int)) and str(value) else ""
    try:
        out["days"] = max(0, min(36500, int(raw.get("days") or 0)))
    except (TypeError, ValueError):
        out["days"] = 0
    out["favorites"] = raw.get("favorites") is True
    out["watch_later"] = raw.get("watch_later") is True
    return out


def load_saved_searches(path: Path | None = None) -> list[dict]:
    try:
        data = json.loads(Path(path or SAVED_SEARCHES_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = data.get("searches") if isinstance(data, dict) else None
    return [r for r in (clean_saved_search(x) for x in (rows or [])) if r][:MAX_SAVED_SEARCHES]


def save_saved_searches(searches: list[dict], path: Path | None = None) -> bool:
    cleaned = [r for r in (clean_saved_search(x) for x in searches) if r][:MAX_SAVED_SEARCHES]
    return _atomic_write_json(Path(path or SAVED_SEARCHES_PATH), {"version": 1, "searches": cleaned})


def upsert_saved_search(searches: list[dict], search: dict) -> list[dict]:
    """Add the search, replacing one with the same name (case-insensitive)."""
    cleaned = clean_saved_search(search)
    if cleaned is None:
        return list(searches)
    kept = [s for s in searches if s["name"].lower() != cleaned["name"].lower()]
    return (kept + [cleaned])[-MAX_SAVED_SEARCHES:]


def monthly_totals(
    entries: Iterable[dict], months: int = 12, now: datetime | None = None
) -> list[tuple[str, int, int]]:
    """Finished downloads per calendar month for the last ``months`` months, oldest first, as (YYYY-MM, bytes, count).
    Months with nothing are included so a chart has no gaps."""
    now = now or datetime.now()
    keys = []
    year, month = now.year, now.month
    for _ in range(max(1, months)):
        keys.append(f"{year:04d}-{month:02d}")
        year, month = (year, month - 1) if month > 1 else (year - 1, 12)
    keys.reverse()
    totals = {key: [0, 0] for key in keys}
    for entry in entries:
        if entry.get("status") != "Completed":
            continue
        key = str(entry.get("date") or "")[:7]
        if key in totals:
            totals[key][0] += entry_size_bytes(entry, check_file=False)
            totals[key][1] += 1
    return [(key, totals[key][0], totals[key][1]) for key in keys]


def storage_breakdown(entries: Iterable[dict], largest: int = 15) -> dict:
    """Sizes of files that still exist, grouped by site and folder.

    Returns {"total_bytes", "files", "missing", "by_site", "by_folder",
    "largest"}; the group lists are (name, bytes, count) biggest first and
    ``largest`` holds (entry, bytes)."""
    sites: dict[str, list[int]] = {}
    folders: dict[str, list[int]] = {}
    sized: list[tuple[dict, int]] = []
    total = files = missing = 0
    seen = set()
    for entry in entries:
        if entry.get("status") != "Completed":
            continue
        path = entry.get("file_path")
        if not path:
            continue
        key = os.path.normcase(os.path.abspath(str(path)))  # one file, however its path was spelled
        if key in seen:
            continue
        seen.add(key)
        try:
            size = os.path.getsize(path)
        except OSError:
            missing += 1
            continue
        total += size
        files += 1
        sized.append((entry, size))
        site = str(entry.get("website") or "Unknown")
        folder = str(Path(path).parent)
        for table, key in ((sites, site), (folders, folder)):
            slot = table.setdefault(key, [0, 0])
            slot[0] += size
            slot[1] += 1

    def ordered(table):
        return [(name, v[0], v[1]) for name, v in sorted(table.items(), key=lambda kv: -kv[1][0])]

    sized.sort(key=lambda pair: -pair[1])
    return {
        "total_bytes": total,
        "files": files,
        "missing": missing,
        "by_site": ordered(sites),
        "by_folder": ordered(folders),
        "largest": sized[:largest],
    }


def cleanup_candidates(
    entries: Iterable[dict],
    older_than_days: int = 0,
    min_bytes: int = 0,
    only_watched: bool = False,
    keep_favorites: bool = True,
    now: datetime | None = None,
) -> list[tuple[dict, int]]:
    """Existing completed files that match a clean-up rule, biggest first.
    Favourites and "watch later" items are protected unless asked otherwise."""
    now = now or datetime.now()
    cutoff = now - timedelta(days=older_than_days) if older_than_days else None
    out = []
    for entry in entries:
        if entry.get("status") != "Completed" or not entry.get("file_path"):
            continue
        if entry.get("imported") is True:
            continue  # the path came from a file someone else wrote, so it is never offered for deletion
        if keep_favorites and (is_favorite(entry) or is_watch_later(entry)):
            continue
        if only_watched and entry.get("watched") is not True:
            continue
        size = entry_size_bytes(entry)
        if not os.path.isfile(entry["file_path"]):
            continue
        folder = entry.get("folder")
        if folder:
            try:
                if os.path.commonpath(
                    [os.path.normcase(os.path.abspath(folder)), os.path.normcase(os.path.abspath(entry["file_path"]))]
                ) != os.path.normcase(os.path.abspath(folder)):
                    continue  # the file is outside the folder the download was saved to
            except ValueError:
                continue
        if min_bytes and size < min_bytes:
            continue
        if cutoff is not None:
            moment = entry_datetime(entry)
            if moment is None or moment > cutoff:
                continue
        out.append((entry, size))
    out.sort(key=lambda pair: -pair[1])
    return out


# ------------------------------------------------------------------ export/import
def _export_rows(entries: Iterable[dict]) -> list[dict]:
    rows = []
    for entry in entries:
        row = {k: entry[k] for k in EXPORT_KEYS if k in entry and entry[k] not in (None, "")}
        rows.append(row)
    return rows


def _write_text_atomic(path: str, text: str) -> None:
    """Write to a temp file next to the target and rename, so a failed write leaves no half file."""
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def export_history_json(entries: Iterable[dict], path: str) -> int:
    rows = _export_rows(entries)
    payload = {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "exported_at": time.strftime("%Y-%m-%d %H:%M"),
        "entries": rows,
    }
    _write_text_atomic(path, json.dumps(payload, ensure_ascii=False, indent=2))
    return len(rows)


def export_history_html(entries: Iterable[dict], path: str, title: str = "Download history") -> int:
    rows = list(entries)
    esc = html.escape
    body = []
    for entry in rows:
        url = str(entry.get("url") or "")
        link = (
            f'<a href="{esc(url, quote=True)}">{esc(url)}</a>' if url.startswith(("http://", "https://")) else esc(url)
        )
        flags = ("★ " if is_favorite(entry) else "") + ("⏰ " if is_watch_later(entry) else "")
        body.append(
            "<tr>"
            f"<td>{esc(str(entry.get('date', '')))}</td>"
            f"<td>{esc(flags)}{esc(str(entry.get('title', '')))}</td>"
            f"<td>{esc(str(entry.get('website', '')))}</td>"
            f"<td>{esc(str(entry.get('size', '')))}</td>"
            f"<td>{esc(str(entry.get('format', '')))}</td>"
            f"<td>{esc(str(entry.get('status', '')))}</td>"
            f"<td>{esc(', '.join(entry_tags(entry)))}</td>"
            f"<td>{link}</td></tr>"
        )
    document = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>{esc(title)}</title><style>"
        "body{font-family:system-ui,sans-serif;margin:2rem;color:#222}"
        "table{border-collapse:collapse;width:100%}th,td{border-bottom:1px solid #ddd;padding:6px 8px;text-align:left;font-size:14px}"
        "th{background:#f4f4f4}tr:hover td{background:#fafafa}a{color:#0a58ca}</style></head><body>"
        f"<h1>{esc(title)}</h1><p>{len(rows)} item(s) · exported {esc(time.strftime('%Y-%m-%d %H:%M'))}</p>"
        "<table><thead><tr><th>Date</th><th>Title</th><th>Site</th><th>Size</th><th>Format</th>"
        "<th>Status</th><th>Tags</th><th>Link</th></tr></thead><tbody>"
        + "".join(body)
        + "</tbody></table></body></html>"
    )
    _write_text_atomic(path, document)
    return len(rows)


def _clean_imported(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    entry: dict = {}
    for key in IMPORT_KEYS:
        if key not in raw:
            continue
        value = raw[key]
        if key == "tags":
            tags = normalize_tags(value)
            if tags:
                entry["tags"] = tags
        elif key in ("favorite", "watch_later"):
            if value in (True, "True", "true", "1", 1):
                entry[key] = True
        elif key in ("size_bytes", "duration"):
            try:
                number = float(value)
                if number >= 0:
                    entry[key] = int(number) if key == "size_bytes" else number
            except (TypeError, ValueError):
                pass
        elif isinstance(value, (str, int, float)) and not isinstance(value, bool):
            entry[key] = str(value)[:2000]
    if not (entry.get("title") or entry.get("url")):
        return None
    entry.setdefault("status", "Completed")
    entry["id"] = uuid.uuid4().hex[:12]
    entry["imported"] = True
    return entry


def _entry_key(entry: dict) -> tuple:
    return (str(entry.get("url") or ""), str(entry.get("date") or ""), str(entry.get("title") or ""))


def read_history_file(path: str) -> list[dict]:
    """Raw rows from a JSON export (wrapped or bare list) or one of our CSVs."""
    if os.path.getsize(path) > MAX_IMPORT_BYTES:
        raise ValueError("The file is too large to be a history export.")
    if path.lower().endswith(".csv"):
        with open(path, encoding="utf-8-sig", newline="") as handle:
            import itertools

            return list(itertools.islice(csv.DictReader(handle), MAX_IMPORT_ENTRIES))
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    if isinstance(data, dict):
        if data.get("format") not in (None, EXPORT_FORMAT):
            raise ValueError("This is not a Media Downloader history file.")
        try:
            version = int(data.get("version") or 1)
        except (TypeError, ValueError):
            raise ValueError("This is not a Media Downloader history file.") from None
        if version > EXPORT_VERSION:
            raise ValueError("This history file was made by a newer version.")
        data = data.get("entries")
    if not isinstance(data, list):
        raise ValueError("No history entries were found in this file.")
    return data[:MAX_IMPORT_ENTRIES]


def import_history(path: str, existing: Iterable[dict]) -> tuple[list[dict], int]:
    """Return (new entries to append, number skipped as duplicates/invalid).
    Entries already present (same url, date and title) are not added again."""
    have = {_entry_key(e) for e in existing}
    fresh: list[dict] = []
    skipped = 0
    for raw in read_history_file(path):
        entry = _clean_imported(raw)
        if entry is None or _entry_key(entry) in have:
            skipped += 1
            continue
        have.add(_entry_key(entry))
        fresh.append(entry)
    return fresh, skipped


def _hash_file(path: str, whole: bool, size: int) -> str:
    """SHA-256 of the whole file, or (quick mode) of its first and last megabyte plus its size."""
    digest = hashlib.sha256()
    chunk = 1024 * 1024
    with open(path, "rb") as handle:
        if whole or size <= 2 * chunk:
            for block in iter(lambda: handle.read(chunk), b""):
                digest.update(block)
        else:
            digest.update(handle.read(chunk))
            handle.seek(size - chunk)
            digest.update(handle.read(chunk))
            digest.update(str(size).encode())
    return digest.hexdigest()


def find_duplicate_files(entries: Iterable[dict], abort_event=None) -> list[list[tuple[dict, int]]]:
    """Groups of finished downloads whose files have identical content, oldest first in each group.

    Files are compared by size, then by a quick hash of their ends, and only then by a full hash, so
    big files that merely share a size are never read in full. Imported history is ignored, and two
    rows that point at the same file are not duplicates of each other."""
    by_size: dict[int, dict[str, tuple[dict, str]]] = {}
    for entry in entries:
        path = entry.get("file_path")
        if entry.get("status") != "Completed" or entry.get("imported") is True or not isinstance(path, str) or not path:
            continue
        try:
            if not os.path.isfile(path):
                continue
            size = os.path.getsize(path)
            real = os.path.normcase(os.path.realpath(path))
        except OSError:
            continue
        if size > 0:
            by_size.setdefault(size, {}).setdefault(real, (entry, path))
    groups: list[list[tuple[dict, int]]] = []
    for size, same_size in by_size.items():
        if len(same_size) < 2:
            continue
        quick: dict[str, list[tuple[dict, str]]] = {}
        for entry, path in same_size.values():
            if abort_event is not None and abort_event.is_set():
                return groups
            try:
                quick.setdefault(_hash_file(path, False, size), []).append((entry, path))
            except OSError:
                continue
        for similar in quick.values():
            if len(similar) < 2:
                continue
            full: dict[str, list[tuple[dict, str]]] = {}
            for entry, path in similar:
                if abort_event is not None and abort_event.is_set():
                    return groups
                try:
                    full.setdefault(_hash_file(path, True, size), []).append((entry, path))
                except OSError:
                    continue
            for same in full.values():
                if len(same) > 1:
                    same.sort(key=lambda pair: str(pair[0].get("date") or ""))
                    groups.append([(entry, size) for entry, _path in same])
    groups.sort(key=lambda group: -(len(group) - 1) * group[0][1])
    return groups


# --------------------------------------------------------------- integrity re-check
MEDIA_EXTENSIONS = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS
PARTIAL_SUFFIXES = (".part", ".ytdl", ".temp", ".tmp")


def list_media_files(folder: str, recursive: bool = True, abort_event=None) -> tuple[list[str], list[str]]:
    """(media files, leftover partial downloads) under ``folder``."""
    media, partial = [], []
    root = Path(folder)
    walker = root.rglob("*") if recursive else root.glob("*")
    for path in walker:
        if abort_event is not None and abort_event.is_set():
            break
        try:
            if not path.is_file():
                continue
        except OSError:
            continue
        name = path.name.lower()
        if name.endswith(PARTIAL_SUFFIXES):
            partial.append(str(path))
        elif path.suffix.lower() in MEDIA_EXTENSIONS and ".converting." not in name:
            media.append(str(path))
    return sorted(media), sorted(partial)


def scan_folder_integrity(
    folder: str,
    recursive: bool = True,
    abort_event=None,
    progress: Callable[[int, int, str], None] | None = None,
    verify: Callable | None = None,
) -> dict:
    """Run the decode check over every media file in ``folder``.

    Returns {"results": [{path, size, status, error}], "partial": [...],
    "checked", "aborted"}; status is passed / failed / unavailable. Empty
    files are reported as failed without running the decoder."""
    if verify is None:
        from core.processing.media import verify_media_file as verify  # type: ignore[assignment]
    media, partial = list_media_files(folder, recursive, abort_event)
    results = []
    aborted = False
    for index, path in enumerate(media, 1):
        if abort_event is not None and abort_event.is_set():
            aborted = True
            break
        if progress:
            try:
                progress(index, len(media), path)
            except Exception:  # noqa: BLE001 - a broken progress callback must not stop the scan
                LOG.debug("scan progress callback failed", exc_info=True)
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        if size == 0:
            results.append({"path": path, "size": 0, "status": "failed", "error": "The file is empty.", "sha256": None})
            continue
        try:
            outcome = verify(path)  # type: ignore[misc]
        except Exception as exc:  # noqa: BLE001 - report this file and carry on with the rest
            LOG.debug("integrity check crashed on %s", path, exc_info=True)
            outcome = {"ok": False, "available": False, "error": f"{type(exc).__name__}: {exc}"}
        status = "passed" if outcome.get("ok") else ("failed" if outcome.get("available") else "unavailable")
        results.append(
            {
                "path": path,
                "size": size,
                "status": status,
                "error": None if status == "passed" else outcome.get("error"),
                "sha256": outcome.get("sha256"),
            }
        )
    return {"results": results, "partial": partial, "checked": len(results), "aborted": aborted}


def apply_scan_to_history(entries: Iterable[dict], scan: dict) -> int:
    """Write scan results onto the history entries whose file was checked."""
    from core.processing.media import apply_verification_result

    by_path = {os.path.normcase(r["path"]): r for r in scan.get("results", [])}
    changed = 0
    for entry in entries:
        path = entry.get("file_path")
        result = by_path.get(os.path.normcase(path)) if path else None
        if not result or result["status"] == "unavailable":
            continue
        apply_verification_result(
            entry,
            {
                "ok": result["status"] == "passed",
                "available": True,
                "sha256": result.get("sha256"),
                "error": result.get("error"),
            },
        )
        changed += 1
    return changed
