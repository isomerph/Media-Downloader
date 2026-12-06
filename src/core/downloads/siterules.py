"""Per-site rules (Qt-free): where a site's downloads go, which queue and priority, a speed limit, scanning.

A rule is {"host": "example.com" | "*.example.com", "folder", "queue", "priority", "limit_kbps", "scan"}; every
field but the host is optional. The most specific host wins (an exact host beats a wildcard, a longer wildcard beats
a shorter one). Rules apply to queue downloads of every kind (yt-dlp, direct, FTP, Metalink) and to torrents added
from a web address.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from core.base import APP_DATA_DIR, _atomic_write_json
from core.net.logins import _normalise_host, host_matches

SITE_RULES_PATH = APP_DATA_DIR / ".mdu_site_rules.json"
PRIORITIES = ("Low", "Normal", "High")
SCAN_CHOICES = ("", "always", "never")
MAX_RULES = 200
MAX_LIMIT_KBPS = 10_000_000
_lock = threading.Lock()
_cache: dict = {}                    # path -> ((mtime_ns, size), rules): the file is parsed again only when it changes


def clean_host(text) -> str:
    """The bare host a rule is about: no scheme, path, port or surrounding dots, lower case (``*.example.com`` stays)."""
    return _normalise_host(str(text or "")).strip(".")[:200]


def _clean_folder(text: str) -> str:
    """A full folder path (a leading ~ is expanded); a relative one is dropped, since it would depend on where the
    app happened to be started from."""
    text = str(text or "").strip()[:500]
    if text.startswith("~"):
        try:
            text = os.path.expanduser(text)
        except (RuntimeError, OSError):
            return ""
    if PureWindowsPath(text).is_absolute() or PurePosixPath(text).is_absolute():
        return text
    return ""


def clean_rule(raw) -> Optional[dict]:
    if not isinstance(raw, dict):
        return None
    host = clean_host(raw.get("host"))
    if not host:
        return None
    rule: Dict[str, Any] = {"host": host}
    folder = _clean_folder(raw.get("folder") or "")
    if folder:
        rule["folder"] = folder
    queue = str(raw.get("queue") or "").strip()[:60]
    if queue:
        rule["queue"] = queue
    if raw.get("priority") in PRIORITIES:
        rule["priority"] = raw["priority"]
    try:
        limit = int(float(raw.get("limit_kbps") or 0))
    except (TypeError, ValueError, OverflowError):          # "inf" and 1e999 are not a speed
        limit = 0
    if limit > 0:
        rule["limit_kbps"] = min(limit, MAX_LIMIT_KBPS)
    if raw.get("scan") in SCAN_CHOICES and raw.get("scan"):
        rule["scan"] = raw["scan"]
    return rule


def _signature(path: Path) -> Optional[Tuple[int, int]]:
    try:
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size
    except OSError:
        return None


def load_rules(path: Optional[Path] = None) -> List[dict]:
    target = Path(path or SITE_RULES_PATH)
    with _lock:
        signature = _signature(target)
        cached = _cache.get(str(target))
        if cached and signature is not None and cached[0] == signature:
            return [dict(r) for r in cached[1]]
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _cache.pop(str(target), None)
            return []
        rules = [r for r in (clean_rule(x) for x in (data if isinstance(data, list) else [])) if r][:MAX_RULES]
        if signature is not None:
            _cache[str(target)] = (signature, rules)
        return [dict(r) for r in rules]


def save_rules(rules: List[dict], path: Optional[Path] = None) -> bool:
    """Write the rules. False when they cannot be written or there are more than ``MAX_RULES`` (none are dropped quietly)."""
    clean, seen = [], set()
    for raw in rules or []:
        rule = clean_rule(raw)
        if rule and rule["host"] not in seen:
            seen.add(rule["host"])
            clean.append(rule)
    if len(clean) > MAX_RULES:
        return False
    target = Path(path or SITE_RULES_PATH)
    with _lock:
        _cache.pop(str(target), None)
        return _atomic_write_json(target, clean)


def _specificity(pattern: str) -> int:
    return 1000 + len(pattern) if not pattern.startswith("*.") else len(pattern)


def rule_for(url: str, rules: Optional[List[dict]] = None) -> Optional[dict]:
    try:
        host = (urlsplit((url or "").strip()).hostname or "").lower()
    except ValueError:
        return None
    if not host:
        return None
    candidates = [r for r in (rules if rules is not None else load_rules()) if host_matches(r["host"], host)]
    return max(candidates, key=lambda r: _specificity(r["host"])) if candidates else None
