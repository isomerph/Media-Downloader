"""Post-download rules: "when a finished file matches X, do Y".

Split out of core/processing/media.py; everything here is still importable from core.processing.media."""

import os
import re
import shlex
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

from core.utils import find_ffmpeg

ACTIONS = ("convert_audio", "remux", "move", "extract", "rename", "command")
KINDS = ("any", "audio", "video", "archive")
MAX_RULES = 20

# format key -> (ffmpeg audio codec, extension, takes a bitrate)
AUDIO_FORMATS = {
    "mp3": ("libmp3lame", ".mp3", True),
    "m4a": ("aac", ".m4a", True),
    "opus": ("libopus", ".opus", True),
    "flac": ("flac", ".flac", False),
}
POST_RULE_CONTAINERS = ("mp4", "mkv")

AUDIO_EXTS = frozenset({".mp3", ".m4a", ".aac", ".opus", ".ogg", ".oga", ".flac", ".wav", ".wma"})
VIDEO_EXTS = frozenset(
    {
        ".mp4",
        ".mkv",
        ".webm",
        ".mov",
        ".m4v",
        ".avi",
        ".flv",
        ".wmv",
        ".ts",
        ".mpg",
        ".mpeg",
        ".3gp",
    }
)
ARCHIVE_EXTS = frozenset({".zip", ".tar", ".tgz", ".gz", ".bz2", ".xz", ".tbz2", ".txz", ".7z", ".rar", ".001", ".z01"})
_COVER_CONTAINERS = frozenset({".mp3", ".m4a", ".flac"})


def default_rule() -> dict:
    return {
        "name": "New rule",
        "enabled": True,
        "kind": "audio",
        "sites": "",
        "extensions": "",
        "min_mb": 0,
        "action": "convert_audio",
        "audio_format": "mp3",
        "bitrate_kbps": 192,
        "container": "mp4",
        "dest_folder": "",
        "keep_original": False,
        "name_template": "{name}",
        "command": "",
        "passwords": "",
    }


