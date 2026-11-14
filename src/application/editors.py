"""Qt-free editor dialogs.

Each classic management dialog (bandwidth schedule, URL rules, cookie profiles, ...) is described here as an
``Editor``: ``open()`` returns a JSON-able schema + data, ``save(data)`` validates with the same rules and messages
as the widget dialog and persists. One generic QML dialog (``EditorDialog.qml``) renders any of them.

Pane kinds
  records    list of records, each with ``fields``; add / remove / reorder; ``title_key`` names the record
  text       one multi-line string
  checklist  tick any of ``items`` (+ optional free text for extra codes), with a filter box
  pick       choose one item from ``items``
"""
from __future__ import annotations

import re
import time
import uuid
from typing import Any, Callable, Dict, List, Optional


def _f(key, kind, label, **extra):
    d = {"key": key, "kind": kind, "label": label}
    d.update(extra)
    return d


class Editor:
    name = ""
    title = ""
    intro = ""
    save_text = "Save"

    def panes(self) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def open(self) -> Dict[str, Any]:
        return {"name": self.name, "title": self.title, "intro": self.intro, "saveText": self.save_text,
                "panes": self.panes()}

    def save(self, data: Dict[str, Any]) -> Dict[str, Any]:
        raise NotImplementedError

    @staticmethod
    def ok(**kw) -> Dict[str, Any]:
        return dict(ok=True, error="", **kw)

    @staticmethod
    def fail(msg: str) -> Dict[str, Any]:
        return {"ok": False, "error": msg}


# --------------------------------------------------------------------------------------------------
class BandwidthEditor(Editor):
    name = "bandwidth"
    title = "Bandwidth schedule"
    intro = ("A schedule or per-site change takes effect on the next download that starts; a running download "
             "keeps the limit it began with.")

    def __init__(self, settings_get: Callable[[str, Any], Any], settings_set: Callable[[str, Any], bool]):
        self._get, self._set = settings_get, settings_set

    def panes(self):
        schedules = [dict(s) for s in (self._get("bandwidth_schedules", []) or []) if isinstance(s, dict)]
        limits = dict(self._get("per_site_speed_limits", {}) or {})
        delays = dict(self._get("per_site_request_delay_ms", {}) or {})
        hosts = sorted(set(limits) | set(delays))
        return [
            {"id": "schedule", "title": "Time-based", "kind": "records",
             "intro": "Throttle downloads to a different speed limit during specific time ranges. The first matching "
                      "range wins. A range whose end is earlier than its start wraps midnight (22:00 to 06:00 covers "
                      "10pm through 6am). Leave the list empty to always use the manual speed limit.",
             "addLabel": "Add rule", "titleKey": "start",
             "fields": [_f("start", "text", "Start (HH:MM)", placeholder="22:00"),
                        _f("end", "text", "End (HH:MM)", placeholder="06:00"),
                        _f("limit_kbps", "text", "Limit (KB/s, 0 = unlimited)", placeholder="500")],
             "new": {"start": "22:00", "end": "06:00", "limit_kbps": "500"},
             "records": [{"start": s.get("start", ""), "end": s.get("end", ""),
                          "limit_kbps": str(s.get("limit_kbps", 0))} for s in schedules]},
            {"id": "sites", "title": "Per-site", "kind": "records",
             "intro": "Override the speed limit and/or per-request delay for specific hosts. More specific hostnames "
                      "win (music.youtube.com beats youtube.com). Speed limit: blank = use the schedule or manual "
                      "limit, 0 = unlimited for this host. Request delay: blank = use the global pacing, a number = "
                      "milliseconds between requests to this host.",
             "addLabel": "Add host", "titleKey": "host",
             "fields": [_f("host", "text", "Hostname", placeholder="youtube.com"),
                        _f("limit", "text", "Speed limit (KB/s)", placeholder="blank = inherit"),
                        _f("delay", "text", "Request delay (ms)", placeholder="blank = global")],
             "new": {"host": "", "limit": "", "delay": ""},
             "records": [{"host": h, "limit": "" if limits.get(h) is None else str(limits[h]),
                          "delay": "" if delays.get(h) is None else str(delays[h])} for h in hosts]},
        ]

    def save(self, data):
        from core.bandwidth_schedule import _HHMM_RE
        schedules = []
        for n, row in enumerate(data.get("schedule", []), 1):
            start, end = str(row.get("start", "")).strip(), str(row.get("end", "")).strip()
            if not _HHMM_RE.match(start) or not _HHMM_RE.match(end):
                return self.fail(f"Time-based row {n}: times must be HH:MM (24-hour).")
            try:
                kbps = int(str(row.get("limit_kbps", "0")).strip() or "0")
            except ValueError:
                return self.fail(f"Time-based row {n}: limit must be a whole number.")
            if kbps < 0:
                return self.fail(f"Time-based row {n}: limit must be zero or greater.")
            schedules.append({"start": start, "end": end, "limit_kbps": kbps})
        limits, delays = {}, {}
        for n, row in enumerate(data.get("sites", []), 1):
            host = str(row.get("host", "")).strip().lower().removeprefix("www.").rstrip(".")
            if not host:
                continue
            text = str(row.get("limit", "")).strip()
            if text:
                try:
                    kbps = int(text)
                except ValueError:
                    return self.fail(f"Per-site row {n}: speed limit must be a whole number (or blank to inherit).")
                if kbps < 0:
                    return self.fail(f"Per-site row {n}: speed limit must be zero or greater.")
                limits[host] = kbps
            text = str(row.get("delay", "")).strip()
            if text:
                try:
                    ms = int(text)
                except ValueError:
                    return self.fail(f"Per-site row {n}: request delay must be a whole number of milliseconds "
                                     "(or blank to use the global pacing).")
                if ms < 0:
                    return self.fail(f"Per-site row {n}: request delay must be zero or greater.")
                delays[host] = ms
        if not (self._set("bandwidth_schedules", schedules) and self._set("per_site_speed_limits", limits)
                and self._set("per_site_request_delay_ms", delays)):
            return self.fail("Could not save the schedule.")
        return self.ok()


