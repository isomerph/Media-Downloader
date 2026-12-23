"""PART 2: create a redacted diagnostic bundle for support / bug reports (split out of services.py)."""

import json
import math
import os
import platform
import re
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path

from core.base import tr
from core.downloads.engine_metrics import engine_metrics

# ============================================================================
# diagnostics_bundle - PART 2: create a redacted diagnostic bundle for support / bug reports.
# ============================================================================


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
        from core.base import __version__

        return __version__
    except Exception:
        return "unknown"


def _redacted_settings(settings: dict) -> dict:
    from core.base import scrub_settings_for_export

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
        try:
            pct = int(float(str(item.get("percentage") or 0).strip().rstrip("%")))
        except (TypeError, ValueError):
            pct = 0
        lines.append(f"{item_id}: {status} {pct}% {category}".rstrip())
    return "\n".join(lines) + "\n"


def _cookie_profiles_summary() -> str:
    try:
        from core.base import load_cookie_profiles

        profiles = load_cookie_profiles()
    except Exception:
        return "(cookie profiles unavailable)\n"
    if not profiles:
        return "(no cookie profiles)\n"
    lines = []
    for p in profiles:
        lines.append(f"{p.get('name', '?')} ({p.get('source', '?')})")
    return "\n".join(lines) + "\n"


_URL_RE = re.compile(r"(?:(?:https?|ftps?|sftp|wss?|smb|file)://|magnet:\?)[^\s'\"<>)\]]+", re.IGNORECASE)
_UNC_RE = re.compile(r"\\\\[^\s\\'\"]+(?:\\[^\s'\"]*)?")
_WIN_USER_RE = re.compile(r"([A-Za-z]:[\\/]+Users[\\/]+)[^\\/'\"\r\n]+", re.IGNORECASE)  # a name may contain a space
_UNIX_USER_RE = re.compile(r"(/(?:home|Users)/)[^/'\"\r\n]+")


_HEADER_RE = re.compile(r"(?i)\b(authorization|proxy-authorization|cookie|set-cookie|x-api-key)(\s*[:=]\s*)[^\r\n]*")
_BEARER_RE = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}")


def redact_log_text(text: str) -> str:
    """Remove web, FTP and magnet addresses, network paths and user-folder names from log text.

    Titles of downloaded videos can still appear in log lines; the bundle
    description says so."""
    text = _HEADER_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}<redacted>", text)
    text = _BEARER_RE.sub(lambda m: f"{m.group(1)} <redacted>", text)
    text = _URL_RE.sub("<url>", text)
    text = _UNC_RE.sub("<network path>", text)
    text = _WIN_USER_RE.sub(r"\1<user>", text)
    return _UNIX_USER_RE.sub(r"\1<user>", text)


def _log_files() -> list:
    try:
        from core.base import LOG_PATH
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
        f"  • suppressed_errors.txt (failures the app skipped on purpose, counted per place; messages redacted)\n"
        f"  • logs/ ({len(logs)} file(s) — rotated log history)\n\n"
        "Web addresses and user-folder names are removed from the logs. "
        "Video titles can still appear in log lines, so skim them before sharing."
    )


def create_bundle(destination: str, settings: dict, queue_items: dict | None = None) -> tuple:
    """Write the diagnostic bundle to `destination`. Returns (ok, message)."""
    queue_items = queue_items or {}
    tmp = f"{destination}.{os.getpid()}.tmp"
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("versions.txt", _versions_text())
            zf.writestr(
                "settings.json",
                json.dumps(_redacted_settings(settings), indent=2, sort_keys=True),
            )
            zf.writestr("queue_summary.txt", _queue_summary(queue_items))
            zf.writestr("cookie_profiles.txt", _cookie_profiles_summary())
            zf.writestr("engine_metrics.txt", engine_metrics.summary_text())
            from core.system import suppressed

            zf.writestr("suppressed_errors.txt", suppressed.summary_text())
            for path in _log_files():
                zf.writestr(
                    f"logs/{path.name}",
                    redact_log_text(path.read_text(encoding="utf-8", errors="replace")),
                )
        os.replace(tmp, destination)
    except (OSError, TypeError, ValueError, zipfile.BadZipFile) as e:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False, f"Could not write diagnostic bundle: {e}"
    return True, destination


