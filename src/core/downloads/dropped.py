"""Turn what was dropped on the drop zone into things the app can add (no Qt)."""

import os
import re
from collections.abc import Iterable
from urllib.parse import urlsplit

MAX_ITEMS = 500
# File types the app already knows how to open: a torrent, a list of links, a saved job file.
ACCEPTED_FILE_SUFFIXES = (".torrent", ".txt", ".urls", ".list", ".json")
_MAGNET = re.compile(r"magnet:\?[^\s\"'<>]+", re.IGNORECASE)
_BTIH = re.compile(r"(?:^|[?&])xt=urn:btih:[0-9a-zA-Z]{32,40}(?:&|$)", re.IGNORECASE)


def magnets_in_text(text: str) -> list[str]:
    """Magnet links in ``text``. A magnet without a torrent hash (``xt=urn:btih:``) is not a download."""
    found = []
    for match in _MAGNET.findall(text or ""):
        match = match.rstrip(".,;)")
        if _BTIH.search(match):
            found.append(match)
    return found


def _dedupe_key(item: str) -> str:
    """Two spellings of the same web address (scheme/host case, default port, fragment) count as one drop."""
    parts = urlsplit(item)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return item
    port = parts.port
    default = 443 if parts.scheme.lower() == "https" else 80
    host = parts.hostname.lower() + (f":{port}" if port and port != default else "")
    return f"{parts.scheme.lower()}://{host}{parts.path or '/'}?{parts.query}"


def items_from_dropped(remote_urls: Iterable[str], local_files: Iterable[str], text: str = "") -> list[str]:
    """The links, magnets and files to hand to the main window, without duplicates, in drop order.

    * web links: http and https only (a dropped ``file:`` or ``javascript:`` link is ignored)
    * magnet links, from the dropped text or from a link
    * local files, only the types the app opens (see ACCEPTED_FILE_SUFFIXES) and only if they exist
    At most MAX_ITEMS are returned."""
    from core.utils import extract_urls_from_text, validate_url

    items: list[str] = []
    seen = set()

    def add(item: str) -> None:
        key = _dedupe_key(item) if item else item
        if item and key not in seen and len(items) < MAX_ITEMS:
            seen.add(key)
            items.append(item)

    for path in local_files or ():
        if isinstance(path, str) and path.lower().endswith(ACCEPTED_FILE_SUFFIXES) and os.path.isfile(path):
            add(path)
    for url in remote_urls or ():
        if not isinstance(url, str):
            continue
        if url.lower().startswith("magnet:"):
            for magnet in magnets_in_text(url):
                add(magnet)
            continue
        ok, checked = validate_url(url.strip())
        if ok and urlsplit(checked).scheme in ("http", "https"):
            add(checked)
    for magnet in magnets_in_text(text or ""):
        add(magnet)
    for url in extract_urls_from_text(text or ""):
        ok, checked = validate_url(url)
        if ok and urlsplit(checked).scheme in ("http", "https"):
            add(checked)
    return items