def _text(value, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _clean_pw(value) -> list[str]:
    from core.processing.archives import clean_passwords

    return clean_passwords(value if isinstance(value, (str, list, tuple)) else "")


def normalize_rule(raw) -> dict | None:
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
    except (TypeError, ValueError, OverflowError):
        rule["bitrate_kbps"] = base["bitrate_kbps"]
    container = raw.get("container")
    rule["container"] = container if container in POST_RULE_CONTAINERS else base["container"]
    rule["dest_folder"] = _text(raw.get("dest_folder"), 500)
    rule["keep_original"] = bool(raw.get("keep_original", False))
    rule["name_template"] = _text(raw.get("name_template"), 200) or base["name_template"]
    rule["command"] = _text(raw.get("command"), 500)
    raw_pw = raw.get("passwords")
    rule["passwords"] = "\n".join(_clean_pw(raw_pw))
    return rule


def normalize_rules(raw) -> list[dict]:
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
    if ext in ARCHIVE_EXTS or re.fullmatch(r"\.[rz]\d{2}", ext):
        return "archive"
    return "other"


def detect_kind(path: str) -> str:
    """Like file_kind, but looks inside video containers: a YouTube
    audio-only download is a .webm / .mp4 with no video stream, and
    should count as audio. If the probe fails it stays "video"."""
    kind = file_kind(path)
    if kind != "video":
        return kind
    try:
        from core.processing.media import probe_media_file

        streams = (probe_media_file(path) or {}).get("streams") or []
    except Exception:  # noqa: BLE001
        return kind
    if not streams:
        return kind
    for stream in streams:
        if stream.get("codec_type") == "video" and not (stream.get("disposition") or {}).get("attached_pic"):
            return "video"
    return "audio" if any(s.get("codec_type") == "audio" for s in streams) else kind


def _split(text: str) -> list[str]:
    return [p.strip().lower() for p in text.replace(";", ",").split(",") if p.strip()]


def rule_matches(
    rule: dict, path: str, website: str = "", size_bytes: int | None = None, actual_kind: str | None = None
) -> bool:
    """Does this (enabled) rule apply to the file at ``path``?
    ``actual_kind`` lets the caller pass an already-detected kind."""
    if not rule.get("enabled", True):
        return False
    kind = rule.get("kind", "any")
    actual = actual_kind or file_kind(path)
    if kind != "any" and actual != kind:
        return False
    if kind == "any" and actual in ("other", "archive"):
        return False  # "any" means audio or video; archives are matched only by a rule that asks for them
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
    """``path``, or ``name (1).ext``, ``name (2).ext``... if it is taken. A link counts as taken, even one that leads
    nowhere: writing to the plain name would create whatever the link points at."""
    path = Path(path)
    if not os.path.lexists(path):
        return path
    for n in range(1, 1000):
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        if not os.path.lexists(candidate):
            return candidate
    return path.with_name(f"{path.stem} ({os.getpid()}){path.suffix}")


def claim_file(path: Path) -> Path:
    """Like ``unique_path`` but safe against another thread or process choosing the same name: the name is taken by
    creating an empty file with ``O_EXCL``, so only one caller can get it. The caller replaces that empty file with
    the real result (``os.replace``), or calls ``release_claim`` when it gives up."""
    path = Path(path)
    for n in range(0, 1000):
        candidate = path if n == 0 else path.with_name(f"{path.stem} ({n}){path.suffix}")
        if os.path.lexists(candidate):  # a link counts, even one leading nowhere: Windows would create its target
            continue
        try:
            os.close(os.open(str(candidate), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
        except FileExistsError:
            continue
        return candidate
    raise FileExistsError(f"No free name for {path.name}")


def claim_directory(path: Path) -> Path:
    """The same for a folder: ``mkdir`` without ``exist_ok`` is atomic, so the caller that gets the folder owns it."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    for n in range(0, 1000):
        candidate = path if n == 0 else path.with_name(f"{path.name} ({n})")
        try:
            candidate.mkdir()
        except FileExistsError:
            continue
        return candidate
    raise FileExistsError(f"No free folder name for {path.name}")


def release_claim(path: Path) -> None:
    """Remove the empty file ``claim_file`` made, if it is still empty (nothing was put in its place)."""
    try:
        if path.is_file() and path.stat().st_size == 0:
            path.unlink()
    except OSError:
        pass


_BAD_NAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def rename_target(template: str, path: str, website: str = "", today: str | None = None) -> str:
    """The new file name for ``path`` from a template with {name}, {ext}, {site} and {date}; the extension is
    always kept. Characters Windows forbids in file names are replaced, and the result is never empty."""
    src = Path(path)
    values = {
        "name": src.stem,
        "ext": src.suffix.lstrip("."),
        "site": website or "unknown",
        "date": today or time.strftime("%Y-%m-%d"),
    }
    try:
        stem = template.format(**values)
    except (KeyError, IndexError, ValueError):
        stem = src.stem  # a template with an unknown {tag}: leave the name alone
    stem = _BAD_NAME_CHARS.sub("_", stem).strip(" .")[:150] or src.stem
    return stem + src.suffix


def _rename_file(rule: dict, path: str, website: str) -> dict:
    src = Path(path)
    new_name = rename_target(rule.get("name_template", "{name}"), path, website)
    if new_name == src.name:
        return {"ok": True, "skipped": True, "output_path": path}
    final: Path | None = None
    try:
        final = claim_file(src.with_name(new_name))
        os.replace(str(src), str(final))
    except OSError as error:
        if final is not None:
            release_claim(final)
        return {"ok": False, "error": str(error), "output_path": path}
    return {"ok": True, "output_path": str(final)}


def _run_command(rule: dict, path: str, website: str, abort_event) -> dict:
    """Run the user's own command with the file as an argument. ``{file}``, ``{folder}``, ``{name}`` and
    ``{site}`` in the command are replaced by single arguments; no shell is involved, so a file name can never
    inject extra commands. Runs for at most five minutes."""
    command = (rule.get("command") or "").strip()
    if not command:
        return {"ok": False, "error": "No command set.", "output_path": path}
    src = Path(path)
    values = {"file": str(src), "folder": str(src.parent), "name": src.name, "site": website or ""}
    try:
        parts = shlex.split(command, posix=os.name != "nt")
    except ValueError as error:
        return {"ok": False, "error": f"Cannot read the command: {error}", "output_path": path}
    if not parts:
        return {"ok": False, "error": "No command set.", "output_path": path}
    args = []
    for part in parts:
        part = part.strip('"') if os.name == "nt" else part
        # one pass, so a file name that itself contains "{site}" is not substituted a second time
        args.append(re.sub(r"\{(file|folder|name|site)\}", lambda m: values[m.group(1)], part))
    from core.utils import batch_args_unsafe

    if batch_args_unsafe(args):
        return {
            "ok": False,
            "output_path": path,
            "error": "Refused: the file name has characters that a batch script would treat as commands.",
        }
    try:
        proc = subprocess.Popen(
            args, cwd=str(src.parent), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace"
        )
    except (OSError, ValueError) as error:
        return {"ok": False, "error": f"Could not start the command: {error}", "output_path": path}
    deadline = time.monotonic() + 300
    while True:
        try:
            output, _ = proc.communicate(timeout=0.5)
            break
        except subprocess.TimeoutExpired:
            if (abort_event is not None and abort_event.is_set()) or time.monotonic() > deadline:
                proc.kill()
                proc.communicate()
                return {
                    "ok": False,
                    "error": "Canceled."
                    if abort_event is not None and abort_event.is_set()
                    else "The command ran longer than five minutes.",
                    "output_path": path,
                }
    if proc.returncode != 0:
        tail = (output or "").strip().splitlines()[-1:] or [""]
        return {
            "ok": False,
            "error": f"The command exited with code {proc.returncode}. {tail[0]}".strip(),
            "output_path": path,
        }
    return {"ok": True, "output_path": path}


def _extract_archive(rule: dict, path: str, abort_event=None) -> dict:
    from core.processing import archives

    src = Path(path)
    parent = Path(rule["dest_folder"]) if rule.get("dest_folder") else src.parent
    aset = archives.archive_set(src)
    if not aset.complete:  # a multi-part set whose other parts are still downloading
        return {"ok": True, "skipped": True, "output_path": path, "note": f"Waiting for {aset.missing} of the archive."}
    if aset.multipart and src != aset.first:
        src = aset.first
    try:
        target = claim_directory(parent / archives.archive_stem(src))  # this folder is ours alone from here on
    except OSError as error:
        return {"ok": False, "error": f"Could not create the folder: {error}", "output_path": path}
    try:
        archives.extract_set(src, target, rule.get("passwords", ""), abort_event)
    except archives.MissingParts as error:
        shutil.rmtree(target, ignore_errors=True)
        return {"ok": True, "skipped": True, "output_path": path, "note": str(error)}
    except Exception as error:  # noqa: BLE001 - zip, tar and the tools raise many different error types
        shutil.rmtree(target, ignore_errors=True)
        return {"ok": False, "error": f"Could not extract: {error}", "output_path": path}
    if not rule.get("keep_original"):
        archives.delete_set(src)  # every part of a multi-part set; a leftover is harmless
        return {"ok": True, "output_path": str(target)}
    return {"ok": True, "output_path": path}


def build_convert_args(ffmpeg: str, src: str, dst: str, rule: dict, with_cover: bool = True) -> list[str]:
    codec, ext, takes_bitrate = AUDIO_FORMATS[rule["audio_format"]]
    args = [
        ffmpeg,
        "-y",
        "-nostdin",
        "-hide_banner",
        "-nostats",
        "-progress",
        "pipe:1",
        "-i",
        str(src),
        "-map",
        "0:a:0",
        "-map_metadata",
        "0",
        "-c:a",
        codec,
    ]
    if takes_bitrate:
        args += ["-b:a", f"{int(rule['bitrate_kbps'])}k"]
    if with_cover and Path(dst).suffix.lower() in _COVER_CONTAINERS and file_kind(src) == "audio":
        # Keep the embedded cover picture, if there is one ("0:v?" is optional).
        args += ["-map", "0:v?", "-c:v", "copy", "-disposition:v:0", "attached_pic"]
    else:
        args += ["-vn"]
    args.append(str(dst))
    return args


def build_remux_args(ffmpeg: str, src: str, dst: str, streams_only: bool = False) -> list[str]:
    # streams_only: keep just video and audio (a subtitle or data stream the
    # target container cannot hold would otherwise fail the whole remux).
    maps = ["-map", "0:v?", "-map", "0:a?"] if streams_only else ["-map", "0"]
    return [
        ffmpeg,
        "-y",
        "-nostdin",
        "-hide_banner",
        "-nostats",
        "-progress",
        "pipe:1",
        "-i",
        str(src),
        *maps,
        "-c",
        "copy",
        str(dst),
    ]


def _run_ffmpeg(args: list[str], abort_event) -> dict:
    from core.processing.media import _run_ffmpeg_subprocess

    return _run_ffmpeg_subprocess(args, abort_event=abort_event, timeout=3600.0)


def _finish_output(temp: Path, final: Path, src: Path, keep_original: bool) -> str | None:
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


def _apply_one(rule: dict, path: str, abort_event, website: str = "") -> dict:
    """Run one matching rule. Returns {ok, skipped, error, output_path}."""
    src = Path(path)
    action = rule["action"]
    if action == "move":
        folder = Path(rule["dest_folder"]) if rule["dest_folder"] else None
        if folder is None:
            return {"ok": False, "error": "No destination folder set.", "output_path": path}
        try:
            final = None
            folder.mkdir(parents=True, exist_ok=True)
            if folder.resolve() == src.parent.resolve():
                return {"ok": True, "skipped": True, "output_path": path}
            final = claim_file(folder / src.name)
            try:
                os.replace(str(src), str(final))
            except OSError:  # another drive: copy, then remove the original
                shutil.move(str(src), str(final))
        except OSError as error:
            if final is not None:
                release_claim(final)
            return {"ok": False, "error": str(error), "output_path": path}
        return {"ok": True, "output_path": str(final)}

    if action == "extract":
        return _extract_archive(rule, path, abort_event)
    if action == "rename":
        return _rename_file(rule, path, website)
    if action == "command":
        return _run_command(rule, path, website, abort_event)

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return {"ok": False, "error": "FFmpeg not found.", "output_path": path}

    if action == "convert_audio":
        _codec, ext, _br = AUDIO_FORMATS[rule["audio_format"]]
    else:
        ext = "." + rule["container"]
    if src.suffix.lower() == ext:
        return {"ok": True, "skipped": True, "output_path": path}  # already in that format
    try:
        final = claim_file(src.with_suffix(ext))
    except OSError as error:
        return {"ok": False, "error": str(error), "output_path": path}
    temp = final.with_name(f".{final.stem}.converting{final.suffix}")

    def attempt(with_cover: bool) -> dict:
        args = (
            build_convert_args(ffmpeg, path, str(temp), rule, with_cover)
            if action == "convert_audio"
            else build_remux_args(ffmpeg, path, str(temp), streams_only=not with_cover)
        )
        return _run_ffmpeg(args, abort_event)

    result = attempt(True)
    if not result.get("ok") and not result.get("aborted") and action == "convert_audio":
        result = attempt(False)  # a cover picture the target can't hold: retry without it
    elif not result.get("ok") and not result.get("aborted"):
        result = attempt(False)  # remux: retry with video and audio only
    if not result.get("ok"):
        try:
            temp.unlink()
        except OSError:
            pass
        release_claim(final)
        message = "Canceled." if result.get("aborted") else (result.get("error") or "FFmpeg failed.")
        return {"ok": False, "error": message, "output_path": path}
    finish_error = _finish_output(temp, final, src, bool(rule.get("keep_original")))
    if finish_error:
        release_claim(final)
        return {"ok": False, "error": finish_error, "output_path": path}
    return {"ok": True, "output_path": str(final)}


def run_rules(
    rules: list[dict],
    path: str,
    website: str = "",
    abort_event: threading.Event | None = None,
    log: Callable[[str], None] | None = None,
) -> dict:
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
        outcome = _apply_one(rule, current, abort_event, website)
        step = {
            "rule": rule["name"],
            "action": rule["action"],
            "ok": bool(outcome.get("ok")),
            "error": outcome.get("error"),
            "skipped": bool(outcome.get("skipped")),
            "output_path": outcome.get("output_path", current),
        }
        steps.append(step)
        if step["ok"]:
            if not step["skipped"]:
                log(f"Rule '{rule['name']}': {Path(current).name} -> {Path(step['output_path']).name}")
            current = step["output_path"]
        else:
            log(f"Rule '{rule['name']}' failed: {step['error']}")
            break
    return {"final_path": current, "changed": current != path, "steps": steps}
