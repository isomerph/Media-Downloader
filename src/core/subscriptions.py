"""Subscriptions: watch a channel or playlist and surface new uploads (split out of base.py; base re-exports every name)."""

from __future__ import annotations

import json
import math
import time
import uuid
from collections.abc import Callable

from core.net.ydl_guard import guard_ydl


def _base():
    # Looked up at call time so a test that patches a path or helper on ``core.base`` still takes effect.
    from core import base

    return base


# ============================================================================
# subscriptions - Subscriptions: watch a channel or playlist and surface new uploads.
# ============================================================================

MODES = ("notify", "queue")
MAX_SUBSCRIPTIONS = 50
MAX_SEEN = 3000
MAX_PENDING = 200
FETCH_LIMIT = 50  # newest entries looked at per check
ERROR_RETRY_SECONDS = 3600  # retry a failed check sooner than the full interval


def new_subscription(url: str, name: str = "") -> dict:
    return {
        "id": uuid.uuid4().hex[:12],
        "name": name or url,
        "url": url.strip(),
        "enabled": True,
        "interval_hours": 6,
        "mode": "notify",
        "include": "",
        "exclude": "",
        "min_minutes": 0,
        "max_minutes": 0,
        "backfill": 0,
        "initialized": False,
        "seen": [],
        "pending": [],
        "last_checked": 0.0,
        "last_error": "",
        "found_total": 0,
    }


