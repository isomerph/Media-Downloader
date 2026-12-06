"""Pure analytics over the persisted download history (split out of services.py)."""

import math
from collections import defaultdict, OrderedDict
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple





# ============================================================================
# stats_analytics - Pure analytics over the persisted download history.
# ============================================================================

def parse_time(entry: dict) -> Optional[datetime]:
    """Parse a stats entry's "time" field. Returns None if it can't be
    understood, so a single bad row never kills a whole aggregation."""
    raw = entry.get("time")
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is not None:
        # V2: everything else here is naive local time; comparing an
        # aware value with it raised TypeError.
        try:
            parsed = parsed.astimezone().replace(tzinfo=None)
        except (OverflowError, OSError, ValueError):
            return None
    return parsed


def entries_in_range(entries: list, days: Optional[int]) -> list:
    """Filter to the last N days. days=None means "all time"."""
    if days is None:
        return list(entries)
    cutoff = datetime.now() - timedelta(days=days)
    return [e for e in entries if (t := parse_time(e)) and t >= cutoff]


# ----------------------------------------------------------------------
# KPI aggregation
# ----------------------------------------------------------------------

def _number(value) -> float:
    """A number from a history field that may be missing, None or text; anything unusable counts as 0."""
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def kpis(entries: list) -> dict:
    """Top-of-page numbers, all derived from the given entries."""
    total = len(entries)
    successful = sum(1 for e in entries if e.get("success"))
    failed = total - successful
    total_bytes = sum(_number(e.get("size")) for e in entries if e.get("success"))
    total_time = sum(_number(e.get("duration")) for e in entries if e.get("success"))

    success_rate = (successful / total * 100) if total else 0.0
    avg_speed = (total_bytes / total_time) if total_time > 0 else 0.0
    avg_size = (total_bytes / successful) if successful else 0.0
    avg_duration = (total_time / successful) if successful else 0.0

    return {
        "total": total,
        "successful": successful,
        "failed": failed,
        "total_bytes": total_bytes,
        "total_time": total_time,
        "success_rate": success_rate,
        "avg_speed": avg_speed,
        "avg_size": avg_size,
        "avg_duration": avg_duration,
    }


# ----------------------------------------------------------------------
# Time-series aggregation
# ----------------------------------------------------------------------

def daily_series(entries: list, days: int = 30) -> List[Tuple[str, dict]]:
    """[(YYYY-MM-DD, {count, success, failed, bytes}), ...] for the last
    `days` days, including empty days so the x-axis is continuous."""
    today = datetime.now().date()
    buckets: Dict[str, dict] = OrderedDict()
    for offset in range(days - 1, -1, -1):
        key = (today - timedelta(days=offset)).isoformat()
        buckets[key] = {"count": 0, "success": 0, "failed": 0, "bytes": 0}

    for entry in entries:
        t = parse_time(entry)
        if t is None:
            continue
        key = t.date().isoformat()
        if key not in buckets:
            continue
        buckets[key]["count"] += 1
        if entry.get("success"):
            buckets[key]["success"] += 1
            buckets[key]["bytes"] += _number(entry.get("size"))
        else:
            buckets[key]["failed"] += 1
    return list(buckets.items())


def weekly_series(entries: list, weeks: int = 12) -> List[Tuple[str, dict]]:
    """Weekly buckets, ISO week starting Monday. Key is the ISO date of
    the Monday that starts each week."""
    today = datetime.now().date()
    this_monday = today - timedelta(days=today.weekday())
    buckets: Dict[str, dict] = OrderedDict()
    for offset in range(weeks - 1, -1, -1):
        monday = this_monday - timedelta(weeks=offset)
        buckets[monday.isoformat()] = {"count": 0, "success": 0, "failed": 0, "bytes": 0}

    for entry in entries:
        t = parse_time(entry)
        if t is None:
            continue
        d = t.date()
        monday = d - timedelta(days=d.weekday())
        key = monday.isoformat()
        if key not in buckets:
            continue
        buckets[key]["count"] += 1
        if entry.get("success"):
            buckets[key]["success"] += 1
            buckets[key]["bytes"] += _number(entry.get("size"))
        else:
            buckets[key]["failed"] += 1
    return list(buckets.items())


def monthly_series(entries: list, months: int = 12) -> List[Tuple[str, dict]]:
    """Monthly buckets, key is "YYYY-MM"."""
    today = datetime.now().date()
    buckets: Dict[str, dict] = OrderedDict()
    for offset in range(months - 1, -1, -1):
        m = today.month - offset
        y = today.year
        while m <= 0:
            m += 12
            y -= 1
        buckets[f"{y:04d}-{m:02d}"] = {"count": 0, "success": 0, "failed": 0, "bytes": 0}

    for entry in entries:
        t = parse_time(entry)
        if t is None:
            continue
        key = f"{t.year:04d}-{t.month:02d}"
        if key not in buckets:
            continue
        buckets[key]["count"] += 1
        if entry.get("success"):
            buckets[key]["success"] += 1
            buckets[key]["bytes"] += _number(entry.get("size"))
        else:
            buckets[key]["failed"] += 1
    return list(buckets.items())


def _months_covered(entries: list) -> int:
    """Number of calendar months spanned by the entries, inclusive.
    Falls back to 12 for an empty or unparseable history, and caps at
    120 (10 years) so a single ancient row doesn't force the chart to
    render hundreds of empty buckets."""
    times = [t for t in (parse_time(e) for e in entries) if t]
    if not times:
        return 12
    earliest = min(times).date()
    latest = max(times).date()
    months = (latest.year - earliest.year) * 12 + (latest.month - earliest.month) + 1
    return max(1, min(months, 120))


