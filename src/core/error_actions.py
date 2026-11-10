"""What the app can offer to do about a failed download.

Qt-free. Two things live here:

* ``fix_actions_for(category)`` - one-click fixes worth showing next to a
  failure ("Update yt-dlp" for a parse error, "Log in" for a login wall).
  Each is ``(action_id, English label)``; the UI translates the label and
  maps the id to a handler.
* ``retry_overrides(kind, options, ...)`` - a dict of yt-dlp option changes
  for "Retry with...". A value of ``None`` means "remove this key". The
  queue manager applies it to a copy of the failed item's options.
"""

from typing import Dict, List, Optional, Tuple

from core.utils import cookie_options_from_profile

# category id (constants.ERROR_CATEGORIES) -> ordered fix actions
_FIX_ACTIONS: Dict[str, List[Tuple[str, str]]] = {
    "login": [("login", "Log in / add cookies")],
    "age_restricted": [("login", "Log in / add cookies")],
    "extraction": [("update_ytdlp", "Update yt-dlp")],
    "http": [("update_ytdlp", "Update yt-dlp")],
    "fragment": [("update_ytdlp", "Update yt-dlp")],
    "unknown": [("update_ytdlp", "Update yt-dlp")],
    "ffmpeg": [("diagnostics", "Open Diagnostics Center")],
    "postprocessing": [("diagnostics", "Open Diagnostics Center")],
    "disk": [("open_folder", "Open download folder")],
    "expired_url": [("open_url", "Open page in browser")],
}

# Option keys that carry a cookie source; replaced as a set.
_COOKIE_KEYS = ("cookiefile", "cookiesfrombrowser")

RETRY_KINDS = ("best_quality", "audio_only", "no_proxy", "cookies")


def fix_actions_for(category: str) -> List[Tuple[str, str]]:
    return list(_FIX_ACTIONS.get(category or "", []))


def retry_overrides(kind: str, options: Optional[dict] = None,
                    cookie_profile: Optional[dict] = None) -> Optional[dict]:
    """Option changes for a "Retry with..." choice, or None when the
    choice doesn't apply (unknown kind, no proxy to drop, empty profile)."""
    options = options or {}
    if kind == "best_quality":
        return {"format": "bestvideo*+bestaudio/best", "format_sort": None}
    if kind == "audio_only":
        return {"format": "bestaudio/best", "format_sort": None}
    if kind == "no_proxy":
        return {"proxy": ""} if options.get("proxy") else None
    if kind == "cookies":
        fresh = cookie_options_from_profile(cookie_profile or {})
        if not fresh:
            return None
        changes = {key: None for key in _COOKIE_KEYS}
        changes.update(fresh)
        return changes
    return None


def apply_overrides(options: dict, overrides: Optional[dict]) -> dict:
    """Return a copy of ``options`` with ``overrides`` applied
    (``None`` values delete the key)."""
    result = dict(options or {})
    for key, value in (overrides or {}).items():
        if value is None:
            result.pop(key, None)
        else:
            result[key] = value
    return result
