"""Small, Qt-free helpers for reading numbers that may be junk.

Settings files, history rows, yt-dlp output, web pages and imported files can all hold a string where a number
is expected, NaN, infinity, a ten-thousand-digit integer, or a digit like "²" that ``str.isdigit()`` accepts
but ``int()`` rejects. Every one of those has crashed the app or drawn a wrong value at some point, so code that
reads such a value goes through these helpers instead of a bare ``int()``/``float()``.
"""
from __future__ import annotations

import math
from typing import Any, Optional


def finite_float(value: Any, default: float = 0.0) -> float:
    """float(value), or ``default`` for None, junk, NaN and infinity. A real 0 stays 0."""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return number if math.isfinite(number) else default


def clamp_pct(value: Any) -> float:
    """A progress figure limited to 0-100; junk, NaN and infinity count as 0."""
    return max(0.0, min(100.0, finite_float(value)))


def safe_int(value: Any, default: int = 0, minimum: Optional[int] = None, maximum: Optional[int] = None) -> int:
    """int(value) for ints, floats and digit strings; ``default`` for anything else. Optional limits are applied.

    A real 0 stays 0 (the old ``int(value or default)`` pattern turned it into ``default``).
    """
    if isinstance(value, bool):
        number = int(value)
    elif isinstance(value, int):
        number = value
    elif isinstance(value, float):
        number = int(value) if math.isfinite(value) else default
    elif isinstance(value, (str, bytes)):
        text = value.decode("ascii", "ignore") if isinstance(value, bytes) else value
        text = text.strip()
        try:
            number = int(text) if text.isascii() else default
        except ValueError:
            try:
                parsed = float(text) if text.isascii() else math.nan
                number = int(parsed) if math.isfinite(parsed) else default
            except (ValueError, OverflowError):
                number = default
    else:
        number = default
    if minimum is not None:
        number = max(minimum, number)
    if maximum is not None:
        number = min(maximum, number)
    return number


def non_negative_int(value: Any) -> int:
    """safe_int clamped at 0 (0 is the usual "unlimited" or "default" value)."""
    return safe_int(value, 0, minimum=0)


def ascii_digits(value: Any) -> bool:
    """True for non-empty text made only of the digits 0-9."""
    text = str(value)
    return text.isascii() and text.isdigit()
