"""Number, size, speed, duration and date formatting for display (split out of core.utils)."""

import locale
import math
import re
import threading


def format_upload_date(raw) -> str:
    if not raw or len(str(raw)) != 8:
        return "Unknown"
    raw = str(raw)
    return f"{raw[0:4]}-{raw[4:6]}-{raw[6:8]}"


def format_duration(seconds) -> str:
    if not seconds:
        return "Unknown"
    try:
        seconds = int(seconds)
    except (ValueError, TypeError, OverflowError):  # nan / inf / junk
        return "Unknown"
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def plural(count: int, one: str, other: str, *, few: str | None = None) -> str:
    """Pick a plural form in one place: ``plural(n, "{n} file", "{n} files").format(n=n)``.

    English has two forms. ``few`` is for languages with a third form; a translation catalogue can swap this
    function for one that follows the language's rules without touching any caller."""
    if count == 1:
        return one
    if few is not None and 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return few
    return other


def format_count(n) -> str:
    if n is None:
        return "Unknown"
    try:
        return f"{int(n):,}"
    except (ValueError, TypeError, OverflowError):
        return str(n)


_locale_lock = threading.Lock()


_locale_ready = False


def _ensure_user_locale() -> None:
    """Bind the C runtime's locale to the user's environment once.
    Caller must hold _locale_lock."""
    global _locale_ready
    if _locale_ready:
        return
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass
    _locale_ready = True


def _locale_number(value: int) -> str:
    with _locale_lock:
        _ensure_user_locale()
        try:
            return locale.format_string("%d", value, grouping=True)
        except (TypeError, ValueError, locale.Error):
            return f"{value:,}"


def _locale_short_date(dt) -> str:
    with _locale_lock:
        _ensure_user_locale()
        try:
            fmt = locale.nl_langinfo(locale.D_L_FMT)  # type: ignore[attr-defined]
            return dt.strftime(fmt)
        except (AttributeError, ValueError, locale.Error):
            return dt.strftime("%Y-%m-%d")


def format_count_localized(n) -> str:
    """Locale-aware integer formatting.

    "1,234" in en_US, "1.234" in de_DE, "١٬٢٣٤" in ar_SA. Falls back
    to format_count's English output when QLocale is unavailable, so
    call sites that need locale-awareness can use this unconditionally
    without an is-Qt-present branch."""
    if n is None:
        return "Unknown"
    try:
        value = int(n)
    except (ValueError, TypeError, OverflowError):
        return str(n)
    return _locale_number(value)


def format_timestamp_localized(stamp, with_time: bool = False) -> str:
    """A Unix time as the person's own short date (and, if asked, the time of day), for showing on screen.
    Empty for 0, ``None`` or a value that is not a time. Stored values keep their fixed formats."""
    from datetime import datetime

    try:
        value = float(stamp)
        if value <= 0:
            return ""
        dt = datetime.fromtimestamp(value)
    except (TypeError, ValueError, OverflowError, OSError):
        return ""
    text = _locale_short_date(dt)
    return f"{text} {dt.strftime('%H:%M')}" if with_time else text


def format_date_localized(raw) -> str:
    """Locale-aware display of a stored date string.

    Accepts the formats the app itself writes:
        "%Y-%m-%d %H:%M"   (history entry "date")
        "%Y-%m-%d %H:%M:%S"
        "%Y-%m-%d"
    Anything else (empty, unrecognised) returns the input unchanged
    so a hand-edited file doesn't crash the display layer."""
    if not raw:
        return "Unknown"
    text = str(raw).strip()
    if not text:
        return "Unknown"
    from datetime import datetime

    dt = None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(text, fmt)
            break
        except ValueError:
            continue
    if dt is None:
        return text
    return _locale_short_date(dt)


def format_speed(bytes_per_sec) -> str:
    if not bytes_per_sec:
        return "-"
    val = float(bytes_per_sec)
    for unit in ("B/s", "KB/s", "MB/s", "GB/s"):
        if val < 1024:
            return f"{val:.1f} {unit}"
        val /= 1024
    return f"{val:.1f} TB/s"


