"""Keyboard shortcuts: the defaults, the person's changes, and conflict checking (no Qt, so it is easy to test).

Changes are stored in the ``shortcuts`` setting as ``{action id: "Ctrl+Shift+X"}`` and travel with exported settings.
A value of ``""`` means "no shortcut"."""

from __future__ import annotations

import re

# action id -> (label, default key). Order is the order shown in the editor.
ACTIONS: dict[str, tuple[str, str]] = {
    "url.focus": ("Focus the link box", "Ctrl+N"),
    "download.focus": ("Focus the Download button", "Ctrl+D"),
    "filter.focus": ("Focus this page's filter or search", "Ctrl+F"),
    "palette": ("Command palette", "Ctrl+K"),
    "dropzone": ("Show or hide the drop zone", "Ctrl+Shift+D"),
    "shortcuts": ("Keyboard shortcuts", "F1"),
    "deps.check": ("Check dependencies", "F5"),
    "go.download": ("Go to Add", "Ctrl+1"),
    "go.queue": ("Go to Downloads", "Ctrl+2"),
    "go.torrents": ("Go to Torrents", "Ctrl+3"),
    "go.history": ("Go to History", "Ctrl+4"),
    "go.tools": ("Go to Tools", "Ctrl+5"),
    "go.settings": ("Go to Settings", "Ctrl+6"),
    "go.feeds": ("Go to Feeds", "Ctrl+7"),
}

# Keys the app or the system already uses; they cannot be given to another action.
RESERVED: dict[str, str] = {
    "Escape": "Clear the filter, then the selection",
    "Ctrl+Q": "Quit",
    "Ctrl+O": "Import links",
    "Ctrl+S": "Export links",
    "Ctrl+C": "Copy",
    "Ctrl+V": "Paste",
    "Ctrl+X": "Cut",
    "Ctrl+A": "Select all",
    "Ctrl+Z": "Undo",
    "Delete": "Remove the selected queue items",
    "Space": "Pause or resume the selected queue item",
}

_PART = re.compile(r"^(?:Ctrl|Alt|Shift|Meta)$", re.I)
_NAMED = {
    "escape",
    "delete",
    "home",
    "end",
    "insert",
    "tab",
    "return",
    "enter",
    "space",
    "backspace",
    "up",
    "down",
    "left",
    "right",
    "pageup",
    "pagedown",
    "print",
    "pause",
}
_ORDER = {"ctrl": 0, "alt": 1, "shift": 2, "meta": 3}


def normalize(sequence: str) -> str:
    """Canonical text for a key sequence ("shift+ctrl+d" -> "Ctrl+Shift+D"); "" for empty or invalid input."""
    parts = [p.strip() for p in str(sequence or "").replace(" ", "").split("+") if p.strip()]
    if not parts:
        return ""
    *mods, key = parts
    if not key or _PART.match(key) or not all(_PART.match(m) for m in mods):
        return ""
    if not (len(key) == 1 or re.fullmatch(r"[Ff](?:[1-9]|1\d|2[0-4])", key) or key.lower() in _NAMED):
        return ""
    mods = sorted({m.capitalize() for m in mods}, key=lambda m: _ORDER[m.lower()])
    key = (
        key.upper()
        if len(key) == 1
        else (key[0].upper() + key[1:].lower() if not re.fullmatch(r"[Ff]\d{1,2}", key) else key.upper())
    )
    return "+".join([*mods, key])


def effective(overrides: dict | None) -> dict[str, str]:
    """Key for every action: the default unless the person changed it."""
    result = {action: normalize(default) for action, (_label, default) in ACTIONS.items()}
    for action, value in (overrides or {}).items():
        if action in result and isinstance(value, str):
            result[action] = normalize(value)
    return result


def find_conflict(bindings: dict[str, str], action: str, sequence: str) -> str | None:
    """Why `sequence` cannot be used for `action`: the name of what already uses it, or None when it is free."""
    key = normalize(sequence)
    if not key:
        return None
    for reserved, what in RESERVED.items():
        if normalize(reserved) == key:
            return what
    for other, bound in bindings.items():
        if other != action and bound == key:
            return ACTIONS[other][0]
    return None


def owner(bindings: dict[str, str], action: str, sequence: str) -> str | None:
    """The other action that currently uses `sequence`, if any (reserved keys have no owner)."""
    key = normalize(sequence)
    if not key:
        return None
    for other, bound in bindings.items():
        if other != action and bound == key:
            return other
    return None


def swap_if_possible(bindings: dict[str, str], action: str, sequence: str) -> str | None:
    """Give `action` the key `sequence`; when another action has it, that action gets `action`'s old key (a swap).
    Returns the other action's id when a swap happened. Refuses (returns None and changes nothing) if the key is
    reserved, or if the old key is empty or would itself clash."""
    key = normalize(sequence)
    other = owner(bindings, action, key)
    if other is None:
        return None
    for reserved in RESERVED:
        if normalize(reserved) == key:
            return None
    old = bindings[action]
    if not old:
        return None
    bindings[action], bindings[other] = key, old
    return other


def clean_overrides(raw) -> dict[str, str]:
    """Settings validation: keep only known actions, normalised, differing from the default, without conflicts."""
    if not isinstance(raw, dict):
        return {}
    bindings = effective(None)
    changes: dict[str, str] = {}
    for action in ACTIONS:
        if action not in raw or not isinstance(raw[action], str):
            continue
        key = normalize(raw[action]) if raw[action].strip() else ""
        if raw[action].strip() and not key:
            continue  # not a key sequence
        if key and find_conflict(bindings, action, key):
            continue  # would clash: ignore the saved value
        bindings[action] = key
        if key != normalize(ACTIONS[action][1]):
            changes[action] = key
    return changes
