"""
PART 2: create a redacted diagnostic bundle for support / bug reports.

The bundle is a .zip containing:
  * versions.txt      - app, Python, Qt, yt-dlp, FFmpeg, OS
  * settings.json     - current settings, run through
                        persistence.scrub_settings_for_export (secrets and
                        local paths stripped)
  * queue_summary.txt - per-item status and error_category, no URLs, no
                        titles, no file paths
  * cookie_profiles.txt - profile names + source only, no file paths
  * logs/             - the rotated log file + its .1/.2/.3 backups

Nothing in the bundle identifies a specific downloaded media file or
its URL. A preview of exactly what will be included is exposed via
`describe_bundle_contents()` so a caller can show it before writing.
"""
import io
import json
import os
import platform
import re
import sys
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Optional


def _versions_text() -> str:
    lines = [
        "Media Downloader Ultra — diagnostic bundle",
        f"Generated: {datetime.now().isoformat(timespec='seconds')}",
        "",
        f"App version: {_app_version()}",
        f"Python: {sys.version.split()[0]}",
        f"Platform: {platform.platform()}",
    ]
    try:
        from PySide6 import __version__ as qt_version  # type: ignore
        lines.append(f"PySide6: {qt_version}")
    except Exception:
        lines.append("PySide6: unavailable")
    try:
        import yt_dlp
        lines.append(f"yt-dlp: {getattr(yt_dlp.version, '__version__', 'unknown')}")
    except Exception:
        lines.append("yt-dlp: unavailable")
    try:
        from core.utils import find_ffmpeg
        _ff = find_ffmpeg()
        # File name only: the full path usually contains the user name.
        lines.append(f"FFmpeg: {os.path.basename(_ff) if _ff else 'not found'}")
    except Exception:
        lines.append("FFmpeg: unavailable")
    return "\n".join(lines) + "\n"


def _app_version() -> str:
    try:
        from core.constants import __version__
        return __version__
    except Exception:
        return "unknown"


def _redacted_settings(settings: dict) -> dict:
    from core.persistence import scrub_settings_for_export
    return scrub_settings_for_export(settings)


def _queue_summary(queue_items: dict) -> str:
    """One line per item: status and category only. No titles, no URLs,
    no paths, no group names."""
    if not queue_items:
        return "(queue empty)\n"
    lines = []
    for item_id, item in queue_items.items():
        if item.get("private"):
            lines.append(f"{item_id}: <private>")
            continue
        status = item.get("status", "?")
        category = item.get("error_category") or ""
        pct = int(item.get("percentage") or 0)
        lines.append(f"{item_id}: {status} {pct}% {category}".rstrip())
    return "\n".join(lines) + "\n"


def _cookie_profiles_summary() -> str:
    try:
        from core.persistence import load_cookie_profiles
        profiles = load_cookie_profiles()
    except Exception:
        return "(cookie profiles unavailable)\n"
    if not profiles:
        return "(no cookie profiles)\n"
    lines = []
    for p in profiles:
        lines.append(f"{p.get('name', '?')} ({p.get('source', '?')})")
    return "\n".join(lines) + "\n"


_URL_RE = re.compile(r"https?://[^\s'\"<>)\]]+", re.IGNORECASE)
_WIN_USER_RE = re.compile(r"([A-Za-z]:[\\/]+Users[\\/]+)[^\\/\s'\"]+", re.IGNORECASE)
_UNIX_USER_RE = re.compile(r"(/(?:home|Users)/)[^/\s'\"]+")


def redact_log_text(text: str) -> str:
    """Remove web addresses and user-folder names from log text.

    Titles of downloaded videos can still appear in log lines; the bundle
    description says so."""
    text = _URL_RE.sub("<url>", text)
    text = _WIN_USER_RE.sub(r"\1<user>", text)
    return _UNIX_USER_RE.sub(r"\1<user>", text)


def _log_files() -> list:
    try:
        from core.constants import LOG_PATH
    except Exception:
        return []
    paths = [LOG_PATH]
    for i in range(1, 4):
        paths.append(LOG_PATH.with_name(LOG_PATH.name + f".{i}"))
    return [p for p in paths if p.is_file()]


def describe_bundle_contents(settings: dict, queue_items: dict) -> str:
    """Human-readable summary of what `create_bundle` would include."""
    logs = _log_files()
    return (
        "Files that will be included:\n"
        f"  • versions.txt (app, Python, Qt, yt-dlp, FFmpeg, OS)\n"
        f"  • settings.json (credentials and local paths stripped)\n"
        f"  • queue_summary.txt ({len(queue_items)} item(s); no URLs or titles)\n"
        f"  • cookie_profiles.txt (names and sources only; no file paths)\n"
        f"  • logs/ ({len(logs)} file(s) — rotated log history)\n\n"
        "Web addresses and user-folder names are removed from the logs. "
        "Video titles can still appear in log lines, so skim them before sharing."
    )


def create_bundle(destination: str, settings: dict,
                  queue_items: Optional[dict] = None) -> tuple:
    """Write the diagnostic bundle to `destination`. Returns (ok, message)."""
    queue_items = queue_items or {}
    try:
        with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("versions.txt", _versions_text())
            zf.writestr(
                "settings.json",
                json.dumps(_redacted_settings(settings), indent=2, sort_keys=True),
            )
            zf.writestr("queue_summary.txt", _queue_summary(queue_items))
            zf.writestr("cookie_profiles.txt", _cookie_profiles_summary())
            for path in _log_files():
                zf.writestr(
                    f"logs/{path.name}",
                    redact_log_text(path.read_text(encoding="utf-8", errors="replace")),
                )
    except (OSError, zipfile.BadZipFile) as e:
        return False, f"Could not write diagnostic bundle: {e}"
    return True, destination