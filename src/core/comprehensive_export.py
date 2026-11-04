"""
Phase 7 item 13: export/import the complete user state.

The "Export Settings" path already exists but only covers settings and
the options panel. This module extends that to everything the app
persists as user state:

    * settings (scrubbed of credentials - see scrub_settings_for_export)
    * download profiles
    * cookie profiles (file paths stripped - they point into the
      exporter's home directory and are useless to the recipient)
    * URL allow/block rules
    * site profiles (hostname -> download profile id)
    * ignored URLs

Format:

    {
        "schema_version": 1,
        "generated_at": "YYYY-MM-DD HH:MM:SS",
        "app_version": "0.1.0",
        "settings": {...},
        "download_profiles": [...],
        "cookie_profiles": [...],   # file_path fields removed
        "url_rules": {"allowlist": [...], "blocklist": [...]},
        "site_profiles": {...},
        "ignored_urls": [...],
    }

The file is designed to be safe to email or commit to a repository.
Every credential-bearing field has already been scrubbed by the time
it lands in `settings`; the cookie profile paths are stripped.
"""

import json
import os
import time
from typing import Optional, Tuple

from core.constants import __version__
from core.persistence import (
    load_download_profiles, load_cookie_profiles, load_ignored_urls,
    load_url_rules, scrub_settings_for_export,
)


EXPORT_SCHEMA_VERSION = 1


def _redact_cookie_profiles(profiles: list) -> list:
    """Strip the file_path from each cookie profile.

    A cookie profile's file_path is an absolute path under the
    exporter's home directory; on the recipient's machine it points
    nowhere useful, and on a shared systems the path itself may be
    sensitive (e.g. "/home/alice/.secrets/...").

    Everything else - name, source, browser, browser_profile - is
    preserved so the recipient can re-point the profile at their own
    cookie source without retyping the rest.
    """
    out = []
    for profile in profiles or []:
        if not isinstance(profile, dict):
            continue
        clean = dict(profile)
        clean.pop("file_path", None)
        out.append(clean)
    return out


def _scrub_download_profiles(profiles: list) -> list:
    """BUG-49: profiles hold full settings dicts (proxy, webhook, cookie
    file, post-download command, raw yt-dlp flags, folders). They get the
    same scrubbing as the main settings before leaving the machine."""
    out = []
    for profile in profiles or []:
        if not isinstance(profile, dict):
            continue
        clean = dict(profile)
        if isinstance(clean.get("settings"), dict):
            clean["settings"] = scrub_settings_for_export(clean["settings"])
        out.append(clean)
    return out


def merge_download_profiles(existing: list, incoming: list) -> list:
    """BUG-50: merge imported profiles into the local ones by id.

    Local profiles that are not in the file are kept; a profile with the
    same id is replaced; new ones are added. Entries that don't normalise
    are skipped. An imported profile can never bring a post-download
    command with it (same rule as the settings import)."""
    from core.persistence import normalize_download_profile
    merged = [p for p in (existing or []) if isinstance(p, dict)]
    index = {p.get("id"): i for i, p in enumerate(merged)}
    for raw in incoming or []:
        profile = normalize_download_profile(raw)
        if profile is None:
            continue
        if isinstance(profile.get("settings"), dict):
            profile["settings"].pop("post_download_command", None)
        if profile["id"] in index:
            merged[index[profile["id"]]] = profile
        else:
            index[profile["id"]] = len(merged)
            merged.append(profile)
    return merged


def build_export_payload(settings: dict) -> dict:
    """Assemble the export dict from the current state."""
    return {
        "schema_version": EXPORT_SCHEMA_VERSION,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "app_version": __version__,
        "settings": scrub_settings_for_export(settings),
        "download_profiles": _scrub_download_profiles(load_download_profiles()),
        "cookie_profiles": _redact_cookie_profiles(load_cookie_profiles()),
        "url_rules": load_url_rules(),
        "site_profiles": _safe_load_site_profiles(),
        "ignored_urls": load_ignored_urls(),
    }


def _safe_load_site_profiles() -> dict:
    """Load site profiles defensively. Missing module (shouldn't
    happen), missing file, or JSON error all yield {} so an export
    never fails because of this one auxiliary store."""
    try:
        from core.site_profiles import load_site_profiles
        return load_site_profiles()
    except Exception:  # noqa: BLE001
        return {}


def export_all(settings: dict, path: str) -> Tuple[bool, str]:
    """Write the full export file. Returns (ok, message)."""
    payload = build_export_payload(settings)
    try:
        # Write to a temp file and replace, so a failed export can't leave
        # a half-written file at the chosen path.
        tmp_path = f"{path}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        os.replace(tmp_path, path)
    except (OSError, TypeError, ValueError) as e:
        return False, f"Could not write export file: {e}"
    return True, f"Exported to {path}"


def load_export_file(path: str) -> Tuple[bool, str, Optional[dict]]:
    """Read and validate an export file. Returns (ok, message, payload).

    Rejects files whose schema_version is missing or greater than this
    build understands - forward-compatibility beats silently
    misapplying a future format.

    Does NOT check the payload's contents beyond top-level shape;
    individual sections are normalized by the caller before applying,
    so a hand-edited or partial file doesn't crash the app.
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        return False, f"Could not read export file: {e}", None

    if not isinstance(raw, dict):
        return False, "Export file must be a JSON object.", None

    version = raw.get("schema_version")
    if not isinstance(version, int) or version > EXPORT_SCHEMA_VERSION:
        return False, (
            f"Export file has unsupported schema_version {version!r} "
            f"(this build understands up to {EXPORT_SCHEMA_VERSION})."
        ), None

    # Normalize shape so callers can assume presence.
    payload = {
        "settings": raw.get("settings") if isinstance(raw.get("settings"), dict) else {},
        "download_profiles": raw.get("download_profiles") if isinstance(raw.get("download_profiles"), list) else [],
        "cookie_profiles": raw.get("cookie_profiles") if isinstance(raw.get("cookie_profiles"), list) else [],
        "url_rules": raw.get("url_rules") if isinstance(raw.get("url_rules"), dict) else {"allowlist": [], "blocklist": []},
        "site_profiles": raw.get("site_profiles") if isinstance(raw.get("site_profiles"), dict) else {},
        "ignored_urls": raw.get("ignored_urls") if isinstance(raw.get("ignored_urls"), list) else [],
    }
    return True, "", payload


def describe_payload(payload: dict) -> str:
    """Human-readable summary for the import preview dialog."""
    return (
        f"Settings: {len(payload['settings'])} keys\n"
        f"Download profiles: {len(payload['download_profiles'])}\n"
        f"Cookie profiles: {len(payload['cookie_profiles'])} "
        f"(file paths will be missing — re-point them after import)\n"
        f"URL rules: "
        f"{len(payload['url_rules'].get('allowlist', []))} allow, "
        f"{len(payload['url_rules'].get('blocklist', []))} block\n"
        f"Site profiles: {len(payload['site_profiles'])}\n"
        f"Ignored URLs: {len(payload['ignored_urls'])}"
    )