# Multiplier per suffix for parse_speed. Binary units (1024-based) to
# match format_speed above and SPEED_LIMIT_MAP in constants - using
# decimal units here would make a "1M" custom limit 976 KB/s instead
# of 1 MB/s and disagree with every other size in the app.
_SPEED_UNIT_MULTIPLIERS = {
    "": 1024,  # bare number = KB/s (matches the old field's behaviour)
    "B": 1,
    "K": 1024,
    "KB": 1024,
    "KIB": 1024,
    "M": 1024**2,
    "MB": 1024**2,
    "MIB": 1024**2,
    "G": 1024**3,
    "GB": 1024**3,
    "GIB": 1024**3,
    "T": 1024**4,
    "TB": 1024**4,
    "TIB": 1024**4,
}


# Number, optional unit letters, optional "/s" or "/sec". The slash
# suffix is accepted so a user who pastes "1.5 M/s" (with a space, or
# copying from a speedtest result) isn't silently rejected.
_SPEED_RE = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*([a-zA-Z]*)\s*(?:/\s*s(?:ec)?)?\s*$")


def parse_speed(text: str) -> int | None:
    """Parse a user-entered speed-limit string into bytes/sec.

    Accepts:
      "500"      -> 512000    (bare number = KB/s, matching the field's
                               documented default unit)
      "500K"     -> 512000
      "500KB"    -> 512000
      "1.5M"     -> 1572864   (the reported bug: this used to be
                               rejected as unparseable)
      "1,5M"     -> 1572864   (comma as decimal separator)
      "2G"       -> 2147483648
      "512B"     -> 512       (explicit bytes, for very small caps)
      "1.5 M/s"  -> 1572864   (whitespace and trailing "/s" tolerated)
      ""         -> None      (empty = no custom value)
      "banana"   -> None

    Returns None for empty input, unparseable text, zero, or a negative
    value. Callers uniformly treat None as "no rate limit", which means
    an invalid custom value degrades to unlimited rather than crashing
    the download - the widget shows a red border to make the problem
    visible (queue_widget._on_custom_speed_changed).

    Binary (1024-based) multipliers, not decimal: a "1M" limit must
    mean the same thing here as it does in format_speed and in
    SPEED_LIMIT_MAP's "1 MB/s" entry, or a user comparing the two
    would see numbers that don't quite line up."""
    if not isinstance(text, str):
        return None
    match = _SPEED_RE.match(text)
    if match is None:
        return None
    number_text = match.group(1).replace(",", ".")
    try:
        number = float(number_text)
    except ValueError:
        return None
    if number <= 0 or not math.isfinite(number):
        return None
    unit = match.group(2).upper()
    # Bare number has no unit; "" is in the map as the KB/s default.
    multiplier = _SPEED_UNIT_MULTIPLIERS.get(unit)
    if multiplier is None:
        return None
    return int(number * multiplier)


def format_eta(seconds) -> str:
    if seconds is None:
        return "-"
    try:
        seconds = max(0, int(seconds))
    except (ValueError, TypeError, OverflowError):
        return "-"
    m, s = divmod(seconds, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def format_size(size) -> str:
    if not size:
        return "Unknown"
    try:
        size = float(size)
    except (TypeError, ValueError, OverflowError):
        return "Unknown"
    if not math.isfinite(size) or size < 0:
        return "Unknown"
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def format_bytes_progress(downloaded, total) -> str:
    """'384.0 MB / 465.0 MB' for an in-flight download; just the
    downloaded amount when the total isn't known (live/unsized streams);
    empty string before any bytes have arrived."""
    if not downloaded:
        return ""
    if total:
        return f"{format_size(downloaded)} / {format_size(total)}"
    return format_size(downloaded)


def parse_language_list(text: str) -> list:
    """'en, es;fr' -> ['en', 'es', 'fr']. Splits on commas, semicolons
    and whitespace, drops blanks and repeats (keeping first-seen order).
    yt-dlp's own patterns ('en.*', '-live_chat') pass through untouched
    since they contain none of those separators."""
    seen = []
    for part in re.split(r"[,;\s]+", text or ""):
        if part and part not in seen:
            seen.append(part)
    return seen


def format_language_list(codes) -> str:
    return ",".join(codes)
