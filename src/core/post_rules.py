"""Post-download rules: "when a finished file matches X, do Y".

Qt-free. A rule picks files by kind (audio / video), site, extension and
minimum size, then does one of:

* ``convert_audio`` - re-encode to MP3 / M4A / Opus / FLAC at a chosen bitrate
* ``remux``         - copy the streams into an MP4 or MKV container (no re-encode)
* ``move``          - move the file to another folder

Rules run in list order on the same file; each step feeds the next. Nothing
is ever overwritten, and the original is removed only after the new file
exists and is non-empty (and only if the rule says not to keep it).
"""

import os
import shutil
import threading
from pathlib import Path
from typing import Callable, List, Optional

ACTIONS = ("convert_audio", "remux", "move")
KINDS = ("any", "audio", "video")
MAX_RULES = 20

# format key -> (ffmpeg audio codec, extension, takes a bitrate)
AUDIO_FORMATS = {
    "mp3": ("libmp3lame", ".mp3", True),
    "m4a": ("aac", ".m4a", True),
    "opus": ("libopus", ".opus", True),
    "flac": ("flac", ".flac", False),
}
CONTAINERS = ("mp4", "mkv")

AUDIO_EXTS = frozenset({".mp3", ".m4a", ".aac", ".opus", ".ogg", ".oga", ".flac", ".wav", ".wma"})
VIDEO_EXTS = frozenset({
    ".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi", ".flv", ".wmv", ".ts", ".mpg", ".mpeg", ".3gp",
})
_COVER_CONTAINERS = frozenset({".mp3", ".m4a", ".flac"})


def default_rule() -> dict:
    return {
        "name": "New rule", "enabled": True,
        "kind": "audio", "sites": "", "extensions": "", "min_mb": 0,
        "action": "convert_audio",
        "audio_format": "mp3", "bitrate_kbps": 192,
        "container": "mp4", "dest_folder": "", "keep_original": False,
    }