# --------------------------------------------------------------------------------------------------
class UrlRulesEditor(Editor):
    name = "url_rules"
    title = "URL allowlist and blocklist"
    intro = "Use one host per line. Subdomains match automatically; the blocklist always takes precedence."
    save_text = "Save rules"

    def panes(self):
        from core.persistence import load_url_rules
        rules = load_url_rules()
        return [{"id": "allowlist", "title": "Allowlist", "kind": "text", "placeholder": "example.com\nvideo.example.org",
                 "value": "\n".join(rules.get("allowlist", []))},
                {"id": "blocklist", "title": "Blocklist", "kind": "text", "placeholder": "spam.example\n*.blocked.test",
                 "value": "\n".join(rules.get("blocklist", []))}]

    @staticmethod
    def _hosts(text: str) -> List[str]:
        from core.utils import normalize_host_rule
        out: List[str] = []
        for line in str(text or "").splitlines():
            host = normalize_host_rule(line)
            if host and host not in out:
                out.append(host)
        return out

    def save(self, data):
        from core.persistence import save_url_rules
        rules = {"allowlist": self._hosts(data.get("allowlist")), "blocklist": self._hosts(data.get("blocklist"))}
        return self.ok() if save_url_rules(rules) else self.fail("Could not save URL rules.")


class IgnoredLinksEditor(Editor):
    name = "ignored_links"
    title = "Ignored links"
    intro = ("Links here are never auto-added by clipboard watching or the watch folder. You can still paste them in "
             "manually at any time. Delete a line to stop ignoring that link.")

    def panes(self):
        from core.persistence import load_ignored_urls
        return [{"id": "urls", "title": "Links", "kind": "text", "placeholder": "Nothing is ignored.",
                 "value": "\n".join(load_ignored_urls())}]

    def save(self, data):
        from core.persistence import save_ignored_urls
        urls: List[str] = []
        for line in str(data.get("urls", "")).splitlines():
            line = line.strip()
            if line and line not in urls:
                urls.append(line)
        return self.ok() if save_ignored_urls(urls) else self.fail("Could not save the ignored links.")


class SubtitleLanguagesEditor(Editor):
    name = "subtitle_languages"
    title = "Subtitle languages"
    intro = "Tick every language you want subtitles for. Add rarer codes in the box below."

    def __init__(self, get: Callable[[], str], set_: Callable[[str], Any]):
        self._get, self._set = get, set_

    def panes(self):
        from core.constants import COMMON_LANGUAGES, LANGUAGE_NAMES
        from core.utils import parse_language_list
        selected = parse_language_list(self._get())
        return [{"id": "langs", "title": "Languages", "kind": "checklist",
                 "items": [{"value": c, "label": f"{LANGUAGE_NAMES.get(c, c)}  ({c})"} for c in COMMON_LANGUAGES],
                 "selected": [c for c in selected if c in COMMON_LANGUAGES],
                 "extraLabel": "Other language codes", "extra": ",".join(c for c in selected if c not in COMMON_LANGUAGES)}]

    def save(self, data):
        from core.constants import COMMON_LANGUAGES
        from core.utils import parse_language_list
        chosen = [c for c in COMMON_LANGUAGES if c in (data.get("langs", {}).get("selected") or [])]
        for code in parse_language_list(data.get("langs", {}).get("extra", "")):
            if code not in chosen:
                chosen.append(code)
        self._set(",".join(chosen))
        return self.ok()


