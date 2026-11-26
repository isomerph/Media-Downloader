"""RSS / Atom feeds that add torrents automatically (Qt-free).

A feed is {"id", "name", "url", "enabled", "include", "exclude", "label", "folder", "interval_min",
"add_existing", "seen", "last_checked", "last_error"}. ``include`` and ``exclude`` hold one pattern per line:
a pattern with * or ? must match the whole title, a plain word matches anywhere in it (case-insensitive).
An empty ``include`` matches every item. The first time a feed is read its current items are only marked as
seen, so a long back catalogue is not downloaded, unless ``add_existing`` is ticked.
"""
from __future__ import annotations

import fnmatch
import json
import re
import threading
import time
import uuid
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable, List, Optional, Tuple
from urllib.parse import urlsplit

from core.base import APP_DATA_DIR, _atomic_write_json

RSS_PATH = APP_DATA_DIR / ".mdu_rss.json"
MAX_FEEDS = 50
MAX_FEED_BYTES = 4 * 1024 * 1024
MAX_SEEN = 3000
MIN_INTERVAL = 5
_lock = threading.Lock()
_MAGNET = re.compile(r"magnet:\?[^\s\"'<>]+", re.I)


class FeedError(Exception):
    pass


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _text(element) -> str:
    return (element.text or "").strip() if element is not None else ""


def parse_feed(data: bytes) -> List[dict]:
    """Items of an RSS 2.0 or Atom feed as [{"id", "title", "link"}]; ``link`` is a magnet link or a .torrent address
    (an item with neither is left out). Feeds that declare entities are refused (they can blow up memory)."""
    if not isinstance(data, (bytes, bytearray)) or len(data) > MAX_FEED_BYTES:
        raise FeedError("The feed is missing or too large.")
    if b"<!entity" in bytes(data).lower():
        raise FeedError("The feed uses features that are not allowed.")
    try:
        root = ET.fromstring(bytes(data))
    except ET.ParseError as exc:
        raise FeedError(f"This is not a valid feed: {exc}")
    items = []
    for node in root.iter():
        if _local(node.tag) not in ("item", "entry"):
            continue
        title, guid, candidates = "", "", []
        for child in node:
            name = _local(child.tag)
            if name == "title":
                title = _text(child)
            elif name in ("guid", "id"):
                guid = _text(child)
                candidates.append(guid)
            elif name == "enclosure":
                candidates.append((child.get("url") or "").strip())
            elif name == "link":
                candidates.append((child.get("href") or "").strip() or _text(child))
            elif name in ("description", "summary", "content"):
                found = _MAGNET.search(_text(child))
                if found:
                    candidates.append(found.group(0))
        link = next((c for c in candidates if _is_torrent_link(c)), "")
        if link:
            items.append({"id": guid or link, "title": title or link, "link": link})
    return items


def _is_torrent_link(text: str) -> bool:
    text = (text or "").strip()
    if text.lower().startswith("magnet:?"):
        return True
    if re.match(r"https?://", text, re.I):
        return urlsplit(text).path.lower().endswith(".torrent")
    return False


def _pattern_hits(pattern: str, title: str) -> bool:
    pattern, title = pattern.strip().lower(), title.lower()
    if not pattern:
        return False
    if "*" in pattern or "?" in pattern:
        return fnmatch.fnmatchcase(title, pattern)
    return pattern in title


def matches(feed: dict, title: str) -> bool:
    include = [p for p in str(feed.get("include") or "").splitlines() if p.strip()]
    exclude = [p for p in str(feed.get("exclude") or "").splitlines() if p.strip()]
    if include and not any(_pattern_hits(p, title) for p in include):
        return False
    return not any(_pattern_hits(p, title) for p in exclude)


def fetch_feed(url: str) -> bytes:
    if not re.match(r"https?://", url or "", re.I):
        raise FeedError("A feed address must start with http:// or https://")
    try:
        from core.utils import NetworkPolicy
        opener = NetworkPolicy.from_options({}).opener()
    except Exception:  # noqa: BLE001
        opener = urllib.request.build_opener()
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with opener.open(request, timeout=30) as response:
            data = response.read(MAX_FEED_BYTES + 1)
    except Exception as exc:  # noqa: BLE001
        raise FeedError(f"Could not read the feed: {exc}")
    if len(data) > MAX_FEED_BYTES:
        raise FeedError("The feed is too large.")
    return data


