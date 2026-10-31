"""
Item 50: per-site default download profiles.

A site profile maps a hostname to a saved download profile id. When a
URL from that host is queued, the profile's settings are applied for
that one enqueue so its format, container, and quality come from the
profile rather than from whatever happens to be on the panel at the
time. The user's session panel is restored afterwards, so a batch that
spans multiple sites still applies each site's profile to its own URLs.

Persistence format (SITE_PROFILES_PATH):

    {
        "youtube.com": "<profile id>",
        "vimeo.com": "<profile id>",
        "builtin:archive": ... (not used - ids are always strings)
    }

Hostname matching is suffix-based, so "www.youtube.com" and
"m.youtube.com" both match a "youtube.com" entry. Exact entries win
over suffix entries - "music.youtube.com" beats "youtube.com".

Profile ids may be either a saved user profile ("<hex id>") or a
built-in one ("builtin:archive"). Built-ins are resolved via
constants.BUILTIN_DOWNLOAD_PROFILES; user profiles via
persistence.load_download_profiles.
"""

import json
import logging
from typing import Optional
from urllib.parse import urlparse

from core.constants import SITE_PROFILES_PATH, BUILTIN_DOWNLOAD_PROFILES
from core.persistence import load_download_profiles, _atomic_write_json

logger = logging.getLogger("MediaDownloader")


def _normalize_host(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "").lower().rstrip(".")
    except (ValueError, AttributeError):
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


def load_site_profiles() -> dict:
    """Load the hostname -> profile-id map. Missing/malformed file
    yields {} rather than raising, so a hand-edited or truncated file
    can't prevent the app from starting."""
    try:
        with open(SITE_PROFILES_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
    if not isinstance(data, dict):
        return {}
    clean: dict = {}
    for key, value in data.items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        key = key.strip().lower().removeprefix("www.").rstrip(".")
        if key and value.strip():
            clean[key] = value.strip()
    return clean


def save_site_profiles(profiles: dict) -> bool:
    """Persist the map. Sanitizes entries the same way load_site_profiles
    does, so a bad entry saved by mistake can't later crash the loader."""
    clean: dict = {}
    for key, value in (profiles or {}).items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        key = key.strip().lower().removeprefix("www.").rstrip(".")
        if key and value.strip():
            clean[key] = value.strip()
    return _atomic_write_json(SITE_PROFILES_PATH, clean)


def _resolve_profile(profile_id: str) -> Optional[dict]:
    """Return the profile dict for a stored id, or None."""
    if not profile_id:
        return None
    if profile_id.startswith("builtin:"):
        return BUILTIN_DOWNLOAD_PROFILES.get(profile_id.split(":", 1)[1])
    return next(
        (p for p in load_download_profiles() if p.get("id") == profile_id),
        None,
    )


def site_profile_for_url(url: str) -> Optional[dict]:
    """Return the site profile that applies to `url`, or None.

    Match order:
      1. Exact hostname (e.g. "music.youtube.com" for
         "https://music.youtube.com/watch?v=...")
      2. Progressively shorter suffixes, ending at the last two labels
         ("youtube.com" for "m.youtube.com")
    """
    host = _normalize_host(url)
    if not host:
        return None
    profiles = load_site_profiles()
    if not profiles:
        return None
    labels = host.split(".")
    # Try the full host first, then drop leading labels one at a time
    # (never below two - "youtube" alone is not a valid site match).
    for i in range(len(labels)):
        if len(labels) - i < 2:
            break
        candidate = ".".join(labels[i:])
        profile_id = profiles.get(candidate)
        if profile_id:
            profile = _resolve_profile(profile_id)
            if profile is not None:
                return profile
    return None


def set_site_profile(url_or_host: str, profile_id: Optional[str]) -> bool:
    """Set (or clear, when profile_id is falsy) the default profile for
    the host of `url_or_host`."""
    host = _normalize_host(url_or_host) or (url_or_host or "").strip().lower()
    if not host:
        return False
    profiles = load_site_profiles()
    if profile_id:
        profiles[host] = profile_id
    else:
        profiles.pop(host, None)
    return save_site_profiles(profiles)