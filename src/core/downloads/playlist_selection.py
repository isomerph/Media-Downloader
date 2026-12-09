"""Playlist selection logic, with no Qt.

Split out of core/processing/media.py; everything here is still importable from core.processing.media."""

import math
import urllib.request
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from core.base import tr
from core.utils import preview_url

SELECTION_MODES = ("video", "selected", "range", "all")
MAX_THUMBNAIL_BYTES = 2 * 1024 * 1024

_FAILURE_STATES = {
    "error",
    "failed",
    "unavailable",
    "private",
    "deleted",
    "needs_auth",
    "premium_only",
    "subscriber_only",
    "needs_premium",
    "needs_subscription",
}


# ---------------------------------------------------------------------------
# Reading one entry
# ---------------------------------------------------------------------------


def entry_date(entry: dict) -> str:
    """Upload date as YYYYMMDD, or ''."""
    value = str(entry.get("upload_date") or entry.get("release_date") or "")
    if len(value) == 8 and value.isascii() and value.isdigit():
        return value
    timestamp = entry.get("release_timestamp") or entry.get("timestamp")
    if timestamp is not None:
        try:
            return datetime.fromtimestamp(float(timestamp), tz=UTC).strftime("%Y%m%d")
        except (OSError, OverflowError, TypeError, ValueError):
            return ""
    return ""


def entry_duration(entry: dict) -> float | None:
    try:
        duration = float(entry.get("duration") or "x")
    except (TypeError, ValueError):
        return None
    return duration if math.isfinite(duration) and duration >= 0 else None


def duration_text(seconds: float | None) -> str:
    """'3:05' or '1:02:03'; 'Unknown' when seconds is None."""
    if seconds is None:
        return tr("Unknown", "Dialogs")
    try:
        total = int(seconds)
    except (OverflowError, ValueError, TypeError):
        return tr("Unknown", "Dialogs")
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def long_duration_text(seconds: float) -> str:
    """'1h 24m', '12m', '45s' for totals in a summary line."""
    try:
        total = max(0, int(seconds))
    except (TypeError, ValueError, OverflowError):
        return tr("Unknown", "Dialogs")
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m"
    return f"{secs}s"


def date_display(value: str) -> str:
    """'20240301' -> '2024-03-01'; anything else unchanged."""
    if len(value) == 8 and value.isascii() and value.isdigit():
        return f"{value[:4]}-{value[4:6]}-{value[6:]}"
    return value


def entry_failed(entry: dict | None) -> bool:
    if not isinstance(entry, dict):
        return True
    return (
        any(
            str(entry.get(key) or "").casefold() in _FAILURE_STATES
            for key in ("status", "availability", "availability_status")
        )
        or bool(entry.get("error"))
        or bool(entry.get("is_unavailable"))
    )


def entry_key(entry: dict, index: int) -> str:
    """Stable identity used by saved configurations."""
    for key in ("id", "url", "webpage_url"):
        value = entry.get(key)
        if value:
            return f"{key}:{value}"
    return f"index:{index}"


def downloaded_indexes(entries: list[dict], known_ids=(), known_urls=()) -> list[int]:
    """Positions of entries already present in the download history.

    ``known_ids`` are video ids and ``known_urls`` already-normalised URLs
    (see core.utils.normalize_url) taken from completed history entries."""
    from core.utils import normalize_url

    ids = {str(i) for i in known_ids if i}
    urls = {u for u in known_urls if u}
    found = []
    for position, entry in enumerate(entries):
        entry_id = entry.get("id")
        if entry_id and str(entry_id) in ids:
            found.append(position)
            continue
        for key in ("url", "webpage_url"):
            value = entry.get(key)
            if value and normalize_url(str(value)) in urls:
                found.append(position)
                break
    return found


def entry_title(entry: dict, index: int) -> str:
    return str(entry.get("title") or entry.get("id") or f"Item {index}")


