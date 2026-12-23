"""Failures the app deliberately swallows (a settings read, a best-effort cleanup, a UI callback) are counted here
instead of vanishing, so repeated hidden errors show up in the support bundle and in the debug log.

Use ``note()`` inside an ``except`` block where the program must go on::

    try:
        callback()
    except Exception:  # noqa: BLE001 - a callback must never stop the worker
        suppressed.note()

Messages are redacted (links, user-folder names, credentials) before they are stored, and the store is bounded.
"""

from __future__ import annotations

import logging
import sys
import threading

LOG = logging.getLogger(__name__)

MAX_PLACES = 200  # distinct places kept; later new places are ignored (existing ones keep counting)
MAX_MESSAGE = 200  # characters kept of the last message

_lock = threading.Lock()
_places: dict[str, tuple[int, str]] = {}


def _clean(exc: BaseException) -> str:
    text = f"{type(exc).__name__}: {exc}"
    try:
        from core.system.diagnostics_bundle import redact_log_text

        text = redact_log_text(text)
    except Exception:  # noqa: BLE001 - the redactor must never be the reason a message is lost; fall back to the type
        text = f"{type(exc).__name__}: <message withheld>"
    text = " ".join(text.split())
    return text if len(text) <= MAX_MESSAGE else text[: MAX_MESSAGE - 1] + "…"


def record(where: str, exc: BaseException) -> None:
    """Count one swallowed failure at ``where`` (a short stable name such as ``"core.net.ftp:close"``)."""
    message = _clean(exc)
    with _lock:
        known = _places.get(where)
        if known is None and len(_places) >= MAX_PLACES:
            return
        _places[where] = ((known[0] if known else 0) + 1, message)
    LOG.debug("suppressed at %s: %s", where, message)


def note(where: str | None = None) -> None:
    """Record the exception being handled right now. ``where`` defaults to ``module:function`` of the caller."""
    exc = sys.exc_info()[1]
    if exc is None:
        return
    if where is None:
        frame = sys._getframe(1)
        where = f"{frame.f_globals.get('__name__', '?')}:{frame.f_code.co_name}"
    record(where, exc)


def summary() -> list[tuple[str, int, str]]:
    """``(where, count, last message)`` for every place, most frequent first."""
    with _lock:
        rows = [(where, count, message) for where, (count, message) in _places.items()]
    return sorted(rows, key=lambda row: (-row[1], row[0]))


def summary_text() -> str:
    rows = summary()
    if not rows:
        return "No suppressed errors recorded.\n"
    return "".join(f"{count:>6}  {where}  {message}\n" for where, count, message in rows)


def reset() -> None:
    with _lock:
        _places.clear()
