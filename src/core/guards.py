"""Checks that run before a download is accepted or started, for every kind of download (Qt-free).

* duplicates: the same address already in the queue, already downloaded (and the file still there), or the file
  name already taken in the target folder;
* disk space: free space against a reserve and the size the download is expected to need.
"""
from __future__ import annotations

import functools

import os
import shutil
from pathlib import Path
from typing import Dict, Iterable, List, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

GB = 1024 ** 3
MB = 1024 ** 2
DEFAULT_RESERVE_MB = 500
_TRACKING_KEYS = {"fbclid", "gclid", "mc_cid", "mc_eid", "igshid", "si", "feature", "ref", "ref_src"}


def _is_tracking(key: str) -> bool:
    key = key.lower()
    return key.startswith("utm_") or key in _TRACKING_KEYS      # exact names: "size" or "sid" are not tracking


@functools.lru_cache(maxsize=16384)
def normalize_url(url: str) -> str:
    """A form of the address that is the same for links that differ only in tracking noise."""
    url = (url or "").strip()
    if url.lower().startswith("magnet:"):
        for part in urlsplit(url).query.split("&"):
            if part.lower().startswith("xt=urn:btih:"):
                value = part[12:]
                if len(value) == 32:                            # the base32 spelling of the same hash
                    try:
                        import base64
                        return "btih:" + base64.b32decode(value.upper()).hex()
                    except ValueError:
                        pass
                return "btih:" + value.lower()
        return url.lower()
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    try:
        host = (parts.hostname or "").lower().removeprefix("www.")
        port = f":{parts.port}" if parts.port and parts.port not in (80, 443, 21) else ""
    except ValueError:                                          # a port that is not a number or out of range
        return url.lower()
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                       if not _is_tracking(k)])
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower().replace("https", "http"), host + port, path, query, ""))


# -- disk space ------------------------------------------------------------------------------------------------
def free_bytes(folder) -> Optional[int]:
    path = Path(folder or ".")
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
        return max(0, int(float(megabytes))) * MB
    except (TypeError, ValueError):
        return DEFAULT_RESERVE_MB * MB


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def space_problem(folder, needed: Optional[int], reserve: int) -> str:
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
def find_duplicate(url: str, folder: str = "", filename: str = "", queue_items: Optional[Dict[str, dict]] = None,
                   history: Optional[Iterable[dict]] = None, ignore_id: str = "") -> str:
    """"" for a new download, else why it looks like a repeat: 'In the queue', 'Already downloaded' or
    'A file with this name exists'."""
    key = normalize_url(url)
    if not key:
        return ""
    for item_id, item in (queue_items or {}).items():
        if item_id == ignore_id or item.get("status") in ("Canceled", "Failed"):
            continue
        if normalize_url(item.get("url", "")) == key:
            return "Already in the queue" if item.get("status") != "Done" else "Already downloaded in this session"
    for entry in history or ():
        if entry.get("status") != "Completed" or normalize_url(entry.get("url", "")) != key:
            continue
        path = entry.get("file_path")
        if not path or os.path.exists(path):         # a deleted file may be fetched again
            return "Already downloaded"
    if folder and filename and (Path(folder) / filename).exists():
        return "A file with this name already exists in the folder"
    return ""


def duplicates_in(urls: List[str], folder: str, queue_items: dict, history: List[dict]) -> Dict[str, str]:
    """url -> reason for every address in ``urls`` that is a repeat (also within the list itself)."""
    out: Dict[str, str] = {}
    seen = set()
    by_url = {}
    for entry in history:
        if entry.get("status") == "Completed":
            by_url.setdefault(normalize_url(entry.get("url", "")), []).append(entry)
    for url in urls:
        key = normalize_url(url)
        if key in seen:
            out[url] = "Listed twice"
            continue
        seen.add(key)
        reason = find_duplicate(url, folder, "", queue_items, by_url.get(key, []))
        if reason:
            out[url] = reason
    return out