def _text(value, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _int(value, low: int, high: int, default: int) -> int:
    try:
        return max(low, min(int(value), high))
    except (TypeError, ValueError, OverflowError):  # OverflowError: a hand-edited "Infinity"
        return default


def normalize_subscription(raw) -> dict | None:
    """A clean copy of ``raw`` or None if it isn't a usable subscription
    (needs an http(s) URL). Bad field values fall back to defaults."""
    if not isinstance(raw, dict):
        return None
    url = _text(raw.get("url"), 1000)
    if not url.lower().startswith(("http://", "https://")):
        return None
    base = new_subscription(url)
    sub = dict(base)
    sub["id"] = _text(raw.get("id"), 32) or base["id"]
    sub["name"] = _text(raw.get("name"), 100) or url
    sub["enabled"] = bool(raw.get("enabled", True))
    sub["interval_hours"] = _int(raw.get("interval_hours"), 1, 168, 6)
    mode = raw.get("mode")
    sub["mode"] = mode if mode in MODES else "notify"
    sub["include"] = _text(raw.get("include"), 200)
    sub["exclude"] = _text(raw.get("exclude"), 200)
    sub["min_minutes"] = _int(raw.get("min_minutes"), 0, 100_000, 0)
    sub["max_minutes"] = _int(raw.get("max_minutes"), 0, 100_000, 0)
    sub["backfill"] = _int(raw.get("backfill"), 0, 50, 0)
    sub["initialized"] = bool(raw.get("initialized", False))
    seen = raw.get("seen")
    sub["seen"] = [str(i) for i in seen if i][-MAX_SEEN:] if isinstance(seen, list) else []
    pending = []
    for entry in raw.get("pending") or [] if isinstance(raw.get("pending"), list) else []:
        if isinstance(entry, dict) and entry.get("id") and entry.get("url"):
            pending.append(
                {"id": str(entry["id"]), "url": _text(entry["url"], 1000), "title": _text(entry.get("title"), 200)}
            )
    sub["pending"] = pending[:MAX_PENDING]
    try:
        checked = float(raw.get("last_checked", 0) or 0)
        sub["last_checked"] = max(0.0, checked) if math.isfinite(checked) else 0.0
    except (TypeError, ValueError, OverflowError):
        sub["last_checked"] = 0.0
    sub["last_error"] = _text(raw.get("last_error"), 300)
    sub["found_total"] = _int(raw.get("found_total"), 0, 10**9, 0)
    return sub


def normalize_subscriptions(raw) -> list[dict]:
    if not isinstance(raw, list):
        return []
    out, ids = [], set()
    for item in raw:
        sub = normalize_subscription(item)
        if sub is None or sub["id"] in ids:
            continue
        ids.add(sub["id"])
        out.append(sub)
        if len(out) >= MAX_SUBSCRIPTIONS:
            break
    return out


def load_subscriptions() -> list[dict]:
    try:
        with open(_base().SUBSCRIPTIONS_PATH, encoding="utf-8-sig") as handle:
            return normalize_subscriptions(json.load(handle))
    except (OSError, ValueError):
        return []


def save_subscriptions(subs: list[dict]) -> bool:
    return _base()._atomic_write_json(_base().SUBSCRIPTIONS_PATH, normalize_subscriptions(subs))


def is_due(sub: dict, now: float | None = None) -> bool:
    if not sub.get("enabled", True):
        return False
    now = time.time() if now is None else now
    last = float(sub.get("last_checked") or 0)
    if last <= 0:
        return True
    wait = int(sub.get("interval_hours", 6)) * 3600
    if sub.get("last_error"):
        wait = min(wait, ERROR_RETRY_SECONDS)
    return now - last >= wait


def _keywords(text: str) -> list[str]:
    return [p.strip().lower() for p in (text or "").replace(";", ",").split(",") if p.strip()]


def passes_filters(sub: dict, entry: dict) -> bool:
    title = str(entry.get("title") or "").lower()
    include = _keywords(sub.get("include", ""))
    if include and not any(word in title for word in include):
        return False
    if any(word in title for word in _keywords(sub.get("exclude", ""))):
        return False
    duration = entry.get("duration")
    if isinstance(duration, (int, float)) and duration > 0:
        minutes = duration / 60.0
        if sub.get("min_minutes") and minutes < sub["min_minutes"]:
            return False
        if sub.get("max_minutes") and minutes > sub["max_minutes"]:
            return False
    return True


def apply_check(sub: dict, entries: list[dict], now: float | None = None) -> tuple[dict, list[dict]]:
    """Fold one feed fetch into ``sub``. ``entries`` are newest-first dicts
    with ``id``, ``url`` and optionally ``title`` / ``duration``. Returns
    ``(updated copy, newly pending entries)``; the input is not modified."""
    now = time.time() if now is None else now
    sub = dict(sub)
    seen = list(sub.get("seen") or [])
    seen_set = set(seen)
    fresh = [e for e in entries if e.get("id") and str(e["id"]) not in seen_set]
    if not sub.get("initialized"):
        candidates = fresh[: int(sub.get("backfill") or 0)]
        sub["initialized"] = True
    else:
        candidates = fresh
    announced = [e for e in candidates if passes_filters(sub, e) and e.get("url")]
    for entry in fresh:  # filtered-out ones must not come back next time
        seen.append(str(entry["id"]))
    sub["seen"] = seen[-MAX_SEEN:]
    pending = list(sub.get("pending") or [])
    pending_ids = {p["id"] for p in pending}
    added = []
    for entry in announced:
        pid = str(entry["id"])
        if pid in pending_ids:
            continue
        item = {"id": pid, "url": entry["url"], "title": str(entry.get("title") or "")[:200]}
        pending.append(item)
        pending_ids.add(pid)
        added.append(item)
    sub["pending"] = pending[-MAX_PENDING:]
    sub["last_checked"] = now
    sub["last_error"] = ""
    sub["found_total"] = int(sub.get("found_total") or 0) + len(added)
    return sub, added


def record_error(sub: dict, message: str, now: float | None = None) -> dict:
    sub = dict(sub)
    sub["last_checked"] = time.time() if now is None else now
    sub["last_error"] = (message or "Check failed")[:300]
    return sub


def _flatten(entries, depth: int = 0) -> list[dict]:
    out = []
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        nested = entry.get("entries")
        if nested is not None and depth < 2:
            out.extend(_flatten(nested, depth + 1))
            continue
        if str(entry.get("ie_key") or "").lower().endswith("tab"):
            continue  # a channel tab (Videos / Shorts), not a video
        out.append(entry)
    return out


def fetch_feed(url: str, cookie_opts: dict | None = None, limit: int = FETCH_LIMIT) -> dict:
    """Fetch the newest entries of a channel / playlist (network).
    Returns ``{"title": str, "entries": [...]}`` or raises on failure."""
    import yt_dlp

    from core.utils import QuietLogger, resolve_entry_url, resolve_optional_ydl_extras

    opts = {
        "quiet": True,
        "no_warnings": True,
        "logger": QuietLogger(),
        "extract_flat": True,
        "playlistend": limit,
        "skip_download": True,
        **resolve_optional_ydl_extras(),
        **(cookie_opts or {}),
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        guard_ydl(ydl, url)
        info = ydl.extract_info(url, download=False) or {}
    entries = []
    for entry in _flatten(info.get("entries") if "entries" in info else [info])[:limit]:
        video_url = resolve_entry_url(entry)
        if entry.get("id") and video_url:
            entries.append(
                {
                    "id": str(entry["id"]),
                    "url": video_url,
                    "title": entry.get("title") or "",
                    "duration": entry.get("duration"),
                }
            )
    return {"title": info.get("title") or "", "entries": entries}


def check_subscription(
    sub: dict, cookie_opts: dict | None = None, fetch: Callable | None = None, now: float | None = None
) -> tuple[dict, list[dict]]:
    """Fetch and fold in one subscription. Never raises: a failed fetch
    comes back as the subscription with ``last_error`` set and no new items.
    ``fetch`` is injectable for tests."""
    fetch = fetch or fetch_feed
    try:
        feed = fetch(sub["url"], cookie_opts)
    except Exception as error:  # noqa: BLE001
        text = str(error).replace("ERROR: ", "").strip().splitlines()[0] if str(error).strip() else ""
        return record_error(sub, text or type(error).__name__, now), []
    updated, added = apply_check(sub, feed.get("entries") or [], now)
    if feed.get("title") and sub.get("name") == sub.get("url"):
        updated["name"] = str(feed["title"])[:100]  # first successful check names it
    return updated, added


_USER_KEYS = (
    "name",
    "url",
    "enabled",
    "interval_hours",
    "mode",
    "include",
    "exclude",
    "min_minutes",
    "max_minutes",
    "backfill",
)


def merge_user_edits(current: list[dict], edited: list[dict]) -> list[dict]:
    """Combine the list the user edited in the dialog with the live list.

    Checks run in the background while the dialog is open, so the live list
    owns the runtime state (seen ids, pending, last check); the dialog owns
    the user-editable fields and which subscriptions exist. Changing a URL
    starts that subscription afresh."""
    live = {s["id"]: s for s in normalize_subscriptions(current)}
    merged = []
    for item in normalize_subscriptions(edited):
        old = live.get(item["id"])
        if old is None:
            merged.append(item)
            continue
        result = dict(old)
        for key in _USER_KEYS:
            result[key] = item[key]
        if item["url"] != old["url"]:
            result.update(
                {
                    "initialized": False,
                    "seen": [],
                    "pending": [],
                    "last_checked": 0.0,
                    "last_error": "",
                    "found_total": 0,
                }
            )
        merged.append(result)
    return merged
