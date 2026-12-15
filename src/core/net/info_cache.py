"""Remembers what a link check just found out, so pressing Download a moment later does not ask the site again.

The link check already runs yt-dlp's full extraction for a single video. Without this, the download starts by
repeating it, which is most of the wait between pressing Download and the first byte. An entry is used once, only
within a few minutes (the media addresses inside it expire), and only when the download would have been set up the
same way (same cookies, proxy, extractor arguments and login)."""

from __future__ import annotations

import copy
import threading
import time
from typing import Any

TTL_SECONDS = 300
MAX_ENTRIES = 16
_FINGERPRINT_KEYS = (
    "cookiefile",
    "cookiesfrombrowser",
    "proxy",
    "extractor_args",
    "source_address",
    "username",
    "geo_bypass",
    "geo_bypass_country",
    "http_headers",
    "impersonate",
    "enable_file_urls",
)

_lock = threading.Lock()
_entries: dict[str, tuple[float, str, dict]] = {}


def fingerprint(options: dict | None) -> str:
    options = options or {}
    return repr(sorted((k, repr(options.get(k))) for k in _FINGERPRINT_KEYS if options.get(k) is not None))


def put(url: str, info: dict | None, options: dict | None, now: float | None = None) -> None:
    """Keep ``info`` for ``url`` when it is one complete video (formats present), not a playlist or a stub."""
    if not isinstance(info, dict) or info.get("_type") not in (None, "video") or not info.get("formats"):
        return
    now = time.monotonic() if now is None else now
    with _lock:
        for key in [k for k, (at, _f, _i) in _entries.items() if now - at > TTL_SECONDS]:
            del _entries[key]
        while len(_entries) >= MAX_ENTRIES:
            del _entries[min(_entries, key=lambda k: _entries[k][0])]
        _entries[url] = (now, fingerprint(options), info)


def take(url: str, options: dict | None, now: float | None = None) -> dict[str, Any] | None:
    """The kept info for ``url`` (a copy), or None. Using it removes it, so a second download looks again."""
    now = time.monotonic() if now is None else now
    with _lock:
        entry = _entries.pop(url, None)
    if entry is None:
        return None
    at, kept_fingerprint, info = entry
    if now - at > TTL_SECONDS or kept_fingerprint != fingerprint(options):
        return None
    return copy.deepcopy(info)


def clear() -> None:
    with _lock:
        _entries.clear()
        _probes.clear()


# What a file link's size check learned (size, range support, name, validators), for the download that follows it.
PROBE_TTL_SECONDS = 60
_probes: dict[str, tuple[float, dict]] = {}


def put_probe(url: str, probe: dict, now: float | None = None) -> None:
    now = time.monotonic() if now is None else now
    with _lock:
        for key in [k for k, (at, _p) in _probes.items() if now - at > PROBE_TTL_SECONDS]:
            del _probes[key]
        while len(_probes) >= MAX_ENTRIES:
            del _probes[min(_probes, key=lambda k: _probes[k][0])]
        _probes[url] = (now, dict(probe))


def take_probe(url: str, now: float | None = None) -> dict | None:
    """The kept probe for ``url`` (used once and only while fresh), or None."""
    now = time.monotonic() if now is None else now
    with _lock:
        entry = _probes.pop(url, None)
    if entry is None or now - entry[0] > PROBE_TTL_SECONDS:
        return None
    return dict(entry[1])
