"""
Raw yt-dlp options (Part 6). Qt-free.

Power users type yt-dlp command-line flags, one or more per line:

    # comments start with #
    --limit-rate 2M
    --sleep-interval 3
    -S "res:720,codec:h264"
    --extractor-args "youtube:player_client=android"

`parse(text)` turns that into the options dict the app passes to yt-dlp, and
tells the user what was ignored and why. Flags that would run programs, read
other config files or take control of where / how the app saves are refused.

`set_active(text)` stores the parsed result; `apply(options)` merges it into a
dict built by the app. The app's own keys win, except `format`, `format_sort`
and `merge_output_format`, which are exactly what a power user wants to override.
"""

import shlex
from dataclasses import dataclass, field
from typing import Dict, List, Tuple

# Flags that execute programs, load other configuration or pick files we manage.
DENIED_FLAGS = {
    "--exec": "runs a program",
    "--exec-before-download": "runs a program",
    "--config-locations": "loads other configuration files",
    "--config-location": "loads other configuration files",
    "--plugin-dirs": "loads plugins",
    "--alias": "defines new flags",
    "-a": "reads a batch file; paste links on the Download page instead",
    "--batch-file": "reads a batch file; paste links on the Download page instead",
    "--load-info-json": "loads a saved video description",
    "--load-info": "loads a saved video description",
    "-o": "the app controls file names (use the filename template)",
    "--output": "the app controls file names (use the filename template)",
    "-P": "the app controls the save folder",
    "--paths": "the app controls the save folder",
    "--print-to-file": "writes files outside the app's control",
    "-U": "updates are handled by the app",
    "--update": "updates are handled by the app",
    "--update-to": "updates are handled by the app",
    "--simulate": "nothing would be downloaded",
    "-s": "nothing would be downloaded",
    "--list-formats": "output is not shown here",
    "-F": "output is not shown here",
    "--dump-json": "output is not shown here",
    "-j": "output is not shown here",
    "--dump-single-json": "output is not shown here",
    "-J": "output is not shown here",
    "--get-url": "output is not shown here",
    "-g": "output is not shown here",
    "--print": "output is not shown here",
    "-O": "output is not shown here",
}

# Keys the app manages itself; a raw flag that sets one is dropped.
PROTECTED_KEYS = {
    "outtmpl", "paths", "progress_hooks", "postprocessor_hooks", "logger", "simulate",
    "skip_download_archive", "download_archive", "cookiefile", "cookiesfrombrowser",
    "ffmpeg_location", "quiet", "no_warnings", "noprogress", "consoletitle",
    "load_info_filename", "batchfile", "listformats", "dump_single_json", "forcejson",
    "forceurl", "forceprint", "print_to_file", "exec_cmd", "update_self", "plugin_dirs",
    "ignoreerrors", "color", "noplaylist", "playlist_items",
}
# Keys a power user is allowed to replace outright.
OVERRIDABLE_KEYS = {"format", "format_sort", "format_sort_force", "merge_output_format",
                    "allow_multiple_video_streams", "allow_multiple_audio_streams"}
_AUDIO_KEYS = {"final_ext"}
# Postprocessors that are yt-dlp bookkeeping, not something the user asked for.
_NOISE_POSTPROCESSORS = {"FFmpegConcat"}
_APP_MANAGED_POSTPROCESSORS = {"FFmpegExtractAudio"}
_BLOCKED_POSTPROCESSORS = {"Exec"}


@dataclass
class RawOptions:
    options: dict = field(default_factory=dict)
    errors: List[str] = field(default_factory=list)       # make the text invalid
    warnings: List[str] = field(default_factory=list)     # parsed, but something was dropped

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def count(self) -> int:
        return len(self.options)