def auto_series(entries: list, days: Optional[int]) -> Tuple[str, List[Tuple[str, dict]]]:
    """Pick a granularity appropriate for the range and return
    (granularity_name, series).

    The bucket count has to cover the requested range, not approximate
    it. The previous implementation used `days // 7` for weeks and
    `days // 30` for months, which under-covered both: "Last 90 days"
    got 12 weeks (84 days) and the chart ended 6 days short of the KPIs
    next to it. Because the series is built oldest-first, the missing
    days were the most recent ones - the right edge of the chart was
    chopped off, which looked like a rendering bug. `math.ceil`
    guarantees the last bucket extends at least to "now".

    "All time" was worse: it always charted the last 24 months
    regardless of how far back the user's history went, so a user with
    five years of downloads saw a two-year chart next to five-year
    KPIs."""
    if days is None:
        return "month", monthly_series(entries, months=_months_covered(entries))
    if days <= 31:
        return "day", daily_series(entries, days=days)
    if days <= 120:
        return "week", weekly_series(entries, weeks=max(4, math.ceil(days / 7)))
    return "month", monthly_series(entries, months=max(4, math.ceil(days / 30)))


# ----------------------------------------------------------------------
# Categorical aggregation
# ----------------------------------------------------------------------

def by_website(entries: list, limit: Optional[int] = None) -> List[Tuple[str, int]]:
    """[(website, count), ...] sorted by count descending. limit=None
    returns every website; a limit returns the top-N."""
    counts: Dict[str, int] = defaultdict(int)
    for entry in entries:
        site = entry.get("website") or "Unknown"
        counts[site] += 1
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return ordered[:limit] if limit is not None else ordered


def by_format(entries: list, limit: Optional[int] = None) -> List[Tuple[str, int]]:
    """Successful downloads grouped by their reported format, sorted by
    count descending."""
    counts: Dict[str, int] = defaultdict(int)
    for entry in entries:
        if not entry.get("success"):
            continue
        fmt = entry.get("format") or "Unknown"
        counts[fmt] += 1
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return ordered[:limit] if limit is not None else ordered


def by_website_bytes(entries: list, limit: int = 10) -> List[Tuple[str, float]]:
    """Same as by_website but aggregating file size instead of count,
    so the "where is my disk going" question has its own answer."""
    totals: Dict[str, float] = defaultdict(float)
    for entry in entries:
        if not entry.get("success"):
            continue
        site = entry.get("website") or "Unknown"
        totals[site] += _number(entry.get("size"))
    ordered = sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))
    return ordered[:limit]


def website_stats(entries: list, limit: int = 10) -> List[dict]:
    """Per-website rows carrying count, total bytes, average size, and
    average duration, so the Performance tab can rank sites by speed or
    by total data used. Sorted by count desc, then by name."""
    by_site: Dict[str, dict] = {}
    for entry in entries:
        site = entry.get("website") or "Unknown"
        row = by_site.setdefault(site, {"website": site, "count": 0,
                                        "bytes": 0, "duration": 0.0,
                                        "successful": 0})
        row["count"] += 1
        if entry.get("success"):
            row["successful"] += 1
            row["bytes"] += _number(entry.get("size"))
            row["duration"] += _number(entry.get("duration"))
    rows = list(by_site.values())
    for row in rows:
        row["avg_size"] = (row["bytes"] / row["successful"]) if row["successful"] else 0
        row["avg_duration"] = (row["duration"] / row["successful"]) if row["successful"] else 0
        row["avg_speed"] = (row["bytes"] / row["duration"]) if row["duration"] > 0 else 0
    rows.sort(key=lambda r: (-r["count"], r["website"]))
    return rows[:limit]


# ----------------------------------------------------------------------
# Small formatting helpers (kept here so analytics stays Qt-free)
# ----------------------------------------------------------------------

def nice_ceiling(value: float) -> float:
    """Round `value` up to a "nice" number for a chart y-axis: 1, 2, 5,
    or 10 multiplied by a power of ten. `nice_ceiling(0)` -> 1 so
    charts with all-zero data still show a valid axis."""
    if value <= 0:
        return 1.0
    exp = math.floor(math.log10(value))
    base = 10 ** exp
    for mult in (1, 2, 5, 10):
        if value <= mult * base:
            return float(mult * base)
    return float(10 * base)


def format_bytes_short(value: float) -> str:
    """'1.2 MB' / '3.4 GB' / '512 B' - compact form for axis ticks and
    KPI cards.

    Uses 1024-based (binary) units to match utils.format_size and
    utils.format_speed, so the same file reads the same number on its
    stats KPI card as on its queue card and its history row. The
    previous implementation used 1000-based units and its docstring
    claimed that matched "Windows and macOS" - Windows Explorer uses
    1024 and macOS Finder switched to 1000 in 10.6, so the docstring
    was wrong about Windows and the dashboard disagreed with the rest
    of the app.

    The 'KB'/'MB' labels are technically inaccurate for 1024-based
    values (those are KiB/MiB), but this is the label convention
    Windows Explorer uses, and switching to KiB/MiB would introduce a
    unit the user has to reconcile against every other app on their
    machine."""
    if value <= 0:
        return "0 B"
    units = ["B", "KB", "MB", "GB", "TB"]
    idx = 0
    v = float(value)
    while v >= 1024 and idx < len(units) - 1:
        v /= 1024.0
        idx += 1
    if idx == 0:
        return f"{int(v)} B"
    return f"{v:.1f} {units[idx]}"


def format_speed_short(bytes_per_sec: float) -> str:
    if bytes_per_sec <= 0:
        return "-"
    return format_bytes_short(bytes_per_sec) + "/s"


def format_duration_short(seconds: float) -> str:
    if seconds <= 0:
        return "-"
    s = int(seconds)
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m}m"
    if m:
        return f"{m}m {s}s"
    return f"{s}s"