def entry_thumbnail_url(entry: dict, wanted_width: int = 240) -> str | None:
    """Best thumbnail URL for a flat playlist entry: the smallest one that is at
    least `wanted_width` wide, else the largest available, else entry['thumbnail']."""
    candidates = []
    for thumb in entry.get("thumbnails") or []:
        if isinstance(thumb, dict) and thumb.get("url"):
            try:
                width = int(thumb.get("width") or 0)
            except (TypeError, ValueError):
                width = 0
            candidates.append((width, str(thumb["url"])))
    if candidates:
        big_enough = sorted(c for c in candidates if c[0] >= wanted_width)
        if big_enough:
            return big_enough[0][1]
        return max(candidates)[1]
    url = entry.get("thumbnail")
    return str(url) if url else None


def fetch_thumbnail_bytes(url: str, proxy: str = "", timeout: float = 8.0) -> bytes | None:
    """Download one thumbnail. Returns None on any failure.

    Only http(s) URLs are fetched (thumbnail URLs come from extractor metadata,
    which a malicious playlist controls) and the request honours the user's
    proxy. Safe to call from a worker thread."""
    from core.utils import _is_http_url, build_proxy_opener

    if not _is_http_url(url):
        return None
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with build_proxy_opener(proxy).open(request, timeout=timeout) as response:
            return response.read(MAX_THUMBNAIL_BYTES) or None
    except Exception:  # noqa: BLE001 - a missing thumbnail is never an error
        return None


# ---------------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------------


@dataclass
class PlaylistFilters:
    title: str = ""
    date_from: str = ""
    date_to: str = ""
    duration_min: str = ""
    duration_max: str = ""
    index_from: str = ""
    index_to: str = ""

    def is_empty(self) -> bool:
        return not any(
            v.strip()
            for v in (
                self.title,
                self.date_from,
                self.date_to,
                self.duration_min,
                self.duration_max,
                self.index_from,
                self.index_to,
            )
        )


def validate_filters(filters: PlaylistFilters, total: int) -> None:
    """Raise ValueError (with a user-readable message) for a bad filter."""
    for value in (filters.date_from.strip(), filters.date_to.strip()):
        if value:
            try:
                datetime.strptime(value, "%Y%m%d")
            except ValueError as error:
                raise ValueError(tr("Dates must use YYYYMMDD format.", "Dialogs")) from error
    for value in (filters.duration_min.strip(), filters.duration_max.strip()):
        if value:
            try:
                number = float(value)
                if number < 0 or not math.isfinite(number):
                    raise ValueError
            except ValueError as error:
                raise ValueError(tr("Durations must be non-negative seconds.", "Dialogs")) from error
    for value in (filters.index_from.strip(), filters.index_to.strip()):
        if value:
            try:
                number = int(value)
            except ValueError as error:
                raise ValueError(tr("Playlist indexes must be whole numbers.", "Dialogs")) from error
            if number < 1 or number > total:
                raise ValueError(tr("Playlist indexes must be between 1 and {count}.", "Dialogs").format(count=total))
    date_from, date_to = filters.date_from.strip(), filters.date_to.strip()
    if date_from and date_to and date_from > date_to:
        raise ValueError(tr("The start date must not be after the end date.", "Dialogs"))
    dmin, dmax = filters.duration_min.strip(), filters.duration_max.strip()
    if dmin and dmax and float(dmin) > float(dmax):
        raise ValueError(tr("The minimum duration must not exceed the maximum.", "Dialogs"))
    ifrom, ito = filters.index_from.strip(), filters.index_to.strip()
    if ifrom and ito and int(ifrom) > int(ito):
        raise ValueError(tr("The first index must not exceed the last index.", "Dialogs"))


def matching_indexes(entries: list[dict], filters: PlaylistFilters) -> list[int]:
    """Zero-based positions of the entries that satisfy every filled-in filter."""
    validate_filters(filters, len(entries))
    date_from, date_to = filters.date_from.strip(), filters.date_to.strip()
    dmin, dmax = filters.duration_min.strip(), filters.duration_max.strip()
    ifrom, ito = filters.index_from.strip(), filters.index_to.strip()
    query = filters.title.strip().casefold()
    matching = []
    for zero_index, entry in enumerate(entries):
        index = zero_index + 1
        date = entry_date(entry)
        duration = entry_duration(entry)
        haystack = " ".join(
            (
                str(entry.get("title") or ""),
                str(entry.get("id") or ""),
                str(index),
            )
        ).casefold()
        if date_from and (not date or date < date_from):
            continue
        if date_to and (not date or date > date_to):
            continue
        if dmin and (duration is None or duration < float(dmin)):
            continue
        if dmax and (duration is None or duration > float(dmax)):
            continue
        if query and query not in haystack:
            continue
        if ifrom and index < int(ifrom):
            continue
        if ito and index > int(ito):
            continue
        matching.append(zero_index)
    return matching