def _tokens(text: str) -> Tuple[List[str], List[str]]:
    tokens: List[str] = []
    errors: List[str] = []
    for number, line in enumerate((text or "").splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        try:
            tokens.extend(shlex.split(stripped, comments=False, posix=True))
        except ValueError as error:
            errors.append(f"Line {number}: {error}")
    return tokens, errors


def _flag_name(token: str) -> str:
    return token.split("=", 1)[0] if token.startswith("--") else token


def _denied_short_in_cluster(token: str):
    """V9: a cluster such as -xU or -xa is several short flags. Walk it the
    way optparse does: letters are flags until one takes a value, and the
    rest of the token is that value (so -fbest does not count 'b', 'e', 's',
    't'). Returns the denied flag found, or None."""
    if not token.startswith("-") or token.startswith("--") or len(token) < 3:
        return None
    try:
        from yt_dlp.options import create_parser
        short_opts = create_parser()._short_opt
    except Exception:  # noqa: BLE001 - fall back to the old two-character check
        return None
    for letter in token[1:]:
        flag = "-" + letter
        if flag in DENIED_FLAGS:
            return flag
        option = short_opts.get(flag)
        if option is None or option.takes_value():
            return None
    return None


def _baseline() -> dict:
    import yt_dlp
    return yt_dlp.parse_options([]).ydl_opts


def parse(text: str) -> RawOptions:
    result = RawOptions()
    tokens, errors = _tokens(text)
    result.errors.extend(errors)
    if result.errors or not tokens:
        return result

    for token in tokens:
        if not token.startswith("-"):
            continue
        name = _flag_name(token)
        # "-fbest" style: a short flag glued to its value is still the short flag.
        short = name[:2] if not name.startswith("--") else name
        for candidate in (name, short):
            if candidate in DENIED_FLAGS:
                result.errors.append(f"{candidate} is not allowed: {DENIED_FLAGS[candidate]}.")
                break
        else:
            clustered = _denied_short_in_cluster(token)
            if clustered:
                result.errors.append(f"{clustered} is not allowed: {DENIED_FLAGS[clustered]}.")
    if result.errors:
        return result

    try:
        import yt_dlp
        parsed = yt_dlp.parse_options(tokens)
    except SystemExit:
        result.errors.append("yt-dlp could not read these options.")
        return result
    except Exception as error:  # OptParseError and friends
        message = str(error).strip().splitlines()[-1] if str(error).strip() else "invalid options"
        result.errors.append(message.split(": error: ", 1)[-1])
        return result
    if parsed.urls:
        result.errors.append(
            "Links do not belong here (found: {}). Paste links on the Download page.".format(
                ", ".join(parsed.urls[:2])))
        return result

    base = _baseline()
    kept: Dict[str, object] = {}
    for key, value in parsed.ydl_opts.items():
        if key == "postprocessors":
            continue
        if key.startswith("_") or base.get(key) == value:
            continue          # yt-dlp's own notes, or unchanged defaults
        if key in _AUDIO_KEYS:
            result.warnings.append("Audio extraction is set under Audio format in the app; the flag was ignored.")
            continue
        if key in PROTECTED_KEYS:
            result.warnings.append(f"'{key}' is managed by the app and was ignored.")
            continue
        kept[key] = value

    processors = []
    for pp in parsed.ydl_opts.get("postprocessors") or []:
        key = pp.get("key")
        if key in _NOISE_POSTPROCESSORS:
            continue
        if key in _APP_MANAGED_POSTPROCESSORS:
            continue
        if key in _BLOCKED_POSTPROCESSORS:
            result.errors.append("Running programs after download is not allowed.")
            continue
        processors.append(pp)
    if processors:
        kept["postprocessors"] = processors
    if result.errors:
        return result
    result.options = kept
    return result


# -- active options (what downloads use) --------------------------------------------

_active = RawOptions()
_active_text = ""


def set_active(text: str) -> RawOptions:
    """Parse and remember `text`. Invalid text leaves no options active."""
    global _active, _active_text
    _active_text = text or ""
    _active = parse(_active_text)
    if not _active.ok:
        _active = RawOptions(errors=_active.errors, warnings=_active.warnings)
    return _active


def active_text() -> str:
    return _active_text


def active() -> RawOptions:
    return _active


def apply(options: dict) -> dict:
    """Merge the active raw options into `options` (in place) and return it."""
    raw = _active.options
    if not raw:
        return options
    for key, value in raw.items():
        if key == "postprocessors":
            existing = options.setdefault("postprocessors", [])
            seen = {(p.get("key"), repr(sorted(p.items(), key=lambda kv: kv[0]))) for p in existing}
            for pp in value:
                marker = (pp.get("key"), repr(sorted(pp.items(), key=lambda kv: kv[0])))
                if marker not in seen:
                    existing.append(dict(pp))
        elif key in OVERRIDABLE_KEYS or key not in options:
            options[key] = list(value) if isinstance(value, list) else (
                dict(value) if isinstance(value, dict) else value)
    return options
