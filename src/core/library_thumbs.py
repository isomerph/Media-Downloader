"""Thumbnails and quick media facts for the library grid (Qt-free)."""

import hashlib
import os
import subprocess
from pathlib import Path
from typing import Optional

from core.constants import APP_DATA_DIR

THUMB_DIR = APP_DATA_DIR / ".ytdlp_gui_thumbs"
THUMB_WIDTH = 320
MAX_CACHE_FILES = 3000


def thumb_path_for(file_path: str, directory: Optional[Path] = None) -> Optional[Path]:
    """Cache location for ``file_path``; changes when the file changes."""
    try:
        stat = os.stat(file_path)
    except OSError:
        return None
    key = f"{os.path.normcase(os.path.abspath(file_path))}|{stat.st_size}|{int(stat.st_mtime)}"
    digest = hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()[:20]
    return (directory or THUMB_DIR) / f"{digest}.jpg"


def probe_facts(file_path: str) -> dict:
    """{"duration": seconds|None, "kind": "video"|"audio"|None} via ffprobe."""
    from core.media_probe import find_ffprobe
    exe = find_ffprobe()
    facts = {"duration": None, "kind": None}
    if not exe:
        return facts
    from core.utils import _subprocess_creation_flags
    try:
        result = subprocess.run(
            [exe, "-v", "error", "-show_entries", "format=duration:stream=codec_type,disposition",
             "-of", "json", file_path],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
            **_subprocess_creation_flags())
        import json
        data = json.loads(result.stdout or "{}")
    except Exception:  # noqa: BLE001 - a bad file just has no facts
        return facts
    try:
        facts["duration"] = float((data.get("format") or {}).get("duration"))
    except (TypeError, ValueError):
        pass
    streams = data.get("streams") or []
    real_video = [s for s in streams if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")]
    if real_video:
        facts["kind"] = "video"
    elif any(s.get("codec_type") == "audio" for s in streams):
        facts["kind"] = "audio"
    return facts


def make_thumbnail(file_path: str, dest: Path, duration: Optional[float] = None,
                   width: int = THUMB_WIDTH) -> bool:
    """Write a JPEG frame (or the cover art of an audio file) to ``dest``."""
    from core.media_probe import find_ffmpeg
    exe = find_ffmpeg()
    if not exe:
        return False
    from core.utils import _subprocess_creation_flags
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".tmp.jpg")
    seek = max(0.0, min(duration * 0.1, 30.0)) if duration else 1.0
    attempts = [seek, 0.0] if seek else [0.0]
    for position in attempts:
        cmd = [exe, "-v", "error", "-y", "-ss", f"{position:.2f}", "-i", file_path,
               "-frames:v", "1", "-vf", f"scale={width}:-2", "-an", str(tmp)]
        try:
            subprocess.run(cmd, capture_output=True, timeout=45, **_subprocess_creation_flags())
        except (OSError, subprocess.SubprocessError):
            continue
        if tmp.is_file() and tmp.stat().st_size > 0:
            os.replace(tmp, dest)
            return True
    try:
        tmp.unlink()
    except OSError:
        pass
    return False


def prune_cache(directory: Optional[Path] = None, keep: int = MAX_CACHE_FILES) -> int:
    folder = directory or THUMB_DIR
    try:
        files = sorted(folder.glob("*.jpg"), key=lambda p: p.stat().st_mtime)
    except OSError:
        return 0
    removed = 0
    for path in files[:max(0, len(files) - keep)]:
        try:
            path.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def ensure_thumbnail(file_path: str, directory: Optional[Path] = None) -> dict:
    """Worker-thread job: probe once and make the thumbnail if missing.
    Returns {"path": str|None, "duration", "kind"}."""
    dest = thumb_path_for(file_path, directory)
    facts = probe_facts(file_path)
    if dest is None:
        return {"path": None, **facts}
    if not dest.is_file():
        if not make_thumbnail(file_path, dest, facts.get("duration")):
            return {"path": None, **facts}
    return {"path": str(dest), **facts}
