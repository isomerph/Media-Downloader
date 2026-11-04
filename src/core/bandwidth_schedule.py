"""
Time-of-day bandwidth schedules.

A schedule is a rule: "between HH:MM and HH:MM, use this speed limit".
The user configures a list; the first rule whose time range contains
"now" wins. If no rule matches, the manual speed limit applies.

Rules support wrapping ranges: start 22:00 / end 06:00 means 10pm to
6am the following day. This is the common case (throttle overnight or
during work hours) and the only sensible interpretation of a range
whose end is "earlier" than its start.

Storage: the schedules live in settings["bandwidth_schedules"], a list
of dicts:
    {"start": "HH:MM", "end": "HH:MM", "limit_kbps": int}

limit_kbps == 0 means "explicitly unlimited" - it overrides the
manual limit during the schedule window. Omit the entry entirely to
fall through to the manual limit.

Per-site limits live in settings["per_site_speed_limits"], a dict of
{hostname: limit_kbps_or_None}. None means "explicitly unlimited" for
that host; a missing key means "no per-site override".
"""

import re
from datetime import datetime, time
from typing import Optional, Tuple


_HHMM_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


def _parse_hhmm(text: str) -> Optional[time]:
    if not isinstance(text, str) or not _HHMM_RE.match(text.strip()):
        return None
    parts = text.strip().split(":")
    return time(hour=int(parts[0]), minute=int(parts[1]))


def _time_in_range(now: time, start: time, end: time) -> bool:
    """True when `now` is within [start, end), wrapping midnight when
    start > end. Equal start == end is interpreted as "full 24 hours"."""
    if start == end:
        return True
    if start < end:
        return start <= now < end
    # Wraps midnight: e.g. start=22:00, end=06:00.
    return now >= start or now < end


def current_schedule(schedules: list,
                     now: Optional[datetime] = None) -> Tuple[bool, Optional[int]]:
    """Return (matched, limit_bytes) for the current time.

    * (False, None) - no schedule matched; caller falls through to
      the manual limit.
    * (True, None)  - a schedule matched AND specifies "unlimited"
      (limit_kbps == 0); the download should have no rate limit.
    * (True, int)   - a schedule matched with a rate limit; the
      download should use this bytes/sec value.
    """
    if not isinstance(schedules, list) or not schedules:
        return False, None
    current = (now or datetime.now()).time()
    for raw in schedules:
        if not isinstance(raw, dict):
            continue
        start = _parse_hhmm(raw.get("start", ""))
        end = _parse_hhmm(raw.get("end", ""))
        if start is None or end is None:
            continue
        if not _time_in_range(current, start, end):
            continue
        try:
            kbps = int(raw.get("limit_kbps", 0))
        except (TypeError, ValueError, OverflowError):
            continue
        if kbps <= 0:
            return True, None
        return True, kbps * 1024
    return False, None

def per_site_request_delay(url: str, per_site_delays: dict) -> Tuple[bool, Optional[int]]:
    """Return (matched, delay_ms) for a URL's host.

    Same three-outcome contract as per_site_limit:
      * (False, None) — no per-site delay; caller uses the global
        min_request_interval_ms / max_request_interval_ms.
      * (True, 0)     — explicit "no delay" for this host (overrides
        the global, like the speed-limit `0 = unlimited` case).
      * (True, N)     — per-site delay; caller should override both
        sleep_interval and max_sleep_interval with N/1000.0.

    Hostname matching is suffix-based, exact entries beat suffixes,
    `www.` is stripped. A None value means "not set" (skip the match
    and keep looking for a less specific rule) — same reasoning as
    per_site_limit's None handling: a None written by an old version
    of the dialog must not be read back as "explicitly zero".
    """
    if not isinstance(per_site_delays, dict) or not per_site_delays:
        return False, None
    from urllib.parse import urlparse
    try:
        host = (urlparse(url).hostname or "").lower().rstrip(".")
    except (ValueError, AttributeError):
        return False, None
    if host.startswith("www."):
        host = host[4:]
    if not host:
        return False, None
    labels = host.split(".")
    for i in range(len(labels)):
        if len(labels) - i < 2:
            break
        candidate = ".".join(labels[i:])
        if candidate not in per_site_delays:
            continue
        value = per_site_delays[candidate]
        if value is None:
            continue
        try:
            delay_ms = int(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if delay_ms <= 0:
            return True, 0
        return True, delay_ms
    return False, None

def per_site_limit(url: str, per_site_limits: dict) -> Tuple[bool, Optional[int]]:
    """Return (matched, limit_bytes) for a URL's host.

    Same three-outcome contract as current_schedule. Hostname matching
    is suffix-based, so "m.youtube.com" matches a "youtube.com" entry.
    Exact entries beat suffix entries (same rule as site_profiles)."""
    if not isinstance(per_site_limits, dict) or not per_site_limits:
        return False, None
    try:
        from urllib.parse import urlparse
        host = (urlparse(url).hostname or "").lower().rstrip(".")
    except (ValueError, AttributeError):
        return False, None
    if host.startswith("www."):
        host = host[4:]
    if not host:
        return False, None
    labels = host.split(".")
    for i in range(len(labels)):
        if len(labels) - i < 2:
            break
        candidate = ".".join(labels[i:])
        if candidate not in per_site_limits:
            continue
        value = per_site_limits[candidate]
        if value is None:
            # None is a legacy artifact: older BandwidthScheduleDialog
            # saves wrote None for a blank Limit field, which the dialog
            # text documents as "inherit the schedule/manual limit".
            # Continue looking for a shorter (less specific) match, so
            # that e.g. {"music.youtube.com": None, "youtube.com": 500}
            # correctly falls through to the 500 KB/s rule instead of
            # silently applying "unlimited" to music.youtube.com.
            continue
        try:
            kbps = int(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if kbps <= 0:
            return True, None
        return True, kbps * 1024
    return False, None