"""Thumbnails and quick media facts for the library grid (Qt-free) (split out of services.py)."""

import hashlib
import os
import subprocess
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

from core.base import (
    APP_DATA_DIR,
)

# ============================================================================
# library_thumbs - Thumbnails and quick media facts for the library grid (Qt-free).
# ============================================================================

THUMB_DIR = APP_DATA_DIR / ".ytdlp_gui_thumbs"
THUMB_WIDTH = 320
MAX_CACHE_FILES = 3000


def is_local_media_path(file_path) -> bool:
    """True for an absolute path on a local drive. Network paths (UNC), addresses (http://, smb://) and
    ffmpeg pseudo-files (concat:, pipe:) are refused: history rows can come from an imported file, and
    opening such a path would contact a server chosen by whoever wrote that file."""
    if not isinstance(file_path, str) or not file_path or "\x00" in file_path:
        return False
    if "://" in file_path or file_path.startswith(("\\\\", "//")):
        return False
    return os.path.isabs(file_path)


def thumb_path_for(file_path: str, directory: Path | None = None) -> Path | None:
    """Cache location for ``file_path``; changes when the file changes."""
    if not is_local_media_path(file_path):
        return None
    try:
        stat = os.stat(file_path)
    except OSError:
        return None
    key = f"{os.path.normcase(os.path.abspath(file_path))}|{stat.st_size}|{int(stat.st_mtime)}"
    digest = hashlib.sha1(key.encode("utf-8", "replace"), usedforsecurity=False).hexdigest()[:20]
    return (directory or THUMB_DIR) / f"{digest}.jpg"


_PROBE_CACHE: "OrderedDict[tuple, dict]" = OrderedDict()
_PROBE_CACHE_SIZE = 512


def probe_facts(file_path: str) -> dict:
    """{"duration": seconds|None, "kind": "video"|"audio"|None} via ffprobe.
    Remembered by file path, size and modification time, so scrolling a long library again does not start
    ffprobe again for files that have not changed."""
    try:
        stat = os.stat(file_path)
        key: tuple | None = (os.path.abspath(file_path), stat.st_size, stat.st_mtime_ns)
    except (OSError, ValueError):
        key = None
    if key is not None and key in _PROBE_CACHE:
        _PROBE_CACHE.move_to_end(key)
        return dict(_PROBE_CACHE[key])
    facts = _probe_facts_uncached(file_path)
    if key is not None and (facts["duration"] is not None or facts["kind"] is not None):
        _PROBE_CACHE[key] = dict(facts)
        while len(_PROBE_CACHE) > _PROBE_CACHE_SIZE:
            _PROBE_CACHE.popitem(last=False)
    return facts


def _probe_facts_uncached(file_path: str) -> dict:
    from core.processing.media import find_ffprobe

    exe = find_ffprobe()
    facts: dict[str, Any] = {"duration": None, "kind": None}
    if not exe or not is_local_media_path(file_path):
        return facts
    from core.utils import _subprocess_creation_flags

    try:
        result = subprocess.run(
            [
                exe,
                "-v",
                "error",
                "-show_entries",
                "format=duration:stream=codec_type,disposition",
                "-of",
                "json",
                os.path.abspath(file_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            **_subprocess_creation_flags(),
        )
        import json

        data = json.loads(result.stdout or "{}")
    except Exception:  # noqa: BLE001 - a bad file just has no facts
        return facts
    try:
        facts["duration"] = float((data.get("format") or {}).get("duration") or "x")
    except (TypeError, ValueError):
        pass
    streams = data.get("streams") or []
    real_video = [
        s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")
    ]
    if real_video:
        facts["kind"] = "video"
    elif any(s.get("codec_type") == "audio" for s in streams):
        facts["kind"] = "audio"
    return facts


def make_thumbnail(file_path: str, dest: Path, duration: float | None = None, width: int = THUMB_WIDTH) -> bool:
    """Write a JPEG frame (or the cover art of an audio file) to ``dest``."""
    from core.utils import find_ffmpeg

    exe = find_ffmpeg()
    if not exe or not is_local_media_path(file_path):
        return False
    from core.utils import _subprocess_creation_flags

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f"{dest.stem}.{os.getpid()}.{threading.get_ident()}.tmp.jpg")
    seek = max(0.0, min(duration * 0.1, 30.0)) if duration else 1.0
    attempts = [seek, 0.0] if seek else [0.0]
    for position in attempts:
        cmd = [
            exe,
            "-v",
            "error",
            "-y",
            "-ss",
            f"{position:.2f}",
            "-i",
            os.path.abspath(file_path),
            "-frames:v",
            "1",
            "-vf",
            f"scale={width}:-2",
            "-an",
            str(tmp),
        ]
        try:
            subprocess.run(cmd, capture_output=True, timeout=45, **_subprocess_creation_flags())
        except (OSError, subprocess.SubprocessError):
            continue
        try:
            if tmp.is_file() and tmp.stat().st_size > 0:
                os.replace(tmp, dest)
                return True
        except OSError:
            continue
    try:
        tmp.unlink()
    except OSError:
        pass
    return False


def prune_cache(directory: Path | None = None, keep: int = MAX_CACHE_FILES) -> int:
    folder = directory or THUMB_DIR
    try:
        files = sorted(folder.glob("*.jpg"), key=lambda p: p.stat().st_mtime)
    except OSError:
        return 0
    removed = 0
    for path in files[: max(0, len(files) - keep)]:
        try:
            path.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def ensure_thumbnail(file_path: str, directory: Path | None = None) -> dict:
    """Worker-thread job: probe once and make the thumbnail if missing.
    Returns {"path": str|None, "duration", "kind"}."""
    dest = thumb_path_for(file_path, directory)
    if dest is None:  # missing file or not a local path: nothing is opened at all
        return {"path": None, "duration": None, "kind": None}
    facts = probe_facts(file_path)
    if not dest.is_file():
        if not make_thumbnail(file_path, dest, facts.get("duration")):
            return {"path": None, **facts}
    return {"path": str(dest), **facts}