def clean_feed(raw) -> Optional[dict]:
    if not isinstance(raw, dict):
        return None
    url = str(raw.get("url") or "").strip()[:2000]
    if not re.match(r"https?://", url, re.I):
        return None
    try:
        interval = max(MIN_INTERVAL, min(10080, int(float(raw.get("interval_min") or 30))))
    except (TypeError, ValueError):
        interval = 30
    seen = [str(x)[:500] for x in raw.get("seen", []) if isinstance(x, (str, int))] if isinstance(raw.get("seen"), list) else []
    try:
        checked = max(0.0, float(raw.get("last_checked") or 0))
    except (TypeError, ValueError):
        checked = 0.0
    return {
        "id": str(raw.get("id") or uuid.uuid4().hex[:10])[:20], "name": str(raw.get("name") or urlsplit(url).netloc)[:100],
        "url": url, "enabled": raw.get("enabled", True) is not False,
        "include": str(raw.get("include") or "")[:2000], "exclude": str(raw.get("exclude") or "")[:2000],
        "label": str(raw.get("label") or "")[:60], "folder": str(raw.get("folder") or "")[:500],
        "interval_min": interval, "add_existing": raw.get("add_existing") is True,
        "seen": seen[-MAX_SEEN:], "last_checked": checked, "last_error": str(raw.get("last_error") or "")[:300],
    }


def load_feeds(path: Optional[Path] = None) -> List[dict]:
    with _lock:
        try:
            data = json.loads((path or RSS_PATH).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
    feeds = data.get("feeds") if isinstance(data, dict) else None
    return [f for f in (clean_feed(x) for x in (feeds or [])) if f][:MAX_FEEDS]


def save_feeds(feeds: List[dict], path: Optional[Path] = None) -> bool:
    cleaned = [f for f in (clean_feed(x) for x in feeds) if f][:MAX_FEEDS]
    with _lock:
        return _atomic_write_json(path or RSS_PATH, {"version": 1, "feeds": cleaned})


def due(feed: dict, now: Optional[float] = None) -> bool:
    now = time.time() if now is None else now
    return bool(feed.get("enabled")) and now - float(feed.get("last_checked") or 0) >= int(feed["interval_min"]) * 60


def check_feed(feed: dict, fetch: Callable[[str], bytes] = fetch_feed, now: Optional[float] = None) -> List[dict]:
    """Read one feed. Returns the new matching items; updates ``feed`` (seen list, time, last error) in place."""
    feed["last_checked"] = time.time() if now is None else now
    try:
        items = parse_feed(fetch(feed["url"]))
    except FeedError as exc:
        feed["last_error"] = str(exc)[:300]
        return []
    feed["last_error"] = ""
    first_time = not feed["seen"]
    seen = set(feed["seen"])
    fresh = []
    for item in items:
        if item["id"] in seen:
            continue
        seen.add(item["id"])
        feed["seen"].append(item["id"])
        if (not first_time or feed.get("add_existing")) and matches(feed, item["title"]):
            fresh.append(item)
    feed["seen"] = feed["seen"][-MAX_SEEN:]
    return fresh


def check_due(feeds: List[dict], fetch: Callable[[str], bytes] = fetch_feed,
              now: Optional[float] = None) -> List[Tuple[dict, List[dict]]]:
    """Check every feed that is due; returns [(feed, new items)] for the ones that have something."""
    out = []
    for feed in feeds:
        if due(feed, now):
            fresh = check_feed(feed, fetch, now)
            if fresh:
                out.append((feed, fresh))
    return out


def save_state(checked: List[dict], path: Optional[Path] = None) -> bool:
    """Write back what a check learned (seen items, time, error) without undoing edits made meanwhile."""
    latest = {f["id"]: f for f in load_feeds(path)}
    for feed in checked:
        if feed["id"] in latest:
            for key in ("seen", "last_checked", "last_error"):
                latest[feed["id"]][key] = feed[key]
    return save_feeds(list(latest.values()), path)