class SiteProfilesEditor(Editor):
    name = "site_profiles"
    title = "Site profiles"
    intro = ("When a link from one of these hosts is queued, its profile's settings are applied to that download. "
             "Hostnames match subdomains automatically.")

    def _choices(self):
        from core.constants import BUILTIN_DOWNLOAD_PROFILES
        from core.persistence import load_download_profiles
        out = [{"value": f"builtin:{pid}", "label": f"{p['name']} (built-in)"} for pid, p in BUILTIN_DOWNLOAD_PROFILES.items()]
        out += [{"value": p["id"], "label": p["name"]} for p in load_download_profiles()]
        return out

    def panes(self):
        from core.site_profiles import load_site_profiles
        choices = self._choices()
        first = choices[0]["value"] if choices else ""
        return [{"id": "sites", "title": "Sites", "kind": "records", "addLabel": "Add site", "titleKey": "host",
                 "fields": [_f("host", "text", "Hostname", placeholder="youtube.com"),
                            _f("profile", "enum", "Profile", choices=choices)],
                 "new": {"host": "", "profile": first},
                 "records": [{"host": h, "profile": p} for h, p in sorted(load_site_profiles().items())]}]

    def save(self, data):
        from core.site_profiles import save_site_profiles
        out: Dict[str, str] = {}
        for row in data.get("sites", []):
            host = str(row.get("host", "")).strip().lower().removeprefix("www.").rstrip(".")
            if host and row.get("profile"):
                out[host] = str(row["profile"])
        return self.ok() if save_site_profiles(out) else self.fail("Could not save site profiles.")


class CookieProfilesEditor(Editor):
    name = "cookie_profiles"
    title = "Cookie profiles"
    intro = ("Save cookies for different sites or accounts so you can switch between them instead of re-picking a "
             "file or browser each time.")

    def panes(self):
        from core.constants import COOKIE_PROFILE_SOURCE_OPTIONS
        from core.persistence import load_cookie_profiles
        from core.utils import cookie_profile_expiry_info
        rows = []
        for p in load_cookie_profiles():
            info = cookie_profile_expiry_info(p)
            note = ""
            if info:
                day = time.strftime("%Y-%m-%d", time.localtime(info["earliest_expiry"]))
                note = f"expired {day}" if info["expired"] else f"expires {day}"
            rows.append({"id": p.get("id", ""), "name": p.get("name", ""), "source": p.get("source", "Cookies file..."),
                         "file_path": p.get("file_path", ""), "browser_profile": p.get("browser_profile", ""),
                         "_note": note, "_warn": bool(info and info["expired"])})
        return [{"id": "profiles", "title": "Profiles", "kind": "records", "addLabel": "Add profile", "titleKey": "name",
                 "duplicate": True,
                 "fields": [_f("name", "text", "Name"),
                            _f("source", "enum", "Source", choices=[{"value": s, "label": s} for s in COOKIE_PROFILE_SOURCE_OPTIONS]),
                            _f("file_path", "file", "Cookies file", show_if={"key": "source", "value": "Cookies file..."}),
                            _f("browser_profile", "text", "Browser profile", placeholder="Default profile (leave blank)",
                               show_if={"key": "source", "not": "Cookies file..."})],
                 "new": {"id": "", "name": "", "source": "Cookies file...", "file_path": "", "browser_profile": ""},
                 "records": rows}]

    def save(self, data):
        from core.constants import BROWSER_LOGIN_COOKIES_DIR, COOKIE_PROFILE_BROWSER_MAP
        from core.persistence import load_cookie_profiles, save_cookie_profiles
        old = {p.get("id"): p for p in load_cookie_profiles()}
        out: List[dict] = []
        for row in data.get("profiles", []):
            name = str(row.get("name", "")).strip()
            if not name:
                return self.fail("Give this cookie profile a name.")
            source = row.get("source") or "Cookies file..."
            prof = dict(old.get(row.get("id"), {}))
            prof.update(id=row.get("id") or uuid.uuid4().hex[:12], name=name, source=source)
            if source == "Cookies file...":
                path = str(row.get("file_path", "")).strip()
                if not path:
                    return self.fail("Pick a cookies file for this profile.")
                prof.update(file_path=path)
                prof.pop("browser", None)
                prof.pop("browser_profile", None)
            else:
                prof.update(browser=COOKIE_PROFILE_BROWSER_MAP.get(source), browser_profile=str(row.get("browser_profile", "")).strip())
                prof.pop("file_path", None)
            out.append(prof)
        # Delete cookie files this app created for profiles that were removed (never the user's own files).
        kept = {p["id"] for p in out}
        for pid, prof in old.items():
            if pid in kept or prof.get("source") != "Cookies file...":
                continue
            path = prof.get("file_path") or ""
            try:
                from pathlib import Path
                resolved = Path(path).resolve()
                if path and BROWSER_LOGIN_COOKIES_DIR.resolve() in resolved.parents and resolved.is_file():
                    resolved.unlink()
            except OSError:
                pass
        return self.ok() if save_cookie_profiles(out) else self.fail("Could not save cookie profiles.")


