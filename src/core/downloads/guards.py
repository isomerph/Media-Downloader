"""Checks that run before a download is accepted or started, for every kind of download (Qt-free).

* duplicates: the same address already in the queue, already downloaded (and the file still there), or the file
  name already taken in the target folder;
* disk space: free space against a reserve and the size the download is expected to need.
"""
from __future__ import annotations

import functools
import os
import shutil
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

GB = 1024 ** 3
MB = 1024 ** 2
DEFAULT_RESERVE_MB = 500
_TRACKING_KEYS = {"fbclid", "gclid", "mc_cid", "mc_eid", "igshid", "si", "feature", "ref", "ref_src"}


def _is_tracking(key: str) -> bool:
    key = key.lower()
    return key.startswith("utm_") or key in _TRACKING_KEYS      # exact names: "size" or "sid" are not tracking


@functools.lru_cache(maxsize=65536)
def normalize_url(url: str) -> str:
    """A form of the address that is the same for links that differ only in tracking noise. Used for duplicate
    detection; the saved "ignored links" list uses the older, gentler ``core.utils.normalize_url``."""
    url = (url or "").strip()
    if url.lower().startswith("magnet:"):
        v2 = ""
        for part in urlsplit(url).query.split("&"):
            low = part.lower()
            if low.startswith("xt=urn:btih:"):                  # a hybrid magnet has both: the v1 hash is the key
                value = part[12:]
                if len(value) == 32:                            # the base32 spelling of the same hash
                    try:
                        import base64
                        return "btih:" + base64.b32decode(value.upper()).hex()
                    except ValueError:
                        pass
                return "btih:" + value.lower()
            if low.startswith("xt=urn:btmh:") and not v2:       # a v2-only magnet: its multihash is the key
                v2 = "btmh:" + part[12:].lower()
        return v2 or url.lower()
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    try:
        host = (parts.hostname or "").lower().removeprefix("www.")
        default_port = {"http": 80, "https": 443, "ftp": 21}.get(parts.scheme.lower())
        port = f":{parts.port}" if parts.port and parts.port != default_port else ""
    except ValueError:                                          # a port that is not a number or out of range
        return url.lower()
    query = urlencode(sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                             if not _is_tracking(k)))                # order does not make a different link
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower().replace("https", "http"), host + port, path, query, ""))


# -- disk space ------------------------------------------------------------------------------------------------
def free_bytes(folder) -> int | None:
    """Free space on the drive that holds ``folder``; None when unknown (including an empty folder, which would
    otherwise mean the app's own working directory, maybe a different drive)."""
    if not folder:
        return None
    path = Path(folder)
    try:
        while not path.exists():
            if path.parent == path:
                return None
            path = path.parent
        return shutil.disk_usage(path).free
    except OSError:
        return None


def reserve_bytes(megabytes) -> int:
    try:
        return min(max(0, int(float(megabytes))), 100_000_000) * MB     # "inf" raises OverflowError, "nan" ValueError
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_RESERVE_MB * MB


def human(n: float) -> str:
    n = max(0.0, float(n)) if n == n else 0.0
    for index, unit in enumerate(("B", "KB", "MB", "GB", "TB")):
        if unit == "B" and n < 1024:
            return f"{n:.0f} B"
        if unit != "B" and (round(n, 1) < 1024 or unit == "TB"):      # 1023.97 KB is "1.0 MB", not "1024.0 KB"
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def space_problem(folder, needed: int | None, reserve: int) -> str:
    """"" when the download fits (or the space is unknown), otherwise a readable reason."""
    free = free_bytes(folder)
    if free is None:
        return ""
    if free < reserve:
        return f"Only {human(free)} is free in {folder}; the limit is {human(reserve)}."
    if needed and free - reserve < needed:
        return f"This needs about {human(needed)} but only {human(max(0, free - reserve))} can be used in {folder}."
    return ""


# -- duplicates ------------------------------------------------------------------------------------------------
def _queue_index(queue_items: Mapping[str, Mapping[str, Any]] | None, ignore_id: str = "") -> dict[str, str]:
    """normalized address -> reason, for the queue items that count (a canceled or failed one does not)."""
    index: dict[str, str] = {}
    for item_id, item in (queue_items or {}).items():
        if item_id == ignore_id or item.get("status") in ("Canceled", "Failed"):
            continue
        key = normalize_url(item.get("url", ""))
        reason = "Already in the queue" if item.get("status") != "Done" else "Already downloaded in this session"
        if key not in index or reason == "Already in the queue":
            index[key] = reason
    return index


def _history_reason(entries: Iterable[dict], key: str) -> str:
    for entry in entries:
        if entry.get("status") != "Completed" or normalize_url(entry.get("url", "")) != key:
            continue
        path = entry.get("file_path")
        if not path or os.path.exists(path):         # a deleted file may be fetched again
            return "Already downloaded"
    return ""


def find_duplicate(url: str, folder: str = "", filename: str = "", queue_items: Mapping[str, Mapping[str, Any]] | None = None,
                   history: Iterable[dict] | None = None, ignore_id: str = "") -> str:
    """"" for a new download, else why it looks like a repeat: 'In the queue', 'Already downloaded' or
    'A file with this name exists'."""
    key = normalize_url(url)
    if not key:
        return ""
    reason = _queue_index(queue_items, ignore_id).get(key) or _history_reason(history or (), key)
    if reason:
        return reason
    if folder and filename and (Path(folder) / filename).exists():
        return "A file with this name already exists in the folder"
    return ""


def duplicates_in(urls: list[str], folder: str, queue_items: dict, history: list[dict]) -> dict[str, str]:
    """url -> reason for every address in ``urls`` that is a repeat (also within the list itself).
    The queue and the history are indexed once, so a long list costs one pass over each, not one per address."""
    out: dict[str, str] = {}
    seen = set()
    queue = _queue_index(queue_items)
    by_url: dict[str, list[dict]] = {}
    for entry in history:
        if entry.get("status") == "Completed":
            by_url.setdefault(normalize_url(entry.get("url", "")), []).append(entry)
    for url in urls:
        key = normalize_url(url)
        if key in seen:
            out[url] = "Listed twice"
            continue
        seen.add(key)
        reason = (queue.get(key) if key else "") or _history_reason(by_url.get(key, []), key)
        if reason:
            out[url] = reason
    return out
