"""RSS / Atom feeds that add torrents automatically (Qt-free).

A feed is {"id", "name", "url", "enabled", "include", "exclude", "label", "folder", "interval_min",
"add_existing", "seen", "last_checked", "last_error"}. ``include`` and ``exclude`` hold one pattern per line:
a pattern with * or ? must match the whole title, a plain word matches anywhere in it (case-insensitive).
An empty ``include`` matches every item. The first time a feed is read its current items are only marked as
seen, so a long back catalogue is not downloaded, unless ``add_existing`` is ticked.
"""

from __future__ import annotations

import functools
import html
import json
import re
import threading
import time
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit
from xml.parsers import expat

from core.base import APP_DATA_DIR, _atomic_write_json

RSS_PATH = APP_DATA_DIR / ".mdu_rss.json"
MAX_FEEDS = 50
MAX_FEED_BYTES = 4 * 1024 * 1024
MAX_SEEN = 3000
MIN_INTERVAL = 5
_lock = threading.RLock()
_MAGNET = re.compile(r"magnet:\?[^\s\"'<>]+", re.I)


class FeedError(Exception):
    pass


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _text(element) -> str:
    return (element.text or "").strip() if element is not None else ""


def parse_feed(data: bytes, kind: str = "torrent") -> list[dict]:
    """Items of an RSS 2.0 or Atom feed as [{"id", "title", "link"}]; ``link`` is a magnet link or a .torrent address
    (an item with neither is left out). With ``kind="media"`` the link is the item's web page instead (a channel or
    podcast feed), for the normal download queue. Feeds that declare entities are refused (they can blow up memory)."""
    if not isinstance(data, (bytes, bytearray)) or len(data) > MAX_FEED_BYTES:
        raise FeedError("The feed is missing or too large.")
    data = bytes(data)

    def refuse(*_args):
        raise FeedError("The feed uses features that are not allowed.")

    # The XML parser itself reports entity declarations, in any encoding (a UTF-16 feed hides "<!ENTITY" from a
    # byte search). ElementTree is only given the feed once the first pass found none.
    scan = expat.ParserCreate()
    scan.EntityDeclHandler = refuse
    try:
        scan.Parse(data, True)
        root = ET.fromstring(data)  # noqa: S314 (the expat pass above refused entities and doctypes)
    except (ET.ParseError, expat.ExpatError) as exc:
        raise FeedError(f"This is not a valid feed: {exc}") from exc
    items = []
    for node in root.iter():
        if _local(node.tag) not in ("item", "entry"):
            continue
        title, guid, candidates = "", "", []  # candidates: (address, certainly a torrent)
        for child in node:
            name = _local(child.tag)
            if name == "title":
                title = _text(child)
            elif name in ("guid", "id"):
                guid = _text(child)
                candidates.append((guid, False))
            elif name in ("enclosure", "link"):
                address = (child.get("url") or child.get("href") or "").strip() or (
                    _text(child) if name == "link" else ""
                )
                typed = "bittorrent" in (child.get("type") or "").lower() and bool(
                    re.match(r"https?://", address, re.I)
                )
                candidates.append((address, typed))  # typed as a torrent: no ".torrent" in the address needed
            elif name == "attr" and (child.get("name") or "").lower() == "magneturl":
                candidates.append(((child.get("value") or "").strip(), False))  # Torznab
            elif name in ("description", "summary", "content"):
                found = _MAGNET.search(_text(child))
                if found:
                    candidates.append((found.group(0), False))
        if kind == "media":
            link = _page_link(node)
            if link:
                items.append({"id": guid or link, "title": title or link, "link": link})
            continue
        link = next((_unescape(c) for c, certain in candidates if certain or _is_torrent_link(c)), "")
        if link:
            items.append({"id": guid or link, "title": title or link, "link": link})
    return items


def _page_link(node) -> str:
    """The web page of a feed item: Atom ``<link rel="alternate" href>`` or RSS ``<link>text</link>``."""
    fallback = ""
    for child in node:
        if _local(child.tag) != "link":
            continue
        address = (child.get("href") or _text(child) or "").strip()
        if not re.match(r"https?://", address, re.I):
            continue
        if (child.get("rel") or "alternate") == "alternate":
            return _unescape(address)
        fallback = fallback or _unescape(address)
    return fallback


def _unescape(link: str) -> str:
    """A magnet taken from HTML text can still carry ``&amp;`` between its parameters, which hides the trackers."""
    return html.unescape(link) if link.lower().startswith("magnet:?") and "&amp;" in link.lower() else link


def _is_torrent_link(text: str) -> bool:
    text = (text or "").strip()
    if text.lower().startswith("magnet:?"):
        return True
    if re.match(r"https?://", text, re.I):
        return urlsplit(text).path.lower().endswith(".torrent")
    return False


@functools.lru_cache(maxsize=512)
def _wildcard(pattern: str):
    """Only ``*`` and ``?`` are wild. Everything else is literal, square brackets included: ``[Group] *`` is how
    torrent titles name their group, and fnmatch would read it as a set of characters."""
    return re.compile("".join(".*" if c == "*" else "." if c == "?" else re.escape(c) for c in pattern), re.DOTALL)


