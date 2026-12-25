"""Quarantine for a flaky test file (E13): open, owned, reasoned and with an expiry date.

A file listed in ``tests/quarantine.json`` still runs every time and its result is still printed. While its entry
has not expired, a failure of that file is reported as QUARANTINED instead of failing the run. Once the entry has
expired the failure counts again, and ``tests/test_quarantine_policy.py`` fails until the entry is removed or
renewed on purpose. No retries and no silent skips. Each entry:

    {"file": "test_x.py", "owner": "name", "reason": "why, with the ticket or log", "expires": "2027-01-31"}
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

PATH = Path(__file__).resolve().parent / "quarantine.json"
MAX_DAYS = 60  # an entry cannot be made for longer than this from today; renewing is a visible edit
FIELDS = ("file", "owner", "reason", "expires")


def load(path: Path = PATH) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []


def problems(entries: list[dict], today: dt.date, existing: set[str]) -> list[str]:
    """What is wrong with the list (empty when it is fine)."""
    found: list[str] = []
    seen: set[str] = set()
    for entry in entries:
        name = str(entry.get("file", "?"))
        missing = [f for f in FIELDS if not str(entry.get(f, "")).strip()]
        if missing:
            found.append(f"{name}: missing {', '.join(missing)}")
            continue
        if name in seen:
            found.append(f"{name}: listed twice")
        seen.add(name)
        if name not in existing:
            found.append(f"{name}: no such test file")
        try:
            expires = dt.date.fromisoformat(str(entry["expires"]))
        except ValueError:
            found.append(f"{name}: expires is not a date (YYYY-MM-DD)")
            continue
        if expires < today:
            found.append(f"{name}: expired on {expires}; fix the test and remove the entry")
        elif (expires - today).days > MAX_DAYS:
            found.append(f"{name}: expires more than {MAX_DAYS} days from now")
    return found


def active(entries: list[dict], name: str, today: dt.date) -> dict | None:
    """The entry that excuses a failure of ``name`` today, if any."""
    for entry in entries:
        if entry.get("file") == name:
            try:
                if dt.date.fromisoformat(str(entry.get("expires", ""))) >= today:
                    return entry
            except ValueError:
                return None
    return None


def report(entries: list[dict], today: dt.date) -> str:
    if not entries:
        return "Quarantine: none."
    lines = ["Quarantine (these files still run; a failure is reported, not hidden):"]
    for e in entries:
        state = "active" if active([e], str(e.get("file")), today) else "EXPIRED"
        lines.append(f"  {e.get('file')} [{state}] owner {e.get('owner')}, until {e.get('expires')}: {e.get('reason')}")
    return "\n".join(lines)