def clone_safe_options(raw: dict) -> dict:
    """Options from a history entry that may be safely replayed. A history file can be imported from elsewhere, so
    only the keys history itself writes are kept, and no post-processor may run a program."""
    from core.base import _HISTORY_SAFE_OPTION_KEYS

    options = {k: v for k, v in raw.items() if k in _HISTORY_SAFE_OPTION_KEYS}
    steps = options.get("postprocessors")
    if steps is not None:
        options["postprocessors"] = (
            [
                step
                for step in steps
                if isinstance(step, dict)
                and not str(step.get("key", "")).lower().startswith("exec")
                and "exec_cmd" not in step
                and "exec_cmd" not in (step.get("args") or {})
            ]
            if isinstance(steps, list)
            else []
        )
    return options


def summarize_dependency_results(results: list) -> str:
    """One-line summary for the log, e.g. 'yt-dlp: OK, ffmpeg: OK,
    Deno: optional, not installed, Download folder: OK' - ported from
    _summarize_dependency_results."""
    parts = []
    for r in results:
        if r.get("skipped"):
            status = "NOT RUN"
        elif r["ok"]:
            status = "OK"
        elif r["required"]:
            status = "MISSING"
        else:
            status = "optional, not installed"
        parts.append(f"{r['name']}: {status}")
    return ", ".join(parts)


def setup_check_lines(folder: str, ffmpeg_path: str | None) -> list[tuple[str, str]]:
    """(level, message) rows for the wizard's last page. ``level`` is
    "ok" or "warn". Pure so it can be tested without a window."""
    rows: list[tuple[str, str]] = []
    folder = (folder or "").strip()
    target = Path(folder) if folder else None
    probe = target
    while probe is not None and not probe.exists() and probe.parent != probe:
        probe = probe.parent  # nearest existing ancestor: where the folder would be created
    if target is None:
        rows.append(("warn", tr("No download folder chosen yet.", "Onboarding")))
    elif probe is not None and probe.is_dir() and os.access(str(probe), os.W_OK):
        rows.append(("ok", tr("Downloads will be saved to {folder}", "Onboarding").format(folder=folder)))
    else:
        rows.append(
            ("warn", tr("{folder} can't be written to - pick another folder.", "Onboarding").format(folder=folder))
        )
    if ffmpeg_path:
        rows.append(
            ("ok", tr("FFmpeg found - merging video and audio and converting formats will work.", "Onboarding"))
        )
    else:
        rows.append(
            (
                "warn",
                tr(
                    "FFmpeg not found. Downloads still work, but merging the best video and "
                    "audio, and converting to MP3, need it. Settings \u2192 Dependencies can help.",
                    "Onboarding",
                ),
            )
        )
    return rows


def describe_status(sub: dict, now: float | None = None) -> str:
    """One line: when it last ran, what's waiting, or what went wrong."""
    now = time.time() if now is None else now
    parts = []
    try:
        last = float(sub.get("last_checked") or 0)
    except (TypeError, ValueError):
        last = 0.0
    if not math.isfinite(last) or last <= 0:
        parts.append(tr("Not checked yet", "Dialogs"))
    else:
        minutes = max(0, int((now - last) // 60))
        if minutes < 1:
            ago = tr("just now", "Dialogs")
        elif minutes < 60:
            ago = tr("{n} min ago", "Dialogs").format(n=minutes)
        elif minutes < 48 * 60:
            ago = tr("{n} h ago", "Dialogs").format(n=minutes // 60)
        else:
            ago = tr("{n} days ago", "Dialogs").format(n=minutes // (24 * 60))
        parts.append(tr("Checked {ago}", "Dialogs").format(ago=ago))
    waiting = len(sub.get("pending") or [])
    if waiting:
        parts.append(tr("{n} new waiting", "Dialogs").format(n=waiting))
    if sub.get("last_error"):
        parts.append(tr("Last check failed: {error}", "Dialogs").format(error=sub["last_error"]))
    return " · ".join(parts)