def _pattern_hits(pattern: str, title: str) -> bool:
    pattern, title = pattern.strip().lower(), title.lower()
    if not pattern:
        return False
    if "*" in pattern or "?" in pattern:
        return _wildcard(pattern).fullmatch(title) is not None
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
        from core.net.netpolicy import NetworkPolicy, default_proxy

        opener = NetworkPolicy.from_options({"proxy": default_proxy()}).opener()
    except Exception:  # noqa: BLE001
        opener = urllib.request.build_opener()
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with opener.open(request, timeout=30) as response:
            data = response.read(MAX_FEED_BYTES + 1)
    except Exception as exc:  # noqa: BLE001
        raise FeedError(f"Could not read the feed: {exc}") from exc
    if len(data) > MAX_FEED_BYTES:
        raise FeedError("The feed is too large.")
    return data


def clean_feed(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    url = str(raw.get("url") or "").strip()[:2000]
    if not re.match(r"https?://", url, re.I):
        return None
    try:
        interval = max(MIN_INTERVAL, min(10080, int(float(raw.get("interval_min") or 30))))
    except (TypeError, ValueError):
        interval = 30
    seen = (
        [str(x)[:500] for x in raw.get("seen", []) if isinstance(x, (str, int))]
        if isinstance(raw.get("seen"), list)
        else []
    )
    try:
        checked = max(0.0, float(raw.get("last_checked") or 0))
    except (TypeError, ValueError):
        checked = 0.0
    return {
        "id": str(raw.get("id") or uuid.uuid4().hex[:10])[:20],
        "name": str(raw.get("name") or urlsplit(url).netloc)[:100],
        "url": url,
        "enabled": raw.get("enabled", True) is not False,
        "kind": "media" if raw.get("kind") == "media" else "torrent",
        "include": str(raw.get("include") or "")[:2000],
        "exclude": str(raw.get("exclude") or "")[:2000],
        "label": str(raw.get("label") or "")[:60],
        "folder": str(raw.get("folder") or "")[:500],
        "interval_min": interval,
        "add_existing": raw.get("add_existing") is True,
        "seen": seen[-MAX_SEEN:],
        "last_checked": checked,
        "last_error": str(raw.get("last_error") or "")[:300],
    }


def load_feeds(path: Path | None = None) -> list[dict]:
    with _lock:
        try:
            data = json.loads((path or RSS_PATH).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
    feeds = data.get("feeds") if isinstance(data, dict) else None
    return _unique_ids([f for f in (clean_feed(x) for x in (feeds or [])) if f][:MAX_FEEDS])


def _unique_ids(feeds: list[dict]) -> list[dict]:
    """Two feeds with one id (a hand-edited file) would be merged when state is saved; the later one gets a new id."""
    used = set()
    for feed in feeds:
        while feed["id"] in used:
            feed["id"] = uuid.uuid4().hex[:10]
        used.add(feed["id"])
    return feeds


def save_feeds(feeds: list[dict], path: Path | None = None) -> bool:
    cleaned = _unique_ids([f for f in (clean_feed(x) for x in feeds) if f][:MAX_FEEDS])
    with _lock:
        return _atomic_write_json(path or RSS_PATH, {"version": 1, "feeds": cleaned})


def due(feed: dict, now: float | None = None) -> bool:
    now = time.time() if now is None else now
    return bool(feed.get("enabled")) and now - float(feed.get("last_checked") or 0) >= int(feed["interval_min"]) * 60


def check_feed(feed: dict, fetch: Callable[[str], bytes] = fetch_feed, now: float | None = None) -> list[dict]:
    """Read one feed. Returns the new matching items; updates ``feed`` (seen list, time, last error) in place."""
    feed["last_checked"] = time.time() if now is None else now
    try:
        items = parse_feed(fetch(feed["url"]), feed.get("kind", "torrent"))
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


def check_due(
    feeds: list[dict], fetch: Callable[[str], bytes] = fetch_feed, now: float | None = None
) -> list[tuple[dict, list[dict]]]:
    """Check every feed that is due; returns [(feed, new items)] for the ones that have something."""
    out = []
    for feed in feeds:
        if due(feed, now):
            fresh = check_feed(feed, fetch, now)
            if fresh:
                out.append((feed, fresh))
    return out


def forget_items(feed_id: str, item_ids: list[str], path: Path | None = None) -> bool:
    """Take items out of a feed's seen list (they could not be added), so the next check offers them again."""
    wanted = {str(i)[:500] for i in item_ids}
    if not wanted:
        return False
    with _lock:
        feeds = load_feeds(path)
        for feed in feeds:
            if feed["id"] == feed_id:
                feed["seen"] = [i for i in feed["seen"] if i not in wanted]
                return save_feeds(feeds, path)
    return False


def save_state(checked: list[dict], path: Path | None = None) -> bool:
    """Write back what a check learned (seen items, time, error) without undoing edits made meanwhile."""
    with _lock:  # one lock across read and write: an edit cannot slip in between
        latest = {f["id"]: f for f in load_feeds(path)}
        for feed in checked:
            if feed["id"] in latest:
                for key in ("seen", "last_checked", "last_error"):
                    latest[feed["id"]][key] = feed[key]
        return save_feeds(list(latest.values()), path)
