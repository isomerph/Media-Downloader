"""Media: audio_processing, video_processing, media_probe, media_verify, media_metadata, media_duplicates, post_rules, format_choice, playlist_selection, raw_options, queue_report.

Merged from separate modules; each section keeps its original name in the banner."""

import csv
import glob
import hashlib
import html
import io
import json
import math
import os
import re
import shlex
import shutil
import stat as stat_module
import subprocess
import tempfile
import threading
import time
import urllib.request
import uuid
from dataclasses import dataclass, field, replace as dataclass_replace
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple
from core.base import tr, VERIFY_SCOPE_OPTIONS
from core.utils import _subprocess_creation_flags, find_bundled_ffprobe, find_ffmpeg, format_size


# ============================================================================
# audio_processing - FFmpeg-based audio post-processing layer.
# ============================================================================

# ---------------------------------------------------------------------------
# Default encoder per output extension
# ---------------------------------------------------------------------------

# Lossless when possible, lossy otherwise. Chosen so a re-encode from a
# processed file never *increases* the size relative to the input codec,
# unless the input was already lossless in which case we keep it lossless.
_EXT_ENCODER = {
    ".mp3":  ["-c:a", "libmp3lame", "-q:a", "2"],
    ".m4a":  ["-c:a", "aac", "-b:a", "192k"],
    ".aac":  ["-c:a", "aac", "-b:a", "192k"],
    ".opus": ["-c:a", "libopus", "-b:a", "128k"],
    ".ogg":  ["-c:a", "libvorbis", "-q:a", "5"],
    ".oga":  ["-c:a", "libvorbis", "-q:a", "5"],
    ".ogv":  ["-c:a", "libvorbis", "-q:a", "5"],
    ".webm": ["-c:a", "libopus", "-b:a", "128k"],
    ".weba": ["-c:a", "libopus", "-b:a", "128k"],
    ".flac": ["-c:a", "flac", "-compression_level", "5"],
    ".wav":  ["-c:a", "pcm_s16le"],
}

# A2: containers that can hold a video stream. When the audio tool's
# output extension is one of these, the input's video stream is
# preserved with -c:v copy; otherwise the video is dropped with -vn.
_VIDEO_CONTAINERS = frozenset({
    ".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi", ".flv",
    ".wmv", ".ts", ".ogv", ".mpg", ".mpeg", ".3gp",
})

# BUG-46: audio containers that can carry an attached cover picture.
_COVER_ART_CONTAINERS = frozenset({".mp3", ".m4a", ".flac"})

def _default_encoder_args(output_path: str) -> list:
    ext = Path(output_path).suffix.lower()
    return list(_EXT_ENCODER.get(ext, ["-c:a", "aac", "-b:a", "192k"]))


# ---------------------------------------------------------------------------
# Options dataclass
# ---------------------------------------------------------------------------

@dataclass
class AudioProcessingOptions:
    """Every knob the audio pipeline exposes.

    All fields default to "no change", so `AudioProcessingOptions()`
    is a no-op that would pass the source through unchanged (aside
    from a re-encode, which is unavoidable once any filter runs).

    Fields are grouped by the review's item number so a future audit
    can map dataclass fields back to the checklist.
    """

    # Item 23: channel handling. At most one of these is used; if both
    # are set, channel_map wins.
    channels: Optional[int] = None          # 1 or 2
    channel_map: Optional[str] = None       # e.g. "stereo|c0=FL|c1=FR"

    # Item 24: sample-rate conversion.
    sample_rate: Optional[int] = None       # 8000..192000

    # Item 25: volume adjustment (dB).
    volume_db: float = 0.0

    # Item 26: fades. Any fade needs the input duration; the runner
    # probes it via ffprobe unless the caller supplies it.
    fade_in_seconds: float = 0.0
    fade_out_seconds: float = 0.0

    # Item 27: silence trimming.
    trim_silence: bool = False
    silence_threshold_db: float = -50.0
    # A1: silence_min_duration is now a UI-only hint. The trim filter
    # uses a fixed small start_duration lookahead (0.05 s) because
    # feeding a larger value into start_duration ate that many seconds
    # of sound off each edge (a 0.5 s setting lost 0.5 s per side).
    # Kept in the dataclass and shown in the dialog so a future refine
    # pass ("only trim silences longer than this") has a field to hook
    # into; nothing in the current pipeline reads it.
    silence_min_duration: float = 0.5

    # Item 28: EBU R128 loudness normalisation (two-pass).
    loudnorm_target_lufs: Optional[float] = None
    loudnorm_true_peak: float = -1.5
    loudnorm_lra: float = 11.0

    # Item 29: ReplayGain 2.0 tag writing. Non-destructive: analyse,
    # then write REPLAYGAIN_* tags via a copy-only pass. Volume is not
    # altered. Kept distinct from item 28 (which *does* alter volume).
    write_replaygain: bool = False
    replaygain_target_lufs: float = -18.0   # RG 2.0 reference

    # Internal: measured loudness from pass 1, populated by the runner.
    _measured_loudness: Optional[dict] = field(default=None, repr=False)


# ---------------------------------------------------------------------------
# Profiles (item 30)
# ---------------------------------------------------------------------------

AUDIO_PROCESSING_PROFILES = {
    "Podcast (mono, -16 LUFS, faded)": AudioProcessingOptions(
        channels=1,
        sample_rate=44100,
        loudnorm_target_lufs=-16.0,
        fade_in_seconds=0.5,
        fade_out_seconds=1.0,
    ),
    "Music (stereo, -14 LUFS)": AudioProcessingOptions(
        channels=2,
        loudnorm_target_lufs=-14.0,
    ),
    "Audiobook (mono, -18 LUFS, gentle fades)": AudioProcessingOptions(
        channels=1,
        sample_rate=44100,
        loudnorm_target_lufs=-18.0,
        fade_in_seconds=0.3,
        fade_out_seconds=0.5,
    ),
    "Speech cleanup (mono, trim silence)": AudioProcessingOptions(
        channels=1,
        sample_rate=44100,
        trim_silence=True,
        silence_threshold_db=-45.0,
        silence_min_duration=0.4,
    ),
    "Tag-only (ReplayGain, no volume change)": AudioProcessingOptions(
        write_replaygain=True,
    ),
}


# ---------------------------------------------------------------------------
# Duration probe
# ---------------------------------------------------------------------------