def search_haystack(entry: dict, index: int) -> str:
    """Lower-cased text the live search box looks in (number, title, id, date)."""
    return " ".join(
        (
            str(index),
            str(entry.get("title") or ""),
            str(entry.get("id") or ""),
            entry_date(entry),
        )
    ).lower()


def failed_indexes(entries: list[dict]) -> list[int]:
    return [i for i, entry in enumerate(entries) if entry_failed(entry)]


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------


def summarize(entries: list[dict], selected: Iterable[int] = ()) -> dict:
    """Numbers for the header and footer.

    total_seconds / selected_seconds are sums over entries whose duration is
    known; *_complete says whether every entry in that group had one."""
    selected = sorted({i for i in selected if 0 <= i < len(entries)})
    durations = [entry_duration(e) for e in entries]
    known = [d for d in durations if d is not None]
    chosen = [durations[i] for i in selected]
    chosen_known = [d for d in chosen if d is not None]
    dates = [d for d in (entry_date(e) for e in entries) if d]
    return {
        "count": len(entries),
        "total_seconds": sum(known),
        "total_complete": len(known) == len(entries) and bool(entries),
        "selected_count": len(selected),
        "selected_seconds": sum(chosen_known),
        "selected_complete": len(chosen_known) == len(chosen),
        "failed_count": sum(1 for e in entries if entry_failed(e)),
        "date_min": min(dates) if dates else "",
        "date_max": max(dates) if dates else "",
    }


# ---------------------------------------------------------------------------
# The result handed to the downloader
# ---------------------------------------------------------------------------


def validate_naming_template(template: str) -> str:
    """Return the cleaned template ('' when empty) or raise ValueError when it
    contains a folder path (a filename template must stay a filename)."""
    cleaned = (template or "").strip()
    if not cleaned:
        return ""
    if (
        "/" in cleaned
        or "\\" in cleaned
        or ".." in cleaned
        or Path(cleaned).is_absolute()
        or (len(cleaned) >= 2 and cleaned[1] == ":")
    ):
        raise ValueError(
            tr(
                "The playlist template must be a filename and cannot contain folder paths or '..'.",
                "Dialogs",
            )
        )
    return cleaned


def build_choice(
    mode: str,
    *,
    total: int,
    selected_entries: list | None = None,
    start: int = 1,
    end: int | None = None,
    naming_template: str = "",
    reverse_order: bool = False,
) -> dict:
    """The dict PlaylistDownloadDialog.choice() returns, so the caller does not
    care which dialog produced it."""
    if mode not in SELECTION_MODES:
        raise ValueError(f"unknown mode {mode!r}")
    if mode == "video":
        choice: dict[str, Any] = {"mode": "video"}
    elif mode == "selected":
        entries = [e for e in (selected_entries or []) if e]
        if not entries:
            raise ValueError(tr("Choose at least one video.", "Dialogs"))
        choice = {"mode": "selected", "entries": entries}
    elif mode == "range":
        last = total if end is None else end
        if start < 1:
            raise ValueError(tr("The first index must be at least 1.", "Dialogs"))
        if last < start:
            raise ValueError(tr("The first index must not exceed the last index.", "Dialogs"))
        choice = {"mode": "range", "start": start, "end": last}
    else:
        choice = {"mode": "all", "start": 1, "end": total}
    cleaned = validate_naming_template(naming_template)
    if cleaned:
        choice["naming_template"] = cleaned
    if mode in ("all", "range"):
        choice["reverse_order"] = bool(reverse_order)
    return choice


# ---------------------------------------------------------------------------
# Saved configurations (schema version 1, same files as the old dialog)
# ---------------------------------------------------------------------------

CONFIG_TEXT_KEYS = (
    "title_filter",
    "date_from",
    "date_to",
    "duration_min",
    "duration_max",
    "index_from",
    "index_to",
    "naming_template",
)


