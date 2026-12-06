"""Time-of-day bandwidth schedules (split out of core.base)."""

from __future__ import annotations
import re
from datetime import datetime, time as dtime
from typing import Optional, Tuple




_HHMM_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")



def is_hhmm(text) -> bool:
    """True for a 24-hour ``HH:MM`` time such as ``07:30``."""
    return isinstance(text, str) and bool(_HHMM_RE.match(text.strip()))



def _parse_hhmm(text: str) -> Optional[dtime]:
    if not isinstance(text, str) or not _HHMM_RE.match(text.strip()):
        return None
    parts = text.strip().split(":")
    return dtime(hour=int(parts[0]), minute=int(parts[1]))



_DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")



def parse_days(value) -> Optional[list]:
    """Weekdays of a schedule rule as sorted numbers 0 (Monday) to 6 (Sunday); [] means every day.

    Accepts a list of numbers or text such as ``"Mon-Fri"``, ``"sat, sun"``, ``"fri-mon"`` (wraps over the weekend),
    ``""`` or ``"every day"``. Returns None when the value is not understood, so the caller can refuse the rule
    instead of silently running it every day."""
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        days = []
        for item in value:
            if isinstance(item, bool) or not isinstance(item, int) or not 0 <= item <= 6:
                return None
            days.append(item)
        return [] if len(set(days)) == 7 else sorted(set(days))
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if text in ("", "daily", "all", "every day", "everyday", "any"):
        return []

    full = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")

    def index(token: str) -> Optional[int]:
        token = token.strip()
        if len(token) < 3 or not token.isascii() or not token.isalpha():
            return None
        for number, name in enumerate(full):
            if name.startswith(token):
                return number
        return None

    found: set = set()
    for part in text.replace(" ", ",").split(","):
        if not part:
            continue
        if "-" in part:
            first, _, last = part.partition("-")
            a, b = index(first), index(last)
            if a is None or b is None:
                return None
            span = range(a, b + 1) if a <= b else list(range(a, 7)) + list(range(0, b + 1))
            found.update(span)
        else:
            number = index(part)
            if number is None:
                return None
            found.add(number)
    return [] if len(found) == 7 else sorted(found)



def format_days(days) -> str:
    """The inverse of parse_days: ``[0, 1, 2, 3, 4]`` -> ``"Mon-Fri"``, ``[]`` -> ``""`` (every day)."""
    parsed = parse_days(days)
    if not parsed:
        return ""
    names = [n.capitalize() for n in _DAY_NAMES]
    parts, i = [], 0
    while i < len(parsed):
        j = i
        while j + 1 < len(parsed) and parsed[j + 1] == parsed[j] + 1:
            j += 1
        parts.append(f"{names[parsed[i]]}-{names[parsed[j]]}" if j - i >= 2 else ", ".join(names[d] for d in parsed[i:j + 1]))
        i = j + 1
    return ", ".join(parts)



def _time_in_range(now: dtime, start: dtime, end: dtime) -> bool:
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
        days = parse_days(raw.get("days"))
        if days:
            weekday = (now or datetime.now()).weekday()
            if start > end and current < end:
                weekday = (weekday - 1) % 7      # after midnight this is still the window that began yesterday
            if weekday not in days:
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
