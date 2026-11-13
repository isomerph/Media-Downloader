"""Qt-free access to the saved application settings, for the new interface.

Only a curated set of everyday settings is exposed; every change goes through
``core.persistence.validate_settings`` so invalid values fall back exactly as they do in the classic window.
"""
from typing import Any, Callable, Dict, List, Optional

# key, kind, group, label, extra (choices / range)
SPECS: List[Dict[str, Any]] = [
    {"key": "folder", "kind": "folder", "group": "Downloads", "label": "Save folder"},
    {"key": "max_concurrent_downloads", "kind": "int", "group": "Downloads", "label": "Downloads at once", "min": 1, "max": 10},
    {"key": "speed_limit", "kind": "enum", "group": "Downloads", "label": "Speed limit"},
    {"key": "container", "kind": "enum", "group": "Downloads", "label": "Video format"},
    {"key": "avoid_overwrite", "kind": "bool", "group": "Files", "label": "Never overwrite existing files"},
    {"key": "embed_metadata", "kind": "bool", "group": "Files", "label": "Embed title and artist"},
    {"key": "download_thumb", "kind": "bool", "group": "Files", "label": "Save thumbnail"},
    {"key": "download_subs", "kind": "bool", "group": "Files", "label": "Download subtitles"},
    {"key": "sub_lang", "kind": "text", "group": "Files", "label": "Subtitle languages"},
    {"key": "sponsorblock", "kind": "bool", "group": "Files", "label": "Remove sponsor segments"},
    {"key": "proxy", "kind": "text", "group": "Network", "label": "Proxy"},
]
_BY_KEY = {s["key"]: s for s in SPECS}


def _choices(key: str) -> List[str]:
    from core import constants
    return {"speed_limit": constants.SPEED_LIMIT_OPTIONS, "container": constants.CONTAINER_OPTIONS}.get(key, [])


class SettingsService:
    def __init__(self, load: Callable[[], dict], save: Callable[[dict], bool],
                 on_change: Optional[Callable[[dict], None]] = None):
        self._load, self._save, self._on_change = load, save, on_change
        self.settings: Dict[str, Any] = dict(load() or {})

    def specs(self) -> List[Dict[str, Any]]:
        out = []
        for s in SPECS:
            item = dict(s)
            if s["kind"] == "enum":
                item["choices"] = _choices(s["key"])
            out.append(item)
        return out

    def values(self) -> Dict[str, Any]:
        from core.persistence import validate_settings
        full = validate_settings(self.settings, base=self.settings)
        return {s["key"]: full.get(s["key"]) for s in SPECS}

    def set(self, key: str, value: Any) -> Dict[str, Any]:
        """Validate, save and apply one setting. Returns {"ok", "value", "error"}."""
        from core.persistence import validate_settings
        spec = _BY_KEY.get(key)
        if spec is None:
            return {"ok": False, "value": None, "error": "Unknown setting."}
        try:
            if spec["kind"] == "bool":
                value = bool(value)
            elif spec["kind"] == "int":
                value = int(value)
            else:
                value = str(value).strip()
        except (TypeError, ValueError):
            return {"ok": False, "value": self.values().get(key), "error": "Enter a valid number."}
        if spec["kind"] == "enum" and value not in _choices(key):
            return {"ok": False, "value": self.values().get(key), "error": "Not one of the available options."}
        candidate = dict(self.settings)
        candidate[key] = value
        validated = validate_settings(candidate, base=self.settings)
        effective = validated.get(key)
        merged = dict(self.settings)
        merged.update(validated)
        if not self._save(merged):
            return {"ok": False, "value": self.values().get(key), "error": "Could not save settings."}
        self.settings = merged
        if self._on_change:
            self._on_change(self.settings)
        return {"ok": True, "value": effective, "error": "" if effective == value else "Adjusted to the nearest allowed value."}