def build_config(
    *,
    playlist_title: str,
    mode: str,
    range_start: int,
    range_end: int,
    selected_keys: list[str],
    texts: dict,
    reverse_order: bool,
) -> dict:
    config = {
        "schema_version": 1,
        "playlist_title": playlist_title,
        "selection_mode": mode,
        "range_start": range_start,
        "range_end": range_end,
        "selected_entries": list(selected_keys),
        "reverse_order": bool(reverse_order),
    }
    for key in CONFIG_TEXT_KEYS:
        config[key] = str(texts.get(key, ""))
    return config


def parse_config(config, total: int) -> dict:
    """Validate a loaded configuration and return it normalised:
    {mode, range_start, range_end, selected_keys (set), texts (dict),
     reverse_order, playlist_title}. Raises ValueError with a readable message."""
    if not isinstance(config, dict) or config.get("schema_version") != 1:
        raise ValueError(tr("Unsupported playlist configuration file.", "Dialogs"))
    saved_title = config.get("playlist_title", "")
    if not isinstance(saved_title, str):
        raise ValueError(tr("Playlist configuration contains an invalid playlist title.", "Dialogs"))
    mode = config.get("selection_mode", "")
    if mode not in ("",) + SELECTION_MODES:
        raise ValueError(tr("Playlist configuration contains an invalid selection mode.", "Dialogs"))
    start = config.get("range_start", 1)
    end = config.get("range_end", total)
    if (
        not isinstance(start, int)
        or isinstance(start, bool)
        or not isinstance(end, int)
        or isinstance(end, bool)
        or start < 1
        or end < start
        or end > max(1, total)
    ):
        raise ValueError(tr("Playlist configuration contains an invalid index range.", "Dialogs"))
    texts = {}
    for key in CONFIG_TEXT_KEYS:
        value = config.get(key, "")
        if not isinstance(value, str):
            raise ValueError(tr("Playlist configuration contains invalid filters.", "Dialogs"))
        texts[key] = value
    keys = config.get("selected_entries", [])
    if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
        raise ValueError(tr("Playlist configuration contains an invalid selection.", "Dialogs"))
    return {
        "playlist_title": saved_title,
        "mode": mode,
        "range_start": start,
        "range_end": end,
        "selected_keys": set(keys),
        "texts": texts,
        "reverse_order": bool(config.get("reverse_order", False)),
    }


def playlist_entry_failed(entry: dict | None) -> bool:
    if not isinstance(entry, dict):
        return True
    failure_states = {
        "error",
        "failed",
        "unavailable",
        "private",
        "deleted",
        "needs_auth",
        "premium_only",
        "subscriber_only",
        "needs_premium",
        "needs_subscription",
    }
    return (
        any(
            str(entry.get(key) or "").casefold() in failure_states
            for key in ("status", "availability", "availability_status")
        )
        or bool(entry.get("error"))
        or bool(entry.get("is_unavailable"))
    )


def playlist_entry_date(entry: dict) -> str:
    value = entry.get("upload_date") or entry.get("release_date") or ""
    value = str(value)
    if len(value) == 8 and value.isascii() and value.isdigit():
        return value
    timestamp = entry.get("release_timestamp") or entry.get("timestamp")
    if timestamp is not None:
        try:
            return datetime.fromtimestamp(float(timestamp)).strftime("%Y%m%d")
        except (OSError, OverflowError, TypeError, ValueError):
            return ""
    return ""


def preview_url_batch(urls: list, proxy: str = "") -> list:
    if len(urls) <= 1:
        return [preview_url(url, proxy=proxy) for url in urls]
    # L23: parallelize — each URL's expansion is I/O-bound; running
    # them sequentially made a 20-URL paste take ~20 s. Four workers
    # is a compromise between throughput and hammering the same host.
    import threading
    from concurrent.futures import ThreadPoolExecutor

    per_host: dict = {}
    guard = threading.Lock()

    def one(url: str):
        host = urlparse(url).netloc.lower()
        with guard:
            gate = per_host.setdefault(host, threading.Semaphore(2))  # at most 2 requests to one host
        with gate:
            return preview_url(url, proxy=proxy)

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(one, url) for url in urls]
        return [f.result() for f in futures]
