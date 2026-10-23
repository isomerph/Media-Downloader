"""
FFmpeg-based audio post-processing layer.

Covers:
  * channel remapping / downmix / upmix  (item 23)
  * sample-rate conversion               (item 24)
  * volume adjustment                    (item 25)
  * fade in / fade out                   (item 26)
  * silence trimming                     (item 27)
  * EBU R128 two-pass loudness normalisation  (item 28)
  * ReplayGain 2.0 tag writing (non-destructive)  (item 29)
  * podcast / music profile presets      (item 30)
  * combination / ordering tests         (item 31)

Structure mirrors the guidance in the review:
    AudioProcessingOptions -> build_audio_filter_chain -> run_audio_processing

All subprocess plumbing follows the abort_event pattern established by
utils.verify_media_file: Popen + a poll loop, so a cancel during a
long re-encode kills ffmpeg within ~250 ms rather than waiting for the
whole file.
"""

from dataclasses import dataclass, field, replace as dataclass_replace
import json
import os
import re
import subprocess
import threading
import time
import shutil
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
    QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

from i18n import tr
from utils import find_ffmpeg, find_bundled_ffprobe, _subprocess_creation_flags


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
    return value if value > 0 else None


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
        if m.get("input_i") is not None:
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
    tmp = path + ".rg-tmp" + Path(path).suffix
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
        output_p.stem + ".trim_tmp" + output_p.suffix,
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

        if temp_output is not None:
            try:
                os.replace(temp_output, output_p)
            except OSError as e:
                return {"ok": False, "aborted": False,
                        "error": f"Could not finalize output: {e}",
                        "output_path": str(output_p)}

        # ReplayGain: measure the final output if requested.
        if options.write_replaygain:
            rg = measure_replaygain(str(output_p), abort_event=abort_event)
            if not rg["ok"] or rg.get("aborted"):
                return {"ok": False, "aborted": rg.get("aborted", False),
                        "error": rg.get("error", "ReplayGain failed"),
                        "output_path": str(output_p)}
            _write_replaygain_tags(
                str(output_p), rg["gain_db"], rg["peak_linear"],
                abort_event=abort_event,
            )

        return {"ok": True, "aborted": False, "error": "",
                "output_path": str(output_p)}
    finally:
        try:
            stage1_target.unlink(missing_ok=True)
        except OSError:
            pass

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

    overwrite_in_place = (
        input_p.resolve() == output_p.resolve()
    )
    actual_output = output_p
    temp_output: Optional[Path] = None
    if overwrite_in_place:
        temp_output = output_p.with_name(
            output_p.name + ".tmp" + output_p.suffix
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

    # Item 29: ReplayGain tags applied to the processed output. Runs
    # after processing so the analysis sees the final audio.
    if options.write_replaygain:
        rg = measure_replaygain(str(output_p), abort_event=abort_event)
        if rg.get("aborted"):
            return {"ok": False, "aborted": True, "error": "Canceled",
                    "output_path": str(output_p)}
        if not rg["ok"]:
            return {"ok": False, "aborted": False,
                    "error": f"ReplayGain analysis failed: {rg['error']}",
                    "output_path": str(output_p)}
        tag_result = _write_replaygain_tags(
            str(output_p), rg["gain_db"], rg["peak_linear"],
            abort_event=abort_event,
        )
        if tag_result.get("aborted"):
            return {"ok": False, "aborted": True, "error": "Canceled",
                    "output_path": str(output_p)}
        if not tag_result["ok"]:
            return {"ok": False, "aborted": False,
                    "error": f"ReplayGain tag write failed: {tag_result['error']}",
                    "output_path": str(output_p)}

    return {"ok": True, "aborted": False, "error": "",
            "output_path": str(output_p)}


# ---------------------------------------------------------------------------
# Dialog
# ---------------------------------------------------------------------------

class AudioProcessingDialog(QDialog):
    """Tools-page dialog: pick files, choose processing options, run.

    Processes files sequentially. Cancels via an abort_event that the
    runner checks every 250 ms, so a long re-encode is interrupted
    within a quarter second of the click.

    A profile combo at the top populates all option fields as a
    bundle (item 30); the individual fields stay editable afterward.
    """

    # Cross-thread signals: the worker thread and the ffmpeg pipe
    # reader both emit into these; Qt auto-queues them to the main
    # thread where the slots run. QTimer.singleShot was used before,
    # but it schedules on the *calling* thread's event loop - which
    # the worker thread doesn't have - so the callbacks never fired
    # and the dialog stayed "running" forever.
    _progress_signal = Signal(int)
    _done_signal = Signal(dict)

    def __init__(self, parent=None, default_folder: str = ""):
        super().__init__(parent)
        self.setWindowTitle(tr("Audio Processing", "AudioProcessing"))
        self.resize(760, 780)
        self._default_folder = default_folder
        self._files: list = []
        self._abort_event: Optional[threading.Event] = None
        self._running = False
        # L1: profile-carried value for AudioProcessingOptions
        # .silence_min_duration, which the pipeline currently ignores.
        # Preserved so a future refine pass (e.g. "only trim silences
        # longer than N") can consume it without a format migration.
        self._silence_min_duration: float = 0.5
        self._build()
        self._progress_signal.connect(self.progress.setValue)
        self._done_signal.connect(self._on_file_done)
        self.finished.connect(self.deleteLater)

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    def _build(self) -> None:
        layout = QVBoxLayout(self)

        # -- File picker + list -----------------------------------------
        files_box = QGroupBox(tr("Files", "AudioProcessing"))
        files_layout = QVBoxLayout(files_box)
        row = QHBoxLayout()
        self.files_label = QLabel(tr("No files selected", "AudioProcessing"))
        row.addWidget(self.files_label, 1)
        add_btn = QPushButton(tr("Add files...", "AudioProcessing"))
        add_btn.clicked.connect(self._add_files)
        row.addWidget(add_btn)
        clear_btn = QPushButton(tr("Clear", "AudioProcessing"))
        clear_btn.clicked.connect(self._clear_files)
        row.addWidget(clear_btn)
        files_layout.addLayout(row)

        out_row = QHBoxLayout()
        out_row.addWidget(QLabel(tr("Output:", "AudioProcessing")))
        self.output_edit = QLineEdit()
        self.output_edit.setPlaceholderText(
            tr("Same folder as each input (default)", "AudioProcessing"),
        )
        out_row.addWidget(self.output_edit, 1)
        browse_out = QPushButton(tr("Browse...", "AudioProcessing"))
        browse_out.clicked.connect(self._browse_output)
        out_row.addWidget(browse_out)
        files_layout.addLayout(out_row)
        layout.addWidget(files_box)

        # -- Profiles + option controls ---------------------------------
        options_box = QGroupBox(tr("Processing", "AudioProcessing"))
        options_layout = QVBoxLayout(options_box)

        profile_row = QHBoxLayout()
        profile_row.addWidget(QLabel(tr("Profile:", "AudioProcessing")))
        self.profile_combo = QComboBox()
        self.profile_combo.addItem(tr("(custom)", "AudioProcessing"), None)
        for name in AUDIO_PROCESSING_PROFILES:
            self.profile_combo.addItem(name, name)
        self.profile_combo.currentIndexChanged.connect(self._apply_profile)
        profile_row.addWidget(self.profile_combo, 1)
        options_layout.addLayout(profile_row)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        inner = QWidget()
        form = QFormLayout(inner)
        scroll.setWidget(inner)
        options_layout.addWidget(scroll, 1)

        # Item 23: channels.
        self.channels_combo = QComboBox()
        self.channels_combo.addItem(tr("Keep", "AudioProcessing"), None)
        self.channels_combo.addItem(tr("Mono (1)", "AudioProcessing"), 1)
        self.channels_combo.addItem(tr("Stereo (2)", "AudioProcessing"), 2)
        form.addRow(tr("Channels:", "AudioProcessing"), self.channels_combo)

        self.channel_map_edit = QLineEdit()
        self.channel_map_edit.setPlaceholderText(
            tr("Optional FFmpeg pan expression", "AudioProcessing")
        )
        self.channel_map_edit.setToolTip(tr(
            "Advanced: a raw FFmpeg pan filter, e.g. "
            "\"stereo|c0=FL|c1=FR\" or \"mono|c0=0.5*FL+0.5*FR\". "
            "Overrides the Channels dropdown.",
            "AudioProcessing",
        ))
        form.addRow(tr("Channel map:", "AudioProcessing"), self.channel_map_edit)

        # Item 24: sample rate.
        self.sample_rate_combo = QComboBox()
        self.sample_rate_combo.addItem(tr("Keep", "AudioProcessing"), None)
        for rate in (8000, 22050, 44100, 48000, 96000):
            self.sample_rate_combo.addItem(f"{rate} Hz", rate)
        form.addRow(tr("Sample rate:", "AudioProcessing"), self.sample_rate_combo)

        # Item 25: volume.
        self.volume_spin = QDoubleSpinBox()
        self.volume_spin.setRange(-30.0, 30.0)
        self.volume_spin.setSingleStep(0.5)
        self.volume_spin.setSuffix(" dB")
        form.addRow(tr("Volume adjustment:", "AudioProcessing"), self.volume_spin)

        # Item 26: fades.
        self.fade_in_spin = QDoubleSpinBox()
        self.fade_in_spin.setRange(0.0, 60.0)
        self.fade_in_spin.setSuffix(" s")
        self.fade_in_spin.setSingleStep(0.1)
        form.addRow(tr("Fade in:", "AudioProcessing"), self.fade_in_spin)

        self.fade_out_spin = QDoubleSpinBox()
        self.fade_out_spin.setRange(0.0, 60.0)
        self.fade_out_spin.setSuffix(" s")
        self.fade_out_spin.setSingleStep(0.1)
        form.addRow(tr("Fade out:", "AudioProcessing"), self.fade_out_spin)

        # Item 27: silence trim.
        self.trim_silence_check = QCheckBox(
            tr("Trim leading and trailing silence", "AudioProcessing")
        )
        form.addRow(self.trim_silence_check)

        self.silence_threshold_spin = QDoubleSpinBox()
        self.silence_threshold_spin.setRange(-90.0, -10.0)
        self.silence_threshold_spin.setValue(-50.0)
        self.silence_threshold_spin.setSuffix(" dB")
        form.addRow(tr("Silence threshold:", "AudioProcessing"),
                    self.silence_threshold_spin)

        # L1: the "min silence duration" spin box has been removed.
        # silenceremove has no "only trim silences longer than N"
        # semantic that doesn't also eat N seconds of audio off each
        # edge (that was the A1 regression), and the double-reverse
        # pattern's start_duration is a lookahead, not a threshold.
        # Rather than leave a dead control, the value is tracked as a
        # non-UI attribute (_silence_min_duration) so loaded profiles
        # still round-trip. See _populate_from_options / _read_options.

        # Item 28: loudness.
        self.loudnorm_check = QCheckBox(
            tr("Normalize loudness (EBU R128)", "AudioProcessing")
        )
        self.loudnorm_check.setToolTip(tr(
            "Two-pass normalisation to a target loudness. Output volume "
            "is altered - distinct from ReplayGain, which only writes tags.",
            "AudioProcessing",
        ))
        form.addRow(self.loudnorm_check)

        self.loudnorm_target_spin = QDoubleSpinBox()
        self.loudnorm_target_spin.setRange(-30.0, -5.0)
        self.loudnorm_target_spin.setValue(-16.0)
        self.loudnorm_target_spin.setSuffix(" LUFS")
        form.addRow(tr("Target loudness:", "AudioProcessing"),
                    self.loudnorm_target_spin)

        self.loudnorm_tp_spin = QDoubleSpinBox()
        self.loudnorm_tp_spin.setRange(-10.0, 0.0)
        self.loudnorm_tp_spin.setValue(-1.5)
        self.loudnorm_tp_spin.setSuffix(" dBTP")
        form.addRow(tr("True peak limit:", "AudioProcessing"),
                    self.loudnorm_tp_spin)

        # Item 29: ReplayGain.
        self.rg_check = QCheckBox(
            tr("Write ReplayGain tags (non-destructive)", "AudioProcessing")
        )
        self.rg_check.setToolTip(tr(
            "Analyzes the final audio with EBU R128 and writes "
            "REPLAYGAIN_TRACK_GAIN / REPLAYGAIN_TRACK_PEAK tags. "
            "Volume is not altered - player support varies by format.",
            "AudioProcessing",
        ))
        form.addRow(self.rg_check)

        layout.addWidget(options_box)

        # -- Progress + log ---------------------------------------------
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(True)
        layout.addWidget(self.progress)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumHeight(120)
        layout.addWidget(self.log_view)

        # -- Buttons ----------------------------------------------------
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.cancel_btn = QPushButton(tr("Cancel", "AudioProcessing"))
        self.cancel_btn.clicked.connect(self._cancel)
        btn_row.addWidget(self.cancel_btn)
        self.run_btn = QPushButton(tr("Process", "AudioProcessing"))
        self.run_btn.setProperty("variant", "accent")
        self.run_btn.clicked.connect(self._run)
        btn_row.addWidget(self.run_btn)
        close_btn = QPushButton(tr("Close", "AudioProcessing"))
        # A4: close() triggers closeEvent, which fires the "cancel the
        # current batch?" prompt when running. reject() skips closeEvent
        # entirely, so a click on Close during a long batch silently
        # discarded the in-progress work with no confirmation.
        close_btn.clicked.connect(self.close)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

    # ------------------------------------------------------------------
    # File management
    # ------------------------------------------------------------------

    def _add_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, tr("Select audio files", "AudioProcessing"),
            self._default_folder,
            tr("Media (*.mp3 *.m4a *.aac *.opus *.ogg *.oga *.flac *.wav "
               "*.mp4 *.mkv *.webm);;All files (*)",
               "AudioProcessing"),
        )
        if not paths:
            return
        for p in paths:
            if p not in self._files:
                self._files.append(p)
        self._refresh_files_label()

    def _clear_files(self) -> None:
        self._files = []
        self._refresh_files_label()

    def _refresh_files_label(self) -> None:
        n = len(self._files)
        if n == 0:
            self.files_label.setText(tr("No files selected", "AudioProcessing"))
        elif n == 1:
            self.files_label.setText(Path(self._files[0]).name)
        else:
            self.files_label.setText(
                tr("{n} files selected", "AudioProcessing").format(n=n)
            )

    def _browse_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, tr("Choose output folder", "AudioProcessing"),
            self.output_edit.text() or self._default_folder,
        )
        if folder:
            self.output_edit.setText(folder)

    # ------------------------------------------------------------------
    # Profile application
    # ------------------------------------------------------------------

    def _apply_profile(self, _index: int) -> None:
        name = self.profile_combo.currentData()
        if not name or name not in AUDIO_PROCESSING_PROFILES:
            return
        opts = AUDIO_PROCESSING_PROFILES[name]
        self._populate_from_options(opts)

    def _populate_from_options(self, opts: AudioProcessingOptions) -> None:
        # Channels
        idx = self.channels_combo.findData(opts.channels)
        self.channels_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.channel_map_edit.setText(opts.channel_map or "")
        # Sample rate
        idx = self.sample_rate_combo.findData(opts.sample_rate)
        self.sample_rate_combo.setCurrentIndex(idx if idx >= 0 else 0)
        # Volume
        self.volume_spin.setValue(opts.volume_db)
        # Fades
        self.fade_in_spin.setValue(opts.fade_in_seconds)
        self.fade_out_spin.setValue(opts.fade_out_seconds)
        # Silence trim
        self.trim_silence_check.setChecked(opts.trim_silence)
        self.silence_threshold_spin.setValue(opts.silence_threshold_db)
        # L1: spin box removed; value preserved for profile round-trip.
        self._silence_min_duration = opts.silence_min_duration
        # Loudness
        self.loudnorm_check.setChecked(opts.loudnorm_target_lufs is not None)
        if opts.loudnorm_target_lufs is not None:
            self.loudnorm_target_spin.setValue(opts.loudnorm_target_lufs)
        self.loudnorm_tp_spin.setValue(opts.loudnorm_true_peak)
        # ReplayGain
        self.rg_check.setChecked(opts.write_replaygain)

    def _read_options(self) -> AudioProcessingOptions:
        return AudioProcessingOptions(
            channels=self.channels_combo.currentData(),
            channel_map=self.channel_map_edit.text().strip() or None,
            sample_rate=self.sample_rate_combo.currentData(),
            volume_db=float(self.volume_spin.value()),
            fade_in_seconds=float(self.fade_in_spin.value()),
            fade_out_seconds=float(self.fade_out_spin.value()),
            trim_silence=self.trim_silence_check.isChecked(),
            silence_threshold_db=float(self.silence_threshold_spin.value()),
            # L1: carried from the loaded profile (or the 0.5 default);
            # not exposed in the UI because the current trim filter
            # ignores it.
            silence_min_duration=self._silence_min_duration,
            loudnorm_target_lufs=(
                self.loudnorm_target_spin.value()
                if self.loudnorm_check.isChecked() else None
            ),
            loudnorm_true_peak=float(self.loudnorm_tp_spin.value()),
            write_replaygain=self.rg_check.isChecked(),
        )

    # ------------------------------------------------------------------
    # Run / cancel
    # ------------------------------------------------------------------

    def _run(self) -> None:
        if self._running:
            return
        if not self._files:
            QMessageBox.information(
                self, tr("Audio Processing", "AudioProcessing"),
                tr("Select at least one file first.", "AudioProcessing"),
            )
            return
        opts = self._read_options()
        if not self._has_any_effect(opts):
            QMessageBox.information(
                self, tr("Audio Processing", "AudioProcessing"),
                tr(
                    "No processing options are enabled. Pick a profile, "
                    "adjust a setting, or choose ReplayGain to write tags.",
                    "AudioProcessing",
                ),
            )
            return

        out_folder = self.output_edit.text().strip()
        if out_folder and not Path(out_folder).is_dir():
            QMessageBox.warning(
                self, tr("Audio Processing", "AudioProcessing"),
                tr("Output folder does not exist: {p}", "AudioProcessing")
                    .format(p=out_folder),
            )
            return

        self._abort_event = threading.Event()
        self._running = True
        self.run_btn.setEnabled(False)
        self.cancel_btn.setText(tr("Cancel", "AudioProcessing"))
        self.log_view.clear()
        self._process_sequential(list(self._files), opts, out_folder)

    def _has_any_effect(self, opts: AudioProcessingOptions) -> bool:
        return any([
            opts.channels is not None,
            bool(opts.channel_map),
            opts.sample_rate is not None,
            abs(opts.volume_db) > 0.01,
            opts.fade_in_seconds > 0.0,
            opts.fade_out_seconds > 0.0,
            opts.trim_silence,
            opts.loudnorm_target_lufs is not None,
            opts.write_replaygain,
        ])

    def _process_sequential(self, files: list, opts: AudioProcessingOptions,
                             out_folder: str) -> None:
        """Process one file at a time via a background thread so the
        dialog stays responsive. Each file completes or fails before
        the next begins; a failure does not stop the batch."""
        self._current_files = files
        self._current_index = 0
        self._current_opts = opts
        self._current_out = out_folder
        self._success_count = 0
        self._fail_count = 0
        # A4: track output names for the batch. Two inputs with the
        # same basename (e.g. /a/song.mp3 and /b/song.mp3) would both
        # map to <out>/song.mp3, so the second silently overwrote the
        # first. Deduplicate with _1, _2 suffixes on clash.
        self._used_output_names: set = set()
        self._next_file()

    def _next_file(self) -> None:
        if self._abort_event is not None and self._abort_event.is_set():
            self._finish_batch(canceled=True)
            return
        if self._current_index >= len(self._current_files):
            self._finish_batch(canceled=False)
            return

        src = self._current_files[self._current_index]
        out_folder = self._current_out
        if out_folder:
            candidate = Path(out_folder) / Path(src).name
            counter = 1
            while candidate.name.lower() in self._used_output_names:
                candidate = Path(out_folder) / (
                    f"{Path(src).stem}_{counter}{Path(src).suffix}"
                )
                counter += 1
            self._used_output_names.add(candidate.name.lower())
            dst = str(candidate)
        else:
            dst = src  # in-place (temp file + atomic rename inside runner)
        self.progress.setValue(0)
        self._append_log(
            tr("[{i}/{n}] Processing: {name}", "AudioProcessing").format(
                i=self._current_index + 1, n=len(self._current_files),
                name=Path(src).name,
            )
        )

        opts = self._current_opts
        abort_event = self._abort_event

        def progress_cb(pct: float) -> None:
            # Called from the ffmpeg pipe-reader thread. Signal.emit
            # is thread-safe; Qt auto-queues to the main thread where
            # progress.setValue runs.
            self._progress_signal.emit(int(pct))

        def worker():
            try:
                result = run_audio_processing(
                    opts, src, dst, abort_event=abort_event,
                    on_progress=progress_cb,
                )
            except Exception as e:  # noqa: BLE001
                # An exception in run_audio_processing would otherwise
                # propagate into the (daemon) thread and vanish - the
                # dialog would hang forever waiting for _done_signal.
                result = {
                    "ok": False, "aborted": False,
                    "error": f"Unexpected error: {e}",
                    "output_path": dst,
                }
            self._done_signal.emit(result)

        threading.Thread(target=worker, daemon=True).start()

    def _on_file_done(self, result: dict) -> None:
        if result.get("aborted"):
            self._append_log(
                tr("Canceled: {name}", "AudioProcessing").format(
                    name=Path(self._current_files[self._current_index]).name,
                )
            )
            self._finish_batch(canceled=True)
            return
        if result["ok"]:
            self._success_count += 1
            self._append_log(
                tr("Done: {path}", "AudioProcessing").format(
                    path=result["output_path"],
                )
            )
        else:
            self._fail_count += 1
            self._append_log(
                tr("Failed: {name} - {error}", "AudioProcessing").format(
                    name=Path(self._current_files[self._current_index]).name,
                    error=result["error"],
                )
            )
        self._current_index += 1
        self._next_file()

    def _finish_batch(self, canceled: bool) -> None:
        self._running = False
        self._abort_event = None
        self.run_btn.setEnabled(True)
        self.progress.setValue(0)
        if canceled:
            self._append_log(tr("Batch canceled.", "AudioProcessing"))
        else:
            self._append_log(
                tr("Batch complete: {ok} done, {fail} failed.",
                   "AudioProcessing").format(
                    ok=self._success_count, fail=self._fail_count,
                )
            )

    def _cancel(self) -> None:
        if self._running and self._abort_event is not None:
            self._abort_event.set()
            self.cancel_btn.setText(tr("Canceling...", "AudioProcessing"))

    def _append_log(self, text: str) -> None:
        self.log_view.appendPlainText(text)

    # ------------------------------------------------------------------
    # Close behaviour
    # ------------------------------------------------------------------

    def closeEvent(self, event) -> None:
        if self._running and self._abort_event is not None:
            reply = QMessageBox.question(
                self, tr("Processing in progress", "AudioProcessing"),
                tr("Cancel the current batch and close?", "AudioProcessing"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                event.ignore()
                return
            self._abort_event.set()
        super().closeEvent(event)