def _probe_duration(path: str, timeout: float = 30.0) -> Optional[float]:
    """Duration of the input in seconds, or None on failure.

    Uses a minimal ffprobe invocation - the caller (build_ffmpeg_args /
    run_audio_processing) needs the duration to compute fade-out start
    times, and to scale progress. Failure is non-fatal: a missing
    duration just means fade-out is skipped and progress is
    indeterminate."""
    exe = find_bundled_ffprobe()
    if not exe:
        return None
    try:
        result = subprocess.run(
            [
                exe, "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", path,
            ],
            capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
            **_subprocess_creation_flags(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    try:
        value = float(result.stdout.strip())
    except (ValueError, AttributeError):
        return None
    return value if math.isfinite(value) and value > 0 else None


# ---------------------------------------------------------------------------
# Loudness measurement (item 28, pass 1)
# ---------------------------------------------------------------------------

_LOUDNORM_JSON_RE = re.compile(r"\{[^{}]*\"input_i\"[^{}]*\}", re.DOTALL)


def _parse_loudnorm_json(stderr: str) -> Optional[dict]:
    """Extract the loudnorm JSON blob from ffmpeg's stderr output.

    ffmpeg writes the block like:

        {
            "input_i" : "-23.45",
            "input_tp" : "-2.14",
            ...
        }

    Terminated by `[Parsed_loudnorm_0 @ ...]` lines. The regex matches
    only the *braced* portion, ignoring surrounding log noise."""
    m = _LOUDNORM_JSON_RE.search(stderr or "")
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except (json.JSONDecodeError, ValueError):
        return None


def measure_loudness(path: str, options: AudioProcessingOptions,
                      abort_event: Optional[threading.Event] = None,
                      timeout: float = 1800.0) -> dict:
    """Pass 1 of two-pass loudnorm: run the analysis, parse the JSON.

    Returns {ok, measured or None, error, aborted}. measured is the
    dict ffmpeg wrote, ready to feed back into the second pass.
    """
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return {"ok": False, "measured": None, "aborted": False,
                "error": "FFmpeg not found"}
    if options.loudnorm_target_lufs is None:
        return {"ok": False, "measured": None, "aborted": False,
                "error": "loudnorm_target_lufs is not set"}
    args = [
        ffmpeg, "-nostdin", "-hide_banner", "-nostats",
        "-i", path,
        "-af",
        f"loudnorm=I={options.loudnorm_target_lufs}"
        f":TP={options.loudnorm_true_peak}"
        f":LRA={options.loudnorm_lra}"
        ":print_format=json",
        "-f", "null", "-",
    ]
    result = _run_ffmpeg_subprocess(
        args, abort_event=abort_event, timeout=timeout,
    )
    if result.get("aborted"):
        return {"ok": False, "measured": None, "aborted": True,
                "error": "Canceled"}
    if not result["ok"]:
        return {"ok": False, "measured": None, "aborted": False,
                "error": result["error"]}
    measured = _parse_loudnorm_json(result.get("stderr_tail", ""))
    if measured is None:
        return {"ok": False, "measured": None, "aborted": False,
                "error": "Could not parse loudnorm output"}
    return {"ok": True, "measured": measured, "aborted": False, "error": ""}


# ---------------------------------------------------------------------------
# ReplayGain analysis (item 29, analysis phase)
# ---------------------------------------------------------------------------

_EBUR128_I_RE = re.compile(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS")
_EBUR128_PEAK_RE = re.compile(r"Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS")


def _parse_ebur128_summary(stderr: str) -> Optional[dict]:
    """Parse ebur128's end-of-run summary into {integrated_lufs, peak_dbfs}.

    ebur128 writes interim `I: -XX.X LUFS` readings continuously
    during the run (one per second, and at t=0 they're near -70 LUFS
    on any file with even brief silence). Only the *final* Summary
    block carries the true integrated value. Using re.search matched
    the first interim reading, which on a typical file meant a
    measured_lufs of -70 -> ReplayGain gain of +52 dB.

    Strategy: locate the last `Summary:` marker and only parse from
    there. If the marker is absent the whole-output fallback still
    uses findall's last match, which is the best available answer.
    """
    if not stderr:
        return None
    summary_idx = stderr.rfind("Summary:")
    if summary_idx >= 0:
        scope = stderr[summary_idx:]
    else:
        scope = stderr
    i_match = _EBUR128_I_RE.search(scope)
    if i_match is None:
        # No final Summary; fall back to the last I: line in the whole
        # output (better than the first, which is silence).
        all_i = _EBUR128_I_RE.findall(stderr)
        if not all_i:
            return None
        try:
            integrated = float(all_i[-1])
        except ValueError:
            return None
        all_peak = _EBUR128_PEAK_RE.findall(stderr)
        try:
            peak = float(all_peak[-1]) if all_peak else 0.0
        except ValueError:
            peak = 0.0
        return {"integrated_lufs": integrated, "peak_dbfs": peak}
    peak_match = _EBUR128_PEAK_RE.search(scope)
    if peak_match is None:
        return None
    try:
        return {
            "integrated_lufs": float(i_match.group(1)),
            "peak_dbfs": float(peak_match.group(1)),
        }
    except ValueError:
        return None


def measure_replaygain(path: str,
                        abort_event: Optional[threading.Event] = None,
                        timeout: float = 1800.0) -> dict:
    """Analyze the file with ebur128; return RG 2.0 gain/peak.

    Returns {ok, gain_db, peak_linear, aborted, error}. gain_db is
    the delta to apply to hit the -18 LUFS reference (RG 2.0); a
    player that honours the tags applies this at playback time.
    peak_linear is the true-peak converted from dBFS to a linear
    amplitude (the format ReplayGain tags use).
    """
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return {"ok": False, "gain_db": 0.0, "peak_linear": 0.0,
                "aborted": False, "error": "FFmpeg not found"}
    args = [
        ffmpeg, "-nostdin", "-hide_banner", "-nostats",
        "-i", path,
        "-af", "ebur128=peak=true",
        "-f", "null", "-",
    ]
    result = _run_ffmpeg_subprocess(
        args, abort_event=abort_event, timeout=timeout,
    )
    if result.get("aborted"):
        return {"ok": False, "gain_db": 0.0, "peak_linear": 0.0,
                "aborted": True, "error": "Canceled"}
    if not result["ok"]:
        return {"ok": False, "gain_db": 0.0, "peak_linear": 0.0,
                "aborted": False, "error": result["error"]}
    parsed = _parse_ebur128_summary(result.get("stderr_tail", ""))
    if parsed is None:
        return {"ok": False, "gain_db": 0.0, "peak_linear": 0.0,
                "aborted": False, "error": "Could not parse ebur128 output"}
    # ReplayGain 2.0: gain to reach -18 LUFS reference.
    gain_db = -18.0 - parsed["integrated_lufs"]
    peak_linear = 10 ** (parsed["peak_dbfs"] / 20.0)
    return {
        "ok": True, "gain_db": gain_db, "peak_linear": peak_linear,
        "aborted": False, "error": "",
        "integrated_lufs": parsed["integrated_lufs"],
    }


# ---------------------------------------------------------------------------
# Filter-chain builder
# ---------------------------------------------------------------------------

def build_audio_filter_chain(options: AudioProcessingOptions,
                              duration: Optional[float] = None) -> str:
    """Return the -af filter-chain string, or "" if no filters apply.

    Ordering rationale (item 31):

      1. silenceremove   - operates on raw signal; must run before
                           anything that assumes the file "starts at 0".
      2. aresample       - rate conversion.
      3. volume          - a pre-normalisation trim/boost; applied
                           *before* loudnorm so loudnorm has a clean
                           input and a single job to do.
      4. loudnorm        - measures the final chain position.
      5. afade in        - presentation; comes after normalisation so
                           the peak of the fade-in is at target.
      6. afade out       - same reasoning; needs the effective duration
                           *after* silence trim for its start point.

    channel handling:
      * channel_map  -> pan=... goes in the filter chain (arbitrary
                        channel layouts).
      * channels only -> -ac N goes in the *output* args, not the chain,
                        because a straight "downmix to N channels" is
                        cleaner as an output option and matches what a
                        user typing ffmpeg -ac 2 would expect.

    If duration is None, fade_out is skipped (we can't compute the
    start time without it). The caller (run_audio_processing) probes
    the duration before calling this.
    """
    filters = []

    if options.trim_silence:
        thr = f"{options.silence_threshold_db}dB"
        # A1 (regression from the A6 fix): stop_periods=1 does not mean
        # "trim trailing silence and stop". It means "after sound is
        # detected, trim one silence period, then STOP EMITTING OUTPUT".
        # On a 7 s file with tones at 0-2 s and 4-6 s the filter cut
        # output at ~2 s and threw away the second tone entirely -
        # strictly worse than the original (which trimmed mid-pauses
        # but at least kept all tones). stop_periods=-1 fixes that but
        # removes every interior pause, which was the A6 complaint.
        #
        # Correct pattern: the "double-reverse trick".
        #   1. trim leading silence  (start_periods=1 only trims start)
        #   2. areverse
        #   3. trim the (formerly trailing) silence as leading
        #   4. areverse back
        # Interior silences are untouched; only the two edges lose
        # their silent padding.
        #
        # start_duration is a lookahead that eats that many seconds of
        # SOUND at each edge. Feeding silence_min_duration (typically
        # 0.5 s) into it was why 0.5 s per side was being lost. Use a
        # small fixed lookahead so the audio damage is negligible.
        # silence_min_duration is kept in the dataclass and shown in
        # the UI (see the "UI only" note there) but no longer feeds
        # into this filter.
        lookahead = 0.05
        sr = (
            f"silenceremove=start_periods=1:start_duration={lookahead}:"
            f"start_threshold={thr}:detection=peak"
        )
        filters.append(f"{sr},areverse,{sr},areverse")

    if options.channel_map:
        filters.append(f"pan={options.channel_map}")

    if options.sample_rate:
        filters.append(f"aresample={int(options.sample_rate)}")

    if abs(options.volume_db) > 0.01:
        filters.append(f"volume={options.volume_db}dB")

    if options.loudnorm_target_lufs is not None:
        m = options._measured_loudness or {}
        ln = (
            f"loudnorm=I={options.loudnorm_target_lufs}"
            f":TP={options.loudnorm_true_peak}"
            f":LRA={options.loudnorm_lra}"
        )
        # If we have the pass-1 measurements, do a linear-mode second
        # pass - cleaner output, no dynamic compression beyond what
        # the target requires. Without them, fall back to dynamic
        # (single-pass) mode.
        #
        # A4: adjust measured_I / measured_TP by volume_db. The chain
        # applies `volume` BEFORE loudnorm, so the signal loudnorm
        # actually sees is (measured_I + volume_db), not measured_I.
        # Passing the unadjusted value made loudnorm apply
        # (target - measured_I) dB when the correct gain for the
        # post-volume signal is (target - (measured_I + volume_db)).
        # Net effect on output: it landed at (target + volume_db) LUFS
        # instead of target.
        # A silent input makes ffmpeg report "-inf"; a linear pass fed
        # that value fails outright, so fall back to dynamic mode.
        def _finite(key):
            try:
                return math.isfinite(float(m[key]))
            except (KeyError, TypeError, ValueError):
                return False
        if m.get("input_i") is not None and all(
                _finite(k) for k in ("input_i", "input_tp", "input_lra", "input_thresh")):
            try:
                measured_i = float(m["input_i"]) + options.volume_db
            except (TypeError, ValueError):
                measured_i = m["input_i"]
            try:
                measured_tp = float(m["input_tp"]) + options.volume_db
            except (TypeError, ValueError):
                measured_tp = m["input_tp"]
            ln += (
                f":measured_I={measured_i}"
                f":measured_TP={measured_tp}"
                f":measured_LRA={m['input_lra']}"
                f":measured_thresh={m['input_thresh']}"
                f":offset={m.get('target_offset', 0)}"
                ":linear=true"
            )
        filters.append(ln)

    if options.fade_in_seconds > 0.0:
        filters.append(f"afade=t=in:st=0:d={options.fade_in_seconds}")

    if options.fade_out_seconds > 0.0 and duration is not None:
        # After trim, the effective duration is at most `duration`;
        # we conservatively use the original duration for the start
        # point (a fade-out starting too late just means it runs a
        # bit into the trimmed section - not a problem). Being wrong
        # in the other direction - starting too early - would cut
        # audible content, which is worse.
        start = max(0.0, duration - options.fade_out_seconds)
        filters.append(
            f"afade=t=out:st={start}:d={options.fade_out_seconds}"
        )

    return ",".join(filters)


# ---------------------------------------------------------------------------
# Full argv builder
# ---------------------------------------------------------------------------

def build_ffmpeg_args(options: AudioProcessingOptions,
                       input_path: str, output_path: str,
                       duration: Optional[float] = None,
                       codec_args: Optional[list] = None) -> list:
    """Build the full ffmpeg argv for a single processing run.

    codec_args overrides the default per-extension encoder args (used
    by the ReplayGain write-only path, which needs `-c copy`).
    """
    ffmpeg = find_ffmpeg() or "ffmpeg"
    args = [ffmpeg, "-y", "-nostdin", "-hide_banner", "-nostats",
            "-progress", "pipe:1", "-i", str(input_path)]

    chain = build_audio_filter_chain(options, duration)
    if chain:
        args.extend(["-af", chain])

    if codec_args is not None:
        args.extend(codec_args)
    else:
        args.extend(_default_encoder_args(output_path))
        # A2: explicit video-stream handling. The audio processing tool
        # is video-agnostic (its options all target the audio stream);
        # when the input happens to contain video, ffmpeg's default
        # behaviour depends on version and container compatibility -
        # some builds re-encode, others copy. Being explicit:
        #   * video containers get -c:v copy (preserve video as-is)
        #   * audio-only containers get -vn (drop video entirely)
        # Without this a .mp4 in / .mp4 out re-encoded the video to
        # h264 - surprising and lossy for what's labelled an audio tool.
        ext = Path(output_path).suffix.lower()
        if ext in _VIDEO_CONTAINERS:
            args.extend(["-c:v", "copy"])
        elif (ext in _COVER_ART_CONTAINERS
              and Path(str(input_path)).suffix.lower() not in _VIDEO_CONTAINERS):
            # BUG-46: an audio input's only video stream is its embedded
            # cover picture. Keep it instead of dropping it with -vn,
            # which lost the art for good on in-place jobs. "0:v?" is
            # optional, so files without art still work.
            args.extend([
                "-map", "0:a:0", "-map", "0:v?",
                "-c:v", "copy", "-disposition:v:0", "attached_pic",
            ])
        else:
            args.extend(["-vn"])

    # -ac goes in output args (not the filter chain) for the simple
    # "downmix to N channels" case; see build_audio_filter_chain.
    if options.channels and not options.channel_map:
        args.extend(["-ac", str(int(options.channels))])

    args.append(str(output_path))
    return args


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

def _stream_reader(stream, callback, accumulator):
    """Drain a subprocess pipe line-by-line.

    Called from a daemon thread. `callback(line)` runs per line (for
    progress); accumulator.append(line) collects stderr for error
    reporting when the caller cares.
    """
    try:
        for line in iter(stream.readline, b""):
            if callback is not None:
                callback(line)
            if accumulator is not None:
                accumulator.append(line)
    except (OSError, ValueError):
        # Pipe closed during process termination - not an error.
        pass
    finally:
        try:
            stream.close()
        except OSError:
            pass


def _run_ffmpeg_subprocess(args: list,
                            abort_event: Optional[threading.Event] = None,
                            timeout: float = 1800.0,
                            duration: Optional[float] = None,
                            on_progress: Optional[Callable[[float], None]] = None
                            ) -> dict:
    """Execute ffmpeg, honour abort_event, return a result dict.

    Returns {ok, aborted, error, returncode, stderr_tail}.

    Progress: ffmpeg is invoked with -progress pipe:1, so stdout
    carries `out_time_us=N` lines. The reader thread parses those
    into percent-complete and calls on_progress. A caller without a
    duration gets no progress (indeterminate), but the abort path
    still works.
    """
    def progress_line(line: bytes) -> None:
        if not on_progress or not duration:
            return
        text = line.decode("utf-8", errors="replace")
        if text.startswith("out_time_us="):
            try:
                us = int(text.split("=", 1)[1].strip())
            except (ValueError, IndexError):
                return
            pct = min(100.0, (us / 1_000_000.0) / duration * 100.0)
            try:
                on_progress(pct)
            except Exception:  # noqa: BLE001 - never let a UI callback kill the worker
                pass

    try:
        process = subprocess.Popen(
            args,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            **_subprocess_creation_flags(),
        )
    except OSError as e:
        return {"ok": False, "aborted": False, "error": str(e),
                "returncode": -1, "stderr_tail": ""}

    stderr_lines: list = []
    out_thread = threading.Thread(
        target=_stream_reader,
        args=(process.stdout, progress_line, None),
        daemon=True,
    )
    err_thread = threading.Thread(
        target=_stream_reader,
        args=(process.stderr, None, stderr_lines),
        daemon=True,
    )
    out_thread.start()
    err_thread.start()

    started_at = time.monotonic()
    while True:
        if abort_event is not None and abort_event.is_set():
            try:
                process.terminate()
            except OSError:
                pass
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    process.kill()
                except OSError:
                    pass
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
            out_thread.join(timeout=1)
            err_thread.join(timeout=1)
            return {"ok": False, "aborted": True, "error": "Canceled",
                    "returncode": process.returncode,
                    "stderr_tail": b"".join(stderr_lines).decode(
                        "utf-8", errors="replace")}
        if time.monotonic() - started_at > timeout:
            try:
                process.terminate()
            except OSError:
                pass
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    process.kill()
                except OSError:
                    pass
            out_thread.join(timeout=1)
            err_thread.join(timeout=1)
            return {"ok": False, "aborted": False, "error": "Timed out",
                    "returncode": process.returncode,
                    "stderr_tail": b"".join(stderr_lines).decode(
                        "utf-8", errors="replace")}
        try:
            process.wait(timeout=0.25)
            break
        except subprocess.TimeoutExpired:
            continue

    out_thread.join(timeout=2)
    err_thread.join(timeout=2)
    stderr_tail = b"".join(stderr_lines).decode("utf-8", errors="replace")
    if process.returncode != 0:
        return {
            "ok": False, "aborted": False,
            "error": stderr_tail.strip()[-2000:] or "ffmpeg exited with error",
            "returncode": process.returncode,
            "stderr_tail": stderr_tail,
        }
    return {"ok": True, "aborted": False, "error": "",
            "returncode": 0, "stderr_tail": stderr_tail}

def _write_replaygain_mp4(path: str, gain_db: float,
                            peak_linear: float) -> dict:
    """Write ReplayGain tags to an MP4/M4A file via mutagen.

    mp4 stores arbitrary tags as free-form atoms in the
    `----:com.apple.iTunes:*` namespace. mutagen.mp4.MP4 exposes those
    as dict entries keyed by the full atom name; the value is a list
    of utf-8 bytes.

    mutagen is a declared dependency (used by the Opus/FLAC
    container-embedding path in options_panel). If it isn't
    installed, the caller sees a clear error instead of silently
    losing the tags."""
    try:
        from mutagen.mp4 import MP4
    except ImportError:
        return {
            "ok": False, "aborted": False,
            "error": "mutagen is required for MP4/M4A ReplayGain tags",
        }
    try:
        audio = MP4(path)
        audio["----:com.apple.iTunes:REPLAYGAIN_TRACK_GAIN"] = [
            f"{gain_db:+.2f} dB".encode("utf-8"),
        ]
        audio["----:com.apple.iTunes:REPLAYGAIN_TRACK_PEAK"] = [
            f"{peak_linear:.6f}".encode("utf-8"),
        ]
        audio["----:com.apple.iTunes:REPLAYGAIN_REFERENCE_LOUDNESS"] = [
            b"-18.0 LUFS",
        ]
        audio.save()
        return {"ok": True, "error": "", "aborted": False}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e), "aborted": False}

def _write_replaygain_tags(path: str, gain_db: float, peak_linear: float,
                            abort_event: Optional[threading.Event] = None
                            ) -> dict:
    """Copy the audio stream, rewriting the metadata with RG tags.

    MP4/M4A is handled by mutagen (see _write_replaygain_mp4) because
    ffmpeg's -metadata writes to the wrong atom table for those
    formats; players don't find ReplayGain tags written by ffmpeg
    into MP4. MP3 / FLAC / Ogg / Opus go through ffmpeg's -c copy
    path, which works correctly for all of those containers."""
    suffix = Path(path).suffix.lower()
    if suffix in (".m4a", ".mp4", ".m4b", ".mov"):
        return _write_replaygain_mp4(path, gain_db, peak_linear)
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return {"ok": False, "error": "FFmpeg not found", "aborted": False}
    tmp = path + "." + uuid.uuid4().hex[:8] + ".rg-tmp" + Path(path).suffix
    args = [
        ffmpeg, "-y", "-nostdin", "-hide_banner", "-nostats",
        "-i", path, "-c", "copy",
        "-metadata", f"REPLAYGAIN_TRACK_GAIN={gain_db:+.2f} dB",
        "-metadata", f"REPLAYGAIN_TRACK_PEAK={peak_linear:.6f}",
        "-metadata", "REPLAYGAIN_REFERENCE_LOUDNESS=-18.0 LUFS",
        tmp,
    ]
    result = _run_ffmpeg_subprocess(args, abort_event=abort_event)
    if result.get("aborted"):
        try:
            Path(tmp).unlink(missing_ok=True)
        except OSError:
            pass
        return {"ok": False, "error": "Canceled", "aborted": True}
    if not result["ok"]:
        try:
            Path(tmp).unlink(missing_ok=True)
        except OSError:
            pass
        return {"ok": False, "error": result["error"], "aborted": False}
    try:
        os.replace(tmp, path)
    except OSError as e:
        try:
            Path(tmp).unlink(missing_ok=True)
        except OSError:
            pass
        return {"ok": False, "error": f"Could not replace: {e}", "aborted": False}
    return {"ok": True, "error": "", "aborted": False}

def _run_tag_only(input_path: str, output_path: str,
                   abort_event: Optional[threading.Event] = None) -> dict:
    """ReplayGain-only pipeline: copy → measure → tag, no re-encode.

    The audio stream is never touched: ffmpeg's `-c copy` in
    _write_replaygain_tags rewrites metadata atoms only. Result: the
    output file has the same audio hash as the input (when the output
    path differs, the input is byte-copied first).
    """
    input_p = Path(input_path)
    output_p = Path(output_path)
    if not input_p.is_file():
        return {
            "ok": False, "aborted": False, "error": "Input file not found",
            "output_path": str(output_p),
        }
    # If the destination is a different path, byte-copy first so the
    # tag write modifies the destination, not the source.
    if str(input_p.resolve()) != str(output_p.resolve()):
        try:
            shutil.copy2(str(input_p), str(output_p))
        except OSError as e:
            return {
                "ok": False, "aborted": False,
                "error": f"Copy failed: {e}",
                "output_path": str(output_p),
            }
    rg = measure_replaygain(str(output_p), abort_event=abort_event)
    if rg.get("aborted"):
        return {
            "ok": False, "aborted": True, "error": "Canceled",
            "output_path": str(output_p),
        }
    if not rg["ok"]:
        return {
            "ok": False, "aborted": False,
            "error": f"ReplayGain analysis failed: {rg['error']}",
            "output_path": str(output_p),
        }
    tag_result = _write_replaygain_tags(
        str(output_p), rg["gain_db"], rg["peak_linear"],
        abort_event=abort_event,
    )
    if tag_result.get("aborted"):
        return {
            "ok": False, "aborted": True, "error": "Canceled",
            "output_path": str(output_p),
        }
    if not tag_result["ok"]:
        return {
            "ok": False, "aborted": False,
            "error": f"ReplayGain tag write failed: {tag_result['error']}",
            "output_path": str(output_p),
        }
    return {
        "ok": True, "aborted": False, "error": "",
        "output_path": str(output_p),
    }

def _replaygain_failure(path: Path, output_p: Path, abort_event=None) -> Optional[dict]:
    """Measure and tag `path`; return a failure result dict, or None on success.

    Runs on the temp file for in-place jobs so the original is only
    replaced once every step has succeeded."""
    rg = measure_replaygain(str(path), abort_event=abort_event)
    if rg.get("aborted"):
        return {"ok": False, "aborted": True, "error": "Canceled",
                "output_path": str(output_p)}
    if not rg["ok"]:
        return {"ok": False, "aborted": False,
                "error": f"ReplayGain analysis failed: {rg['error']}",
                "output_path": str(output_p)}
    tag = _write_replaygain_tags(
        str(path), rg["gain_db"], rg["peak_linear"], abort_event=abort_event,
    )
    if tag.get("aborted"):
        return {"ok": False, "aborted": True, "error": "Canceled",
                "output_path": str(output_p)}
    if not tag["ok"]:
        return {"ok": False, "aborted": False,
                "error": f"ReplayGain tag write failed: {tag['error']}",
                "output_path": str(output_p)}
    return None


def _run_trim_then_fade(options: AudioProcessingOptions,
                         input_p: Path, output_p: Path,
                         original_duration: Optional[float],
                         *, abort_event: Optional[threading.Event] = None,
                         on_progress: Optional[Callable[[float], None]] = None,
                         temp_output: Optional[Path] = None,
                         ) -> dict:
    """Two-stage trim + fade-out pipeline (A7).

    Stage 1: apply only the trim filter, writing to a temp file.
    Stage 2: apply the remaining filters (volume, loudnorm, fades,
    resample, channel layout) to the trimmed file, using the trimmed
    duration for the fade-out start time.

    Without this two-stage split, the fade-out start was computed from
    the *original* duration: on a 7 s source trimmed to 4.5 s, a 2 s
    fade would start at 5.0 s — past the end of the file — and no
    fade would be applied at all.
    """
    # Stage 1: trim only. No fades, no volume, no loudnorm, no
    # resample, no channel mapping — those run in stage 2 on the
    # already-trimmed file.
    stage1_options = dataclass_replace(
        options,
        fade_in_seconds=0.0,
        fade_out_seconds=0.0,
        volume_db=0.0,
        loudnorm_target_lufs=None,
        _measured_loudness=None,
        channels=None,
        channel_map=None,
        sample_rate=None,
        write_replaygain=False,
    )
    # Temp file in the destination directory so the eventual rename
    # stays on the same filesystem.
    stage1_target = output_p.with_name(
        output_p.stem + "." + uuid.uuid4().hex[:8] + ".trim_tmp" + output_p.suffix,
    )
    try:
        args1 = build_ffmpeg_args(
            stage1_options, str(input_p), str(stage1_target),
            duration=original_duration,
        )
        result1 = _run_ffmpeg_subprocess(
            args1, abort_event=abort_event, timeout=1800.0,
        )
        if result1.get("aborted"):
            return {"ok": False, "aborted": True, "error": "Canceled",
                    "output_path": str(output_p)}
        if not result1["ok"]:
            return {"ok": False, "aborted": False,
                    "error": f"Trim stage failed: {result1['error']}",
                    "output_path": str(output_p)}

        trimmed_duration = _probe_duration(str(stage1_target))
        if trimmed_duration is None:
            # Trim may not have changed the length — fall back to the
            # original duration rather than skipping the fade.
            trimmed_duration = original_duration

        # Stage 2: everything except the (already-applied) trim.
        stage2_options = dataclass_replace(options, trim_silence=False)
        stage2_target = temp_output if temp_output is not None else output_p
        args2 = build_ffmpeg_args(
            stage2_options, str(stage1_target), str(stage2_target),
            duration=trimmed_duration,
        )
        result2 = _run_ffmpeg_subprocess(
            args2, abort_event=abort_event, duration=trimmed_duration,
            on_progress=on_progress,
        )
        if result2.get("aborted"):
            return {"ok": False, "aborted": True, "error": "Canceled",
                    "output_path": str(output_p)}
        if not result2["ok"]:
            return {"ok": False, "aborted": False,
                    "error": f"Fade stage failed: {result2['error']}",
                    "output_path": str(output_p)}

        # ReplayGain runs on the temp file for in-place jobs, so the
        # original is replaced only after every step has succeeded.
        if options.write_replaygain:
            failure = _replaygain_failure(
                temp_output if temp_output is not None else output_p,
                output_p, abort_event,
            )
            if failure is not None:
                if temp_output is not None:
                    try:
                        temp_output.unlink(missing_ok=True)
                    except OSError:
                        pass
                return failure

        if temp_output is not None:
            try:
                os.replace(temp_output, output_p)
            except OSError as e:
                try:
                    temp_output.unlink(missing_ok=True)
                except OSError:
                    pass
                return {"ok": False, "aborted": False,
                        "error": f"Could not finalize output: {e}",
                        "output_path": str(output_p)}

        return {"ok": True, "aborted": False, "error": "",
                "output_path": str(output_p)}
    finally:
        try:
            stage1_target.unlink(missing_ok=True)
        except OSError:
            pass

_CHANNEL_MAP_RE = re.compile(r"[A-Za-z0-9_|=+*.<> -]+")


def is_valid_channel_map(text: str) -> bool:
    """V8: the map goes straight into `pan=...`. Anything with a comma,
    semicolon, quote or bracket would add extra filters to the chain."""
    return bool(_CHANNEL_MAP_RE.fullmatch(str(text or "").strip()))


def run_audio_processing(options: AudioProcessingOptions,
                          input_path: str, output_path: str,
                          abort_event: Optional[threading.Event] = None,
                          on_progress: Optional[Callable[[float], None]] = None,
                          ) -> dict:
    """Full pipeline: probe → (measure loudness) → process → (write RG tags).

    Returns a dict {ok, aborted, error, output_path}.

    If `input_path == output_path`, the output is written to a temp
    file next to it and atomically renamed on success - a failure part
    way through never leaves the original clobbered.

    If loudnorm is enabled, `measure_loudness` runs first; if that
    fails or is canceled, we abort before touching the destination.

    If ReplayGain is enabled, tags are written to the (already
    processed) output as a final step.
    """
    input_p = Path(input_path)
    output_p = Path(output_path)
    if not input_p.is_file():
        return {"ok": False, "aborted": False, "error": "Input file not found",
                "output_path": str(output_p)}
    if options.channel_map and not is_valid_channel_map(options.channel_map):
        return {"ok": False, "aborted": False,
                "error": "Invalid channel map. Use a layout and assignments such as "
                         "stereo|c0=FL|c1=FR (letters, digits and | = + * . - < > only).",
                "output_path": str(output_p)}

    overwrite_in_place = (
        input_p.resolve() == output_p.resolve()
    )
    actual_output = output_p
    temp_output: Optional[Path] = None
    if overwrite_in_place:
        # C01: an unguessable name, so nobody can pre-place a symlink there.
        temp_output = output_p.with_name(
            output_p.name + "." + uuid.uuid4().hex[:8] + ".tmp" + output_p.suffix
        )
        actual_output = temp_output

    duration = _probe_duration(str(input_p))
    working = options

    # Item 29: tag-only mode. When *only* write_replaygain is set (no
    # filters, no rate change, no volume, no loudnorm), skip the
    # re-encode entirely. measure_replaygain reads the source, then
    # _write_replaygain_tags writes the tags with -c copy - the audio
    # bytes are never touched. Before this check, even a tag-only run
    # went through the full ffmpeg encode path, changing the audio
    # hash of every file processed.
    tag_only = (
        options.write_replaygain
        and options.channels is None
        and not options.channel_map
        and options.sample_rate is None
        and abs(options.volume_db) < 0.01
        and options.fade_in_seconds <= 0.0
        and options.fade_out_seconds <= 0.0
        and not options.trim_silence
        and options.loudnorm_target_lufs is None
    )
    if tag_only:
        return _run_tag_only(
            str(input_p), str(output_p), abort_event=abort_event,
        )

    # Item 28: two-pass loudnorm. Measure first, then pass the values
    # into the second pass via _measured_loudness.
    if options.loudnorm_target_lufs is not None:
        measured = measure_loudness(
            str(input_p), options, abort_event=abort_event,
        )
        if measured.get("aborted"):
            return {"ok": False, "aborted": True, "error": "Canceled",
                    "output_path": str(output_p)}
        if not measured["ok"]:
            return {"ok": False, "aborted": False,
                    "error": f"Loudness analysis failed: {measured['error']}",
                    "output_path": str(output_p)}
        working = dataclass_replace(options,
                                    _measured_loudness=measured["measured"])

    # A7: when both trim and fade-out are enabled, the fade-out start
    # time can't be computed from the *original* duration. Trim
    # reduces the file, and the fade needs to start from the trimmed
    # length. Do the trim as a first stage, probe the result, then
    # apply the fade (and any other remaining filters) to the trimmed
    # temp file.
    if working.trim_silence and working.fade_out_seconds > 0.0:
        return _run_trim_then_fade(
            working, input_p, output_p, duration,
            abort_event=abort_event, on_progress=on_progress,
            temp_output=temp_output,
        )

    args = build_ffmpeg_args(
        working, str(input_p), str(actual_output), duration=duration,
    )
    result = _run_ffmpeg_subprocess(
        args, abort_event=abort_event, duration=duration,
        on_progress=on_progress,
    )
    if result.get("aborted"):
        if temp_output is not None:
            try:
                temp_output.unlink(missing_ok=True)
            except OSError:
                pass
        return {"ok": False, "aborted": True, "error": "Canceled",
                "output_path": str(output_p)}
    if not result["ok"]:
        if temp_output is not None:
            try:
                temp_output.unlink(missing_ok=True)
            except OSError:
                pass
        return {"ok": False, "aborted": False,
                "error": result["error"], "output_path": str(output_p)}

    # ReplayGain runs on the temp file for in-place jobs: the original is
    # replaced only after every step (encode, analysis, tagging) succeeded.
    if options.write_replaygain:
        failure = _replaygain_failure(actual_output, output_p, abort_event)
        if failure is not None:
            if temp_output is not None:
                try:
                    temp_output.unlink(missing_ok=True)
                except OSError:
                    pass
            return failure

    # Atomic rename when we wrote to a temp file.
    if temp_output is not None:
        try:
            os.replace(temp_output, output_p)
        except OSError as e:
            try:
                temp_output.unlink(missing_ok=True)
            except OSError:
                pass
            return {"ok": False, "aborted": False,
                    "error": f"Could not finalize output: {e}",
                    "output_path": str(output_p)}

    return {"ok": True, "aborted": False, "error": "",
            "output_path": str(output_p)}

# ============================================================================
# video_processing - FFmpeg-based video post-processing layer.
# ============================================================================

# Reuse the audio module's mature subprocess plumbing rather than
# duplicating ~150 lines. Both modules run ffmpeg the same way; the
# only difference is the argv they build.


# ---------------------------------------------------------------------------
# Module constants
# ---------------------------------------------------------------------------

# Codec family -> (software encoder, [hardware encoders], [stream-copy
# source codec_names]). Stream copy is only possible when the source
# codec_name matches one of the "copy" names for the chosen family -
# that's how a user picking "H.264" on an H.264 source gets a
# container-remux instead of a re-encode.
_CODEC_FAMILIES: dict = {
    "copy":   (None,       [], []),
    "h264":   ("libx264",  ["h264_nvenc", "h264_qsv", "h264_amf", "h264_videotoolbox"],
               ["h264", "avc1"]),
    "h265":   ("libx265",  ["hevc_nvenc", "hevc_qsv", "hevc_amf", "hevc_videotoolbox"],
               ["hevc", "h265"]),
    "vp9":    ("libvpx-vp9", [], ["vp9"]),
    "av1":    ("libsvtav1", ["av1_nvenc", "av1_qsv"],
               ["av1", "av01"]),
}

CODEC_DISPLAY = {
    "copy": "Copy (no re-encode)",
    "h264": "H.264 (AVC)",
    "h265": "H.265 (HEVC)",
    "vp9":  "VP9",
    "av1":  "AV1",
}

# Software encoder -> available presets. Used to shape the encoder
# arguments; not every encoder accepts every preset name.
_ENCODER_PRESETS = {
    "libx264":      ["ultrafast", "superfast", "veryfast", "faster", "fast",
                     "medium", "slow", "slower", "veryslow"],
    "libx265":      ["ultrafast", "superfast", "veryfast", "faster", "fast",
                     "medium", "slow", "slower", "veryslow"],
    "libvpx-vp9":   ["realtime", "good", "best"],
    "libsvtav1":    ["0", "4", "6", "8", "10", "12"],
    "h264_nvenc":   ["p1", "p2", "p3", "p4", "p5", "p6", "p7"],
    "hevc_nvenc":   ["p1", "p2", "p3", "p4", "p5", "p6", "p7"],
    "av1_nvenc":    ["p1", "p2", "p3", "p4", "p5", "p6", "p7"],
    "h264_qsv":     ["veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"],
    "hevc_qsv":     ["veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"],
    "h264_amf":     ["speed", "balanced", "quality"],
    "hevc_amf":     ["speed", "balanced", "quality"],
    "h264_videotoolbox": [],
    "hevc_videotoolbox": [],
}

DEFAULT_PRESET_BY_ENCODER = {
    "libx264": "medium",
    "libx265": "medium",
    "libvpx-vp9": "good",
    "libsvtav1": "6",
    "h264_nvenc": "p4",
    "hevc_nvenc": "p4",
    "av1_nvenc": "p4",
    "h264_qsv": "medium",
    "hevc_qsv": "medium",
    "h264_amf": "balanced",
    "hevc_amf": "balanced",
}

# Compression presets (item 33). Each is a full recipe: encoder,
# quality mode + value, and a preset. Picking one overwrites the
# corresponding fields, but they stay individually editable.
COMPRESSION_PRESETS = {
    "Balanced (H.264, CRF 23)": {
        "video_codec": "h264", "quality_mode": "crf", "crf": 23,
        "encoder_preset": "medium",
    },
    "Small file (H.264, CRF 28)": {
        "video_codec": "h264", "quality_mode": "crf", "crf": 28,
        "encoder_preset": "slow",
    },
    "High quality (H.264, CRF 18)": {
        "video_codec": "h264", "quality_mode": "crf", "crf": 18,
        "encoder_preset": "slow",
    },
    "Most compatible (H.264 MP4)": {
        "video_codec": "h264", "quality_mode": "crf", "crf": 20,
        "encoder_preset": "medium", "force_yuv420p": True,
    },
    "Efficient (H.265, CRF 22)": {
        "video_codec": "h265", "quality_mode": "crf", "crf": 22,
        "encoder_preset": "slow",
    },
    "VP9 (web-friendly)": {
        "video_codec": "vp9", "quality_mode": "crf", "crf": 32,
        "encoder_preset": "good",
    },
}

DEINTERLACE_FILTERS = ["yadif", "bwdif"]
TONEMAP_METHODS = ["zscale", "libplacebo"]
SPLIT_MODES = ["none", "time", "size"]
ROTATE_OPTIONS = [0, 90, 180, 270]
INTERPOLATE_TARGETS = [30, 60, 90, 120]


# ---------------------------------------------------------------------------
# Options dataclass
# ---------------------------------------------------------------------------

@dataclass
class VideoProcessingOptions:
    """Every knob the video pipeline exposes.

    All fields default to "no change", so `VideoProcessingOptions()`
    is a no-op. The `video_codec = "copy"` default makes the naive
    instantiation actually useful: it means "remux the container with
    no re-encode", which is what a user who opens the dialog and only
    changes container format expects.

    Field grouping matches the review's item numbers so a future audit
    can map dataclass fields back to the checklist.
    """

    # Item 32: re-encode settings. `video_codec` picks the codec family
    # ("copy" for stream copy). `quality_mode` selects between the
    # three mutually-exclusive quality targets: "crf", "bitrate", or
    # "size". Exactly one of the three value fields is read, based on
    # `quality_mode`.
    video_codec: str = "copy"
    quality_mode: str = "crf"
    crf: int = 23
    bitrate_kbps: Optional[int] = None
    target_size_mb: Optional[float] = None
    encoder_preset: Optional[str] = None

    # Item 39: hardware encoding. When True, the software encoder for
    # `video_codec` is replaced by the first available hardware variant
    # from _CODEC_FAMILIES. If no hardware encoder is available at run
    # time, the pipeline silently falls back to software (a log line is
    # emitted by the runner).
    use_hardware_encoder: bool = False
    hardware_encoder: Optional[str] = None  # explicit override

    # Item 32: resolution. Either dimension may be None, meaning "keep
    # the source's". `scale_mode` controls how a single target dimension
    # interacts with the other one: "exact" forces both (with padding
    # or cropping to fit aspect ratio), "fit" preserves aspect ratio.
    target_width: Optional[int] = None
    target_height: Optional[int] = None
    scale_mode: str = "fit"  # "fit" | "exact"

    # Item 32: frame rate. `target_fps` is overridden by
    # `interpolate_to_fps` when both are set (interpolation already
    # changes the fps).
    target_fps: Optional[float] = None

    # Item 34: geometry.
    rotate: int = 0                       # 0, 90, 180, 270
    flip_horizontal: bool = False
    flip_vertical: bool = False
    crop_width: Optional[int] = None
    crop_height: Optional[int] = None
    crop_x: int = 0
    crop_y: int = 0

    # Item 35: split output.
    split_mode: str = "none"              # "none" | "time" | "size"
    split_seconds: Optional[int] = None
    split_size_mb: Optional[int] = None

    # Item 36: HDR→SDR tone-mapping.
    tonemap_hdr: bool = False
    tonemap_method: str = "zscale"        # "zscale" | "libplacebo"

    # Item 37: deinterlace.
    deinterlace: bool = False
    deinterlace_filter: str = "yadif"     # "yadif" | "bwdif"

    # Item 41: frame interpolation. Overrides `target_fps`.
    interpolate_to_fps: Optional[float] = None

    # Item 33 + 40: convenience. `force_yuv420p` pins the output pixel
    # format to yuv420p, which is what makes "Most compatible" broadly
    # playable. `force_faststart` adds -movflags +faststart for MP4.
    force_yuv420p: bool = False
    force_faststart: bool = False

    # Internal: the source's probed info, populated by the runner.
    # Not part of the dataclass's "user intent" - it's cached here so
    # build_video_filter_chain and can_stream_copy can consult it
    # without re-probing.
    _source_info: Optional[dict] = field(default=None, repr=False)


# ---------------------------------------------------------------------------
# Probe
# ---------------------------------------------------------------------------

def probe_video_info(path: str, timeout: float = 30.0) -> dict:
    """Probe a video file for the fields the pipeline needs.

    Returns a dict with these keys (None when the value couldn't be
    determined):

        duration        seconds
        bitrate_kbps    overall bitrate
        width, height   video pixel dimensions
        fps             average frame rate
        vcodec          codec_name string ("h264", "hevc", "vp9", "av1", ...)
        pix_fmt         pixel format string
        color_transfer  "smpte2084" / "arib-std-b67" / "bt709" / ...
        field_order     "progressive", "tt", "bb", "tb", "bt", None
        has_audio       bool

    Returns {} on any probe failure - callers treat that as "probe
    failed", which is the same as "all fields None". Never raises.
    """
    exe = find_bundled_ffprobe()
    if not exe:
        return {}
    try:
        result = subprocess.run(
            [
                exe, "-v", "error", "-show_streams", "-show_format",
                "-of", "json", path,
            ],
            capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
            **_subprocess_creation_flags(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if result.returncode != 0:
        return {}
    try:
        data = json.loads(result.stdout)
    except (json.JSONDecodeError, ValueError):
        return {}

    info: dict = {}
    fmt = data.get("format") or {}
    try:
        info["duration"] = float(fmt.get("duration") or 0) or None
        if info["duration"] is not None and not math.isfinite(info["duration"]):
            info["duration"] = None
    except (TypeError, ValueError):
        info["duration"] = None
    try:
        info["bitrate_kbps"] = int(int(fmt.get("bit_rate") or 0) / 1000) or None
    except (TypeError, ValueError):
        info["bitrate_kbps"] = None

    video_stream = next(
        (s for s in data.get("streams") or [] if s.get("codec_type") == "video"),
        None,
    )
    audio_stream = next(
        (s for s in data.get("streams") or [] if s.get("codec_type") == "audio"),
        None,
    )
    if video_stream:
        info["width"] = video_stream.get("width")
        info["height"] = video_stream.get("height")
        info["vcodec"] = (video_stream.get("codec_name") or "").lower() or None
        info["pix_fmt"] = video_stream.get("pix_fmt")
        info["color_transfer"] = (
            (video_stream.get("color_transfer") or "").lower() or None
        )
        info["field_order"] = (
            (video_stream.get("field_order") or "").lower() or None
        )
        fps_str = (
            video_stream.get("avg_frame_rate")
            or video_stream.get("r_frame_rate")
            or ""
        )
        try:
            num, _, den = fps_str.partition("/")
            info["fps"] = (
                float(num) / float(den)
                if den and float(den) > 0
                else (float(num) if num else None)
            )
        except (ValueError, ZeroDivisionError):
            info["fps"] = None
        if info["fps"] is not None and (not math.isfinite(info["fps"]) or info["fps"] <= 0):
            info["fps"] = None
    else:
        info["width"] = info["height"] = info["vcodec"] = None
        info["pix_fmt"] = info["color_transfer"] = info["field_order"] = None
        info["fps"] = None

    info["has_audio"] = audio_stream is not None
    try:
        info["audio_bitrate_kbps"] = (
            int(int((audio_stream or {}).get("bit_rate") or 0) / 1000) or None
        )
    except (TypeError, ValueError):
        info["audio_bitrate_kbps"] = None
    return info


# ---------------------------------------------------------------------------
# Hardware encoder detection (item 39)
# ---------------------------------------------------------------------------

_HW_ENCODER_NAMES = (
    "h264_nvenc", "hevc_nvenc", "av1_nvenc",
    "h264_qsv", "hevc_qsv", "av1_qsv",
    "h264_amf", "hevc_amf",
    "h264_videotoolbox", "hevc_videotoolbox",
    "h264_vaapi", "hevc_vaapi",
)


def detect_hardware_encoders() -> dict:
    """Detect which hardware H.264 / H.265 / AV1 encoders are compiled
    into the ffmpeg binary the app uses.

    Returns {encoder_name: True} for every encoder present. Empty dict
    when ffmpeg is missing or its -encoders output can't be parsed.
    Cached per-process (the ffmpeg binary doesn't change at runtime).
    """
    global _HW_ENCODER_CACHE
    if _HW_ENCODER_CACHE is not None:
        return _HW_ENCODER_CACHE

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        _HW_ENCODER_CACHE = {}
        return _HW_ENCODER_CACHE
    try:
        result = subprocess.run(
            [ffmpeg, "-hide_banner", "-encoders"],
            capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=10,
            **_subprocess_creation_flags(),
        )
    except (OSError, subprocess.TimeoutExpired):
        _HW_ENCODER_CACHE = {}
        return _HW_ENCODER_CACHE
    if result.returncode != 0:
        _HW_ENCODER_CACHE = {}
        return _HW_ENCODER_CACHE

    output = result.stdout or ""
    present = {}
    for name in _HW_ENCODER_NAMES:
        # "V....D h264_nvenc" etc. Anchor on whitespace + name +
        # end-of-token so a substring like "h264_nvenc_old" doesn't
        # accidentally match.
        if re.search(rf"\s{re.escape(name)}\s", output):
            present[name] = True
    _HW_ENCODER_CACHE = present
    return present


_HW_ENCODER_CACHE: Optional[dict] = None
# V5: separate cache for the "does this encoder actually work on
# this machine?" test. Populated lazily by _verify_hw_encoder, only
# when the user actually requests a hardware encoder - keeping dialog
# open fast on machines that never pick hardware.
_HW_VERIFIED_CACHE: dict = {}


def _verify_hw_encoder(ffmpeg: str, encoder: str) -> bool:
    """Test-encode one 32x32 frame with `encoder`. Returns True when
    it succeeds. Encoders compiled into ffmpeg but lacking a usable
    GPU / driver fail here (NVENC without a GPU, QSV without Intel,
    VAAPI without a device) and are skipped by _pick_encoder.

    Cached in _HW_VERIFIED_CACHE so a batch of N videos doesn't spawn
    N subprocesses. The result can't change within a session."""
    if encoder in _HW_VERIFIED_CACHE:
        return _HW_VERIFIED_CACHE[encoder]
    try:
        result = subprocess.run(
            [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
             "-f", "lavfi", "-i", "color=c=black:s=32x32:d=0.04",
             "-frames:v", "1", "-c:v", encoder, "-f", "null", "-"],
            capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=5,
            **_subprocess_creation_flags(),
        )
        ok = result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    _HW_VERIFIED_CACHE[encoder] = ok
    return ok


def reset_hardware_encoder_cache() -> None:
    """Clear the detected-encoders cache. Only tests should need this -
    production code never changes ffmpeg binaries mid-run."""
    global _HW_ENCODER_CACHE
    _HW_ENCODER_CACHE = None
    _HW_VERIFIED_CACHE.clear()


# ---------------------------------------------------------------------------
# Filter chain builder
# ---------------------------------------------------------------------------

def build_video_filter_chain(options: VideoProcessingOptions,
                              source_info: Optional[dict] = None) -> str:
    """Return the -vf filter-chain string, or "" if no filters apply.

    The chain is built in the fixed order documented at the top of the
    module. Each step is guarded by its own options check so an unused
    step contributes nothing.

    `source_info` (optional) supplies the source resolution, frame rate,
    and color metadata. Without it, the deinterlace and tonemap steps
    still work (they don't need those fields), but the scale-mode
    "fit" path can only scale both dimensions - see the fit branch.
    """
    source_info = source_info or {}
    filters: List[str] = []

    # -- 1. Deinterlace (item 37). Must run first: every later filter
    # expects progressive frames. Running scale before deinterlace
    # doubles the comb artifacts before they're removed.
    if options.deinterlace:
        # yadif is fast, one-frame lookahead, good quality on most
        # sources. bwdif is slower but better at preserving detail on
        # high-motion footage. Both accept mode=send_field, which
        # halves the frame duration while keeping the frame count -
        # that's the "deinterlace without changing fps" behaviour most
        # users expect. mode=send_frame keeps the original fps but
        # loses one field's worth of temporal resolution.
        deint = options.deinterlace_filter or "yadif"
        if deint not in DEINTERLACE_FILTERS:
            deint = "yadif"
        filters.append(f"{deint}=mode=send_frame:parity=auto:deint=all")

    # -- 2. HDR→SDR (item 36). Both approaches need to run on the
    # source's original pixel format - if a scale filter ran first, the
    # tonemapper would be operating on already-lossy RGB8 data and the
    # output would have clipped highlights.
    #
    # V3 fix: zscale needs a known input transfer function. On a
    # *probed* source with no colour tags, it fails at run time with
    # "no packets" - the filterchain rejects the input and the whole
    # run produces nothing. Skip the tonemap when the probe
    # positively returned a non-HDR transfer, and log a note in the
    # caller (run_video_processing).
    #
    # An *empty* source_info is treated as "not probed" rather than
    # "probed and untagged": the unit tests, and any future caller
    # that doesn't probe first, still get the filter chain the way
    # the options ask for it. `run_video_processing` always probes,
    # so the production path never sees the empty case.
    _HDR_TRANSFERS = ("smpte2084", "arib-std-b67", "smpte428")
    _source_transfer = (
        (source_info.get("color_transfer") or "").lower()
    )
    _probed = bool(source_info)
    _should_tonemap = options.tonemap_hdr and (
        not _probed or _source_transfer in _HDR_TRANSFERS
    )
    if _should_tonemap:
        method = options.tonemap_method or "zscale"
        if method == "libplacebo":
            # Single-filter route. Requires a libplacebo-enabled ffmpeg
            # build; on builds without it, ffmpeg errors out and the
            # runner surfaces the error. That's preferable to silently
            # falling back to zscale, which produces visibly different
            # output.
            filters.append(
                "libplacebo=tonemapping=bt.2390:colorspace=bt709"
                ":color_primaries=bt709:color_trc=bt709"
            )
        else:
            # zscale route: two zscale passes with a tonemap in
            # between. The linear intermediate (format=gbrpf32le) is
            # what preserves the highlight roll-off; without it the
            # tonemapper operates on gamma-encoded values and clips.
            filters.append(
                "zscale=t=linear:npl=100,format=gbrpf32le,"
                "zscale=p=bt709,tonemap=tonemap=hable:desat=0,"
                "zscale=t=bt709:m=bt709:r=tv,format=yuv420p"
            )

    # -- 3. Crop (item 34). Reduces the source region before scale.
    # Doing it after scale would force the scaler to process pixels
    # that are about to be thrown away.
    if options.crop_width and options.crop_height:
        x = max(0, options.crop_x)
        y = max(0, options.crop_y)
        filters.append(
            f"crop={int(options.crop_width)}:{int(options.crop_height)}:{x}:{y}"
        )

    # -- 4. Rotate (item 34). transpose changes the effective
    # dimensions, so it must precede scale - otherwise a "1920x1080
    # target" on a rotated 90-degree source would produce a 1920x1080
    # portrait video (wrong) instead of a 1080x1920 one (right).
    if options.rotate == 90:
        filters.append("transpose=1")   # 90° clockwise
    elif options.rotate == 180:
        # Double transpose is semantically cleaner than a dedicated
        # 180-degree filter (ffmpeg has none) and identical in output.
        filters.append("transpose=1,transpose=1")
    elif options.rotate == 270:
        filters.append("transpose=2")   # 90° counter-clockwise

    # -- 5. Flip (item 34). Order-agnostic with respect to scale, but
    # placed here for consistency with the rotate step above.
    if options.flip_horizontal:
        filters.append("hflip")
    if options.flip_vertical:
        filters.append("vflip")

    # -- 6. Scale (item 32). After transpose. When both dimensions are
    # set and scale_mode is "fit", the ffmpeg `scale` filter's own
    # -1-based aspect-ratio preservation does the work. When only one
    # dimension is set, we pass the source's other dimension *or* -1
    # (ffmpeg's "keep aspect ratio") depending on mode.
    width = options.target_width
    height = options.target_height
    if width or height:
        if options.scale_mode == "exact" and width and height:
            filters.append(f"scale={int(width)}:{int(height)}")
        elif width and height:
            # fit mode, both dims given: scale to fit inside the box
            # preserving aspect ratio, then pad. That's what
            # "fit inside 1080p" means to a user - the frame stays
            # 16:9 even if the source is 4:3.
            filters.append(
                f"scale={int(width)}:{int(height)}:force_original_aspect_ratio=decrease,"
                f"pad={int(width)}:{int(height)}:(ow-iw)/2:(oh-ih)/2"
            )
        elif width:
            filters.append(f"scale={int(width)}:-2")
        else:
            filters.append(f"scale=-2:{int(height)}")

    # -- 7. Frame interpolation (item 41). Replaces the fps filter when
    # set. minterpolate runs at 10-100x realtime; the dialog warns
    # about this when the user enables it.
    if options.interpolate_to_fps and options.interpolate_to_fps > 0:
        filters.append(
            f"minterpolate=fps={float(options.interpolate_to_fps)}"
            ":mi_mode=mci:mc_mode=aobmc:vsbmc=1"
        )
    # -- 8. fps (item 32). Skipped when interpolate_to_fps is set -
    # the interpolator already produces the target fps.
    elif options.target_fps and options.target_fps > 0:
        filters.append(f"fps={float(options.target_fps)}")

    return ",".join(filters)


# ---------------------------------------------------------------------------
# Stream copy eligibility (item 40)
# ---------------------------------------------------------------------------

def can_stream_copy(options: VideoProcessingOptions,
                     source_info: dict) -> bool:
    """Return True when the pipeline can copy the video stream instead
    of re-encoding it.

    Stream copy is possible only when nothing in the options would
    change the video stream's decoded content:

      * No filters are applied (no crop/scale/rotate/deinterlace/
        tonemap/interpolate/fps change).
      * The chosen codec family matches the source's codec_name.
      * No quality change is requested (bitrate / CRF / target size
        all force re-encode, since stream copy has no quality knob).

    When True, the pipeline uses `-c:v copy` and the "quality loss"
    warning (item 40) is skipped - there's no quality loss to warn
    about.
    """
    if not source_info:
        return False
    if options.video_codec == "copy":
        return not build_video_filter_chain(options, source_info)

    family = _CODEC_FAMILIES.get(options.video_codec)
    if not family:
        return False
    _sw, _hw, copy_names = family
    source_codec = (source_info.get("vcodec") or "").lower()
    if not source_codec or source_codec not in copy_names:
        return False
    if build_video_filter_chain(options, source_info):
        return False
    if options.bitrate_kbps or options.target_size_mb:
        return False
    if options.quality_mode == "size" and options.target_size_mb:
        return False

    source_pix_fmt = (source_info.get("pix_fmt") or "").lower()
    if options.force_yuv420p and source_pix_fmt != "yuv420p":
        # The compatibility preset's pixel-format requirement is only
        # satisfiable by re-encoding.
        return False

    # A8: crf 23 is the "no explicit quality change" sentinel. A
    # non-default CRF normally forces re-encode - *except* when the
    # "Most compatible" preset is active (force_yuv420p=True) and
    # the source already satisfies it. In that case the preset's
    # goal is "make it broadly playable", which stream-copying an
    # already-h264/yuv420p source does perfectly. The CRF 20 in the
    # preset is nominal, not a request to re-encode to CRF 20.
    if options.crf is not None and options.crf != 23:
        compatibility_only = (
            options.force_yuv420p and source_pix_fmt == "yuv420p"
        )
        if not compatibility_only:
            return False
    return True


# ---------------------------------------------------------------------------
# Estimated output size (item 38)
# ---------------------------------------------------------------------------

def estimate_output_size_mb(options: VideoProcessingOptions,
                             source_info: dict) -> Optional[float]:
    """Rough output-size estimate in MB, or None when it can't be
    computed. The dialog displays this as a hint; it's not authoritative.
    """
    duration = source_info.get("duration")
    if not duration or duration <= 0:
        return None

    if options.quality_mode == "size" and options.target_size_mb:
        return float(options.target_size_mb)
    if options.quality_mode == "bitrate" and options.bitrate_kbps:
        return (options.bitrate_kbps * 1000 * duration) / (8 * 1024 * 1024)
    # CRF mode: no formula. Heuristic based on the source bitrate -
    # coarse enough that the dialog can show something plausible
    # without misleading the user, and the label says "~".
    source_bitrate = source_info.get("bitrate_kbps") or 4000
    # CRF 23 is roughly "same size as source at same resolution";
    # each 6 CRF points roughly halves the size.
    crf_delta = (_crf_value(options)) - 23
    factor = 2 ** (-crf_delta / 6.0)
    estimate = (source_bitrate * factor * duration) / (8 * 1024)
    return max(0.1, estimate)


# ---------------------------------------------------------------------------
# Encoder argument builder
# ---------------------------------------------------------------------------

def _crf_value(options) -> int:
    """CRF to use; 0 is a valid (lossless) value, so only None means default."""
    return 23 if options.crf is None else int(options.crf)


def _encoder_fallback_notes(options: VideoProcessingOptions,
                              source_info: Optional[dict]) -> List[str]:
    """V1: human-readable notes for any silent encoder substitution
    the pipeline is about to make.

    Currently only fires for the "copy codec + filter" contradiction.
    The returned list is threaded into the result dict so the dialog
    can show the user why their copy request is being upgraded.
    """
    notes: List[str] = []
    if options.video_codec == "copy" and source_info:
        if build_video_filter_chain(options, source_info):
            notes.append(
                "Codec 'Copy' can't be used with the selected filters; "
                "falling back to H.264."
            )
    return notes


def _pick_encoder(options: VideoProcessingOptions,
                   source_info: Optional[dict] = None) -> Tuple[str, bool]:
    """Resolve the actual ffmpeg encoder name and whether it's hardware.

    Returns (encoder_name, is_hardware). encoder_name may be "copy"
    (only when the user asked for it AND no filter is pending).

    V1: when the user's codec choice is "copy" but they've enabled a
    filter (crop / scale / rotate / deinterlace / tonemap / fps /
    interpolate / flip), ffmpeg refuses the run with
    "Filtergraph '<chain>' was specified, but codec copy was selected".
    This used to abort every such batch as "0 done / 1 failed".
    Silently upgrade to libx264 so the operation can complete; the
    caller logs a note (see _encoder_fallback_notes) so the user sees
    what happened.
    """
    if options.video_codec == "copy":
        if source_info is not None:
            if build_video_filter_chain(options, source_info):
                return "libx264", False
        return "copy", False
    family = _CODEC_FAMILIES.get(options.video_codec)
    if not family:
        return "libx264", False
    sw_encoder, hw_encoders, _copy_names = family

    if options.hardware_encoder:
        # Explicit override - assume the caller knows it's available.
        return options.hardware_encoder, True

    if options.use_hardware_encoder:
        available = detect_hardware_encoders()
        ffmpeg = find_ffmpeg()
        for hw in hw_encoders:
            if hw not in available:
                continue
            # V5: compiled-in is not the same as usable. Verify with a
            # tiny test encode before committing - ffmpeg fails hard
            # when the GPU / driver the encoder needs isn't present,
            # and there's no automatic fallback.
            if ffmpeg and _verify_hw_encoder(ffmpeg, hw):
                return hw, True
            # Non-functional on this machine - skip and try the next
            # candidate. If none work, fall through to software below.
        # Requested hardware but nothing usable - fall through to
        # software. The runner emits a log line about this.

    return sw_encoder, False


def build_encoder_args(options: VideoProcessingOptions,
                        source_info: dict,
                        pass_num: int = 0) -> List[str]:
    """Build the -c:v ... -preset ... -crf ... block for the encoder.

    `pass_num` is 0 for single-pass, 1 for pass 1 of two-pass, 2 for
    pass 2. Two-pass only kicks in for size-targeted encoding.
    """
    # V1: pass source_info so _pick_encoder can detect the
    # "copy + filter" contradiction and upgrade to libx264.
    encoder, is_hw = _pick_encoder(options, source_info)

    if encoder == "copy":
        return ["-c:v", "copy"]

    args: List[str] = ["-c:v", encoder]

    preset = options.encoder_preset
    available_presets = _ENCODER_PRESETS.get(encoder, [])
    if not preset or (available_presets and preset not in available_presets):
        preset = DEFAULT_PRESET_BY_ENCODER.get(encoder)
    if preset and available_presets:
        args.extend(["-preset", preset])

    # Encoder-specific quality knobs.
    bitrate_mode = bool(options.quality_mode == "bitrate" and options.bitrate_kbps)
    if bitrate_mode and encoder in ("libx264", "libx265", "libvpx-vp9", "libsvtav1"):
        # The user asked for a bitrate: honour it instead of falling through
        # to the CRF branches below (which ignored it).
        args.extend(["-b:v", f"{int(options.bitrate_kbps)}k"])
    elif encoder.startswith("libx26"):
        # libx264 / libx265: CRF is the natural quality knob.
        if pass_num == 1:
            args.extend(["-crf", str(_crf_value(options))])
            args.extend(["-pass", "1"])
        elif pass_num == 2:
            args.extend(["-crf", str(_crf_value(options))])
            args.extend(["-pass", "2"])
        else:
            args.extend(["-crf", str(_crf_value(options))])
    elif encoder == "libvpx-vp9":
        # VP9 two-pass: pass 1 uses -b:v 0, pass 2 uses the target
        # bitrate or CRF. Any quality mode works with VP9's two-pass
        # structure; the review's item 38 support piggybacks on it.
        args.extend(["-b:v", "0"])
        if pass_num == 1:
            args.extend(["-pass", "1"])
        elif pass_num == 2:
            args.extend(["-pass", "2"])
        if options.quality_mode != "size" and options.crf is not None:
            args.extend(["-crf", str(options.crf)])
    elif encoder == "libsvtav1":
        # SVT-AV1 accepts a numeric preset (0-13) as its quality/speed
        # knob; we map "crf" onto it. AV1's CRF has a much wider range
        # than H.264/5.
        args.extend(["-crf", str(options.crf if options.crf is not None else 35)])
    elif encoder.endswith("_nvenc"):
        # NVENC: -rc vbr -cq N is the closest analogue to CRF. For
        # bitrate mode, use -b:v directly. Two-pass NVENC (multipass)
        # is a different mechanism; not exposed here.
        if options.quality_mode == "bitrate" and options.bitrate_kbps:
            args.extend(["-rc", "vbr", "-b:v", f"{options.bitrate_kbps}k"])
        else:
            args.extend(["-rc", "vbr", "-cq", str(_crf_value(options))])
    elif encoder.endswith("_qsv"):
        # QSV: -global_quality N, roughly analogous to CRF.
        if options.quality_mode == "bitrate" and options.bitrate_kbps:
            args.extend(["-b:v", f"{options.bitrate_kbps}k"])
        else:
            args.extend(["-global_quality", str(_crf_value(options))])
    elif encoder.endswith("_amf"):
        # AMF uses -rc cqp with separate I/P quality values.
        args.extend([
            "-rc", "cqp",
            "-qp_i", str(_crf_value(options)),
            "-qp_p", str(_crf_value(options)),
        ])
    elif encoder.endswith("_videotoolbox"):
        # VideoToolbox uses a 1-100 quality scale where higher is
        # better; map CRF 23 → quality 65.
        q = max(1, min(100, 100 - (_crf_value(options))))
        args.extend(["-q:v", str(q)])
    else:
        # Unknown encoder: fall back to bitrate mode so the output is
        # at least produced.
        if options.bitrate_kbps:
            args.extend(["-b:v", f"{options.bitrate_kbps}k"])
        else:
            args.extend(["-crf", str(_crf_value(options))])

    # -- 38: size-targeted bitrate. When the user sets a target file
    # size, we compute the required bitrate from the duration, falling
    # back to the estimator if the source duration is unknown. The copied
    # audio's bitrate and container overhead are subtracted below.
    if options.quality_mode == "size" and options.target_size_mb:
        duration = source_info.get("duration")
        if duration and duration > 0:
            # target_bits / duration = bitrate; convert to kbit/s.
            # The audio is copied, but it still takes bytes: take its bitrate
            # (128 kbps when unknown) and ~2% container overhead off the
            # budget, or the file overshoots the target.
            audio_kbps = 0
            if source_info.get("has_audio"):
                audio_kbps = source_info.get("audio_bitrate_kbps") or 128
            kbps = int(
                (options.target_size_mb * 8 * 1024 * 1024 * 0.98) / duration / 1000
            ) - audio_kbps
            kbps = max(50, kbps)
            # V1 fix: the previous code deleted "-crf" from args here,
            # which then made the cleanup loop below (which strips
            # "-crf" AND its value) never find a "-crf" to strip. The
            # value stayed orphaned and ffmpeg treated it as an output
            # path ("Error initializing the muxer for 23"). The loop
            # below already does the right thing; the deleted line was
            # the bug.
            # Drop any existing CRF value that was appended above.
            cleaned: List[str] = []
            skip_next = False
            for a in args:
                if skip_next:
                    skip_next = False
                    continue
                if a == "-crf":
                    skip_next = True
                    continue
                cleaned.append(a)
            args = cleaned + ["-b:v", f"{kbps}k"]

    # Force a broadly-compatible pixel format (item 33's "Most
    # compatible" preset).
    if options.force_yuv420p and encoder not in ("copy",):
        args.extend(["-pix_fmt", "yuv420p"])

    return args


# ---------------------------------------------------------------------------
# Full argv builder
# ---------------------------------------------------------------------------

def build_video_ffmpeg_args(options: VideoProcessingOptions,
                       input_path: str, output_path: str,
                       source_info: dict,
                       pass_num: int = 0,
                       passlog_prefix: Optional[str] = None) -> List[str]:
    """Build the full ffmpeg argv for a single processing run.

    `pass_num` is 0 (single-pass), 1 (pass 1), or 2 (pass 2).
    `passlog_prefix` is required for two-pass.

    `output_path` may be a segment pattern (`output_%03d.mp4`) when
    `options.split_mode != "none"` - the caller is responsible for
    building that pattern; this function treats it as an opaque
    destination.
    """
    ffmpeg = find_ffmpeg() or "ffmpeg"
    args: List[str] = [
        ffmpeg, "-y", "-nostdin", "-hide_banner", "-nostats",
        "-progress", "pipe:1", "-i", str(input_path),
    ]

    chain = build_video_filter_chain(options, source_info)
    if chain:
        args.extend(["-vf", chain])

    # Stream-copy bypass: can_stream_copy has already verified that no
    # filters and no quality changes are pending, so -c:v copy is safe.
    if can_stream_copy(options, source_info):
        args.extend(["-c:v", "copy"])
    else:
        args.extend(
            build_encoder_args(options, source_info, pass_num=pass_num)
        )

    # Two-pass: passlogfile for pass 1 and 2. Pass 1 discards output
    # via -f null. Pass 2 needs the real output format inferred from
    # the extension (ffmpeg handles that automatically).
    if pass_num == 1 and passlog_prefix:
        args.extend(["-passlogfile", passlog_prefix])
        args.extend(["-an"])
        args.extend(["-f", "null", _null_device()])
    elif pass_num == 2 and passlog_prefix:
        args.extend(["-passlogfile", passlog_prefix])

    # Audio: always copy when we're not touching the audio stream at
    # all. This is the case for every video-only operation (all of
    # P2's items). If a future feature needs audio re-encode (e.g.
    # loudness normalisation baked into a video transcode), it will
    # add its own -c:a args here.
    if pass_num != 1:
        args.extend(["-c:a", "copy"])

    # MP4 faststart (item 33's "Most compatible" preset). Ignored by
    # non-MP4 muxers; ffmpeg silently drops the flag.
    if options.force_faststart and pass_num != 1:
        args.extend(["-movflags", "+faststart"])

    # Split output (item 35): -f segment with -segment_time or -fs.
    # -reset_timestamps 1 makes each output start at 0 seconds, which
    # is what a user opening a piece expects (otherwise the second
    # piece's timeline begins at 60 s and some players refuse it).
    if options.split_mode != "none" and pass_num != 1:
        args.extend(["-f", "segment", "-reset_timestamps", "1"])
        if options.split_mode == "time" and options.split_seconds:
            args.extend(["-segment_time", str(int(options.split_seconds))])
        elif options.split_mode == "size" and options.split_size_mb:
            # -fs is in bytes. Segment boundaries snap to the nearest
            # keyframe, so actual file sizes may differ slightly.
            # ffmpeg has no per-segment size option (-fs is a limit on the
            # whole output and silently truncates it), so the piece length
            # is derived from the estimated bitrate instead.
            seconds = size_split_seconds(options, source_info)
            if seconds:
                args.extend(["-segment_time", str(seconds)])

    # Pass 1 target is /dev/null, already appended above. Only append
    # the real destination for single-pass and pass 2.
    if pass_num != 1:
        args.append(str(output_path))
    return args


def _null_device() -> str:
    """The OS's null device. Windows: "NUL" (no /). POSIX: "/dev/null"."""
    return "NUL" if os.name == "nt" else "/dev/null"


def size_split_seconds(options: VideoProcessingOptions,
                       source_info: Optional[dict]) -> Optional[int]:
    """Piece length (seconds) that keeps each split piece under
    `split_size_mb`, or None when the duration is unknown.

    Based on the estimated output size with a 10% safety margin; pieces are
    cut at keyframes, so they are close to - not exactly - the target. With
    None the muxer writes a single piece, which loses nothing."""
    if not options.split_size_mb or not source_info:
        return None
    duration = source_info.get("duration")
    total_mb = estimate_output_size_mb(options, source_info)
    if not duration or duration <= 0 or not total_mb or total_mb <= 0:
        return None
    seconds = duration * float(options.split_size_mb) / total_mb * 0.9
    return max(1, int(seconds))


def discover_segments(pattern_path, started_at: float) -> List[str]:
    """Files a segment run produced, in order.

    Handles any %0Nd width and file names containing glob characters such
    as [ ] ; files written before `started_at` (left over from an earlier
    run into the same folder) are not reported."""
    pattern = Path(pattern_path)
    parts = re.split(r"%0\d+d", pattern.name)
    wildcard = "*".join(glob.escape(part) for part in parts)
    found = []
    for path in sorted(pattern.parent.glob(wildcard)):
        try:
            if path.stat().st_mtime >= started_at - 2.0:    # 2 s: coarse filesystem clocks
                found.append(str(path))
        except OSError:
            continue
    return found


def build_segment_pattern(output_path: str) -> str:
    """Convert a plain output path into an ffmpeg segment pattern.

    "video.mp4" -> "video_%03d.mp4"

    If the path already contains "%0Nd" (the user typed a pattern
    themselves), it's returned unchanged. Otherwise the pattern is
    inserted before the extension. Directories are preserved.
    """
    if re.search(r"%0\d+d", output_path):
        return output_path
    p = Path(output_path)
    return str(p.with_name(f"{p.stem}_%03d{p.suffix}"))


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

def run_video_processing(options: VideoProcessingOptions,
                          input_path: str, output_path: str,
                          abort_event: Optional[threading.Event] = None,
                          on_progress: Optional[Callable[[float], None]] = None,
                          ) -> dict:
    """Execute the full video-processing pipeline.

    Steps:
      1. Probe the input for dimensions, duration, codec, and color.
      2. If quality_mode == "size", run a two-pass encode (pass 1 to
         null, pass 2 to the real destination).
      3. Otherwise, a single-pass encode.
      4. If split_mode != "none", the destination is a segment pattern
         and one ffmpeg invocation produces N output files.

    Returns {"ok", "aborted", "error", "output_path", "outputs"}:
      * output_path echoes the input destination (or the pattern, in
        split mode).
      * outputs is a list of paths actually produced. In single-output
        mode it's a one-element list; in split mode it's every
        segment file (discovered by globbing the pattern). Empty on
        failure.

    If `input_path == output_path` (in-place), the output is written to
    a temp file next to the destination and atomically renamed on
    success - matching audio_processing's in-place safety model.
    """
    # V2: initialise `notes` before the input check. The early "file
    # not found" return can't run _encoder_fallback_notes yet (there's
    # no probed source_info to reason about), but every return path in
    # this function includes a "notes" key, so the variable has to
    # exist from the start.
    notes: List[str] = []

    input_p = Path(input_path)
    output_p = Path(output_path)
    if not input_p.is_file():
        return {
            "ok": False, "aborted": False,
            "error": "Input file not found",
            "output_path": str(output_p), "outputs": [], "notes": notes,
        }

    source_info = probe_video_info(str(input_p))
    working = dataclass_replace(options, _source_info=source_info)

    # V1: build the fallback notes now that we've probed the source;
    # every downstream return path carries them.
    notes = _encoder_fallback_notes(working, source_info)

    # V3: log when tonemap was requested but the source was probed
    # and found to lack HDR colour metadata. The `and source_info`
    # guard matters: if the probe itself failed (empty dict), the
    # filter chain still runs (best effort), so a "skipped" note
    # would be misleading. Only log the skip when the probe
    # positively said "not HDR".
    if working.tonemap_hdr and source_info:
        _src_transfer = (
            (source_info.get("color_transfer") or "").lower()
        )
        if _src_transfer not in ("smpte2084", "arib-std-b67", "smpte428"):
            notes.append(
                "Source has no HDR colour metadata "
                f"(color_transfer: {_src_transfer or 'untagged'}); "
                "tonemap skipped."
            )
    # V2: the WebM container can only hold VP8 / VP9 / AV1 video
    # (and Opus / Vorbis audio). Encoding H.264 or H.265 into a .webm
    # output fails with "Invalid argument" at mux time. Because the
    # output extension always mirrors the input's, a user who picks
    # H.264 on a .webm source hits this on every run. Switch the
    # output to .mkv (universal container, holds the chosen codec
    # verbatim) and note it — the source file is left untouched.
    if (
        output_p.suffix.lower() == ".webm"
        and working.video_codec in ("h264", "h265")
    ):
        new_output = output_p.with_suffix(".mkv")
        # BUG-47: the caller picked a free .webm name, not a free .mkv
        # one; ffmpeg runs with -y, so an existing file would be replaced.
        _counter = 1
        while new_output.exists() and new_output.resolve() != input_p.resolve():
            new_output = output_p.with_name(f"{output_p.stem} ({_counter}).mkv")
            _counter += 1
        notes.append(
            f"WebM can't hold {working.video_codec.upper()}; "
            f"writing to {new_output.name} instead."
        )
        output_p = new_output

    # In-place detection + temp path. In split mode, "in place" is
    # meaningless (the pattern produces new files); skip the check.
    overwrite_in_place = (
        working.split_mode == "none"
        and input_p.resolve() == output_p.resolve()
    )
    actual_output = output_p
    temp_output: Optional[Path] = None
    if overwrite_in_place:
        # C01: an unguessable name, so nobody can pre-place a symlink there.
        temp_output = output_p.with_name(
            output_p.name + "." + uuid.uuid4().hex[:8] + ".tmp" + output_p.suffix
        )
        actual_output = temp_output

    # Split mode replaces the destination with a pattern.
    run_started = time.time()
    if working.split_mode != "none":
        actual_output = Path(build_segment_pattern(str(actual_output)))

    # Duration for progress + two-pass bitrate math.
    duration = source_info.get("duration") or _probe_duration(str(input_p))

    # Two-pass size-targeted encoding (item 38): run pass 1, then pass 2.
    two_pass = (
        working.quality_mode == "size"
        and working.target_size_mb is not None
        and working.split_mode == "none"  # segment muxer doesn't support two-pass
    )

    passlog_dir: Optional[str] = None
    passlog_prefix: Optional[str] = None
    try:
        if two_pass:
            passlog_dir = tempfile.mkdtemp(prefix="vp_pass_")
            passlog_prefix = str(Path(passlog_dir) / "ffmpeg2pass")

            # Pass 1 (analysis).
            args1 = build_video_ffmpeg_args(
                working, str(input_p), str(actual_output),
                source_info, pass_num=1, passlog_prefix=passlog_prefix,
            )
            result1 = _run_ffmpeg_subprocess(
                args1, abort_event=abort_event, timeout=7200.0,
                duration=None, on_progress=None,  # no progress on analysis pass
            )
            if result1.get("aborted"):
                return _aborted_result(output_p, notes)
            if not result1["ok"]:
                return _failed_result(
                    output_p,
                    f"Two-pass analysis failed: {result1['error']}",
                    notes,
                )

        # Pass 2 (or single-pass).
        args = build_video_ffmpeg_args(
            working, str(input_p), str(actual_output),
            source_info, pass_num=2 if two_pass else 0,
            passlog_prefix=passlog_prefix,
        )
        # Split mode is indeterminate: each segment's ffmpeg progress
        # resets, so the percent jumps 0→100 per segment. Fall back to
        # no progress callbacks and let the dialog show an indeterminate
        # bar instead.
        progress_cb = None if working.split_mode != "none" else on_progress
        result = _run_ffmpeg_subprocess(
            args, abort_event=abort_event, duration=duration,
            on_progress=progress_cb,
        )
        if result.get("aborted"):
            if temp_output is not None:
                try:
                    temp_output.unlink(missing_ok=True)
                except OSError:
                    pass
            return _aborted_result(output_p, notes)
        if not result["ok"]:
            if temp_output is not None:
                try:
                    temp_output.unlink(missing_ok=True)
                except OSError:
                    pass
            return _failed_result(output_p, result["error"], notes)

        # In-place: atomic rename.
        if temp_output is not None:
            try:
                os.replace(temp_output, output_p)
            except OSError as e:
                try:
                    temp_output.unlink(missing_ok=True)
                except OSError:
                    pass
                return _failed_result(
                    output_p, f"Could not finalize output: {e}", notes,
                )

        # Discover produced files (split mode: glob the pattern).
        outputs = [str(output_p)]
        if working.split_mode != "none":
            outputs = discover_segments(actual_output, run_started)

        return {
            "ok": True, "aborted": False, "error": "",
            "output_path": str(output_p),
            "outputs": outputs,
            "notes": notes,
        }
    finally:
        if passlog_dir is not None:
            try:
                shutil.rmtree(passlog_dir, ignore_errors=True)
            except OSError:
                pass


def _aborted_result(output_path: Path, notes: Optional[List[str]] = None) -> dict:
    return {
        "ok": False, "aborted": True, "error": "Canceled",
        "output_path": str(output_path), "outputs": [],
        "notes": list(notes or []),
    }


def _failed_result(output_path: Path, message: str,
                    notes: Optional[List[str]] = None) -> dict:
    return {
        "ok": False, "aborted": False, "error": message,
        "output_path": str(output_path), "outputs": [],
        "notes": list(notes or []),
    }

# ============================================================================
# media_probe - File inspection and non-destructive metadata editing tools.
# ============================================================================

def find_ffprobe() -> Optional[str]:
    """Find an ffprobe binary. Delegates to the shared search in
    utils, which covers the project's bin/, ~/Downloads, ~/bin, the
    standard POSIX bin dirs, PATH, and an MD_BIN_DIR override."""
    return find_bundled_ffprobe()


def ffprobe_version() -> str:
    """Return FFprobe's version banner or a clear unavailable/error status."""
    executable = find_ffprobe()
    if not executable:
        return tr("FFprobe not found", "MediaTools")
    try:
        result = subprocess.run(
            [executable, "-version"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=10,
            **_subprocess_creation_flags(),
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return tr("FFprobe unavailable: {error}", "MediaTools").format(error=error)
    if result.returncode:
        message = result.stderr.strip() or tr("version check failed", "MediaTools")
        return tr("FFprobe unavailable: {error}", "MediaTools").format(error=message)
    return (result.stdout.splitlines() or [tr("Version unknown", "MediaTools")])[0]


def probe_media_file(path: str) -> dict:
    executable = find_ffprobe()
    if not executable:
        raise RuntimeError(tr("FFprobe was not found. Check the bundled tools or install FFmpeg.", "MediaTools"))
    result = subprocess.run(
        [
            executable, "-v", "error", "-show_format", "-show_streams",
            "-show_chapters", "-of", "json", path,
        ],
        capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=90,
        **_subprocess_creation_flags(),
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or tr("FFprobe could not read this file.", "MediaTools"))
    return json.loads(result.stdout)


def export_probe_json(data: dict, destination: str) -> str:
    """Write the complete FFprobe result to a UTF-8 JSON file."""
    with open(destination, "w", encoding="utf-8") as output_file:
        json.dump(data, output_file, indent=2, ensure_ascii=False)
        output_file.write("\n")
    return destination


def build_media_inspector_sections(data: dict) -> dict:
    """Build the Media Inspector's focused views from a single FFprobe result."""
    streams = data.get("streams") or []
    format_data = data.get("format") or {}
    video_streams = [stream for stream in streams if stream.get("codec_type") == "video"]
    audio_streams = [stream for stream in streams if stream.get("codec_type") == "audio"]
    subtitle_streams = [stream for stream in streams if stream.get("codec_type") == "subtitle"]

    def stream_text(items: list, empty_message: str) -> str:
        if not items:
            return empty_message
        blocks = []
        for ordinal, stream in enumerate(items, start=1):
            stream_index = stream.get("index", ordinal - 1)
            codec = stream.get("codec_long_name") or stream.get("codec_name") or "Unknown codec"
            title = stream.get("tags", {}).get("title")
            heading = f"Stream {stream_index}: {codec}"
            if title:
                heading += f" — {title}"
            details = {
                key: value for key, value in stream.items()
                if key not in {"index", "codec_type", "codec_name", "codec_long_name"}
            }
            blocks.append(f"{heading}\n{json.dumps(details, indent=2, ensure_ascii=False)}")
        return "\n\n".join(blocks)

    metadata_blocks = []
    if format_data.get("tags"):
        metadata_blocks.append(
            "Container metadata\n"
            + "\n".join(f"{key}: {value}" for key, value in sorted(format_data["tags"].items()))
        )
    for stream in streams:
        tags = stream.get("tags") or {}
        if tags:
            metadata_blocks.append(
                f"Stream {stream.get('index', '?')} metadata\n"
                + "\n".join(f"{key}: {value}" for key, value in sorted(tags.items()))
            )
    for index, chapter in enumerate(data.get("chapters") or [], start=1):
        tags = chapter.get("tags") or {}
        if tags:
            metadata_blocks.append(
                f"Chapter {index} metadata\n"
                + "\n".join(f"{key}: {value}" for key, value in sorted(tags.items()))
            )

    video_color_streams = []
    for stream in video_streams:
        color_data = {
            key: stream[key]
            for key in (
                "pix_fmt", "bits_per_raw_sample", "bits_per_sample",
                "color_range", "color_space", "color_transfer", "color_primaries",
            )
            if stream.get(key) not in (None, "")
        }
        hdr_side_data = [
            side_data for side_data in stream.get("side_data_list") or []
            if any(
                word in str(side_data.get("side_data_type", "")).casefold()
                for word in ("hdr", "mastering", "content light", "dolby")
            )
        ]
        hdr_tags = {
            key: value for key, value in (stream.get("tags") or {}).items()
            if any(word in str(key).casefold() for word in ("hdr", "mastering", "content_light", "dolby"))
        }
        transfer = str(stream.get("color_transfer") or "").casefold()
        if transfer in {"smpte2084", "arib-std-b67"}:
            color_data["HDR transfer function"] = stream["color_transfer"]
        if hdr_side_data:
            color_data["HDR side data"] = hdr_side_data
        if hdr_tags:
            color_data["HDR tags"] = hdr_tags
        video_color_streams.append(
            f"Video stream {stream.get('index', '?')}\n"
            + (json.dumps(color_data, indent=2, ensure_ascii=False) if color_data else "No color/HDR details reported.")
        )

    chapter_blocks = []
    for index, chapter in enumerate(data.get("chapters") or [], start=1):
        tags = chapter.get("tags") or {}
        title = tags.get("title", "")
        heading = f"Chapter {index}" + (f": {title}" if title else "")
        timing = (
            f"Start: {chapter.get('start_time', chapter.get('start', 'Unknown'))}\n"
            f"End: {chapter.get('end_time', chapter.get('end', 'Unknown'))}"
        )
        chapter_blocks.append(heading + "\n" + timing)
        if tags:
            chapter_blocks[-1] += "\nMetadata:\n" + "\n".join(
                f"  {key}: {value}" for key, value in sorted(tags.items())
            )

    container_data = dict(data)
    container_data["streams"] = []
    container_data["chapters"] = []
    sections = {
        "Video": stream_text(video_streams, "No video streams found."),
        "Audio": stream_text(audio_streams, "No audio streams found."),
        "Subtitle": stream_text(subtitle_streams, "No subtitle streams found."),
        "Metadata": "\n\n".join(metadata_blocks) if metadata_blocks else "No metadata tags found.",
        "Chapters": "\n\n".join(chapter_blocks) if chapter_blocks else "No chapters found.",
        "Container": summarize_probe(container_data),
        "HDR / Color": "\n\n".join(video_color_streams) if video_color_streams else "No video color or HDR information found.",
        "Technical Summary": summarize_probe(data),
    }
    return sections


def export_media_report(sections: dict, destination: str) -> str:
    """Export all Media Inspector views as one UTF-8 plain-text report."""
    with open(destination, "w", encoding="utf-8") as report_file:
        for title, content in sections.items():
            report_file.write(f"{title}\n{'=' * len(title)}\n{content}\n\n")
    return destination


def summarize_probe(data: dict) -> str:
    fmt = data.get("format") or {}
    tags = fmt.get("tags") or {}
    lines = [
        tr("Container information", "MediaTools"),
        f"File: {fmt.get('filename', 'Unknown')}",
        f"Container: {fmt.get('format_long_name') or fmt.get('format_name') or 'Unknown'}",
        f"Duration: {_duration_text(fmt.get('duration'))}",
        f"Size: {format_size(_safe_int(fmt.get('size'), 0))}",
    ]
    if fmt.get("bit_rate"):
        lines.append(f"Overall bitrate: {_bitrate_text(fmt['bit_rate'])}")
    for key in ("start_time", "probe_score"):
        if fmt.get(key) is not None:
            lines.append(f"{key.replace('_', ' ').title()}: {fmt[key]}")
    if tags:
        lines.append(f"\n{tr('Container metadata', 'MediaTools')}:")
        lines.extend(f"  {key}: {value}" for key, value in sorted(tags.items()))
    for index, stream in enumerate(data.get("streams") or [], start=1):
        kind = stream.get("codec_type", "stream").title()
        stream_index = stream.get("index", index - 1)
        codec = stream.get("codec_long_name") or stream.get("codec_name") or "Unknown codec"
        lines.append(f"\n{kind} stream {stream_index}:")
        lines.append(f"  Codec: {codec}")
        if stream.get("profile"):
            lines.append(f"  Profile: {stream['profile']}")
        if stream.get("bit_rate"):
            lines.append(f"  Bitrate: {_bitrate_text(stream['bit_rate'])}")
        if stream.get("width") and stream.get("height"):
            lines.append(f"  Resolution: {stream['width']} x {stream['height']}")
        fps = _fps_text(stream.get("avg_frame_rate") or stream.get("r_frame_rate"))
        if fps:
            lines.append(f"  FPS: {fps}")
        if stream.get("pix_fmt"):
            lines.append(f"  Pixel format: {stream['pix_fmt']}")
        bit_depth = _stream_bit_depth(stream)
        if bit_depth:
            lines.append(f"  Bit depth: {bit_depth}")
        for field_key, label in (
            ("color_space", "Color space"),
            ("color_transfer", "Color transfer"),
            ("color_primaries", "Color primaries"),
        ):
            if stream.get(field_key):
                lines.append(f"  {label}: {stream[field_key]}")
        if stream.get("channels") is not None:
            channel_layout = stream.get("channel_layout")
            channel_text = f"{stream['channels']} channels"
            if channel_layout:
                channel_text += f" ({channel_layout})"
            lines.append(f"  Audio channels: {channel_text}")
        if stream.get("sample_rate"):
            lines.append(f"  Sample rate: {stream['sample_rate']} Hz")
        stream_tags = stream.get("tags") or {}
        if stream_tags:
            lines.append("  Metadata:")
            lines.extend(f"    {key}: {value}" for key, value in sorted(stream_tags.items()))
        hdr_data = []
        for side_data in stream.get("side_data_list") or []:
            side_type = str(side_data.get("side_data_type", ""))
            if any(word in side_type.casefold() for word in ("hdr", "mastering", "content light", "dolby")):
                hdr_data.append(side_data)
        for key, value in stream_tags.items():
            if any(word in str(key).casefold() for word in ("hdr", "mastering", "content_light", "dolby")):
                hdr_data.append({key: value})
        transfer = str(stream.get("color_transfer") or "").casefold()
        if transfer in {"smpte2084", "arib-std-b67"} and not hdr_data:
            hdr_data.append({"HDR transfer function": stream["color_transfer"]})
        if hdr_data:
            lines.append("  HDR metadata:")
            lines.extend(
                f"    {key}: {value}"
                for item in hdr_data
                for key, value in item.items()
            )
    for chapter_index, chapter in enumerate(data.get("chapters") or [], start=1):
        lines.append(f"\nChapter {chapter_index}:")
        lines.append(f"  Start: {chapter.get('start_time', chapter.get('start', 'Unknown'))}")
        lines.append(f"  End: {chapter.get('end_time', chapter.get('end', 'Unknown'))}")
        chapter_tags = chapter.get("tags") or {}
        if chapter_tags:
            lines.extend(f"  {key}: {value}" for key, value in sorted(chapter_tags.items()))
    return "\n".join(lines)


def _bitrate_text(value) -> str:
    try:
        return f"{int(value) / 1000:.0f} kb/s"
    except (TypeError, ValueError):
        return str(value)


def _fps_text(value) -> str:
    if not value or value in ("0/0", "N/A"):
        return ""
    try:
        fps = float(Fraction(str(value)))
    except (ValueError, ZeroDivisionError):
        return str(value)
    return f"{fps:.3f}".rstrip("0").rstrip(".")


def _stream_bit_depth(stream: dict) -> str:
    for key in ("bits_per_raw_sample", "bits_per_sample"):
        value = stream.get(key)
        if value not in (None, "", "0", 0):
            return str(value)
    pixel_format = str(stream.get("pix_fmt") or "")
    match = re.search(r"(?:p|le|be)(10|12|14|16)(?:le|be)?$", pixel_format)
    if match:
        return match.group(1)
    if pixel_format.startswith(("yuv420p", "yuv422p", "yuv444p", "yuvj420p", "yuvj422p", "yuvj444p", "nv12", "rgb")):
        return "8"
    return ""

def _safe_int(value, default: int = 0) -> int:
    """M22: best-effort int() for ffprobe fields. Some files report
    'N/A', '' or an opaque string for size/bit_rate; a probe summary
    that raises on that would take the entire Media Inspector down for
    one uncooperative file. Same rationale as _bitrate_text/_fps_text —
    the difference is that those return a formatted string and we want
    a number to feed format_size()."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _duration_text(value) -> str:
    try:
        seconds = max(0, int(float(value)))
    except (TypeError, ValueError, OverflowError):
        return "Unknown"
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"

# ============================================================================
# media_verify
# ============================================================================

def _probe_container_duration(path: str) -> Optional[float]:
    """Return the container's declared duration in seconds, or None
    when it can't be determined.

    Uses a minimal ffprobe -show_entries query rather than the full
    probe_media_file, because this runs on the verification path where
    a file has just been downloaded and latency matters. Failure (no
    ffprobe, unparseable output, non-zero exit) is not an error - the
    caller treats None as "cannot check for truncation" and falls back
    to "decode succeeded = pass".

    Broad except is deliberate. A test may have patched
    media_tools.subprocess.Popen to a fake that subprocess.run can't
    work with; that shouldn't crash verification."""
    try:
        executable = find_ffprobe()
        if not executable:
            return None
        result = subprocess.run(
            [
                executable, "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                path,
            ],
            capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30,
            **_subprocess_creation_flags(),
        )
    except Exception:  # noqa: BLE001 - never let an ffprobe failure crash verification
        return None
    if result.returncode != 0:
        return None
    try:
        value = float(result.stdout.strip())
    except (ValueError, AttributeError):
        return None
    return value if math.isfinite(value) and value > 0 else None


def _parse_decoded_duration_us(stdout: str) -> Optional[float]:
    """Extract the last `out_time_us=N` from ffmpeg's `-progress`
    output and return it in seconds, or None when no progress block
    was seen.

    ffmpeg emits periodic progress blocks on stdout when started with
    `-progress pipe:1`; each block ends with `progress=continue` (or
    `progress=end` on exit). The last block's `out_time_us` value is
    how far into the file ffmpeg actually decoded - which, for a
    truncated file, is where the readable data ran out.

    `out_time_us` is microseconds. `out_time_ms` is also microseconds
    despite the name (historical ffmpeg quirk); preferring the
    explicit `_us` field avoids having to remember that."""
    if not isinstance(stdout, str):
        return None
    latest_us = None
    for line in stdout.splitlines():
        line = line.strip()
        if line.startswith("out_time_us="):
            value = line[len("out_time_us="):].strip()
            try:
                latest_us = int(value)
            except ValueError:
                continue
    if latest_us is None or latest_us <= 0:
        return None
    return latest_us / 1_000_000.0


def verify_media_file(path: str, abort_event: Optional[threading.Event] = None) -> dict:
    """Decode a completed media file and return its local SHA-256 fingerprint.

    A successful decode is a readability check, not proof that the
    download matches a trusted publisher checksum. The SHA-256 is useful
    only as a local fingerprint unless compared with a separately trusted
    digest.

    Two independent failure modes are checked:

      * `-xerror -err_detect explode` make ffmpeg exit non-zero on the
        first decode error, so a file whose bytes are corrupt anywhere
        in the middle of the stream is caught when ffmpeg's return code
        is inspected.

      * The container's declared duration (via ffprobe) is compared to
        the duration ffmpeg actually decoded (via `-progress pipe:1`).
        A file that was truncated at a packet boundary decodes cleanly
        up to the cut and then exits 0, so the return-code check alone
        would pass it. The duration comparison catches it: the decoded
        position is significantly short of the container's declared
        runtime.

    The tolerance is `max(1.0s, 2% of container duration)`. Some
    slack is required because a container duration is often a rounded
    value and some codecs stop a frame or two early; a truncated
    download, by contrast, is missing seconds-to-minutes of content,
    well past the tolerance.

    `abort_event`: an optional threading.Event. When set, the running
    ffmpeg decode is terminated within ~250ms and the result carries
    `aborted: True` instead of a decode error. QueueManager threads this
    through so a user's Cancel or Pause click during the (potentially
    long) verification pass actually does something - the previous
    `subprocess.run` call blocked until ffmpeg exited on its own,
    ignoring the click entirely.

    The 30-minute wall-clock timeout is preserved from the old
    subprocess.run call and enforced manually inside the poll loop."""
    media_path = Path(path)
    if not media_path.is_file():
        return {"available": False, "ok": False, "error": tr("The completed file could not be found for verification.", "MediaTools")}
    try:
        size = media_path.stat().st_size
    except OSError as error:
        return {"available": False, "ok": False, "error": str(error)}
    if size <= 0:
        return {"available": True, "ok": False, "error": tr("The downloaded file is empty.", "MediaTools")}

    executable = find_ffmpeg()
    if not executable:
        return {"available": False, "ok": False, "error": tr("FFmpeg was not found; media verification could not run.", "MediaTools")}
    command = [
        executable, "-nostdin", "-hide_banner", "-v", "error", "-xerror",
        "-err_detect", "explode",
        # Machine-readable progress on stdout. Without this ffmpeg
        # writes nothing on stdout and the truncation check below has
        # no way to know how far into the file the decode actually got.
        # The poll loop already drains stdout via communicate(), so the
        # pipe can't fill up and block ffmpeg.
        "-progress", "pipe:1",
        "-i", str(media_path),
        "-map", "0:v?", "-map", "0:a?", "-f", "null", "-",
    ]

    # Popen + a poll loop instead of subprocess.run: run() blocks until
    # the subprocess exits and offers no interruption hook, so a cancel
    # click during a 30-minute decode would do nothing until ffmpeg
    # finished on its own. Polling communicate() every 250ms lets us
    # notice the abort event within a quarter second and terminate
    # ffmpeg. communicate() is designed to be retried after
    # TimeoutExpired - its internal buffers keep accumulating, so
    # retrying doesn't lose output.
    try:
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
            **_subprocess_creation_flags(),
        )
    except OSError as error:
        return {"available": False, "ok": False, "error": str(error)}

    timeout_seconds = 1800
    started_at = time.monotonic()
    stderr = ""
    try:
        while True:
            if abort_event is not None and abort_event.is_set():
                # Kill ffmpeg and drain its pipes so nothing leaks.
                process.terminate()
                try:
                    process.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    try:
                        process.communicate(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
                return {
                    "available": True, "ok": False, "aborted": True,
                    "error": tr("Verification was canceled.", "MediaTools"),
                }
            if time.monotonic() - started_at > timeout_seconds:
                process.terminate()
                try:
                    process.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    try:
                        process.communicate(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
                return {"available": False, "ok": False, "error": tr("Verification timed out.", "MediaTools")}
            try:
                # Renamed from _stdout: the progress output now has a
                # use beyond "discard it" - see the truncation check
                # after the returncode test below.
                stdout, stderr = process.communicate(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                # Expected: keep looping so the abort check runs again.
                continue
    except Exception as error:  # noqa: BLE001 - never let verification crash the queue
        try:
            process.kill()
        except OSError:
            pass
        return {"available": False, "ok": False, "error": str(error)}

    if process.returncode:
        return {
            "available": True, "ok": False,
            "error": (stderr or "").strip()[-3000:] or tr("FFmpeg reported a media decode error.", "MediaTools"),
        }

    # Truncation check. A file cut at a packet boundary decodes cleanly
    # to the cut and exits 0, so the return-code gate above treats it
    # as a successful verification. Comparing the decoded position to
    # the container's declared duration catches it.
    #
    # Both sides are best-effort: when either is unavailable (no
    # ffprobe, no progress output), the check is skipped rather than
    # failing the verification. That keeps a stripped-down environment
    # (or a future ffmpeg version that changes the progress format)
    # from turning a working decode into a "failed" result.
    #
    # Runs before the hash because the hash is the expensive part - if
    # the file is truncated, we want to bail out without reading
    # gigabytes of bytes that we already know are wrong.
    container_duration = _probe_container_duration(str(media_path))
    decoded_duration = _parse_decoded_duration_us(stdout)
    if container_duration is not None and decoded_duration is not None:
        tolerance = max(1.0, container_duration * 0.02)
        if decoded_duration < container_duration - tolerance:
            return {
                "available": True, "ok": False,
                "error": tr(
                    "Decode ended early: only {decoded:.1f}s of a "
                    "{container:.1f}s file was readable. The download "
                    "appears to be truncated.",
                    "MediaTools",
                ).format(
                    decoded=decoded_duration, container=container_duration,
                ),
            }

    try:
        fingerprint = sha256_file(str(media_path), abort_event=abort_event)
    except OSError as error:
        return {"available": False, "ok": False, "error": str(error)}
    except Exception:
        # The abort between chunks raises DownloadCancelled (or the
        # fallback CancelledError) - route that to the same aborted
        # result shape as the ffmpeg poll loop, so the QueueManager
        # sees one consistent signal no matter which phase was
        # canceled. Any other exception is a genuine failure and
        # bubbles as "unavailable" rather than pretending it was a
        # clean cancel.
        if abort_event is not None and abort_event.is_set():
            return {
                "available": True, "ok": False, "aborted": True,
                "error": tr("Verification was canceled.", "MediaTools"),
            }
        raise
    if abort_event is not None and abort_event.is_set():
        return {
            "available": True, "ok": False, "aborted": True,
            "error": tr("Verification was canceled.", "MediaTools"),
        }
    return {"available": True, "ok": True, "sha256": fingerprint, "size": size}


# ---------------------------------------------------------------------------
# Verification history, automatic rules, and reports
# ---------------------------------------------------------------------------

VIDEO_EXTENSIONS = {
    ".mp4", ".mkv", ".webm", ".mov", ".avi", ".flv", ".m4v", ".ts", ".wmv",
    ".mpg", ".mpeg", ".3gp", ".3g2", ".ogv", ".mts", ".m2ts", ".asf", ".vob",
}
AUDIO_EXTENSIONS = {
    ".mp3", ".m4a", ".aac", ".opus", ".ogg", ".oga", ".flac", ".wav", ".wma",
    ".aiff", ".aif", ".mka", ".ac3", ".amr", ".weba",
}
# These containers hold either kind of media (audio-only WebM, video Ogg), so
# the extension cannot say; both scopes accept them rather than silently skip.
AMBIGUOUS_EXTENSIONS = {".webm", ".ogg", ".mka"}
VERIFY_SCOPES = tuple(VERIFY_SCOPE_OPTIONS)
VERIFICATION_HISTORY_LIMIT = 20
VERIFICATION_STATUS_LABELS = {
    "passed": "Passed", "failed": "Failed", "unavailable": "Could not run",
    "skipped": "Skipped by rule", "running": "Running",
}


def verification_rules_from_settings(settings: dict) -> dict:
    """Normalize the automatic-verification settings into one rules dict."""
    max_size = settings.get("auto_verify_max_size_mb", 0)
    scope = settings.get("auto_verify_scope", VERIFY_SCOPES[0])
    return {
        "enabled": bool(settings.get("auto_verify_enabled", True)),
        "max_size_mb": (
            int(max_size)
            if isinstance(max_size, (int, float)) and not isinstance(max_size, bool)
            and math.isfinite(max_size) and max_size >= 0 else 0
        ),
        "scope": scope if scope in VERIFY_SCOPES else VERIFY_SCOPES[0],
    }


def should_auto_verify(rules: dict, file_path: str, size_bytes: Optional[int] = None) -> tuple:
    """Return (True, "") when a finished download should be verified, else
    (False, reason) explaining which rule skipped it."""
    if not rules.get("enabled", True):
        return False, tr("Automatic verification is turned off.", "MediaTools")
    extension = Path(file_path).suffix.lower()
    scope = rules.get("scope", VERIFY_SCOPES[0])
    if scope == "Video only" and extension not in VIDEO_EXTENSIONS and extension not in AMBIGUOUS_EXTENSIONS:
        return False, tr("Skipped by rule: only video files are verified.", "MediaTools")
    if scope == "Audio only" and extension not in AUDIO_EXTENSIONS and extension not in AMBIGUOUS_EXTENSIONS:
        return False, tr("Skipped by rule: only audio files are verified.", "MediaTools")
    limit_mb = rules.get("max_size_mb", 0) or 0
    if limit_mb > 0:
        if size_bytes is None:
            try:
                size_bytes = os.path.getsize(file_path)
            except OSError:
                size_bytes = None
        if size_bytes is not None and size_bytes > limit_mb * 1024 * 1024:
            return False, tr(
                "Skipped by rule: file is larger than {limit} MB.", "MediaTools",
            ).format(limit=limit_mb)
    return True, ""


def apply_verification_result(entry: dict, result: dict, checked_at: Optional[str] = None) -> dict:
    """Record one verification outcome on a history entry (in place) and
    append it to the entry's verification history. Returns the new record."""
    status = "passed" if result.get("ok") else ("failed" if result.get("available") else "unavailable")
    sha256 = result.get("sha256")
    previous = entry.get("file_sha256")
    record = {
        "checked_at": checked_at or time.strftime("%Y-%m-%d %H:%M"),
        "status": status,
        "sha256": sha256,
        "error": None if status == "passed" else result.get("error"),
        # True when the file's fingerprint differs from the last recorded one.
        "changed": bool(previous and sha256 and previous != sha256),
    }
    entry["verification_status"] = status
    entry["verification_error"] = record["error"]
    entry["verification_checked_at"] = record["checked_at"]
    if sha256:
        entry["file_sha256"] = sha256
    history = list(entry.get("verification_history") or [])
    history.append(record)
    entry["verification_history"] = history[-VERIFICATION_HISTORY_LIMIT:]
    return record


def seed_verification_history(entry: dict, checked_at: Optional[str] = None) -> None:
    """Give an entry that was verified (or skipped) at download time its
    first history record, so the history view and reports are never empty
    for it. Does nothing if it already has history or no recorded status."""
    status = entry.get("verification_status")
    if not status or entry.get("verification_history"):
        return
    entry["verification_checked_at"] = checked_at or entry.get("date") or time.strftime("%Y-%m-%d %H:%M")
    entry["verification_history"] = [{
        "checked_at": entry["verification_checked_at"], "status": status,
        "sha256": entry.get("file_sha256"), "error": entry.get("verification_error"),
        "changed": False,
    }]


def summarize_verification(entries: list) -> dict:
    counts = {"total": len(entries), "passed": 0, "failed": 0, "unavailable": 0, "skipped": 0, "not_recorded": 0}
    for entry in entries:
        status = entry.get("verification_status")
        counts[status if status in counts else "not_recorded"] += 1
    return counts


_VERIFICATION_REPORT_FIELDS = (
    "title", "file_path", "status", "sha256", "checked_at", "error", "checks", "hash_changed",
)


def _verification_report_row(entry: dict) -> dict:
    history = entry.get("verification_history") or []
    return {
        "title": entry.get("title", ""),
        "file_path": entry.get("file_path") or "",
        "status": entry.get("verification_status") or "not recorded",
        "sha256": entry.get("file_sha256") or "",
        "checked_at": entry.get("verification_checked_at") or "",
        "error": entry.get("verification_error") or "",
        "checks": len(history),
        "hash_changed": any(record.get("changed") for record in history),
    }




def export_verification_report(entries: list, destination: str) -> str:
    """Write verification results for history entries. The format follows
    the destination's extension: .json, .csv, or plain text otherwise."""
    rows = [_verification_report_row(entry) for entry in entries]
    summary = summarize_verification(entries)
    generated = time.strftime("%Y-%m-%d %H:%M:%S")
    extension = Path(destination).suffix.lower()
    if extension == ".json":
        with open(destination, "w", encoding="utf-8") as report_file:
            json.dump({"generated_at": generated, "summary": summary, "entries": rows}, report_file, indent=2)
    elif extension == ".csv":
        with open(destination, "w", encoding="utf-8", newline="") as report_file:
            writer = csv.DictWriter(report_file, fieldnames=_VERIFICATION_REPORT_FIELDS)
            writer.writeheader()
            # Titles come from the web: neutralise spreadsheet formulas.
            writer.writerows(
                {key: _csv_safe_cell(value) for key, value in row.items()}
                for row in rows
            )
    else:
        lines = [
            "Verification report", "===================", f"Generated: {generated}",
            "Files: {total} | Passed: {passed} | Failed: {failed} | Could not run: {unavailable} "
            "| Skipped: {skipped} | Not recorded: {not_recorded}".format(**summary), "",
        ]
        for row in rows:
            lines.append(f"{row['title']} [{row['status']}]")
            lines.append(f"  File: {row['file_path'] or 'unknown'}")
            if row["sha256"]:
                lines.append(f"  SHA-256: {row['sha256']}")
            if row["checked_at"]:
                lines.append(f"  Last checked: {row['checked_at']} ({row['checks']} check(s))")
            if row["hash_changed"]:
                lines.append("  WARNING: file contents changed between checks")
            if row["error"]:
                lines.append(f"  Error: {row['error']}")
            lines.append("")
        with open(destination, "w", encoding="utf-8") as report_file:
            report_file.write("\n".join(lines))
    return destination

# ============================================================================
# media_metadata
# ============================================================================

METADATA_FIELDS = (
    ("title", "title", "Title"),
    ("artist", "artist", "Artist"),
    ("album", "album", "Album"),
    ("genre", "genre", "Genre"),
    ("year", "date", "Year"),
    ("track_number", "track", "Track number"),
    ("disc_number", "disc", "Disc number"),
    ("album_artist", "album_artist", "Album artist"),
    ("composer", "composer", "Composer"),
    ("comment", "comment", "Comment"),
    ("description", "description", "Description"),
    ("copyright", "copyright", "Copyright"),
    ("publisher", "publisher", "Publisher"),
)


def extract_standard_metadata(data: dict) -> dict:
    """Return recognized tags using the editor's stable field names."""
    fmt = data.get("format") or {}
    normalized = {
        str(key).casefold().replace("-", "_"): str(value)
        for key, value in (fmt.get("tags") or {}).items()
    }
    streams = data.get("streams") or []
    streams = sorted(streams, key=lambda stream: stream.get("codec_type") != "audio")
    for stream in streams:
        for key, value in (stream.get("tags") or {}).items():
            normalized.setdefault(
                str(key).casefold().replace("-", "_"), str(value)
            )
    aliases = {
        "year": ("date", "year", "tdrc", "tyer"),
        "track_number": ("track", "tracknumber", "track_number", "trkn"),
        "disc_number": ("disc", "discnumber", "disc_number", "tpos"),
        "album_artist": ("album_artist", "albumartist", "aart", "tpe2"),
        "artist": ("artist", "author", "tpe1"),
        "title": ("title", "tit2"),
        "album": ("album", "talb"),
        "genre": ("genre", "tcon"),
        "composer": ("composer", "tcom"),
        "comment": ("comment", "description_comment", "comm"),
        "description": ("description", "synopsis"),
        "copyright": ("copyright", "tcop"),
        "publisher": ("publisher", "label", "tpub"),
    }
    result = {}
    for key_name, _tag_name, _label in METADATA_FIELDS:
        value = next((normalized[key] for key in aliases[key_name] if normalized.get(key)), "")
        result[key_name] = value
    return result

# Matches exactly one of the documented metadata placeholders, and
# nothing else. Any other brace-containing text in a tag value - a
# song title like "Song {Live}", a pasted fragment like "{stem.x}",
# an ordinal like "{0}" - is user content and is deliberately left
# alone. The previous implementation used str.format_map, which
# treated every brace as a format field: "{Live}" raised KeyError and
# was reported as a bogus "Invalid metadata template", while
# "{stem.x}" and "{0}" raised AttributeError / IndexError that
# _save_copy didn't catch at all (its except clause only listed
# ValueError), so a tag value with a stray dot in it crashed the
# metadata write with a raw traceback instead of saving the file.
_METADATA_PLACEHOLDER_RE = re.compile(r"\{(stem|filename|index)\}")

def render_metadata_template(metadata: dict, source: str, index: int = 1) -> dict:
    """Expand the documented per-file placeholders in metadata values.

    Only three placeholders are recognized, and only in their exact
    form: {stem}, {filename}, {index}. Every other brace-containing
    sequence in a tag value is preserved verbatim, so ordinary text
    containing braces round-trips through the editor unchanged.

    A regex is used rather than string.Template because the app's
    documented syntax is "{name}", not "$name" - switching would
    silently break every template users had already saved. The regex
    also keeps the substitution deterministic: replacing "{stem}" in
    a value that also contains, say, "{stem.x}" only substitutes the
    exact match, never the longer sequence.
    """
    source_path = Path(source)
    values = {
        "filename": source_path.name,
        "stem": source_path.stem,
        "index": str(index),
    }

    def substitute(value) -> str:
        # str() for the same reason the old code had it: values
        # coming off the editor are strings, but the batch path can
        # in principle receive a non-str from a caller, and coercing
        # here keeps the contract "returns a dict of str -> str".
        return _METADATA_PLACEHOLDER_RE.sub(
            lambda match: values[match.group(1)], str(value),
        )

    return {key: substitute(value) for key, value in metadata.items()}

def write_metadata_copy(source: str, destination: str, metadata: dict,
                        replace_existing: bool = False,
                        preserve_metadata: bool = True) -> str:
    executable = find_ffmpeg()
    if not executable:
        raise RuntimeError(tr("FFmpeg was not found. Check the bundled tools or install FFmpeg.", "MediaTools"))
    if not Path(source).is_file():
        raise ValueError(tr("Choose an existing source file.", "MediaTools"))
    if os.path.normcase(os.path.abspath(source)) == os.path.normcase(os.path.abspath(destination)):
        raise ValueError(tr("Choose a different output file to preserve the original.", "MediaTools"))
    metadata_map = "0" if preserve_metadata else "-1"
    command = [
        executable, "-hide_banner", "-y" if replace_existing else "-n",
        "-i", source, "-map", "0", "-map_metadata", metadata_map,
        "-map_chapters", metadata_map, "-c", "copy",
    ]
    command.extend(
        arg for key, value in metadata.items() if value.strip()
        for arg in ("-metadata", f"{key}={value.strip()}")
    )
    command.append(destination)
    result = subprocess.run(
        command, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=600,
        **_subprocess_creation_flags(),
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip()[-3000:] or tr("FFmpeg could not write the output file.", "MediaTools"))
    return destination


def write_metadata_copies(sources: list, output_folder: str, metadata: dict,
                          replace_existing: bool = False,
                          preserve_metadata: bool = True) -> list:
    """Write one non-destructive metadata copy per source and report each result."""
    destination_root = Path(output_folder)
    if not destination_root.is_dir():
        raise ValueError(tr("Choose an existing output folder for batch editing.", "MediaTools"))
    results = []
    used_names = set()
    for index, source in enumerate(sources, start=1):
        source_path = Path(source)
        base_name = f"{source_path.stem}_metadata"
        candidate = destination_root / f"{base_name}{source_path.suffix}"
        counter = 2
        while candidate.name.casefold() in used_names:
            candidate = destination_root / f"{base_name}_{counter}{source_path.suffix}"
            counter += 1
        used_names.add(candidate.name.casefold())
        if candidate.exists() and not replace_existing:
            results.append({"source": str(source_path), "status": "skipped", "path": str(candidate)})
            continue
        try:
            values = render_metadata_template(metadata, str(source_path), index)
            write_metadata_copy(
                str(source_path), str(candidate), values,
                replace_existing=replace_existing,
                preserve_metadata=preserve_metadata,
            )
            results.append({"source": str(source_path), "status": "written", "path": str(candidate)})
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:   # incl. TimeoutExpired
            results.append({"source": str(source_path), "status": "failed", "path": str(candidate), "error": str(error)})
    return results

# ============================================================================
# media_duplicates
# ============================================================================

def sha256_file(path: str, chunk_size: int = 1024 * 1024,
                abort_event: Optional[threading.Event] = None) -> str:
    """Return the SHA-256 fingerprint of a file without loading it all
    in memory.

    `abort_event`, when supplied, is checked between chunks. If it's
    set, this raises the same DownloadCancelled the ffmpeg poll loop
    raises, so a cancel click during the hash pass returns promptly
    instead of waiting for a multi-GB read to complete."""
    digest = hashlib.sha256()
    with open(path, "rb") as media_file:
        while True:
            if abort_event is not None and abort_event.is_set():
                from core.utils import CancelledError
                raise CancelledError("Verification canceled during hashing")
            chunk = media_file.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()
def sha256_head(path: str, head_size: int) -> str:
    """SHA-256 of the first `head_size` bytes of a file (or the whole
    file, if it's shorter than that).

    Used as a cheap pre-filter by find_duplicate_files: two files that
    are byte-identical obviously share their first N bytes, so hashing
    the head is a necessary condition for a duplicate match. Files whose
    heads differ are guaranteed not to be duplicates, and this is a much
    cheaper way to eliminate them than a full read - a 64 KB read on a
    2 GB file vs a 2 GB read.

    Correctness note: because it returns the hash of whatever bytes it
    read, calling it with `head_size >= file_size` returns the file's
    full-content hash. find_duplicate_files relies on that for small
    files - see the HEAD_SIZE branch there."""
    digest = hashlib.sha256()
    remaining = head_size
    with open(path, "rb") as media_file:
        while remaining > 0:
            chunk = media_file.read(min(remaining, 1024 * 1024))
            if not chunk:
                break
            digest.update(chunk)
            remaining -= len(chunk)
    return digest.hexdigest()

# Size threshold above which find_duplicate_files hashes the head of a
# file before hashing the whole thing. 64 KB is small enough to be
# cheap on every file that reaches this stage, and large enough that
# two files sharing it are very likely the same content. Files at or
# below this size skip the two-stage path entirely (see the size check
# in the second pass) because their "head hash" already IS their full
# hash - hashing twice would read the whole file twice for no gain.
_DUPLICATE_HEAD_BYTES = 64 * 1024


def find_duplicate_files(folder: str, recursive: bool = True, abort_event=None) -> dict:
    """Find repeated basenames and byte-identical files under a folder.

    Three passes, cheapest first - the previous implementation hashed
    every file in the tree regardless of size, which on a media library
    meant reading and SHA-256ing gigabytes of data whose sizes already
    proved they couldn't be duplicates:

      1. lstat pass - one syscall per entry. Records size and (dev, ino)
         for each regular file, and builds the "same filename" grouping.
         Symlinks and non-regular files are skipped (see below).
      2. Size-grouping pass - in-memory. Files with a unique size can't
         be duplicates and are dropped without ever being opened. Within
         a size group, hardlinks (same dev+ino) are collapsed to a single
         representative so two directory entries for the same physical
         file aren't reported as content duplicates.
      3. Hash pass - only 2+-member size groups reach this. Files above
         _DUPLICATE_HEAD_BYTES are pre-filtered by a hash of their first
         64 KB; only files whose heads match get their whole contents
         hashed. Files at or below that size go straight to a full hash
         (the head hash would cover the same bytes, so two reads of the
         same small file would be wasted).

    Symlinks are skipped entirely. The old code called `path.is_file()`,
    which follows symlinks - so a symlink and its target were reported
    as "duplicates of each other", and two symlinks pointing at the same
    file were reported as duplicates too. Neither is a duplicate; both
    are the same file under different names. Skipping them also avoids
    the case where a symlink loop makes rglob walk in circles.

    The result intentionally reports filename matches separately from
    content matches: equal names are only a hint, while equal SHA-256
    fingerprints mean the files are byte-identical to each other.
    """
    root = Path(folder)
    if not root.is_dir():
        raise ValueError(tr("Choose an existing folder to scan.", "MediaTools"))

    paths = root.rglob("*") if recursive else root.iterdir()

    by_name: dict = {}
    by_size: dict = {}
    unreadable: list = []

    # -- Pass 1: lstat every entry ---------------------------------------
    #
    # os.lstat, not path.stat(): we need the file's own type and size,
    # not its target's. Doing it in one call avoids the two-syscall
    # (is_symlink + stat) sequence Path's helpers would produce, which
    # matters when the tree has tens of thousands of entries.
    for path in paths:
        if abort_event is not None and abort_event.is_set():
            return {"groups": [], "unreadable": [], "aborted": True}
        try:
            file_stat = os.lstat(path)
        except OSError as error:
            unreadable.append({"path": str(path), "error": str(error)})
            continue

        if stat_module.S_ISLNK(file_stat.st_mode):
            # A symlink is not itself a duplicate - see docstring.
            continue
        if not stat_module.S_ISREG(file_stat.st_mode):
            # Directories, sockets, devices, fifos: nothing to hash.
            continue
        if path.suffix.lower() in {".part", ".ytdl", ".aria2", ".tmp"}:
            continue

        by_name.setdefault(path.name.casefold(), []).append(str(path))
        by_size.setdefault(file_stat.st_size, []).append(
            (str(path), file_stat.st_dev, file_stat.st_ino),
        )

    # -- Pass 2 + 3: size groups, then hashes ----------------------------
    by_hash: dict = {}
    for size, entries in by_size.items():
        if abort_event is not None and abort_event.is_set():
            return {"groups": [], "unreadable": [], "aborted": True}
        if len(entries) < 2:
            # A unique file size rules out ever being a content duplicate.
            # This is where the old implementation spent most of its time:
            # a typical media folder is full of files with unique sizes,
            # and it hashed every one of them.
            continue

        # Collapse hardlinks. Two directory entries with the same
        # (st_dev, st_ino) are the same physical file, so reporting them
        # as content "duplicates" of each other is misleading - they
        # occupy one file's worth of disk, which is the thing a
        # duplicate-finder is usually trying to reclaim.
        #
        # ino == 0 is treated as "no inode information available" - some
        # filesystems report 0 rather than a real inode, and on those we
        # can't do the dedup. Erring on the side of "don't collapse" is
        # the safe choice: the worst case is the old behaviour.
        seen_inodes: set = set()
        candidates: list = []
        for path_str, dev, ino in entries:
            if abort_event is not None and abort_event.is_set():
                return {"groups": [], "unreadable": [], "aborted": True}
            if ino != 0:
                inode_key = (dev, ino)
                if inode_key in seen_inodes:
                    continue
                seen_inodes.add(inode_key)
            candidates.append(path_str)

        if len(candidates) < 2:
            # Every "duplicate" was a hardlink to the same file.
            continue

        if size <= _DUPLICATE_HEAD_BYTES:
            # Small file: the head hash would be the full hash anyway,
            # so two-stage hashing would just read the file twice. Hash
            # each candidate once and be done.
            for path_str in candidates:
                if abort_event is not None and abort_event.is_set():
                    return {"groups": [], "unreadable": [], "aborted": True}
                try:
                    fingerprint = sha256_file(path_str, abort_event=abort_event)
                except OSError as error:
                    unreadable.append({"path": path_str, "error": str(error)})
                    continue
                except Exception:
                    if abort_event is not None and abort_event.is_set():
                        return {"groups": [], "unreadable": [], "aborted": True}
                    raise
                by_hash.setdefault(fingerprint, []).append(path_str)
            continue

        # Large file: head-hash first. Two files whose first 64 KB
        # differ cannot be identical, so the full-content hash is only
        # needed for the subgroup whose heads matched. On a folder full
        # of similar-sized-but-not-identical files (different encodes of
        # the same source, say), this eliminates most of the read work
        # the old implementation always paid.
        by_head: dict = {}
        for path_str in candidates:
            if abort_event is not None and abort_event.is_set():
                return {"groups": [], "unreadable": [], "aborted": True}
            try:
                head_hash = sha256_head(path_str, _DUPLICATE_HEAD_BYTES)
            except OSError as error:
                unreadable.append({"path": path_str, "error": str(error)})
                continue
            by_head.setdefault(head_hash, []).append(path_str)

        for head_paths in by_head.values():
            if abort_event is not None and abort_event.is_set():
                return {"groups": [], "unreadable": [], "aborted": True}
            if len(head_paths) < 2:
                continue
            for path_str in head_paths:
                if abort_event is not None and abort_event.is_set():
                    return {"groups": [], "unreadable": [], "aborted": True}
                try:
                    fingerprint = sha256_file(path_str, abort_event=abort_event)
                except OSError as error:
                    unreadable.append({"path": path_str, "error": str(error)})
                    continue
                except Exception:
                    if abort_event is not None and abort_event.is_set():
                        return {"groups": [], "unreadable": [], "aborted": True}
                    raise
                by_hash.setdefault(fingerprint, []).append(path_str)

    # -- Assemble the result (unchanged shape) ---------------------------
    groups = [
        {"kind": "filename", "files": sorted(files)}
        for files in by_name.values() if len(files) > 1
    ]
    groups.extend(
        {"kind": "content", "sha256": fingerprint, "files": sorted(files)}
        for fingerprint, files in by_hash.items() if len(files) > 1
    )
    groups.sort(key=lambda group: (group["kind"], group["files"][0].casefold()))
    return {"groups": groups, "unreadable": unreadable}

# BUG-52: whole-word markers, so "Copyright" or "Season_1" are not copies.
_COPY_MARKER_RE = re.compile(
    r"(?:(?<![a-z0-9])(?:copy|duplicate|backup)(?![a-z0-9])"
    r"|\(\d+\)\s*$)"
)


def _suggest_keeper(group: dict) -> Optional[str]:
    """Best-effort "which one should I keep" suggestion for a duplicate
    group, or None when no confident choice can be made.

    Content groups (byte-identical): the files are identical, so any
    of them is *the same file*. The suggestion is the one whose path
    looks most canonical: shallowest (not buried under a backup
    tree), no copy-style markers in the filename ("copy", "(1)",
    "_backup"), and earliest mtime as the final tiebreaker (the
    original rather than a later copy).

    Filename groups (same name, different content): the files are
    *different* files. The largest is a rough proxy for the best
    quality - larger encoding at the same nominal resolution - so
    that one is suggested, but tagged "(suggested)" by the caller so
    the user understands it's advisory.

    The path/mtime heuristics are deliberately conservative. None of
    them guarantees the "right" answer, but all of them produce a
    plausible default so a user facing 10 identical files has a
    starting point."""
    files = group.get("files") or []
    if len(files) < 2:
        return None
    if group.get("kind") == "filename":
        # Same name, different content - larger is a quality proxy.
        def size_of(path):
            try:
                return os.path.getsize(path)
            except OSError:
                return 0
        return max(files, key=size_of)
    # Content group - byte-identical. Prefer the "original" copy.
    def rank(path):
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            mtime = float("inf")
        name_lower = Path(path).stem.casefold()
        has_copy_marker = int(bool(_COPY_MARKER_RE.search(name_lower)))
        # BUG-52: mtime now comes before the path text. The path is unique,
        # so as the last key it never decided anything.
        return (has_copy_marker, len(Path(path).parts), mtime, path.casefold())
    return min(files, key=rank)

# ============================================================================
# post_rules - Post-download rules: "when a finished file matches X, do Y".
# ============================================================================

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
VIDEO_EXTS = frozenset({
    ".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi", ".flv", ".wmv", ".ts", ".mpg", ".mpeg", ".3gp",
})
ARCHIVE_EXTS = frozenset({".zip", ".tar", ".tgz", ".gz", ".bz2", ".xz", ".tbz2", ".txz", ".7z", ".rar", ".001", ".z01"})
_COVER_CONTAINERS = frozenset({".mp3", ".m4a", ".flac"})


def default_rule() -> dict:
    return {
        "name": "New rule", "enabled": True,
        "kind": "audio", "sites": "", "extensions": "", "min_mb": 0,
        "action": "convert_audio",
        "audio_format": "mp3", "bitrate_kbps": 192,
        "container": "mp4", "dest_folder": "", "keep_original": False,
        "name_template": "{name}", "command": "", "passwords": "",
    }


def _text(value, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _clean_pw(value) -> List[str]:
    from core.archives import clean_passwords
    return clean_passwords(value if isinstance(value, (str, list, tuple)) else "")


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
        from core.media import probe_media_file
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
    """``path``, or ``name (1).ext``, ``name (2).ext``... if it is taken."""
    path = Path(path)
    if not path.exists():
        return path
    for n in range(1, 1000):
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        if not candidate.exists():
            return candidate
    return path.with_name(f"{path.stem} ({os.getpid()}){path.suffix}")


def _safe_extract(archive: Path, target: Path) -> int:
    """Unpack a zip or tar into ``target``; returns the number of files. Refuses any member that would land
    outside ``target`` (absolute paths, ``..``, links pointing out), so a hostile archive cannot overwrite files."""
    import tarfile
    import zipfile
    root = target.resolve()

    def inside(name: str) -> bool:
        return (root / name).resolve().is_relative_to(root)

    count = 0
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as zf:
            members = zf.infolist()
            for info in members:
                if not inside(info.filename):
                    raise ValueError(f"Unsafe path in archive: {info.filename}")
            zf.extractall(target)
            count = sum(1 for info in members if not info.is_dir())
    elif tarfile.is_tarfile(archive):
        with tarfile.open(archive) as tf:
            members = tf.getmembers()
            for member in members:
                if not inside(member.name) or member.issym() or member.islnk() or member.isdev():
                    raise ValueError(f"Unsafe entry in archive: {member.name}")
            if hasattr(tarfile, "data_filter"):        # Python 3.12+ (and security releases of 3.8-3.11)
                tf.extractall(target, members=members, filter="data")
            else:
                tf.extractall(target, members=members)  # every member was checked above
            count = sum(1 for member in members if member.isfile())
    else:
        raise ValueError("Not a zip or tar archive")
    return count


_BAD_NAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def rename_target(template: str, path: str, website: str = "", today: Optional[str] = None) -> str:
    """The new file name for ``path`` from a template with {name}, {ext}, {site} and {date}; the extension is
    always kept. Characters Windows forbids in file names are replaced, and the result is never empty."""
    src = Path(path)
    values = {"name": src.stem, "ext": src.suffix.lstrip("."), "site": website or "unknown",
              "date": today or time.strftime("%Y-%m-%d")}
    try:
        stem = template.format(**values)
    except (KeyError, IndexError, ValueError):
        stem = src.stem                    # a template with an unknown {tag}: leave the name alone
    stem = _BAD_NAME_CHARS.sub("_", stem).strip(" .")[:150] or src.stem
    return stem + src.suffix


def _rename_file(rule: dict, path: str, website: str) -> dict:
    src = Path(path)
    new_name = rename_target(rule.get("name_template", "{name}"), path, website)
    if new_name == src.name:
        return {"ok": True, "skipped": True, "output_path": path}
    final = unique_path(src.with_name(new_name))
    try:
        os.replace(str(src), str(final))
    except OSError as error:
        return {"ok": False, "error": str(error), "output_path": path}
    return {"ok": True, "output_path": str(final)}


def _run_command(rule: dict, path: str, website: str, abort_event) -> dict:
    """Run the user's own command with the file as an argument. ``{file}``, ``{folder}``, ``{name}`` and
    ``{site}`` in the command are replaced by single arguments; no shell is involved, so a file name can never
    inject extra commands. Runs for at most five minutes."""
    import shlex
    import subprocess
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
    try:
        proc = subprocess.Popen(args, cwd=str(src.parent), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace")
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
                return {"ok": False, "error": "Canceled." if abort_event is not None and abort_event.is_set()
                        else "The command ran longer than five minutes.", "output_path": path}
    if proc.returncode != 0:
        tail = (output or "").strip().splitlines()[-1:] or [""]
        return {"ok": False, "error": f"The command exited with code {proc.returncode}. {tail[0]}".strip(),
                "output_path": path}
    return {"ok": True, "output_path": path}


def _extract_archive(rule: dict, path: str, abort_event=None) -> dict:
    from core import archives
    src = Path(path)
    parent = Path(rule["dest_folder"]) if rule.get("dest_folder") else src.parent
    aset = archives.archive_set(src)
    if not aset.complete:                       # a multi-part set whose other parts are still downloading
        return {"ok": True, "skipped": True, "output_path": path,
                "note": f"Waiting for {aset.missing} of the archive."}
    if aset.multipart and src != aset.first:
        src = aset.first
    target = unique_path(parent / archives.archive_stem(src))
    try:
        target.mkdir(parents=True, exist_ok=False)
        archives.extract_set(src, target, rule.get("passwords", ""), abort_event)
    except archives.MissingParts as error:
        shutil.rmtree(target, ignore_errors=True)
        return {"ok": True, "skipped": True, "output_path": path, "note": str(error)}
    except Exception as error:  # noqa: BLE001 - zip, tar and the tools raise many different error types
        shutil.rmtree(target, ignore_errors=True)
        return {"ok": False, "error": f"Could not extract: {error}", "output_path": path}
    if not rule.get("keep_original"):
        archives.delete_set(src)                # every part of a multi-part set; a leftover is harmless
        return {"ok": True, "output_path": str(target)}
    return {"ok": True, "output_path": path}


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


def build_remux_args(ffmpeg: str, src: str, dst: str, streams_only: bool = False) -> List[str]:
    # streams_only: keep just video and audio (a subtitle or data stream the
    # target container cannot hold would otherwise fail the whole remux).
    maps = ["-map", "0:v?", "-map", "0:a?"] if streams_only else ["-map", "0"]
    return [ffmpeg, "-y", "-nostdin", "-hide_banner", "-nostats", "-progress", "pipe:1",
            "-i", str(src), *maps, "-c", "copy", str(dst)]


def _run_ffmpeg(args: List[str], abort_event) -> dict:
    from core.media import _run_ffmpeg_subprocess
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


def _apply_one(rule: dict, path: str, abort_event, website: str = "") -> dict:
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

    if action == "extract":
        return _extract_archive(rule, path, abort_event)
    if action == "rename":
        return _rename_file(rule, path, website)
    if action == "command":
        return _run_command(rule, path, website, abort_event)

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
                if action == "convert_audio"
                else build_remux_args(ffmpeg, path, str(temp), streams_only=not with_cover))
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
        outcome = _apply_one(rule, current, abort_event, website)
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

# ============================================================================
# format_choice - Format choices for the Simple download screen (Part 5). Qt-free.
# ============================================================================

UI_LEVELS = ("simple", "advanced")
DEFAULT_UI_LEVEL = "simple"

CONTAINERS = ("Auto", "MP4", "MKV", "WebM")

# Video codecs each container can hold without re-encoding.
_VIDEO_OK = {
    "MP4": ("avc1", "h264", "hev", "hvc", "av01", "av1"),
    "WebM": ("vp9", "vp09", "vp8", "av01", "av1"),
}
_AUDIO_OK = {
    "MP4": ("mp4a", "aac", "mp3", "ac-3", "ec-3"),
    "WebM": ("opus", "vorbis"),
}

_CAPTIONS = {2160: "4K", 1440: "2K", 1080: "Full HD", 720: "HD", 480: "SD"}


def normalize_ui_level(value) -> str:
    text = str(value or "").strip().lower()
    return text if text in UI_LEVELS else DEFAULT_UI_LEVEL


def _has_video(fmt: dict) -> bool:
    return str(fmt.get("vcodec") or "none") != "none"


def _has_audio(fmt: dict) -> bool:
    return str(fmt.get("acodec") or "none") != "none"


def available_heights(formats: Optional[Sequence[dict]]) -> List[int]:
    """Distinct video heights, tallest first. Audio-only and unknown-height
    formats are ignored."""
    heights = set()
    for fmt in formats or ():
        if not isinstance(fmt, dict) or not _has_video(fmt):
            continue
        try:
            height = int(fmt.get("height") or 0)
        except (TypeError, ValueError):
            continue
        if height > 0:
            heights.add(height)
    return sorted(heights, reverse=True)


def height_label(height: Optional[int]) -> str:
    return "Best" if not height else f"{int(height)}p"


def height_caption(height: Optional[int]) -> str:
    if not height:
        return ""
    return _CAPTIONS.get(int(height), "")


def parse_height(quality_value) -> Optional[int]:
    """'1080p' -> 1080, 'Best' / '' / junk -> None."""
    text = str(quality_value or "").strip()
    if not text or text.lower() == "best":
        return None
    try:
        value = int(text.rstrip("pP"))
    except ValueError:
        return None
    return value if value > 0 else None


@dataclass(frozen=True)
class ContainerChoice:
    value: str
    available: bool
    note: str = ""


def _starts(value, prefixes) -> bool:
    text = str(value or "").lower()
    return any(text.startswith(p) for p in prefixes)


def _fits(formats: Sequence[dict], height: Optional[int], container: str) -> bool:
    """True when a stream set for `container` exists at or below `height`
    (at any height when `height` is None) without re-encoding."""
    if container not in _VIDEO_OK or container not in _AUDIO_OK:
        return False
    video_prefixes, audio_prefixes = _VIDEO_OK[container], _AUDIO_OK[container]

    def tall_enough(fmt):
        try:
            h = int(fmt.get("height") or 0)
        except (TypeError, ValueError):   # extractors sometimes give "N/A"
            h = 0
        return height is None or h <= height

    videos = [f for f in formats if isinstance(f, dict) and _has_video(f) and tall_enough(f)
              and _starts(f.get("vcodec"), video_prefixes)]
    if not videos:
        return False
    if any(_has_audio(f) and _starts(f.get("acodec"), audio_prefixes) for f in videos):
        return True
    return any(
        isinstance(f, dict) and not _has_video(f) and _has_audio(f)
        and _starts(f.get("acodec"), audio_prefixes)
        for f in formats
    )


def container_choices(formats: Optional[Sequence[dict]], height: Optional[int] = None) -> List[ContainerChoice]:
    """Auto and MKV always work (MKV holds anything). MP4 / WebM are offered only
    when matching streams exist, so picking them never forces a re-encode."""
    formats = list(formats or ())
    choices = [ContainerChoice("Auto", True, "Best match for the chosen quality")]
    for name in ("MP4", "MKV", "WebM"):
        if name == "MKV":
            choices.append(ContainerChoice("MKV", True, "Holds any video and audio"))
        elif _fits(formats, height, name):
            choices.append(ContainerChoice(name, True))
        else:
            choices.append(ContainerChoice(name, False, f"No {name}-compatible streams at this quality"))
    return choices


def selector_for(height: Optional[int], container: str = "Auto") -> str:
    """A yt-dlp selector that prefers streams native to `container`, then falls
    back to anything at the same height so the download never fails just because
    the container preference could not be met."""
    cap = f"[height<={int(height)}]" if height else ""
    container = container if container in CONTAINERS else "Auto"
    generic = f"bv*{cap}+ba/b{cap}"
    if container == "MP4":
        return f"bv*{cap}[ext=mp4]+ba[ext=m4a]/{generic}"
    if container == "WebM":
        return f"bv*{cap}[ext=webm]+ba[ext=webm]/{generic}"
    return generic


def estimate_size(formats: Optional[Sequence[dict]], height: Optional[int]) -> Optional[int]:
    """Approximate download size in bytes (None when the site reports no sizes)."""
    from core.utils import estimate_video_size
    value = estimate_video_size(list(formats or ()), height_label(height) if height else "Best")
    return int(value) if value else None


def size_text(num_bytes: Optional[int]) -> str:
    if not num_bytes:
        return ""
    try:
        size = float(num_bytes)
    except (TypeError, ValueError, OverflowError):
        return ""
    if not math.isfinite(size) or size < 0:
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit in ("B", "KB") else f"{size:.1f} {unit}"
        size /= 1024
    return ""

# ============================================================================
# playlist_selection - Playlist selection logic, with no Qt.
# ============================================================================

SELECTION_MODES = ("video", "selected", "range", "all")
MAX_THUMBNAIL_BYTES = 2 * 1024 * 1024

_FAILURE_STATES = {
    "error", "failed", "unavailable", "private", "deleted",
    "needs_auth", "premium_only", "subscriber_only", "needs_premium",
    "needs_subscription",
}


# ---------------------------------------------------------------------------
# Reading one entry
# ---------------------------------------------------------------------------

def entry_date(entry: dict) -> str:
    """Upload date as YYYYMMDD, or ''."""
    value = str(entry.get("upload_date") or entry.get("release_date") or "")
    if len(value) == 8 and value.isascii() and value.isdigit():
        return value
    timestamp = entry.get("release_timestamp") or entry.get("timestamp")
    if timestamp is not None:
        try:
            return datetime.fromtimestamp(float(timestamp), tz=timezone.utc).strftime("%Y%m%d")
        except (OSError, OverflowError, TypeError, ValueError):
            return ""
    return ""


def entry_duration(entry: dict) -> Optional[float]:
    try:
        duration = float(entry.get("duration"))
    except (TypeError, ValueError):
        return None
    return duration if math.isfinite(duration) and duration >= 0 else None


def duration_text(seconds: Optional[float]) -> str:
    """'3:05' or '1:02:03'; 'Unknown' when seconds is None."""
    if seconds is None:
        return tr("Unknown", "Dialogs")
    try:
        total = int(seconds)
    except (OverflowError, ValueError, TypeError):
        return tr("Unknown", "Dialogs")
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def long_duration_text(seconds: float) -> str:
    """'1h 24m', '12m', '45s' for totals in a summary line."""
    try:
        total = max(0, int(seconds))
    except (TypeError, ValueError, OverflowError):
        return tr("Unknown", "Dialogs")
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m"
    return f"{secs}s"


def date_display(value: str) -> str:
    """'20240301' -> '2024-03-01'; anything else unchanged."""
    if len(value) == 8 and value.isascii() and value.isdigit():
        return f"{value[:4]}-{value[4:6]}-{value[6:]}"
    return value


def entry_failed(entry: Optional[dict]) -> bool:
    if not isinstance(entry, dict):
        return True
    return (
        any(str(entry.get(key) or "").casefold() in _FAILURE_STATES
            for key in ("status", "availability", "availability_status"))
        or bool(entry.get("error"))
        or bool(entry.get("is_unavailable"))
    )


def entry_key(entry: dict, index: int) -> str:
    """Stable identity used by saved configurations."""
    for key in ("id", "url", "webpage_url"):
        value = entry.get(key)
        if value:
            return f"{key}:{value}"
    return f"index:{index}"


def downloaded_indexes(entries: List[dict], known_ids=(), known_urls=()) -> List[int]:
    """Positions of entries already present in the download history.

    ``known_ids`` are video ids and ``known_urls`` already-normalised URLs
    (see core.utils.normalize_url) taken from completed history entries."""
    from core.utils import normalize_url
    ids = {str(i) for i in known_ids if i}
    urls = {u for u in known_urls if u}
    found = []
    for position, entry in enumerate(entries):
        entry_id = entry.get("id")
        if entry_id and str(entry_id) in ids:
            found.append(position)
            continue
        for key in ("url", "webpage_url"):
            value = entry.get(key)
            if value and normalize_url(str(value)) in urls:
                found.append(position)
                break
    return found


def entry_title(entry: dict, index: int) -> str:
    return str(entry.get("title") or entry.get("id") or f"Item {index}")


def entry_thumbnail_url(entry: dict, wanted_width: int = 240) -> Optional[str]:
    """Best thumbnail URL for a flat playlist entry: the smallest one that is at
    least `wanted_width` wide, else the largest available, else entry['thumbnail']."""
    candidates = []
    for thumb in entry.get("thumbnails") or []:
        if isinstance(thumb, dict) and thumb.get("url"):
            try:
                width = int(thumb.get("width") or 0)
            except (TypeError, ValueError):
                width = 0
            candidates.append((width, str(thumb["url"])))
    if candidates:
        big_enough = sorted(c for c in candidates if c[0] >= wanted_width)
        if big_enough:
            return big_enough[0][1]
        return max(candidates)[1]
    url = entry.get("thumbnail")
    return str(url) if url else None


def fetch_thumbnail_bytes(url: str, proxy: str = "", timeout: float = 8.0) -> Optional[bytes]:
    """Download one thumbnail. Returns None on any failure.

    Only http(s) URLs are fetched (thumbnail URLs come from extractor metadata,
    which a malicious playlist controls) and the request honours the user's
    proxy. Safe to call from a worker thread."""
    from core.utils import _is_http_url, build_proxy_opener
    if not _is_http_url(url):
        return None
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with build_proxy_opener(proxy).open(request, timeout=timeout) as response:
            return response.read(MAX_THUMBNAIL_BYTES) or None
    except Exception:  # noqa: BLE001 - a missing thumbnail is never an error
        return None


# ---------------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------------

@dataclass
class PlaylistFilters:
    title: str = ""
    date_from: str = ""
    date_to: str = ""
    duration_min: str = ""
    duration_max: str = ""
    index_from: str = ""
    index_to: str = ""

    def is_empty(self) -> bool:
        return not any(v.strip() for v in (
            self.title, self.date_from, self.date_to, self.duration_min,
            self.duration_max, self.index_from, self.index_to,
        ))


def validate_filters(filters: PlaylistFilters, total: int) -> None:
    """Raise ValueError (with a user-readable message) for a bad filter."""
    for value in (filters.date_from.strip(), filters.date_to.strip()):
        if value:
            try:
                datetime.strptime(value, "%Y%m%d")
            except ValueError as error:
                raise ValueError(tr("Dates must use YYYYMMDD format.", "Dialogs")) from error
    for value in (filters.duration_min.strip(), filters.duration_max.strip()):
        if value:
            try:
                number = float(value)
                if number < 0 or not math.isfinite(number):
                    raise ValueError
            except ValueError as error:
                raise ValueError(tr("Durations must be non-negative seconds.", "Dialogs")) from error
    for value in (filters.index_from.strip(), filters.index_to.strip()):
        if value:
            try:
                number = int(value)
            except ValueError as error:
                raise ValueError(tr("Playlist indexes must be whole numbers.", "Dialogs")) from error
            if number < 1 or number > total:
                raise ValueError(
                    tr("Playlist indexes must be between 1 and {count}.", "Dialogs").format(count=total)
                )
    date_from, date_to = filters.date_from.strip(), filters.date_to.strip()
    if date_from and date_to and date_from > date_to:
        raise ValueError(tr("The start date must not be after the end date.", "Dialogs"))
    dmin, dmax = filters.duration_min.strip(), filters.duration_max.strip()
    if dmin and dmax and float(dmin) > float(dmax):
        raise ValueError(tr("The minimum duration must not exceed the maximum.", "Dialogs"))
    ifrom, ito = filters.index_from.strip(), filters.index_to.strip()
    if ifrom and ito and int(ifrom) > int(ito):
        raise ValueError(tr("The first index must not exceed the last index.", "Dialogs"))


def matching_indexes(entries: List[dict], filters: PlaylistFilters) -> List[int]:
    """Zero-based positions of the entries that satisfy every filled-in filter."""
    validate_filters(filters, len(entries))
    date_from, date_to = filters.date_from.strip(), filters.date_to.strip()
    dmin, dmax = filters.duration_min.strip(), filters.duration_max.strip()
    ifrom, ito = filters.index_from.strip(), filters.index_to.strip()
    query = filters.title.strip().casefold()
    matching = []
    for zero_index, entry in enumerate(entries):
        index = zero_index + 1
        date = entry_date(entry)
        duration = entry_duration(entry)
        haystack = " ".join((
            str(entry.get("title") or ""), str(entry.get("id") or ""), str(index),
        )).casefold()
        if date_from and (not date or date < date_from):
            continue
        if date_to and (not date or date > date_to):
            continue
        if dmin and (duration is None or duration < float(dmin)):
            continue
        if dmax and (duration is None or duration > float(dmax)):
            continue
        if query and query not in haystack:
            continue
        if ifrom and index < int(ifrom):
            continue
        if ito and index > int(ito):
            continue
        matching.append(zero_index)
    return matching


def search_haystack(entry: dict, index: int) -> str:
    """Lower-cased text the live search box looks in (number, title, id, date)."""
    return " ".join((
        str(index), str(entry.get("title") or ""), str(entry.get("id") or ""), entry_date(entry),
    )).lower()


def failed_indexes(entries: List[dict]) -> List[int]:
    return [i for i, entry in enumerate(entries) if entry_failed(entry)]


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------

def summarize(entries: List[dict], selected: Iterable[int] = ()) -> dict:
    """Numbers for the header and footer.

    total_seconds / selected_seconds are sums over entries whose duration is
    known; *_complete says whether every entry in that group had one."""
    selected = sorted({i for i in selected if 0 <= i < len(entries)})
    durations = [entry_duration(e) for e in entries]
    known = [d for d in durations if d is not None]
    chosen = [durations[i] for i in selected]
    chosen_known = [d for d in chosen if d is not None]
    dates = [d for d in (entry_date(e) for e in entries) if d]
    return {
        "count": len(entries),
        "total_seconds": sum(known),
        "total_complete": len(known) == len(entries) and bool(entries),
        "selected_count": len(selected),
        "selected_seconds": sum(chosen_known),
        "selected_complete": len(chosen_known) == len(chosen),
        "failed_count": sum(1 for e in entries if entry_failed(e)),
        "date_min": min(dates) if dates else "",
        "date_max": max(dates) if dates else "",
    }


# ---------------------------------------------------------------------------
# The result handed to the downloader
# ---------------------------------------------------------------------------

def validate_naming_template(template: str) -> str:
    """Return the cleaned template ('' when empty) or raise ValueError when it
    contains a folder path (a filename template must stay a filename)."""
    from pathlib import Path
    cleaned = (template or "").strip()
    if not cleaned:
        return ""
    if (
        "/" in cleaned or "\\" in cleaned or ".." in cleaned
        or Path(cleaned).is_absolute()
        or (len(cleaned) >= 2 and cleaned[1] == ":")
    ):
        raise ValueError(tr(
            "The playlist template must be a filename and cannot contain folder paths or '..'.",
            "Dialogs",
        ))
    return cleaned


def build_choice(mode: str, *, total: int, selected_entries: Optional[list] = None,
                 start: int = 1, end: Optional[int] = None, naming_template: str = "",
                 reverse_order: bool = False) -> dict:
    """The dict PlaylistDownloadDialog.choice() returns, so the caller does not
    care which dialog produced it."""
    if mode not in SELECTION_MODES:
        raise ValueError(f"unknown mode {mode!r}")
    if mode == "video":
        choice = {"mode": "video"}
    elif mode == "selected":
        entries = [e for e in (selected_entries or []) if e]
        if not entries:
            raise ValueError(tr("Choose at least one video.", "Dialogs"))
        choice = {"mode": "selected", "entries": entries}
    elif mode == "range":
        last = total if end is None else end
        if start < 1:
            raise ValueError(tr("The first index must be at least 1.", "Dialogs"))
        if last < start:
            raise ValueError(tr("The first index must not exceed the last index.", "Dialogs"))
        choice = {"mode": "range", "start": start, "end": last}
    else:
        choice = {"mode": "all", "start": 1, "end": total}
    cleaned = validate_naming_template(naming_template)
    if cleaned:
        choice["naming_template"] = cleaned
    if mode in ("all", "range"):
        choice["reverse_order"] = bool(reverse_order)
    return choice


# ---------------------------------------------------------------------------
# Saved configurations (schema version 1, same files as the old dialog)
# ---------------------------------------------------------------------------

CONFIG_TEXT_KEYS = (
    "title_filter", "date_from", "date_to", "duration_min", "duration_max",
    "index_from", "index_to", "naming_template",
)


def build_config(*, playlist_title: str, mode: str, range_start: int, range_end: int,
                 selected_keys: List[str], texts: dict, reverse_order: bool) -> dict:
    config = {
        "schema_version": 1,
        "playlist_title": playlist_title,
        "selection_mode": mode,
        "range_start": range_start,
        "range_end": range_end,
        "selected_entries": list(selected_keys),
        "reverse_order": bool(reverse_order),
    }
    for key in CONFIG_TEXT_KEYS:
        config[key] = str(texts.get(key, ""))
    return config


def parse_config(config, total: int) -> dict:
    """Validate a loaded configuration and return it normalised:
    {mode, range_start, range_end, selected_keys (set), texts (dict),
     reverse_order, playlist_title}. Raises ValueError with a readable message."""
    if not isinstance(config, dict) or config.get("schema_version") != 1:
        raise ValueError(tr("Unsupported playlist configuration file.", "Dialogs"))
    saved_title = config.get("playlist_title", "")
    if not isinstance(saved_title, str):
        raise ValueError(tr("Playlist configuration contains an invalid playlist title.", "Dialogs"))
    mode = config.get("selection_mode", "")
    if mode not in ("",) + SELECTION_MODES:
        raise ValueError(tr("Playlist configuration contains an invalid selection mode.", "Dialogs"))
    start = config.get("range_start", 1)
    end = config.get("range_end", total)
    if (
        not isinstance(start, int) or isinstance(start, bool)
        or not isinstance(end, int) or isinstance(end, bool)
        or start < 1 or end < start or end > max(1, total)
    ):
        raise ValueError(tr("Playlist configuration contains an invalid index range.", "Dialogs"))
    texts = {}
    for key in CONFIG_TEXT_KEYS:
        value = config.get(key, "")
        if not isinstance(value, str):
            raise ValueError(tr("Playlist configuration contains invalid filters.", "Dialogs"))
        texts[key] = value
    keys = config.get("selected_entries", [])
    if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
        raise ValueError(tr("Playlist configuration contains an invalid selection.", "Dialogs"))
    return {
        "playlist_title": saved_title,
        "mode": mode,
        "range_start": start,
        "range_end": end,
        "selected_keys": set(keys),
        "texts": texts,
        "reverse_order": bool(config.get("reverse_order", False)),
    }

# ============================================================================
# raw_options - Raw yt-dlp options (Part 6). Qt-free.
# ============================================================================

# Flags that execute programs, load other configuration or pick files we manage.
DENIED_FLAGS = {
    "--exec": "runs a program",
    "--exec-before-download": "runs a program",
    "--config-locations": "loads other configuration files",
    "--config-location": "loads other configuration files",
    "--plugin-dirs": "loads plugins",
    "--alias": "defines new flags",
    "--netrc-cmd": "runs a program to get a password",
    "--downloader": "runs another program to download",
    "--external-downloader": "runs another program to download",
    "--downloader-args": "passes arguments to another download program",
    "--external-downloader-args": "passes arguments to another download program",
    "--write-pages": "writes files outside the app's control",
    "--dump-pages": "prints pages that are not shown here",
    "--cache-dir": "the app controls where it keeps files",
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
    "netrc_cmd", "external_downloader", "external_downloader_args", "write_pages", "dump_intermediate_pages",
    "cachedir",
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


def _canonical_tokens(tokens: List[str]) -> List[str]:
    """yt-dlp accepts any unambiguous start of a long flag (``--config-loc`` for ``--config-locations``). Spell every
    long flag in full first, so the block list below sees the real name and cannot be walked around."""
    try:
        from yt_dlp.options import create_parser
        parser = create_parser()
        match = parser._match_long_opt
    except Exception:  # noqa: BLE001 - without the parser, fall back to the tokens as typed
        return tokens
    out = []
    for token in tokens:
        if token.startswith("--") and token != "--":
            name, equals, value = token.partition("=")
            try:
                name = match(name)
            except Exception:  # noqa: BLE001 - unknown or ambiguous: yt-dlp reports it itself
                pass
            token = name + equals + value
        out.append(token)
    return out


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

    tokens = _canonical_tokens(tokens)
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

# ============================================================================
# queue_report - Export the current queue state as a report.
# ============================================================================

def _report_number(value, kind, digits=None):
    """Numeric report cell; junk, NaN and infinity become 0 instead of raising."""
    try:
        number = float(value or 0)
        if not math.isfinite(number):
            return kind(0)
        return round(number, digits) if digits is not None else kind(number)
    except (TypeError, ValueError, OverflowError):
        return kind(0)


def _item_row(item_id: str, item: Dict) -> Dict:
    """Flatten one queue item to a report-friendly row.

    All strings are coerced and truncated to keep the CSV sane.
    Errors are capped at 500 chars - enough to identify the failure
    without a paragraph of yt-dlp internals in every cell.
    """
    return {
        "id": item_id,
        "title": str(item.get("title", "") or ""),
        "url": str(item.get("url", "") or ""),
        "website": str(item.get("website", "") or ""),
        "status": str(item.get("status", "") or ""),
        "priority": str(item.get("priority", "Normal") or "Normal"),
        "folder": str(item.get("folder", "") or ""),
        "file_path": str(item.get("file_path", "") or ""),
        "file_size_bytes": _report_number(item.get("file_size_bytes"), int),
        "percentage": _report_number(item.get("percentage"), float, 1),
        "retry_count": _report_number(item.get("retry_count"), int),
        "error_category": str(item.get("error_category", "") or ""),
        "error_title": str(item.get("error_title", "") or ""),
        "error": str(item.get("error", "") or "")[:500],
        "group_id": str(item.get("group_id", "") or ""),
        "group_title": str(item.get("group_title", "") or ""),
    }

# C3: characters Excel interprets as the start of a formula when they
# appear as the first character of a cell.
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@")


def _csv_safe_cell(value):
    """Prefix formula-trigger strings with ' so Excel treats them as
    literal text.

    Non-strings pass through unchanged - a numeric cell can't be a
    formula. Empty strings pass through too, since prefixing them
    would produce a one-character cell that Excel shows as a stray
    apostrophe.
    """
    if not isinstance(value, str) or not value:
        return value
    if value[0] in _CSV_FORMULA_PREFIXES or value[0] in "\t\r":
        return "'" + value
    return value

def generate_report(queue_items: Dict[str, Dict], fmt: str = "json") -> str:
    """Render the queue as a report string.

    fmt is one of: "json", "csv", "html". Case-insensitive.
    Returns "" for an empty queue in CSV/HTML (no headers to write);
    JSON always returns a valid `{"items": []}` object.

    Private items are excluded: they never appear in history or stats,
    and a report exported while one is in the queue would otherwise
    leak its title and URL to whatever the user shared the report
    with. Same contract as persistence.save_queue_state's
    private-item filter.
    """
    fmt = (fmt or "json").lower()
    rows = [
        _item_row(i, it) for i, it in queue_items.items()
        if not it.get("private")
    ]
    generated_at = time.strftime("%Y-%m-%d %H:%M:%S")

    if fmt == "json":
        return json.dumps(
            {"generated_at": generated_at, "items": rows},
            indent=2,
        )

    if fmt == "csv":
        if not rows:
            return ""
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        # C3: prefix formula-trigger cells with an apostrophe. Excel
        # interprets a cell whose first character is '=', '+', '-',
        # or '@' as a formula, so a malicious title like
        #   =HYPERLINK("http://evil","click")
        # becomes a live hyperlink when the CSV is opened. The leading
        # apostrophe tells Excel "this is literal text" and is
        # stripped in the displayed value; every other CSV reader
        # (Python csv, pandas, LibreOffice) treats it as a harmless
        # leading character.
        #
        # Non-string values (ints for size, floats for percentage)
        # are left untouched - a plain number can't start with a
        # formula trigger. csv.writer converts them to strings itself.
        for row in rows:
            writer.writerow({
                key: _csv_safe_cell(value) for key, value in row.items()
            })
        return buf.getvalue()

    if fmt == "html":
        esc = html.escape
        parts = [
            "<!DOCTYPE html><html><head><meta charset='utf-8'>",
            "<title>Queue report</title>",
            "<style>",
            "body{font-family:sans-serif;margin:1em;}",
            "table{border-collapse:collapse;font-size:90%;}",
            "th,td{border:1px solid #ccc;padding:4px 8px;text-align:left;}",
            "th{background:#eee;}",
            "tr:nth-child(even){background:#f8f8f8;}",
            "</style></head><body>",
            "<h1>Queue report</h1>",
            f"<p>Generated {esc(generated_at)}</p>",
        ]
        if not rows:
            parts.append("<p><em>Queue is empty.</em></p>")
        else:
            headers = list(rows[0].keys())
            parts.append("<table><thead><tr>")
            parts.extend(f"<th>{esc(h)}</th>" for h in headers)
            parts.append("</tr></thead><tbody>")
            for row in rows:
                parts.append("<tr>")
                parts.extend(
                    f"<td>{esc(str(row[h]))}</td>" for h in headers
                )
                parts.append("</tr>")
            parts.append("</tbody></table>")
        parts.append("</body></html>")
        return "".join(parts)

    raise ValueError(f"Unknown report format: {fmt!r}")