class DownloadProfilesEditor(Editor):
    name = "download_profiles"
    title = "Download profiles"
    intro = "Rename or remove saved download profiles."

    def panes(self):
        from core.persistence import load_download_profiles
        return [{"id": "profiles", "title": "Profiles", "kind": "records", "titleKey": "name", "noAdd": True,
                 "fields": [_f("name", "text", "Name")], "records": [{"id": p["id"], "name": p["name"]} for p in load_download_profiles()]}]

    def save(self, data):
        from core.persistence import load_download_profiles, save_download_profiles
        by_id = {p["id"]: p for p in load_download_profiles()}
        out = []
        for row in data.get("profiles", []):
            prof = by_id.get(row.get("id"))
            name = str(row.get("name", "")).strip()
            if prof is not None and name:
                prof = dict(prof)
                prof["name"] = name
                out.append(prof)
        return self.ok() if save_download_profiles(out) else self.fail("Could not save profiles.")


class PostRulesEditor(Editor):
    name = "post_rules"
    title = "After-download rules"
    intro = ("When a download finishes, matching rules run top to bottom on the file. Nothing is overwritten; the "
             "original is only removed after the new file is made, and only if \"Keep original\" is off.")

    def __init__(self, get: Callable[[], list], set_: Callable[[list], Any]):
        self._get, self._set = get, set_

    def panes(self):
        from core.post_rules import AUDIO_FORMATS, CONTAINERS, MAX_RULES, default_rule, normalize_rules
        return [{"id": "rules", "title": "Rules", "kind": "records", "titleKey": "name", "reorder": True, "toggleKey": "enabled",
                 "max": MAX_RULES, "addLabel": "Add rule",
                 "fields": [
                     _f("name", "text", "Name"),
                     _f("kind", "enum", "Applies to", choices=[{"value": "audio", "label": "Audio files"}, {"value": "video", "label": "Video files"}, {"value": "any", "label": "Audio or video"}]),
                     _f("sites", "text", "Sites", placeholder="any site; or e.g. youtube, vimeo"),
                     _f("extensions", "text", "Extensions", placeholder="any; or e.g. webm, m4a"),
                     _f("min_mb", "int", "At least (MB, 0 = any size)", min=0, max=1000000),
                     _f("action", "enum", "Then", choices=[{"value": "convert_audio", "label": "Convert audio"}, {"value": "remux", "label": "Change container (no re-encode)"}, {"value": "move", "label": "Move to folder"}]),
                     _f("audio_format", "enum", "Convert to", choices=[{"value": k, "label": k.upper()} for k in AUDIO_FORMATS], show_if={"key": "action", "value": "convert_audio"}),
                     _f("bitrate_kbps", "int", "Bitrate (kbps)", min=32, max=320, step=32, show_if={"key": "action", "value": "convert_audio"}),
                     _f("container", "enum", "Container", choices=[{"value": k, "label": k.upper()} for k in CONTAINERS], show_if={"key": "action", "value": "remux"}),
                     _f("dest_folder", "folder", "Folder", show_if={"key": "action", "value": "move"}),
                     _f("keep_original", "bool", "Keep the original file")],
                 "new": default_rule(), "records": normalize_rules(self._get() or [])}]

    def save(self, data):
        from core.post_rules import normalize_rules
        self._set(normalize_rules(data.get("rules", [])))
        return self.ok()


class EditorRegistry:
    def __init__(self):
        self._editors: Dict[str, Editor] = {}

    def add(self, editor: Editor) -> None:
        self._editors[editor.name] = editor

    def names(self) -> List[str]:
        return sorted(self._editors)

    def get(self, name: str) -> Optional[Editor]:
        return self._editors.get(name)