def _text(value, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def normalize_rule(raw) -> Optional[dict]:
    """A clean copy of ``raw`` with every field valid, or None if it is not
    a rule at all. Anything malformed falls back to the default."""
    if not isinstance(raw, dict):
        return None
    base = default_rule()
    rule = dict(base)
    rule["name"] = _text(raw.get("name"), 60) or base["name"]
    rule["enabled"] = bool(raw.get("enabled", True))
    kind = raw.get("kind")
    rule["kind"] = kind if kind in KINDS else base["kind"]
    rule["sites"] = _text(raw.get("sites"), 200)
    rule["extensions"] = _text(raw.get("extensions"), 100)
    try:
        rule["min_mb"] = max(0.0, min(float(raw.get("min_mb", 0) or 0), 1_000_000.0))
    except (TypeError, ValueError):
        rule["min_mb"] = 0
    action = raw.get("action")
    rule["action"] = action if action in ACTIONS else base["action"]
    fmt = raw.get("audio_format")
    rule["audio_format"] = fmt if fmt in AUDIO_FORMATS else base["audio_format"]
    try:
        rule["bitrate_kbps"] = max(32, min(int(raw.get("bitrate_kbps", 192)), 320))
    except (TypeError, ValueError):
        rule["bitrate_kbps"] = base["bitrate_kbps"]
    container = raw.get("container")
    rule["container"] = container if container in CONTAINERS else base["container"]
    rule["dest_folder"] = _text(raw.get("dest_folder"), 500)
    rule["keep_original"] = bool(raw.get("keep_original", False))
    return rule


def normalize_rules(raw) -> List[dict]:
    if not isinstance(raw, list):
        return []
    rules = []
    for item in raw:
        rule = normalize_rule(item)
        if rule is not None:
            rules.append(rule)
        if len(rules) >= MAX_RULES:
            break
    return rules


def file_kind(path: str) -> str:
    ext = Path(path).suffix.lower()
    if ext in AUDIO_EXTS:
        return "audio"
    if ext in VIDEO_EXTS:
        return "video"
    return "other"


def detect_kind(path: str) -> str:
    """Like file_kind, but looks inside video containers: a YouTube
    audio-only download is a .webm / .mp4 with no video stream, and
    should count as audio. If the probe fails it stays "video"."""
    kind = file_kind(path)
    if kind != "video":
        return kind
    try:
        from core.media_probe import probe_media_file
        streams = (probe_media_file(path) or {}).get("streams") or []
    except Exception:  # noqa: BLE001
        return kind
    if not streams:
        return kind
    for stream in streams:
        if stream.get("codec_type") == "video" and not (stream.get("disposition") or {}).get("attached_pic"):
            return "video"
    return "audio" if any(s.get("codec_type") == "audio" for s in streams) else kind


def _split(text: str) -> List[str]:
    return [p.strip().lower() for p in text.replace(";", ",").split(",") if p.strip()]


def rule_matches(rule: dict, path: str, website: str = "", size_bytes: Optional[int] = None,
                 actual_kind: Optional[str] = None) -> bool:
    """Does this (enabled) rule apply to the file at ``path``?
    ``actual_kind`` lets the caller pass an already-detected kind."""
    if not rule.get("enabled", True):
        return False
    kind = rule.get("kind", "any")
    actual = actual_kind or file_kind(path)
    if kind != "any" and actual != kind:
        return False
    if kind == "any" and actual == "other":
        return False  # never touch files we can't classify
    sites = _split(rule.get("sites", ""))
    if sites:
        site = (website or "").lower()
        if not any(s in site for s in sites):
            return False
    exts = [e if e.startswith(".") else "." + e for e in _split(rule.get("extensions", ""))]
    if exts and Path(path).suffix.lower() not in exts:
        return False
    min_mb = float(rule.get("min_mb") or 0)
    if min_mb > 0:
        if size_bytes is None:
            try:
                size_bytes = os.path.getsize(path)
            except OSError:
                return False
        if size_bytes < min_mb * 1024 * 1024:
            return False
    return True


def unique_path(path: Path) -> Path:
    """``path``, or ``name (1).ext``, ``name (2).ext``... if it is taken."""
    path = Path(path)
    if not path.exists():
        return path
    for n in range(1, 1000):
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        if not candidate.exists():
            return candidate
    return path.with_name(f"{path.stem} ({os.getpid()}){path.suffix}")


def build_convert_args(ffmpeg: str, src: str, dst: str, rule: dict,
                       with_cover: bool = True) -> List[str]:
    codec, ext, takes_bitrate = AUDIO_FORMATS[rule["audio_format"]]
    args = [ffmpeg, "-y", "-nostdin", "-hide_banner", "-nostats", "-progress", "pipe:1",
            "-i", str(src), "-map", "0:a:0", "-map_metadata", "0", "-c:a", codec]
    if takes_bitrate:
        args += ["-b:a", f"{int(rule['bitrate_kbps'])}k"]
    if (with_cover and Path(dst).suffix.lower() in _COVER_CONTAINERS
            and file_kind(src) == "audio"):
        # Keep the embedded cover picture, if there is one ("0:v?" is optional).
        args += ["-map", "0:v?", "-c:v", "copy", "-disposition:v:0", "attached_pic"]
    else:
        args += ["-vn"]
    args.append(str(dst))
    return args


def build_remux_args(ffmpeg: str, src: str, dst: str) -> List[str]:
    return [ffmpeg, "-y", "-nostdin", "-hide_banner", "-nostats", "-progress", "pipe:1",
            "-i", str(src), "-map", "0", "-c", "copy", str(dst)]


def _run_ffmpeg(args: List[str], abort_event) -> dict:
    from core.audio_processing import _run_ffmpeg_subprocess
    return _run_ffmpeg_subprocess(args, abort_event=abort_event, timeout=3600.0)


def _finish_output(temp: Path, final: Path, src: Path, keep_original: bool) -> Optional[str]:
    """Move the finished temp file into place; returns an error message or None."""
    try:
        if not temp.is_file() or temp.stat().st_size <= 0:
            return "The converted file came out empty."
        os.replace(str(temp), str(final))
    except OSError as error:
        return str(error)
    if not keep_original and src != final:
        try:
            src.unlink()
        except OSError:
            pass  # the new file exists; a leftover original is harmless
    return None


def _apply_one(rule: dict, path: str, abort_event) -> dict:
    """Run one matching rule. Returns {ok, skipped, error, output_path}."""
    src = Path(path)
    action = rule["action"]
    if action == "move":
        folder = Path(rule["dest_folder"]) if rule["dest_folder"] else None
        if folder is None:
            return {"ok": False, "error": "No destination folder set.", "output_path": path}
        try:
            folder.mkdir(parents=True, exist_ok=True)
            final = unique_path(folder / src.name)
            if final.parent.resolve() == src.parent.resolve():
                return {"ok": True, "skipped": True, "output_path": path}
            shutil.move(str(src), str(final))
        except OSError as error:
            return {"ok": False, "error": str(error), "output_path": path}
        return {"ok": True, "output_path": str(final)}

    from core.utils import find_ffmpeg
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return {"ok": False, "error": "FFmpeg not found.", "output_path": path}

    if action == "convert_audio":
        _codec, ext, _br = AUDIO_FORMATS[rule["audio_format"]]
    else:
        ext = "." + rule["container"]
    if src.suffix.lower() == ext:
        return {"ok": True, "skipped": True, "output_path": path}  # already in that format
    final = unique_path(src.with_suffix(ext))
    temp = final.with_name(f".{final.stem}.converting{final.suffix}")

    def attempt(with_cover: bool) -> dict:
        args = (build_convert_args(ffmpeg, path, str(temp), rule, with_cover)
                if action == "convert_audio" else build_remux_args(ffmpeg, path, str(temp)))
        return _run_ffmpeg(args, abort_event)

    result = attempt(True)
    if not result.get("ok") and not result.get("aborted") and action == "convert_audio":
        result = attempt(False)  # a cover picture the target can't hold: retry without it
    if not result.get("ok"):
        try:
            temp.unlink()
        except OSError:
            pass
        message = "Canceled." if result.get("aborted") else (result.get("error") or "FFmpeg failed.")
        return {"ok": False, "error": message, "output_path": path}
    error = _finish_output(temp, final, src, bool(rule.get("keep_original")))
    if error:
        return {"ok": False, "error": error, "output_path": path}
    return {"ok": True, "output_path": str(final)}


def run_rules(rules: List[dict], path: str, website: str = "",
              abort_event: Optional[threading.Event] = None,
              log: Optional[Callable[[str], None]] = None) -> dict:
    """Apply every matching rule, in order, to the file at ``path``.

    Returns ``{"final_path", "changed", "steps"}`` where each step is
    ``{"rule", "action", "ok", "error", "skipped", "output_path"}``. A failed
    step stops the chain so later rules never act on a half-done file."""
    log = log or (lambda _m: None)
    current = path
    steps = []
    for rule in normalize_rules(rules):
        if not os.path.isfile(current):
            break
        if not rule_matches(rule, current, website, actual_kind=detect_kind(current)):
            continue
        outcome = _apply_one(rule, current, abort_event)
        step = {"rule": rule["name"], "action": rule["action"],
                "ok": bool(outcome.get("ok")), "error": outcome.get("error"),
                "skipped": bool(outcome.get("skipped")),
                "output_path": outcome.get("output_path", current)}
        steps.append(step)
        if step["ok"]:
            if not step["skipped"]:
                log(f"Rule '{rule['name']}': {Path(current).name} -> {Path(step['output_path']).name}")
            current = step["output_path"]
        else:
            log(f"Rule '{rule['name']}' failed: {step['error']}")
            break
    return {"final_path": current, "changed": current != path, "steps": steps}
