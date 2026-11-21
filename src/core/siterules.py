"""Per-site rules (Qt-free): where a site's downloads go, which queue and priority, a speed limit, scanning.

A rule is {"host": "example.com" | "*.example.com", "folder", "queue", "priority", "limit_kbps", "scan"}; every
field but the host is optional. The most specific host wins (an exact host beats a wildcard, a longer wildcard beats
a shorter one). Rules apply to queue downloads of every kind (yt-dlp, direct, FTP, Metalink) and to torrents added
from a web address.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import List, Optional
from urllib.parse import urlsplit

from core.base import APP_DATA_DIR, _atomic_write_json
from core.logins import host_matches

SITE_RULES_PATH = APP_DATA_DIR / ".mdu_site_rules.json"
PRIORITIES = ("Low", "Normal", "High")
SCAN_CHOICES = ("", "always", "never")
MAX_RULES = 200
_lock = threading.Lock()


def clean_rule(raw) -> Optional[dict]:
    if not isinstance(raw, dict):
        return None
    host = str(raw.get("host") or "").strip().lower()[:200]
    if not host:
        return None
    rule = {"host": host}
    folder = str(raw.get("folder") or "").strip()[:500]
    if folder:
        rule["folder"] = folder
    queue = str(raw.get("queue") or "").strip()[:60]
    if queue:
        rule["queue"] = queue
    if raw.get("priority") in PRIORITIES:
        rule["priority"] = raw["priority"]
    try:
        limit = int(float(raw.get("limit_kbps") or 0))
    except (TypeError, ValueError):
        limit = 0
    if limit > 0:
        rule["limit_kbps"] = limit
    if raw.get("scan") in SCAN_CHOICES and raw.get("scan"):
        rule["scan"] = raw["scan"]
    return rule


def load_rules(path: Optional[Path] = None) -> List[dict]:
    with _lock:
        try:
            data = json.loads((path or SITE_RULES_PATH).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
    rules = [r for r in (clean_rule(x) for x in (data if isinstance(data, list) else [])) if r]
    return rules[:MAX_RULES]


def save_rules(rules: List[dict], path: Optional[Path] = None) -> bool:
    clean, seen = [], set()
    for raw in rules or []:
        rule = clean_rule(raw)
        if rule and rule["host"] not in seen:
            seen.add(rule["host"])
            clean.append(rule)
    with _lock:
        return _atomic_write_json(path or SITE_RULES_PATH, clean[:MAX_RULES])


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
