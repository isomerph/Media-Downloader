"""Services: workers, direct_download, direct_worker, download_service, library, library_thumbs, stats_analytics, comprehensive_export, diagnostics_bundle.

Merged from separate modules; each section keeps its original name in the banner."""

import csv
import hashlib
import html
import http.client
import json
import logging
import math
import os
import platform
import re
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import yt_dlp
import zipfile
from collections import defaultdict, deque, OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.message import Message
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import unquote, urlparse
from core.base import tr
from core.base import (
    __version__,
    _atomic_write_json,
    _scrub_download_settings,
    APP_DATA_DIR,
    AUX_SUBFOLDERS,
    Event,
    load_cookie_profiles,
    load_download_profiles,
    load_ignored_urls,
    load_url_rules,
    Scheduler,
    scrub_settings_for_export,
)
from core.media import AMBIGUOUS_EXTENSIONS, AUDIO_EXTENSIONS, VIDEO_EXTENSIONS
from core.logins import auth_headers_for, login_for, strip_url_credentials
from core.utils import (
    _subprocess_creation_flags,
    build_aria2c_ydl_options,
    CancelledError,
    clean_error_text,
    detect_content_category,
    HOST_LIMITER,
    HostLimiter,
    NetworkPolicy,
    cookie_header_for,
    find_sidecar_checksum,
    parse_custom_headers,
    PauseException,
    QuietLogger,
    resolve_download_folder,
    resolve_optional_ydl_extras,
)


# ============================================================================
# workers - Background work primitives, Qt-free.
# ============================================================================

# L19: _BY_NAME is a private yt-dlp symbol with no stability guarantee.
# Before this guard, a future yt-dlp release that renamed or removed it
# made the import fail at module load — the whole app refused to start,
# with a traceback pointing at this line. Now the import is best-effort:
# if it fails, aria2c downloads still work (using yt-dlp's stock
# Aria2cFD), only the per-byte aria2c progress adapter is unavailable.
# Aria2cProgressFD becomes None so callers can skip the install step.
try:
    from yt_dlp.downloader.external import Aria2cFD, _BY_NAME
    _ARIA2_ADAPTER_AVAILABLE = True
except ImportError:
    Aria2cFD = None  # type: ignore[assignment,misc]
    _BY_NAME = None  # type: ignore[assignment]
    _ARIA2_ADAPTER_AVAILABLE = False



# ---------------------------------------------------------------------------
# Pools
# ---------------------------------------------------------------------------
#
# helper_pool handles fast jobs (link checks, dependency checks, update
# checks) so it can be wider. heavy_pool handles long subprocess work
# (verification, media probe) and is deliberately narrow so a burst of
# verifications can't peg the CPU alongside the download pipeline.

helper_pool = ThreadPoolExecutor(
    max_workers=4, thread_name_prefix="mdu-helper",
)
heavy_pool = ThreadPoolExecutor(
    max_workers=2, thread_name_prefix="mdu-heavy",
)


# ---------------------------------------------------------------------------
# aria2c progress adapter
# ---------------------------------------------------------------------------

_ARIA2_PROGRESS_RE = re.compile(
    r"(?P<downloaded>\d+(?:\.\d+)?)(?P<downloaded_unit>[KMGT]?i?B)"
    r"\s*/\s*(?P<total>\d+(?:\.\d+)?)(?P<total_unit>[KMGT]?i?B)"
    r"(?:\s*\(\s*(?P<percentage>\d+(?:\.\d+)?)%\s*\))?"
    r".*?\bDL:\s*(?P<speed>\d+(?:\.\d+)?)(?P<speed_unit>[KMGT]?i?B)",
    re.IGNORECASE,
)
_ARIA2_CONNECTIONS_RE = re.compile(r"\bCN:(?P<connections>\d+)", re.IGNORECASE)
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_SIZE_UNITS = {
    "B": 1, "KB": 1000, "KIB": 1024,
    "MB": 1000 ** 2, "MIB": 1024 ** 2,
    "GB": 1000 ** 3, "GIB": 1024 ** 3,
    "TB": 1000 ** 4, "TIB": 1024 ** 4,
}


def parse_aria2c_progress(line: str) -> Optional[dict]:
    """Parse one aria2 console-readout line into byte/s progress values."""
    match = _ARIA2_PROGRESS_RE.search(_ANSI_ESCAPE_RE.sub("", line))
    if not match:
        return None

    values = match.groupdict()

    def byte_count(number: str, unit: str) -> int:
        return int(float(number) * _SIZE_UNITS[unit.upper()])

    downloaded = byte_count(values["downloaded"], values["downloaded_unit"])
    total = byte_count(values["total"], values["total_unit"])
    speed = byte_count(values["speed"], values["speed_unit"])
    if total <= 0:
        return None
    percentage = float(values["percentage"]) if values["percentage"] else downloaded / total * 100
    eta = math.ceil(max(0, total - downloaded) / speed) if speed > 0 else None
    connection_match = _ARIA2_CONNECTIONS_RE.search(_ANSI_ESCAPE_RE.sub("", line))
    return {
        "downloaded_bytes": downloaded,
        "total_bytes": total,
        "percentage": min(100.0, percentage),
        "speed": speed,
        "eta": eta,
        "connection_count": int(connection_match.group("connections")) if connection_match else None,
    }


if _ARIA2_ADAPTER_AVAILABLE:
    class Aria2cProgressFD(Aria2cFD):
        """Capture aria2c's console readout and forward it to yt-dlp hooks."""

        def _call_process(self, cmd, info_dict):
            process = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
                **_subprocess_creation_flags(),
            )
            stderr_chunks = deque(maxlen=64)
            callback_errors = []
            callback_lock = threading.Lock()
            last_progress = None

            def consume(line: bytes) -> None:
                nonlocal last_progress
                text = line.decode("utf-8", errors="replace")
                progress = parse_aria2c_progress(text)
                if progress is None or callback_errors:
                    return
                status = {"status": "downloading", **progress, "info_dict": info_dict}
                try:
                    with callback_lock:
                        # M10: call the hook BEFORE the dedup short-circuits.
                        # The hook is what raises CancelledError/PauseException
                        # on a user Cancel/Pause; deduping first meant a
                        # cancel request was silently dropped whenever the
                        # next aria2 read line happened to repeat the
                        # previous one, leaving the aria2 process running
                        # until a distinct update arrived - seconds to
                        # minutes on a stable-rate download. The dedup still
                        # suppresses redundant progress updates; it just no
                        # longer suppresses the cancel check.
                        self._hook_progress(status, info_dict)
                        signature = tuple(progress[key] for key in (
                            "downloaded_bytes", "total_bytes", "speed", "eta",
                        ))
                        if signature == last_progress:
                            return
                        if (last_progress is not None
                                and progress["total_bytes"] == last_progress[1]
                                and progress["downloaded_bytes"] < last_progress[0]):
                            return
                        last_progress = signature
                except BaseException as error:  # pass pause/cancel back to DownloadWorker
                    callback_errors.append(error)
                    try:
                        process.terminate()
                    except OSError:
                        pass

            def read_stream(stream, on_line=None, chunks=None) -> None:
                pending = b""
                while True:
                    chunk = stream.read(4096)
                    if not chunk:
                        break
                    if chunks is not None:
                        chunks.append(chunk)
                    if on_line is None:
                        continue
                    pending += chunk
                    lines = re.split(br"[\r\n]+", pending)
                    pending = lines.pop()
                    for line in lines:
                        if line:
                            on_line(line)
                if pending and on_line is not None:
                    on_line(pending)

            stdout_thread = threading.Thread(
                target=read_stream, args=(process.stdout, consume), daemon=True,
            )
            stderr_thread = threading.Thread(
                target=read_stream, args=(process.stderr, consume, stderr_chunks), daemon=True,
            )
            stdout_thread.start()
            stderr_thread.start()
            returncode = process.wait()
            stdout_thread.join()
            stderr_thread.join()

            if callback_errors:
                raise callback_errors[0]
            return "", b"".join(stderr_chunks).decode("utf-8", errors="replace"), returncode

else:
    # L19: yt-dlp's private _BY_NAME symbol is gone. Keep the name
    # defined (as None) so _install_aria2c_progress_adapter can guard
    # on it and skip the install.
    Aria2cProgressFD = None  # type: ignore[assignment,misc]


# ---------------------------------------------------------------------------
# Item 20: BurnSubtitles postprocessor
# ---------------------------------------------------------------------------
#
# yt-dlp has no first-class "burn subtitles into the video" step - only
# a soft-embed (FFmpegEmbedSubtitle). Burn-in is done by running ffmpeg
# with the `subtitles=` filter, which re-encodes the video stream. That
# needs a custom PostProcessor, since the alternative (an Exec PP with
# shell placeholders) is fragile for paths containing spaces, colons, or
# apostrophes.
#
# The PP is registered in yt-dlp's postprocessor table. It's guarded so
# a future yt-dlp rename of the registry doesn't crash import.

_burn_subtitles_lock = threading.Lock()
_burn_subtitles_installed = False


def burn_subtitles_command(ffmpeg: str, video: str, subtitle: str, output: str) -> list:
    """ffmpeg command that burns `subtitle` into `video`.

    The streams are mapped explicitly: without -map, ffmpeg keeps only one
    audio stream, so alternate-language tracks were silently dropped when
    the burned file replaced the original."""
    # The path is escaped for the two parsing levels ffmpeg applies, as its filter documentation describes:
    # first for the option value (":" and "'" and "\\"), then for the filtergraph ("\\ ' , ; [ ]"), each with a
    # backslash, and with no surrounding quotes. (Quoting the name and splicing in an escaped apostrophe worked
    # on some ffmpeg builds and failed on newer ones.) Forward slashes are safe on Windows too.
    sub_for_filter = str(subtitle).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    for ch in ("\\", "'", ",", ";", "[", "]"):
        sub_for_filter = sub_for_filter.replace(ch, "\\" + ch)
    return [
        ffmpeg, "-y", "-i", str(video),
        "-map", "0:v:0", "-map", "0:a?",
        "-vf", f"subtitles=filename={sub_for_filter}",
        "-c:a", "copy", "-c:v", "libx264",
        "-preset", "fast", "-crf", "18",
        str(output),
    ]


def _install_burn_subtitles_pp() -> None:
    """Register the BurnSubtitles postprocessor with yt-dlp.

    yt-dlp resolves postprocessor `key` values through
    ``yt_dlp.postprocessor.postprocessors.value``, not through
    ``downloader.external._BY_NAME``. It also appends "PP" to the
    key when looking up the class (``{"key": "BurnSubtitles"}`` ->
    ``value["BurnSubtitlesPP"]``), so the registry key must include
    the suffix.

    Idempotent, thread-safe, and a no-op when yt-dlp's postprocessor
    package is unavailable - the PP simply isn't offered in that
    build."""
    global _burn_subtitles_installed
    if _burn_subtitles_installed:
        return
    try:
        from yt_dlp.postprocessor import postprocessors
        from yt_dlp.postprocessor.common import PostProcessor
    except ImportError:
        return

    from core.utils import find_ffmpeg

    class BurnSubtitlesPP(PostProcessor):
        """Re-encodes the video with ffmpeg's subtitles filter so the
        subtitle text is permanently visible. Lossy - the video is
        decoded and re-encoded at CRF 18. Slower than embedding. The
        original subtitle file is deleted after a successful burn.

        Params (from the options dict's postprocessors entry):
          lang       - subtitle language code
          sub_format - subtitle file extension (srt/vtt/ass)
        """

        def __init__(self, downloader=None, **kwargs):
            super().__init__(downloader)
            self._lang = kwargs.get("lang") or "en"
            self._sub_format = kwargs.get("sub_format") or "srt"

        def run(self, info):
            import subprocess
            from pathlib import Path

            video_path = info.get("filepath") or info.get("_filename")
            if not video_path:
                self.report_warning("BurnSubtitles: no file path in info dict")
                return [], info
            video = Path(video_path)
            sub = video.with_suffix(f".{self._lang}.{self._sub_format}")
            if not sub.exists():
                self.report_warning(
                    f"BurnSubtitles: no subtitle at {sub.name}; skipping"
                )
                return [], info

            ffmpeg = find_ffmpeg()
            if not ffmpeg:
                self.report_warning("BurnSubtitles: ffmpeg not found")
                return [], info

            burned = video.with_name(f"{video.stem}.burned{video.suffix}")
            cmd = burn_subtitles_command(ffmpeg, video, sub, burned)
            try:
                result = subprocess.run(
                    cmd, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=3600,
                    **_subprocess_creation_flags(),
                )
            except (OSError, subprocess.TimeoutExpired) as e:
                self.report_error(f"BurnSubtitles: {e}")
                try:
                    burned.unlink(missing_ok=True)   # partial output
                except OSError:
                    pass
                return [], info

            if result.returncode != 0:
                tail = (result.stderr or "")[-500:]
                self.report_error(f"BurnSubtitles failed: {tail}")
                try:
                    burned.unlink(missing_ok=True)
                except OSError:
                    pass
                return [], info

            try:
                burned.replace(video)
            except OSError as e:
                self.report_error(f"BurnSubtitles: could not replace video: {e}")
                return [], info
            try:
                sub.unlink(missing_ok=True)
            except OSError:
                pass
            return [], info

    with _burn_subtitles_lock:
        postprocessors.value["BurnSubtitlesPP"] = BurnSubtitlesPP
        _burn_subtitles_installed = True


_aria2_registry_lock = threading.Lock()


def _install_aria2c_progress_adapter() -> None:
    # L19: the private yt-dlp registry may not exist in a future
    # release. Skip the install rather than crash — the download still
    # runs via yt-dlp's stock Aria2cFD, just without per-byte progress.
    if Aria2cProgressFD is None or _BY_NAME is None:
        return
    # yt-dlp resolves external downloaders by executable basename.
    with _aria2_registry_lock:
        _BY_NAME["aria2c"] = Aria2cProgressFD


# ---------------------------------------------------------------------------
# Generic one-shot background function runner
# ---------------------------------------------------------------------------

class _FunctionTask:
    """Runs `fn(*args, **kwargs)` on the pool thread. Callbacks fire on
    that same thread; if a scheduler was supplied to run_in_background,
    it wraps them so they marshal to the caller's thread."""

    def __init__(self, fn: Callable[..., Any], *args,
                 on_done=None, on_error=None, **kwargs) -> None:
        self._fn = fn
        self._args = args
        self._kwargs = kwargs
        self.on_done = on_done
        self.on_error = on_error

    def run(self) -> None:
        try:
            result = self._fn(*self._args, **self._kwargs)
        except Exception as e:  # noqa: BLE001
            if self.on_error is not None:
                self.on_error(str(e) or repr(e))
            return
        if self.on_done is not None:
            self.on_done(result)


def run_in_background(fn: Callable, *args,
                       on_done: Optional[Callable] = None,
                       on_error: Optional[Callable[[str], None]] = None,
                       pool: Optional[ThreadPoolExecutor] = None,
                       scheduler: Optional[Scheduler] = None,
                       **kwargs) -> _FunctionTask:
    """Run `fn(*args, **kwargs)` on a background thread.

    When `scheduler` is supplied, `on_done` and `on_error` are
    marshalled through it (QtScheduler in the app, SynchronousScheduler
    in tests and CLI mode). Without a scheduler the callbacks fire on
    the worker thread, which is correct for callers that don't have an
    event loop to return to."""
    if scheduler is not None and on_done is not None:
        _done: Optional[Callable[..., Any]] = lambda r: scheduler.post(on_done, r)  # noqa: E731
    else:
        _done = on_done
    if scheduler is not None and on_error is not None:
        _err: Optional[Callable[..., Any]] = lambda e: scheduler.post(on_error, e)  # noqa: E731
    else:
        _err = on_error
    task = _FunctionTask(fn, *args, on_done=_done, on_error=_err, **kwargs)
    (pool or helper_pool).submit(task.run)
    return task


# ---------------------------------------------------------------------------
# Download worker
# ---------------------------------------------------------------------------

class DownloadSignals:
    """Events for a single queue item's download lifecycle.

    Each attribute is a core.base.Event, so listeners are plain
    callables. QueueManager wires them through a Scheduler so handlers
    land on the caller's thread (the GUI thread in the app)."""

    def __init__(self) -> None:
        self.debug_message = Event()          # item_id, message
        self.progress = Event()               # item_id, pct, title, status, speed, eta
        self.progress_detail = Event()        # item_id, downloaded, total, frag_i, frag_n
        self.metrics = Event()                # item_id, metrics_dict
        self.postprocessor_progress = Event() # item_id, pp_hook_dict
        self.file_ready = Event()             # item_id, filename
        self.finished = Event()               # item_id, ok, err, canceled, duration
        self.paused = Event()                 # item_id


class _ThumbnailAwareLogger(QuietLogger):
    """QuietLogger that forwards thumbnail and postprocessor warnings
    to the Developer console.

    yt-dlp emits "Unable to embed thumbnail", "No thumbnail found",
    "unable to convert thumbnail", and similar messages through its
    logger interface. Without surfacing these, a thumbnail-embed
    failure is completely silent — the download looks successful, the
    file just comes out without a cover image, and the user has no
    way to find out why. Every other yt-dlp warning is still
    suppressed to keep the log focused on things the user can act on.

    Takes the debug_message Event directly rather than a callable.
    Event.emit() already swallows listener exceptions, so a torn-down
    receiver can't crash the worker thread."""

    THUMBNAIL_HINTS = (
        "thumbnail", "embed", "cover", "attached_pic",
        "ffmpegthumbnailsconvertor",
    )

    def __init__(self, item_id: str, debug_signal):
        self._item_id = item_id
        self._debug_signal = debug_signal

    def _maybe_forward(self, msg: str) -> None:
        text = str(msg)
        lowered = text.lower()
        if not any(hint in lowered for hint in self.THUMBNAIL_HINTS):
            return
        self._debug_signal.emit(
            self._item_id, f"yt-dlp: {text.strip()[:300]}",
        )

    def warning(self, msg):
        self._maybe_forward(msg)

    def error(self, msg):
        self._maybe_forward(msg)


def _is_throttle_error(message: str) -> bool:
    """True when a server is telling us to slow down (HTTP 429 or 503)."""
    text = message.lower()
    return "http error 429" in text or "http error 503" in text or "too many requests" in text


class LiveSpeedFollower:
    """Follows a speed limit that can change while a download runs (a time-of-day schedule starting or ending).

    ``getter`` returns the limit in bytes/s, or None for unlimited. It is asked at most every CHECK_SECONDS.
    After a change the caller must wait ``delay`` seconds between chunks: yt-dlp's own throttle works on the
    average speed of the whole run, so it would stall for a long time after a drop, or ignore a rise."""

    CHECK_SECONDS = 10.0

    def __init__(self, getter: Callable[[], Optional[int]], initial: Optional[int] = None,
                 clock: Callable[[], float] = time.monotonic):
        self._getter, self._clock = getter, clock
        self.limit: Optional[int] = int(initial) if initial else None
        self._last_check = clock()
        self._bucket: Optional[Tuple[float, int]] = None      # (time, bytes) when the lowered limit began

    def check(self, downloaded: int) -> bool:
        """Ask for the current limit. True when it changed."""
        now = self._clock()
        if now - self._last_check < self.CHECK_SECONDS:
            return False
        self._last_check = now
        try:
            new = self._getter()
            new = int(new) if new and new > 0 else None
        except Exception:  # noqa: BLE001 - a broken provider must never stop a download
            return False
        if new == self.limit:
            return False
        self._bucket = (now, max(0, int(downloaded))) if new else None
        self.limit = new
        return True

    def delay(self, downloaded: int) -> float:
        """Seconds to wait so the bytes since the last change stay within the limit (0 when unlimited)."""
        if self._bucket is None or not self.limit:
            return 0.0
        started, base = self._bucket
        due = max(0, int(downloaded) - base) / self.limit
        return max(0.0, min(due - (self._clock() - started), 2.0))


class DownloadWorker:
    """One yt-dlp download job. Reports back via core.base.Event.

    cancel_event / pause_flag are plain threading primitives (not Qt)
    because yt-dlp's progress_hooks callback runs on this worker thread
    with no knowledge of Qt - raising an exception when a flag is set
    is the cheapest way to ask it to stop.

    Started via threading.Thread(target=worker.run, daemon=True) from
    QueueManager._start_worker."""

    def __init__(self, item_id: str, url: str, options: dict,
                 cancel_event: threading.Event,
                 pause_flag_getter: Callable[[], bool]):
        self.item_id = item_id
        self.url = url
        self.options = dict(options)
        self.cancel_event = cancel_event
        self.pause_flag_getter = pause_flag_getter
        self.signals = DownloadSignals()
        self._last_progress_update = 0.0
        self._progress_throttle_seconds = 0.2
        self._download_started_at: Optional[float] = None
        self._peak_speed = 0.0
        # Set by the queue manager: asks for the speed limit that applies right now (see LiveSpeedFollower).
        self.speed_limit_getter: Optional[Callable[[], Optional[int]]] = None
        self._ydl: Any = None
        self._follower: Optional[LiveSpeedFollower] = None

    def _follow_speed_limit(self, downloaded: int) -> None:
        if self.speed_limit_getter is None:
            return
        if self._follower is None:
            self._follower = LiveSpeedFollower(self.speed_limit_getter, self.options.get("ratelimit"))
        follower = self._follower
        if follower.check(downloaded) and self._ydl is not None:
            params = getattr(self._ydl, "params", None)
            if isinstance(params, dict):
                # From now on the follower alone enforces the limit. yt-dlp's own throttle averages over the
                # whole run, so after a change it would either stall or ignore the new number.
                params.pop("ratelimit", None)
        wait = follower.delay(downloaded)
        if wait > 0:
            self.cancel_event.wait(wait)

    def _progress_hook(self, d: dict) -> None:
        status = d.get("status")

        # M10: do NOT honour a pending cancel/pause on the terminal
        # `finished` event. `finished` is yt-dlp's confirmation that
        # every byte landed, and it is the only place the final
        # filename reaches this hook (via file_ready). Raising here on
        # a pending cancel meant file_ready was never emitted, so the
        # queue manager never learned the completed file's path and
        # ended up with a path-less "Canceled" entry that orphaned the
        # completed file. Pending cancels/pauses are still honoured on
        # the downloading branch (below), on the postprocessor hook,
        # and on the post-download re-check in run().
        if status != "finished":
            if self.cancel_event.is_set():
                raise CancelledError("Canceled by user")
            if self.pause_flag_getter():
                raise PauseException

        if status == "downloading":
            self._follow_speed_limit(d.get("downloaded_bytes") or 0)
            now = time.monotonic()
            if now - self._last_progress_update < self._progress_throttle_seconds:
                return
            self._last_progress_update = now

            downloaded = d.get("downloaded_bytes", 0)
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            percentage = (downloaded / total * 100) if total else 0
            title = d.get("info_dict", {}).get("title")
            speed = d.get("speed")
            eta = d.get("eta")
            if self._download_started_at is None:
                self._download_started_at = now
            elapsed = max(0.0, now - self._download_started_at)
            if speed is not None:
                self._peak_speed = max(self._peak_speed, speed)
            self.signals.metrics.emit(self.item_id, {
                "average_speed": downloaded / elapsed if elapsed > 0 and downloaded else None,
                "peak_speed": self._peak_speed or None,
                "downloaded_time": elapsed,
                "connection_count": d.get("connection_count"),
            })
            self.signals.progress_detail.emit(
                self.item_id, downloaded, total,
                d.get("fragment_index"), d.get("fragment_count"),
            )
            self.signals.progress.emit(self.item_id, percentage, title, None, speed, eta)
        elif d["status"] == "finished":
            info = d.get("info_dict") or {}
            filename = d.get("filename") or info.get("filepath") or info.get("_filename")
            if filename:
                self.signals.file_ready.emit(self.item_id, filename)
            # ("processing", None) is a marker, not baked English text -
            # queue_widget._status_display() renders it in whatever
            # language is active.
            self.signals.progress.emit(self.item_id, 100, None, ("processing", None), None, None)

    def _postprocessor_hook(self, d: dict) -> None:
        """Called by yt-dlp before and after each post-processor step.

        Phase 6.2: honours the same cancel/pause flags that the download
        progress hook checks, so a click during post-processing (merge,
        remux, convert, embed) actually does something. Before this,
        once yt-dlp transitioned from downloading to post-processing,
        progress_hooks stopped firing and neither flag had any effect
        until the entire pipeline finished.

        yt-dlp calls this hook only at *step boundaries* - "started"
        before a PP runs, "finished" after. There is no hook during the
        internal ffmpeg subprocess a PP spawns, so a cancel that lands
        mid-encode takes effect when that encode finishes, not
        immediately. For stream-copy merges and metadata writes this is
        sub-second; for a full re-encode it equals the remaining ffmpeg
        runtime. Making it truly immediate would require patching
        yt-dlp to expose its ffmpeg Popen object.

        Raising here (either CancelledError or PauseException)
        propagates out through yt-dlp's download() call and is already
        handled by DownloadWorker.run()."""
        if self.cancel_event.is_set():
            raise CancelledError("Canceled by user")
        if self.pause_flag_getter():
            raise PauseException
        if d.get("status") != "finished":
            return
        self.signals.postprocessor_progress.emit(self.item_id, d)

    def run(self) -> None:
        start_time = time.time()
        options = dict(self.options)
        _install_aria2c_progress_adapter()
        # Item 20: register the BurnSubtitles PP once per process. The
        # installer is idempotent and a no-op when _BY_NAME is
        # unavailable (a future yt-dlp that renamed the private dict).
        _install_burn_subtitles_pp()
        options["progress_hooks"] = [self._progress_hook]
        options["postprocessor_hooks"] = [self._postprocessor_hook]
        options["logger"] = _ThumbnailAwareLogger(
            self.item_id, self.signals.debug_message,
        )

        try:
            from core.base import repair_lazy_imports
            repair_lazy_imports()
            # One slot on the shared per-host cap while this job runs, so yt-dlp jobs and direct files
            # to the same server count against each other. Never refused: a media job always starts.
            host = (urlparse(self.url).hostname or "").lower()
            HOST_LIMITER.try_acquire(host, force=True)
            try:
                saved = login_for(self.url)
                if saved and not options.get("username"):
                    options["username"], options["password"] = saved       # for sites whose extractor logs in
                self._ydl = yt_dlp.YoutubeDL(options)
                self._ydl.download([self.url])
            except Exception as error:  # noqa: BLE001 - re-raised below after teaching the limiter
                if _is_throttle_error(str(error)):
                    HOST_LIMITER.penalize(host)
                raise
            finally:
                HOST_LIMITER.release(host)
        except PauseException:
            self.signals.paused.emit(self.item_id)
        except CancelledError:
            duration = time.time() - start_time
            self.signals.finished.emit(
                self.item_id, False, "Canceled by user", True, duration,
            )
        except Exception as e:  # noqa: BLE001
            msg = clean_error_text(str(e))
            canceled = "canceled by user" in msg.lower()
            duration = time.time() - start_time
            self.signals.finished.emit(
                self.item_id, False, msg, canceled, duration,
            )
        else:
            duration = time.time() - start_time
            # M10: a cancel (or pause) request can arrive between the
            # last progress-hook check and download() returning. The
            # pipeline ran to completion anyway, but the user asked to
            # stop it, so honour that intent. The file path emitted via
            # file_ready is kept so the completed file is still
            # discoverable in the queue state.
            if self.cancel_event.is_set():
                self.signals.finished.emit(
                    self.item_id, False, "Canceled by user", True, duration,
                )
            elif self.pause_flag_getter():
                self.signals.paused.emit(self.item_id)
            else:
                self.signals.finished.emit(
                    self.item_id, True, "", False, duration,
                )

# ============================================================================
# direct_download - Direct-file download engine (Qt-free, standard library only).
# ============================================================================

LOG = logging.getLogger("MediaDownloader")
CHUNK = 64 * 1024
MIN_SEGMENT = 1024 * 1024
MAX_CONNECTIONS = 16
STATE_SUFFIX, PART_SUFFIX = ".mdu", ".part"
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


class DownloadError(Exception):
    pass


class Cancelled(DownloadError):
    pass


class NoRangeSupport(DownloadError):
    pass


@dataclass
class Probe:
    url: str                      # final URL after redirects
    size: Optional[int]
    ranges: bool
    filename: str
    etag: str = ""
    last_modified: str = ""


@dataclass
class Result:
    path: Path
    size: int
    sha256: str
    resumed: bool
    connections_used: int


_INVISIBLE_RE = re.compile("[\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")


def safe_filename(name: str, default: str = "download") -> str:
    name = unquote(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = _INVISIBLE_RE.sub("", name)             # direction overrides and zero-width marks can fake an extension
    name = re.sub(r'[\x00-\x1f<>:"|?*]', "_", name).strip(" .")
    if not name or name.split(".")[0].lower() in _RESERVED:
        return default if not name else "_" + name
    if len(name) > 200:                              # shorten the stem, never the extension
        stem, dot, ext = name.rpartition(".")
        if dot and 0 < len(ext) <= 20:
            name = stem[:200 - len(ext) - 1].rstrip(" .") + "." + ext
        else:
            name = name[:200]
    return name


def filename_from_headers(content_disposition: str, url: str) -> str:
    if content_disposition:
        msg = Message()
        msg["content-disposition"] = content_disposition
        fname = msg.get_filename()
        m = re.search(r"filename\*\s*=\s*([^']*)'[^']*'([^;]+)", content_disposition, re.I)
        if m:
            try:
                fname = unquote(m.group(2), encoding=m.group(1) or "utf-8")
            except LookupError:
                fname = unquote(m.group(2))
        if fname:
            return safe_filename(fname.replace("%", "%25"))      # already decoded: keep a literal %41
    return safe_filename(urlparse(url).path)


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    for i in range(1, 10000):
        cand = path.with_name(f"{path.stem} ({i}){path.suffix}")
        if not cand.exists():
            return cand
    raise DownloadError("Could not find a free file name")


class _Segment:
    __slots__ = ("start", "end", "pos", "active")

    def __init__(self, start: int, end: int, pos: Optional[int] = None):
        self.start, self.end, self.pos, self.active = start, end, start if pos is None else pos, False

    @property
    def remaining(self) -> int:
        return max(0, self.end - self.pos)


class _RateLimiter:
    def __init__(self, bytes_per_sec: int):
        self.rate, self._next, self._lock = max(0, int(bytes_per_sec)), 0.0, threading.Lock()

    def set_rate(self, bytes_per_sec: Optional[int]) -> None:
        with self._lock:
            self.rate = max(0, int(bytes_per_sec or 0))
            self._next = 0.0

    def wait(self, nbytes: int, cancel: threading.Event) -> None:
        if not self.rate:
            return
        with self._lock:
            now = time.monotonic()
            self._next = max(self._next, now) + nbytes / self.rate
            delay = self._next - now - 1.0          # allow a one-second burst
        while delay > 0 and not cancel.is_set():
            time.sleep(min(delay, 0.1))
            delay -= 0.1


class DirectDownloader:
    def __init__(self, url: str, folder, filename: Optional[str] = None, connections: int = 8,
                 headers: Optional[Dict[str, str]] = None, timeout: float = 20.0, retries: int = 5,
                 speed_limit: int = 0, progress: Optional[Callable[[dict], None]] = None,
                 cancel: Optional[threading.Event] = None, expected_sha256: str = "",
                 min_segment: int = MIN_SEGMENT, overwrite: bool = False, backoff: float = 1.0,
                 policy: Optional[NetworkPolicy] = None, host_limiter: Optional[HostLimiter] = None,
                 patience: float = 0.0, refresh_url: Optional[Callable[[str], Optional[str]]] = None,
                 expected_hash: str = ""):
        if urlparse(url).scheme not in ("http", "https"):
            raise DownloadError("Only http(s) links are supported")
        self.url, self.folder = url, Path(folder)
        self._origin = urlparse(url).netloc.lower()       # where the user's cookies are allowed to go
        self._origin_scheme = urlparse(url).scheme.lower()
        self.policy = policy or NetworkPolicy()
        self.host_limiter = host_limiter or HOST_LIMITER
        self.host = (urlparse(url).hostname or "").lower()
        self._opener = self.policy.opener()
        self.filename = safe_filename(filename) if filename else None
        self.connections = max(1, min(MAX_CONNECTIONS, int(connections)))
        self.headers = {k: v for k, v in (headers or {}).items() if k.lower() not in ("range", "host")}
        self.headers.setdefault("User-Agent", "Mozilla/5.0 MediaDownloaderUltra")
        self.timeout, self.retries, self.backoff = timeout, retries, backoff
        self.limiter = _RateLimiter(speed_limit)
        self.progress, self.cancel = progress, cancel or threading.Event()
        self.expected_sha256 = expected_sha256.lower().strip()
        self.expected_hash = (expected_hash or "").lower().strip()        # "sha1:<hex>", "sha512:<hex>" or "md5:<hex>"
        self.min_segment, self.overwrite = max(1, int(min_segment)), overwrite
        self._lock = threading.Lock()
        self._segments: List[_Segment] = []
        self._downloaded = 0
        self._cap = self.connections               # lowered when the server pushes back
        self._active = 0
        self._peak = 0
        self._error: Optional[Exception] = None
        self._no_range = False
        self._speed_marks: List = []
        # How long a lost connection (sleep, Wi-Fi switch, router restart) is waited out before giving up.
        # 0 keeps the old behaviour: only the retry count matters.
        self.patience = max(0.0, float(patience))
        # Called with the address that was refused (HTTP 401/403/404/410 in the middle of a download) to get a fresh
        # one for the same file, e.g. when a signed link expires.
        self.refresh_url = refresh_url
        self._refreshes = 0
        self._refresh_lock = threading.Lock()

    # ---- probing -------------------------------------------------------------------------------------------
    def _open(self, extra: Optional[Dict[str, str]] = None, method: str = "GET"):
        headers = {**self.headers, **(extra or {})}
        now = urlparse(self.url)
        if now.netloc.lower() != self._origin or (self._origin_scheme == "https" and now.scheme.lower() != "https"):
            # after a redirect to another server, or from https down to http: no cookies, no login
            headers = {k: v for k, v in headers.items() if k.lower() not in ("cookie", "authorization")}
        req = urllib.request.Request(self.url, headers=headers, method=method)
        return self._opener.open(req, timeout=self.timeout)

    def probe(self) -> Probe:
        """Size, Range support and file name. Tries HEAD, then a 1-byte ranged GET."""
        info: Optional[Probe] = None
        try:
            with self._open(method="HEAD") as r:
                length = r.headers.get("Content-Length")
                info = Probe(r.geturl(), int(length) if length and length.isascii() and length.isdigit() else None,
                             "bytes" in (r.headers.get("Accept-Ranges") or "").lower(),
                             filename_from_headers(r.headers.get("Content-Disposition", ""), r.geturl()),
                             r.headers.get("ETag", ""), r.headers.get("Last-Modified", ""))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            if isinstance(exc, urllib.error.HTTPError):
                exc.close()
        if info is None or info.size is None or not info.ranges:
            try:
                with self._open({"Range": "bytes=0-0"}) as r:
                    total = None
                    cr = r.headers.get("Content-Range", "")
                    m = re.match(r"bytes\s+\d+-\d+/(\d+)", cr)
                    if r.status == 206 and m:
                        total, ranges = int(m.group(1)), True
                    else:
                        length = r.headers.get("Content-Length")
                        total = int(length) if length and length.isascii() and length.isdigit() else None
                        ranges = False
                    info = Probe(r.geturl(), total, ranges,
                                 filename_from_headers(r.headers.get("Content-Disposition", ""), r.geturl()),
                                 r.headers.get("ETag", ""), r.headers.get("Last-Modified", ""))
            except urllib.error.HTTPError as exc:
                exc.close()
                raise DownloadError(f"The server answered HTTP {exc.code}")
            except (urllib.error.URLError, OSError) as exc:
                raise DownloadError(f"Could not reach the server: {exc}")
        return info

    # ---- state file ----------------------------------------------------------------------------------------
    def _save_state(self, state_path: Path, probe: Probe) -> None:
        with self._lock:
            segs = [[s.start, s.end, s.pos] for s in self._segments]
        tmp = state_path.with_suffix(STATE_SUFFIX + ".tmp")
        try:
            tmp.write_text(json.dumps({"url": self.url, "size": probe.size, "etag": probe.etag,
                                       "last_modified": probe.last_modified, "segments": segs}), encoding="utf-8")
            os.replace(tmp, state_path)
        except OSError as exc:
            LOG.debug("Could not save resume state: %s", exc)

    @staticmethod
    def _load_state(state_path: Path, part: Path, probe: Probe) -> Optional[List[_Segment]]:
        try:
            st = json.loads(state_path.read_text(encoding="utf-8"))
            if (st["size"] != probe.size or (st.get("etag") or "") != probe.etag
                    or (st.get("last_modified") or "") != probe.last_modified
                    or not part.is_file() or part.stat().st_size != probe.size):
                return None
            segs = [_Segment(int(a), int(b), int(c)) for a, b, c in st["segments"]]
            ok = all(0 <= s.start <= s.pos <= s.end <= probe.size for s in segs)
            ok = ok and sum(s.end - s.start for s in segs) == probe.size
            return segs if ok else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    # ---- segment bookkeeping -------------------------------------------------------------------------------
    def _plan(self, size: int) -> List[_Segment]:
        n = max(1, min(self.connections, size // self.min_segment or 1))
        step = -(-size // n)
        return [_Segment(i * step, min(size, (i + 1) * step)) for i in range(n) if i * step < size]

    def _claim(self) -> Optional[_Segment]:
        """An idle segment, else half of the biggest running one (work stealing)."""
        with self._lock:
            for s in self._segments:
                if not s.active and s.remaining > 0:
                    s.active = True
                    return s
            busiest = max((s for s in self._segments if s.active), key=lambda s: s.remaining, default=None)
            if busiest and busiest.remaining >= 2 * self.min_segment:
                mid = busiest.pos + busiest.remaining // 2
                new = _Segment(mid, busiest.end)
                busiest.end = mid
                new.active = True
                self._segments.append(new)
                return new
        return None

    # ---- workers ---------------------------------------------------------------------------------------------
    @staticmethod
    def _is_network_trouble(exc: BaseException) -> bool:
        """A lost or reset connection, as opposed to the server answering with an error."""
        if isinstance(exc, urllib.error.HTTPError):
            return False
        return isinstance(exc, (urllib.error.URLError, ConnectionError, TimeoutError, socket.timeout,
                                socket.gaierror, http.client.HTTPException))

    def _worker(self, part: Path) -> None:
        failures = 0
        down_since: Optional[float] = None
        trouble = 0
        try:
            fh = open(part, "r+b")
        except OSError as exc:
            self._fail(DownloadError(f"Could not open the file: {exc}"))
            return
        with fh:
            while not self.cancel.is_set() and self._error is None:
                with self._lock:
                    if self._active > self._cap:       # server asked us to slow down: retire this connection
                        return
                seg = self._claim()
                if seg is None:
                    return
                try:
                    self._fetch(seg, fh)
                    failures = 0
                    down_since, trouble = None, 0
                except NoRangeSupport:
                    self._no_range = True
                    self._fail(NoRangeSupport("Server ignored the Range header"))
                    return
                except (urllib.error.URLError, OSError, ConnectionError, TimeoutError, DownloadError,
                        http.client.HTTPException) as exc:
                    with self._lock:
                        seg.active = False
                    if isinstance(exc, DownloadError) and not isinstance(exc, _Retry):
                        self._fail(exc)
                        return
                    if isinstance(exc, ssl.SSLCertVerificationError) or \
                            isinstance(getattr(exc, "reason", None), ssl.SSLCertVerificationError):
                        self._fail(DownloadError(f"The site's security certificate was refused: {exc}"))
                        return
                    if self.patience > 0 and self._is_network_trouble(exc):
                        # Offline is not a failed attempt: keep trying with a growing pause until the patience runs out.
                        now = time.monotonic()
                        down_since = down_since if down_since is not None else now
                        if now - down_since > self.patience:
                            self._fail(DownloadError(f"No connection for {int(self.patience)} seconds: {exc}"))
                            return
                        trouble += 1
                        self._sleep(min(15.0, max(self.backoff, 0.01) * 2 ** min(trouble, 5)))
                        continue
                    failures += 1
                    if isinstance(exc, _Retry) and exc.lower_cap:
                        with self._lock:
                            self._cap = max(1, min(self._cap, self._active) - 1)
                    if failures > self.retries:
                        self._fail(DownloadError(f"Too many failed attempts: {exc}"))
                        return
                    self._sleep(getattr(exc, "delay", None) or min(30.0, self.backoff * 2 ** (failures - 1)))
                else:
                    with self._lock:
                        seg.active = False

    def _sleep(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end and not self.cancel.is_set():
            time.sleep(0.05)

    def _fail(self, exc: Exception) -> None:
        with self._lock:
            if self._error is None:
                self._error = exc

    def _refresh(self, refused: str) -> bool:
        """Ask for a fresh address after the server refused ``refused``. One caller at a time; True when it changed."""
        if self.refresh_url is None:
            return False
        with self._refresh_lock:
            if self.url != refused:
                return True                       # another connection already got a new address
            if self._refreshes >= 3:
                return False
            self._refreshes += 1
            try:
                fresh = self.refresh_url(refused)
            except Exception:  # noqa: BLE001 - a broken resolver just means "no new link"
                LOG.debug("link refresh failed", exc_info=True)
                return False
            if not fresh or fresh == refused or urlparse(fresh).scheme not in ("http", "https"):
                return False
            old = self.url
            self.url = fresh
            try:
                size = self.probe().size
            except DownloadError:
                size = None
            expected = sum(x.end - x.start for x in self._segments)
            if size is not None and expected and size != expected:
                self.url = old                    # a different file: do not mix its bytes into this one
                return False
            return True

    def _fetch(self, seg: _Segment, fh) -> None:
        if seg.remaining <= 0:
            return
        used = self.url
        try:
            resp = self._open({"Range": f"bytes={seg.pos}-{seg.end - 1}"})
        except urllib.error.HTTPError as exc:
            code, retry_after = exc.code, exc.headers.get("Retry-After", "")
            exc.close()
            if code in (401, 403, 404, 410) and self._refresh(used):
                raise _Retry("The link expired; using a fresh one")
            if code in (429, 503):
                self.host_limiter.penalize(self.host)
                try:
                    delay = min(60.0, float(retry_after))
                except ValueError:
                    delay = None
                raise _Retry(f"HTTP {code}", lower_cap=True, delay=delay)
            if code == 416 and seg.remaining <= 0:
                return
            if code >= 500:
                raise _Retry(f"HTTP {code}")
            raise DownloadError(f"The server answered HTTP {code}")
        with resp:
            if resp.status != 206:
                raise NoRangeSupport()
            m = re.match(r"bytes\s+(\d+)-", resp.headers.get("Content-Range", ""))
            if not m or int(m.group(1)) != seg.pos:
                raise _Retry("Server returned a different range")
            while not self.cancel.is_set():
                with self._lock:
                    want = seg.end - seg.pos
                if want <= 0:
                    return                              # another connection took over the tail
                data = resp.read(min(CHUNK, want))
                if not data:
                    if seg.remaining > 0:
                        raise _Retry("Connection closed early")
                    return
                self.limiter.wait(len(data), self.cancel)
                with self._lock:
                    n = min(len(data), seg.end - seg.pos)
                    pos = seg.pos
                if n <= 0:
                    return
                try:
                    fh.seek(pos)
                    fh.write(data[:n])
                except OSError as exc:
                    raise DownloadError(f"Could not write to the disk: {exc}. Check the free space and the folder.") from exc
                with self._lock:
                    n = min(n, max(0, seg.end - seg.pos))      # the tail may have been handed to another connection
                    seg.pos += n
                    self._downloaded += n

    # ---- single-stream fallback ---------------------------------------------------------------------------------
    def _single_stream(self, part: Path, probe: Probe) -> None:
        self._segments = [_Segment(0, probe.size or 0)]
        with self._open() as resp, open(part, "wb") as fh:
            while not self.cancel.is_set():
                data = resp.read(CHUNK)
                if not data:
                    break
                self.limiter.wait(len(data), self.cancel)
                fh.write(data)
                with self._lock:
                    self._downloaded += len(data)
                    self._segments[0].pos = self._downloaded
        if probe.size is None:
            self._segments[0].end = self._downloaded

    # ---- run -------------------------------------------------------------------------------------------------------
    def run(self) -> Result:
        self.folder.mkdir(parents=True, exist_ok=True)
        probe = self.probe()
        name = self.filename or probe.filename
        final = self.folder / name
        if final.exists() and not self.overwrite:
            final = unique_path(final)
        part = final.with_name(final.name + PART_SUFFIX)
        state_path = final.with_name(final.name + STATE_SUFFIX)
        # A previous run may have used the un-numbered name; look for its state under the plain name first.
        plain = self.folder / name
        for cand_final in (plain, final):
            if cand_final.exists() and not self.overwrite:
                continue                       # never resume onto (and later replace) a finished file we must keep
            cp, cs = cand_final.with_name(cand_final.name + PART_SUFFIX), cand_final.with_name(cand_final.name + STATE_SUFFIX)
            if cs.exists() and probe.size and self._load_state(cs, cp, probe):
                final, part, state_path = cand_final, cp, cs
                break
        resumed = False
        started = time.monotonic()
        if probe.size and probe.ranges:
            segs = self._load_state(state_path, part, probe)
            resumed = segs is not None
            if segs is None:
                with open(part, "wb") as fh:
                    fh.truncate(probe.size)
                segs = self._plan(probe.size)
            self._segments = segs
            self._downloaded = sum(s.pos - s.start for s in segs)
            self.url = probe.url
            self._run_segments(part, state_path, probe)
            if self._no_range:
                self._error, self._downloaded = None, 0
                self._single_stream(part, probe)
        else:
            self.url = probe.url
            self._single_stream(part, probe)
        if self.cancel.is_set():
            if probe.size and probe.ranges:
                self._save_state(state_path, probe)
            raise Cancelled("Download cancelled")
        if self._error is not None:
            if probe.size and probe.ranges:
                self._save_state(state_path, probe)
            raise self._error
        size = part.stat().st_size
        if probe.size is not None and size != probe.size:
            part.unlink(missing_ok=True)                 # otherwise the saved state says "complete" and every retry fails the same way
            state_path.unlink(missing_ok=True)
            raise DownloadError(f"Size mismatch: got {size} bytes, expected {probe.size}")
        digest = self._sha256(part)
        if self.expected_sha256 and digest != self.expected_sha256.strip().lower():
            part.unlink(missing_ok=True)
            state_path.unlink(missing_ok=True)
            raise DownloadError("Checksum mismatch: the file is damaged or was changed")
        algo, _, wanted = self.expected_hash.strip().lower().partition(":")
        wanted = wanted.strip()
        if wanted and algo in ("sha1", "sha384", "sha512", "md5") and self._digest(part, algo) != wanted:
            part.unlink(missing_ok=True)
            state_path.unlink(missing_ok=True)
            raise DownloadError("Checksum mismatch: the file is damaged or was changed")
        if final.exists() and not self.overwrite:     # another download took this name while this one was running
            final = unique_path(final)
        os.replace(part, final)
        state_path.unlink(missing_ok=True)
        self._report("done", started, probe.size or size)
        return Result(final, size, digest, resumed, self._peak or 1)

    def _run_segments(self, part: Path, state_path: Path, probe: Probe) -> None:
        threads: List[threading.Thread] = []
        restarts = 0
        started, last_save = time.monotonic(), time.monotonic()

        def spawn():
            t = threading.Thread(target=self._counted_worker, args=(part,), daemon=True)
            threads.append(t)
            t.start()
        for _ in range(min(self.connections, max(1, len([s for s in self._segments if s.remaining > 0])))):
            spawn()
        while True:
            alive = [t for t in threads if t.is_alive()]
            if not alive:
                # Every connection retired at once (a busy server lowered the cap) while parts were still missing:
                # start one more, which is always allowed, instead of giving up. Bounded so a real fault still ends.
                with self._lock:
                    missing = any(s.remaining > 0 for s in self._segments)
                if missing and self._error is None and not self.cancel.is_set() and restarts < 200:
                    restarts += 1
                    spawn()
                    time.sleep(0.05)
                    continue
                break
            # keep the connection count at the cap while there is still something to steal
            with self._lock:
                need = self._cap - self._active
                work_left = any(s.remaining > 0 and not s.active for s in self._segments) or \
                    any(s.active and s.remaining >= 2 * self.min_segment for s in self._segments)
            if need > 0 and work_left and self._error is None and not self.cancel.is_set():
                for _ in range(max(0, min(need, self._cap - len(alive)))):
                    spawn()
            time.sleep(0.1)
            now = time.monotonic()
            if now - last_save >= 1.0:
                self._save_state(state_path, probe)
                last_save = now
            self._report("downloading", started, probe.size)
        # a worker that failed leaves bytes undone with no one to do them
        with self._lock:
            unfinished = any(s.remaining > 0 for s in self._segments)
        if unfinished and self._error is None and not self.cancel.is_set():
            self._fail(DownloadError("The download stopped before every part arrived"))

    def _counted_worker(self, part: Path) -> None:
        # The first connection of a file is always allowed; extra ones must fit under the server's shared cap.
        with self._lock:                       # reserve the slot in the same step as the "am I first" test
            first = self._active == 0
            self._active += 1
        if not self.host_limiter.try_acquire(self.host, force=first):
            with self._lock:
                self._active -= 1
            return
        with self._lock:
            self._peak = max(self._peak, self._active)
        try:
            self._worker(part)
        finally:
            with self._lock:
                self._active -= 1
            self.host_limiter.release(self.host)

    # ---- reporting / checksum ----------------------------------------------------------------------------------
    def _report(self, state: str, started: float, total: Optional[int]) -> None:
        if not self.progress:
            return
        now = time.monotonic()
        with self._lock:
            done, active = self._downloaded, self._active
            segments = [[s.start, s.pos, s.end] for s in self._segments[:256]]
        self._speed_marks = [(t, b) for t, b in self._speed_marks if now - t <= 3.0] + [(now, done)]
        t0, b0 = self._speed_marks[0]
        speed = (done - b0) / (now - t0) if now > t0 else 0.0
        eta = int((total - done) / speed) if total and speed > 1 else None
        try:
            self.progress({"state": state, "downloaded": done, "total": total, "speed": speed, "eta": eta,
                           "connections": active, "segments": segments})
        except Exception:  # noqa: BLE001 - a broken callback must not kill the download
            LOG.debug("progress callback failed", exc_info=True)

    @staticmethod
    def _digest(path: Path, algo: str) -> str:
        h = hashlib.new(algo)
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(block)
        return h.hexdigest()

    @staticmethod
    def _sha256(path: Path) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(block)
        return h.hexdigest()


class _Retry(DownloadError):
    def __init__(self, text: str, lower_cap: bool = False, delay: Optional[float] = None):
        super().__init__(text)
        self.lower_cap, self.delay = lower_cap, delay

# ============================================================================
# direct_worker - Queue worker for plain-file downloads.
# ============================================================================

DIRECT_KIND = "direct"
DEFAULT_PATIENCE = 900.0          # seconds a lost connection is waited out before a direct download gives up
_THROTTLE_SECONDS = 0.2
_WATCH_INTERVAL = 0.1


def page_link_refresher(page_url: str, options: Optional[dict] = None, cookie: str = "",
                        download_url: str = "") -> Optional[Callable[[str], Optional[str]]]:
    """A function that gets a fresh address for the same file from the page the link came from, or None.

    Signed links often expire while a big file is still downloading. The page that offered the file (the referrer)
    is read again and the link whose file name matches the refused one is returned. Without a referrer there is
    nothing to ask, so the download simply fails as before.
    """
    if not (page_url or "").lower().startswith(("http://", "https://")):
        return None

    def refresh(refused: str) -> Optional[str]:
        from core.grabber import grab_page
        wanted = unquote(Path(urlparse(refused).path).name).lower()
        if not wanted:
            return None
        headers = {}
        if cookie and urlparse(page_url).netloc.lower() == urlparse(download_url or refused).netloc.lower():
            headers["Cookie"] = cookie                         # only to the site the cookie belongs to
        for link in grab_page(page_url, options, headers=headers):
            if link.url != refused and unquote(Path(urlparse(link.url).path).name).lower() == wanted:
                return link.url
        return None
    return refresh


class DirectWorker:
    def __init__(self, item_id: str, url: str, options: dict,
                 cancel_event: threading.Event,
                 pause_flag_getter: Callable[[], bool]):
        self.item_id = item_id
        self.url = url
        self.options = dict(options)
        self.cancel_event = cancel_event
        self.pause_flag_getter = pause_flag_getter
        self.signals = DownloadSignals()
        self._stop = threading.Event()
        self._finished = threading.Event()
        self._last_emit = 0.0
        self._started = 0.0
        self._peak = 0.0
        # Set by the queue manager: asks for the speed limit that applies right now (see LiveSpeedFollower).
        self.speed_limit_getter: Optional[Callable[[], Optional[int]]] = None
        self._follower: Optional[LiveSpeedFollower] = None
        self._engine: Any = None

    # The engine only knows one "stop" event; a watcher folds cancel and pause into it.
    def _watch(self) -> None:
        while not self._finished.is_set():
            if self.cancel_event.is_set() or self.pause_flag_getter():
                self._stop.set()
                return
            self._finished.wait(_WATCH_INTERVAL)

    def _follow_speed_limit(self, downloaded: int) -> None:
        if self.speed_limit_getter is None or self._engine is None:
            return
        if self._follower is None:
            self._follower = LiveSpeedFollower(self.speed_limit_getter, self.options.get("ratelimit"))
        if self._follower.check(downloaded):
            limiter = getattr(self._engine, "limiter", None)
            if limiter is not None:
                limiter.set_rate(self._follower.limit)

    def _on_progress(self, d: dict) -> None:
        self._follow_speed_limit(d.get("downloaded", 0) or 0)
        now = time.monotonic()
        if d.get("state") != "done" and now - self._last_emit < _THROTTLE_SECONDS:
            return
        self._last_emit = now
        done, total = d.get("downloaded", 0), d.get("total")
        speed = d.get("speed") or 0.0
        self._peak = max(self._peak, speed)
        elapsed = max(0.0, now - self._started)
        pct = min(100.0, done / total * 100) if total else 0
        self.signals.metrics.emit(self.item_id, {
            "average_speed": done / elapsed if elapsed > 0 and done else None,
            "peak_speed": self._peak or None,
            "downloaded_time": elapsed,
            "connection_count": d.get("connections"),
            "segments": d.get("segments"),
            "segments_total": total,
        })
        self.signals.progress_detail.emit(self.item_id, done, total, None, None)
        self.signals.progress.emit(self.item_id, pct, None, None, speed or None, d.get("eta"))

    def run(self) -> None:
        self._started = time.monotonic()
        wall = time.time()
        threading.Thread(target=self._watch, daemon=True).start()
        opts = self.options
        policy = NetworkPolicy.from_options(opts)
        headers = policy.header_dict()
        cookie = cookie_header_for(self.url, opts.get("direct_cookies"))
        if opts.get("direct_cookie_header"):                    # from the browser that started the download
            cookie = opts["direct_cookie_header"]
        if cookie:
            headers["Cookie"] = cookie
        expected = opts.get("direct_sha256") or ""
        headers.update(auth_headers_for(self.url))       # a saved login (or user:pass@ in the address) for this host
        if not expected and opts.get("direct_find_checksum") and urlparse(self.url).scheme.lower() in ("http", "https"):
            expected = find_sidecar_checksum(strip_url_credentials(self.url), policy,
                                             {k: v for k, v in headers.items() if k.lower() != "cookie"})
        candidates = [self.url] + [m for m in (opts.get("direct_mirrors") or []) if m and m != self.url]
        try:
            for position, candidate in enumerate(candidates):
                attempt_headers = dict(headers)
                if position:
                    # A mirror is a different server: never send the first host's cookie, look up its own.
                    attempt_headers.pop("Cookie", None)
                    attempt_headers.pop("Authorization", None)
                    attempt_headers.update(auth_headers_for(candidate))
                    mirror_cookie = cookie_header_for(candidate, opts.get("direct_cookies"))
                    if mirror_cookie:
                        attempt_headers["Cookie"] = mirror_cookie
                try:
                    from core.ftp import FtpDownloader, is_ftp_url
                    engine = FtpDownloader if is_ftp_url(candidate) else DirectDownloader
                    extra: Dict[str, Any] = {"expected_hash": opts.get("direct_hash") or ""} if engine is FtpDownloader else {}
                    if engine is DirectDownloader:
                        extra = {"expected_hash": opts.get("direct_hash") or "", "patience": float(opts.get("direct_patience", DEFAULT_PATIENCE)),
                                 "refresh_url": page_link_refresher(attempt_headers.get("Referer", ""), opts,
                                                                    attempt_headers.get("Cookie", ""), candidate)}
                    self._engine = engine(  # type: ignore[arg-type]
                        strip_url_credentials(candidate) if not is_ftp_url(candidate) else candidate,
                        opts.get("direct_folder") or ".", filename=opts.get("direct_filename") or None,
                        connections=int(opts.get("direct_connections") or 8),
                        headers=attempt_headers or None,
                        speed_limit=policy.rate_limit, policy=policy,
                        progress=self._on_progress, cancel=self._stop,
                        expected_sha256=expected,
                        retries=int(opts.get("direct_retries", 5)),
                        backoff=float(opts.get("direct_backoff", 1.0)),
                        **extra,
                    )
                    result = self._engine.run()
                    break
                except Cancelled:
                    raise                      # Cancel or Pause is for the whole job, never "try the next mirror"
                except (DownloadError, OSError, ValueError) as failure:
                    if position == len(candidates) - 1:
                        raise  # every address failed: report the last error
                    LOG.info("Address %d of %d failed (%s); trying the next one", position + 1, len(candidates), failure)
        except Cancelled:
            if self.pause_flag_getter() and not self.cancel_event.is_set():
                self.signals.paused.emit(self.item_id)
            else:
                self.signals.finished.emit(self.item_id, False, "Canceled by user", True, time.time() - wall)
        except (DownloadError, OSError, ValueError) as exc:
            self.signals.finished.emit(self.item_id, False, str(exc), False, time.time() - wall)
        except Exception as exc:  # noqa: BLE001 - never leave the queue slot held
            self.signals.finished.emit(self.item_id, False, f"{type(exc).__name__}: {exc}", False, time.time() - wall)
        else:
            checked = bool(expected) or bool(opts.get("direct_hash"))        # both engines check the hash they are given
            self.signals.metrics.emit(self.item_id, {
                "file_sha256": result.sha256,
                # Tells QueueManager the file was already checked by the engine (size always, hash when given).
                "_verification_finished": True,
                "verification_status": "passed" if checked else "skipped",
                "verification_error": "" if checked else "Size checked; no checksum was provided.",
            })
            self.signals.file_ready.emit(self.item_id, str(result.path))
            self.signals.progress.emit(self.item_id, 100, result.path.name, None, None, None)
            self.signals.finished.emit(self.item_id, True, "", False, time.time() - wall)
        finally:
            self._finished.set()

# ============================================================================
# download_service - Download option-building logic extracted from main.py. No Qt.
# ============================================================================

# ---------------------------------------------------------------------------
# yt-dlp base options (used by every download and playlist entry)
# ---------------------------------------------------------------------------

def build_base_options(
    options_panel,
    retry_policy: dict,
    folder: Path,
    outtmpl: str,
    *,
    aux_paths: Optional[dict] = None,
) -> tuple:
    """Return (opts_dict, aria2c_warning).

    `opts_dict` is the yt-dlp options every download starts from;
    `aria2c_warning` is "" normally, or the one-line message to log
    when the user has enabled aria2c but no binary is on the system.
    The caller decides whether to actually log it (main.py only logs
    once per session via its own _aria2c_missing_warned flag).

    Side effects deliberately NOT done here:
      * queue_manager.set_retry_policy(retry_policy) — caller's job
      * writing into settings["thumbnail_webm_choice"] — caller's job
    """
    opts = {
        **resolve_optional_ydl_extras(),
        "outtmpl": str(folder / outtmpl),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "retries": 0,
        "fragment_retries": 0,
        "extractor_retries": 0,
        "socket_timeout": 30,
        "continuedl": retry_policy.get("resume_partial_downloads", True),
        "concurrent_fragment_downloads":
            options_panel.concurrent_fragment_downloads(),
        "http_chunk_size": 10 * 1024 * 1024,
    }

    min_ms = options_panel.min_request_interval_ms()
    max_ms = options_panel.max_request_interval_ms()
    if min_ms > 0:
        opts["sleep_interval"] = min_ms / 1000.0
        if max_ms >= min_ms:
            opts["max_sleep_interval"] = max_ms / 1000.0

    if aux_paths:
        opts["paths"] = aux_paths

    aria2c_opts = build_aria2c_ydl_options(
        options_panel.aria2c_enabled(), options_panel.aria2c_connections(),
    )
    aria2c_warning = ""
    if aria2c_opts:
        opts.update(aria2c_opts)
    elif options_panel.aria2c_requested():
        aria2c_warning = (
            "aria2c is enabled but its binary wasn't found - falling "
            "back to the native downloader."
        )

    if options_panel.download_archive_enabled():
        archive_path = options_panel.download_archive_path()
        if archive_path:
            opts["download_archive"] = archive_path

    proxy = options_panel.proxy()
    if proxy:
        opts["proxy"] = proxy

    user_agent = options_panel.user_agent()
    if user_agent:
        opts.setdefault("http_headers", {})["User-Agent"] = user_agent

    referer = options_panel.referer()
    if referer:
        opts.setdefault("http_headers", {})["Referer"] = referer

    custom_headers = parse_custom_headers(options_panel.custom_headers())
    if custom_headers:
        opts.setdefault("http_headers", {}).update(custom_headers)

    force_ip = options_panel.force_ip_mode()
    if force_ip == "ipv4":
        opts["force_ipv4"] = True
    elif force_ip == "ipv6":
        opts["force_ipv6"] = True

    source_address = options_panel.source_address()
    if source_address:
        opts["source_address"] = source_address

    opts.update(options_panel.cookie_ydl_options())
    return opts, aria2c_warning


# ---------------------------------------------------------------------------
# Per-download options-panel snapshot
# ---------------------------------------------------------------------------

def download_settings_snapshot(
    *,
    panel: dict,
    quick_preset: str,
    folder: Path,
    quality: str,
    selector: Optional[str],
    vbr: Optional[int],
    fps: Optional[int],
    vcodec: Optional[str],
    acodec: Optional[str],
) -> dict:
    """Assemble the scrubbed per-download snapshot that gets persisted
    to the queue state and to every history entry.

    Every argument is a value the caller already has; this function
    only combines them and applies the credential scrub. Returns a
    dict with a single "panel" sub-dict whose secret-bearing keys
    are removed."""
    return _scrub_download_settings({
        "panel": panel,
        "folder": str(folder),
        "quick_preset": quick_preset,
        "quality": quality,
        "selector": selector or "",
        "video_bitrate_limit": vbr,
        "fps": fps,
        "vcodec": vcodec,
        "acodec": acodec,
    })


# ---------------------------------------------------------------------------
# Destination folder resolution
# ---------------------------------------------------------------------------

def resolve_standalone_folder(
    base_folder: Path,
    website: str,
    *,
    folder_structure: str,
    media_type: str,
    subdirectory_extractor: bool,
    category_folder: str = "",
    video_folder_name: str = "Videos",
    audio_folder_name: str = "Audio",
) -> Path:
    """Compute and create the destination folder for a single (non-
    playlist) download. Falls back to `base_folder` if the target
    can't be created (permission issue, disk full) so a slightly
    misplaced download is better than a hard failure."""
    folder = resolve_download_folder(
        base_folder, folder_structure, website, media_type,
        subdirectory_extractor=subdirectory_extractor,
        category_folder=category_folder,
        video_folder_name=video_folder_name,
        audio_folder_name=audio_folder_name,
    )
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        return base_folder
    return folder


# ---------------------------------------------------------------------------
# Content categorisation (item 51)
# ---------------------------------------------------------------------------

def category_folder_for(
    info: dict,
    *,
    enabled: bool,
    category_folder_edits: dict,
    settings: dict,
) -> str:
    """Return the category subfolder name for this info dict, or "" if
    auto-categorisation is off.

    `category_folder_edits` is `{category_id: folder_text}`; it may be
    empty (widgets absent), in which case the settings dict's per-
    category override is used, or its default."""
    if not enabled:
        return ""
    category = detect_content_category(info)
    edit_text = category_folder_edits.get(category)
    if edit_text is not None:
        return str(edit_text).strip() or category.capitalize()
    return str(
        settings.get(f"category_folder_{category}", category.capitalize())
    ).strip() or category.capitalize()


# ---------------------------------------------------------------------------
# Auxiliary-file subfolders (item 52)
# ---------------------------------------------------------------------------

def aux_subfolder_paths(
    folder: Path,
    *,
    enabled_checks: dict,
    settings: dict,
) -> dict:
    """Build the yt-dlp `paths` dict for auxiliary files.

    `enabled_checks` is `{aux_key: bool}` reflecting the current
    widget state; if a key is absent (widgets not yet built), the
    `settings["aux_subfolder_<key>"]` flag is used instead."""
    result: dict = {}
    for aux_key, subdir_name in AUX_SUBFOLDERS.items():
        if aux_key in enabled_checks:
            enabled = bool(enabled_checks[aux_key])
        else:
            enabled = bool(settings.get(f"aux_subfolder_{aux_key}", False))
        if not enabled:
            continue
        sub_path = folder / subdir_name
        try:
            sub_path.mkdir(parents=True, exist_ok=True)
        except OSError:
            continue
        result[aux_key] = str(sub_path)
    return result


# ---------------------------------------------------------------------------
# Thumbnail-embed / WebM container conflict
# ---------------------------------------------------------------------------

def detect_thumbnail_incompatibility(
    *,
    media_type: str,
    container: str,
    audio_format: str,
) -> str:
    """Return "" when the current settings produce a container that
    can hold an embedded thumbnail, or a short reason code otherwise.

    Reason codes:
        "video_webm"              explicit WebM video container
        "video_auto_maybe_webm"   "Auto" container - may become WebM
        "audio_wav"               WAV output
        "audio_auto_maybe_webm"   "Auto" audio - Opus-in-WebM is common
    """
    if media_type == "video":
        if container == "WebM":
            return "video_webm"
        if container == "Auto":
            return "video_auto_maybe_webm"
        return ""
    if audio_format == "WAV":
        return "audio_wav"
    if audio_format == "Auto":
        return "audio_auto_maybe_webm"
    return ""


def check_thumbnail_embed_compatibility(
    *,
    embed_thumb: bool,
    media_type: str,
    container: str,
    audio_format: str,
    saved_choice: str,
) -> tuple:
    """Return (action, reason).

    `action` is one of:
        "ok"          no conflict; caller proceeds normally
        "use_mkv"     caller should switch the container and proceed
        "skip_embed"  caller should set _skip_embed_this_batch and proceed
        "ask"         caller should show the choice dialog

    `reason` is the detect_thumbnail_incompatibility() code, or "".

    The caller remains responsible for:
      * showing the dialog when action == "ask"
      * mutating self.settings["thumbnail_webm_choice"] from the result
      * calling _apply_thumbnail_embed_container_choice() on use_mkv
      * setting self._skip_embed_this_batch on skip_embed"""
    if not embed_thumb:
        return "ok", ""
    reason = detect_thumbnail_incompatibility(
        media_type=media_type, container=container, audio_format=audio_format,
    )
    if not reason:
        return "ok", ""
    if saved_choice == "mkv":
        return "use_mkv", reason
    if saved_choice == "skip":
        return "skip_embed", reason
    return "ask", reason


# ---------------------------------------------------------------------------
# Media options (format, postprocessors, sidecar files)
# ---------------------------------------------------------------------------

def build_media_options(panel, quality_value: str, audio_formats=None,
                        audio_format_id=None, video_format_info=None,
                        format_selector_override=None, fps=None, vcodec=None,
                        acodec=None, max_vbr=None) -> dict:
    """yt-dlp options for the chosen media type: format selector, convert/embed
    postprocessors, subtitles, thumbnails, SponsorBlock, clip, sidecar files.

    `panel` is anything exposing the option accessors (the widget OptionsPanel, or
    application.download_options.PanelOptions). Moved verbatim from OptionsPanel."""
    from core import media as raw_options
    from core.utils import build_audio_postprocessor, video_format_selector
    options: dict = {}
    if panel.media_type() == "video":
        if format_selector_override:
            options["format"] = format_selector_override
        elif video_format_info:
            fmt_id = video_format_info["format_id"]
            options["format"] = f"{fmt_id}+bestaudio/best" if video_format_info["needs_audio"] else fmt_id
        else:
            # fps/vcodec/acodec are the friendly Simple-mode filter
            # dropdowns (video_tab.py) - "Any" unless the person
            # narrowed things down, in which case they just add
            # another yt-dlp format-selector clause (see
            # utils.video_format_selector's docstring for why this
            # is filter clauses rather than an enumerated format_id).
            options["format"] = video_format_selector(
                quality_value, fps=fps, vcodec_label=vcodec,
                acodec_label=acodec, max_vbr=max_vbr,
                max_size_bytes=panel.max_size_bytes(),
            )
        container = panel.container()
        if container != "Auto":
            ext = container.lower()
            options["merge_output_format"] = ext
            options.setdefault("postprocessors", []).append(
                {"key": "FFmpegVideoRemuxer", "preferedformat": ext}
            )
        elif panel.force_mkv_merge():
            # Only sets the merge container for multi-stream downloads;
            # doesn't add a remux postprocessor, so single-stream files
            # are left in their original container untouched.
            options["merge_output_format"] = "mkv"
    else:
        chosen_fmt = None
        if audio_formats:
            chosen_fmt = next(
                (f for f in audio_formats if f.get("format_id") == audio_format_id), None
            ) or audio_formats[0]
        options["format"] = chosen_fmt["format_id"] if chosen_fmt else "bestaudio/best"

        # None for "Auto" (keep the source audio untouched); otherwise
        # the FFmpegExtractAudio step, with a bitrate only when it makes
        # sense (see utils.build_audio_postprocessor).
        audio_pp = build_audio_postprocessor(panel.audio_format(), panel.mp3_quality(), chosen_fmt)
        if audio_pp:
            options["postprocessors"] = [audio_pp]

    # Cutting comes before every embed step (yt-dlp runs it in this order too); cutting afterwards
    # re-writes the file and can lose the cover image, subtitles and chapters.
    if panel.sponsorblock_enabled():
        categories = panel.sponsorblock_categories()
        options["sponsorblock_remove"] = set(categories)
        options.setdefault("postprocessors", []).extend([
            {"key": "SponsorBlock", "categories": set(categories), "when": "after_filter"},
            {"key": "ModifyChapters", "remove_sponsor_segments": set(categories)},
        ])

    if panel.download_subs() and panel.sub_langs_entered():
        langs = panel.sub_langs()
        options["writesubtitles"] = True
        options["subtitleslangs"] = langs
        if panel.include_auto_captions():
            options["writeautomaticsub"] = True
        sub_format = panel.sub_format()
        if sub_format:
            options["subtitlesformat"] = sub_format.lower()
            options.setdefault("postprocessors", []).append(
                {"key": "FFmpegSubtitlesConvertor", "format": sub_format.lower()}
            )
        # Item 20: three delivery modes.
        #
        #   sidecar  - .srt/.vtt lands next to the media file, no
        #              embed step, no burn-in. What "Download
        #              subtitles" alone used to do.
        #
        #   embed    - soft track inside the video container. Only
        #              works for video (audio containers don't have
        #              a subtitle track). "already_have_subtitle"
        #              keeps the sidecar file (M13 fix, preserved).
        #
        #   burn_in  - permanently visible, re-encoded. Falls back
        #              to embed for audio (subs can't be burned
        #              into an audio-only file) and for multi-language
        #              selections (each language would otherwise need
        #              its own output file). The log message is added
        #              at enqueue time (see main._add_all_to_queue).
        mode = panel.subtitle_delivery_mode()
        if mode in ("embed", "burn_in") and panel.media_type() == "video":
            if mode == "embed" or len(langs) != 1:
                options["embedsubtitles"] = True
                options.setdefault("postprocessors", []).append(
                    {"key": "FFmpegEmbedSubtitle", "already_have_subtitle": True}
                )
            else:
                # Single-language burn-in. Requires the
                # BurnSubtitles PP to have been registered (the
                # worker does this at run() time; see workers.py).
                options.setdefault("postprocessors", []).append({
                    "key": "BurnSubtitles",
                    "lang": langs[0],
                    "sub_format": sub_format.lower() if sub_format else "srt",
                })

    if panel.download_thumb():
        options["writethumbnail"] = True
        # Item 19: convert to the chosen format if not "Original".
        # For audio embeds, yt-dlp's EmbedThumbnail PP will still
        # convert to JPG for MP3/M4A internally regardless of this
        # setting - this only affects the sidecar image file.
        fmt = panel.thumbnail_format()
        if fmt in ("JPG", "PNG"):
            options.setdefault("postprocessors", []).append({
                "key": "FFmpegThumbnailsConvertor",
                "format": fmt.lower(),
            })

    if panel.embed_metadata() or panel.embed_chapters():
        # FFmpegMetadata is the *one* postprocessor that both
        # --add-metadata and --embed-chapters resolve to in the
        # yt-dlp CLI; there is no "chapters" PP and no "metadata"
        # PP. So the two checkboxes have to share a single entry
        # in the postprocessors list, with each sub-flag set to
        # match its own checkbox.
        #
        # The old code hard-coded add_chapters=True on the
        # metadata-only path (so "Embed metadata" always pulled
        # chapters in too), then wrote two keys - options[
        # "addmetadata"] and options["addchapters"] - that are
        # only CLI flag names, not Python-API option keys. They
        # were silently ignored, which is why "Embed chapters"
        # alone did nothing. Both top-level writes are gone.
        #
        # Pass add_metadata=False explicitly when the metadata
        # checkbox is off: the PP's own default for add_metadata
        # is True, so omitting the key would re-introduce the
        # "chapters-only drags metadata along" bug.
        options.setdefault("postprocessors", []).append({
            "key": "FFmpegMetadata",
            "add_metadata": panel.embed_metadata(),
            "add_chapters": panel.embed_chapters(),
        })
    if panel.embed_thumb_in_file():
        # Let EmbedThumbnail run its own pipeline end-to-end:
        # fetch the thumbnail, convert webp → jpg (or png for mkv)
        # as required by the output container, then attach it as
        # the cover image.
        #
        # Do NOT add FFmpegThumbnailsConvertor manually, and do NOT
        # set already_have_thumbnail=True. Both of those tell
        # EmbedThumbnail to skip its internal conversion, and
        # because YouTube serves .webp files that mp4/mkv can't
        # accept as an attached picture, the embed silently no-ops:
        # the side file gets written, the cover is not. Letting the
        # PP do its own thing is what makes --write-thumbnail
        # --embed-thumbnail work from the CLI.
        options["writethumbnail"] = True
        options.setdefault("postprocessors", []).append({
            "key": "EmbedThumbnail",
        })

    if panel.clip_enabled():
        from core.utils import parse_clip_time
        # M14: parse_clip_time is now strict - "1e3" and "1:60:00"
        # both return None. If the *start* is non-blank but invalid
        # we don't silently coerce to 0 (the old `or 0.0`), which
        # used to turn a typo into a "download the whole video"
        # fallback. The user-facing error is raised before enqueue
        # by main._add_all_to_queue via utils.validate_clip; this
        # branch's job is only to not half-apply a broken range.
        start_text = panel.clip_start().strip()
        end_text = panel.clip_end().strip()
        start = parse_clip_time(start_text) if start_text else 0.0
        end = parse_clip_time(end_text) if end_text else None
        if start is not None and (end is None or end > start):
            span = {"start_time": start, "end_time": end if end is not None else float("inf")}
            options["download_ranges"] = lambda info, ydl, _s=span: [dict(_s)]
            options["force_keyframes_at_cuts"] = panel.clip_keyframes()

    if panel.split_chapters():
        options["split_chapters"] = True
        options.setdefault("postprocessors", []).append(
            {"key": "FFmpegSplitChapters", "force_keyframes": panel.clip_keyframes()}
        )

    # Items 21 + 22: sidecar files. getcomments (item 21) needs
    # writeinfojson to be useful, so enabling comments auto-enables
    # the info.json sidecar - the tooltip says so.
    if panel.save_infojson() or panel.save_comments():
        options["writeinfojson"] = True
        if panel.save_comments():
            options["getcomments"] = True
    if panel.save_description():
        options["writedescription"] = True

    return raw_options.apply(options)

# ============================================================================
# library - Library logic over download-history entries (Qt-free).
# ============================================================================

MAX_TAGS_PER_ENTRY = 12
MAX_TAG_LENGTH = 32
EXPORT_FORMAT = "mdu-history"
EXPORT_VERSION = 1
MAX_IMPORT_ENTRIES = 5000
MAX_IMPORT_BYTES = 50 * 1024 * 1024
HISTORY_LIMIT = 1000                      # save_history keeps the last N

KINDS = ("video", "audio", "other")
DATE_FILTERS = (("today", 1), ("week", 7), ("month", 30), ("year", 365))
LENGTH_BUCKETS = {                         # name -> (min_minutes, max_minutes); 0 = open ended
    "short": (0, 10), "medium": (10, 60), "long": (60, 0),
}

# Keys an imported entry may keep. download_options / download_settings are
# deliberately left out: a hand-made file must not be able to feed arbitrary
# yt-dlp options into "re-download previous".
IMPORT_KEYS = (
    "title", "website", "size", "size_bytes", "format", "status", "folder", "file_path",
    "url", "video_id", "date", "description", "duration", "tags", "favorite", "watch_later",
    "file_sha256", "verification_status", "kind", "watched",
)
EXPORT_KEYS = IMPORT_KEYS


# ---------------------------------------------------------------- tags & flags
def normalize_tags(value) -> List[str]:
    """Accept 'a, b' or ['a', 'b']; trimmed, lower-cased, unique, capped."""
    if isinstance(value, str):
        parts = re.split(r"[,\n;]", value)
    elif isinstance(value, (list, tuple, set)):
        parts = [str(p) for p in value]
    else:
        parts = []
    out: List[str] = []
    for part in parts:
        tag = " ".join(part.replace("#", " ").split()).lower()[:MAX_TAG_LENGTH]
        if tag and tag not in out:
            out.append(tag)
        if len(out) >= MAX_TAGS_PER_ENTRY:
            break
    return out


def entry_tags(entry: dict) -> List[str]:
    return normalize_tags(entry.get("tags") or [])


def set_tags(entry: dict, tags) -> List[str]:
    cleaned = normalize_tags(tags)
    if cleaned:
        entry["tags"] = cleaned
    else:
        entry.pop("tags", None)
    return cleaned


def _set_flag(entry: dict, key: str, value: bool) -> bool:
    if value:
        entry[key] = True
    else:
        entry.pop(key, None)
    return bool(value)


def is_favorite(entry: dict) -> bool:
    return bool(entry.get("favorite"))


def is_watch_later(entry: dict) -> bool:
    return bool(entry.get("watch_later"))


def mark_watched(entry: dict, value: bool = True) -> bool:
    return _set_flag(entry, "watched", value)


def set_favorite(entry: dict, value: bool) -> bool:
    return _set_flag(entry, "favorite", value)


def set_watch_later(entry: dict, value: bool) -> bool:
    return _set_flag(entry, "watch_later", value)


def all_tags(entries: Iterable[dict]) -> List[Tuple[str, int]]:
    """(tag, how many entries) sorted by count then name."""
    counts: Dict[str, int] = {}
    for entry in entries:
        for tag in entry_tags(entry):
            counts[tag] = counts.get(tag, 0) + 1
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))


# ----------------------------------------------------------------- entry facts
def entry_kind(entry: dict) -> str:
    if entry.get("kind") in ("video", "audio"):          # set once the file has been probed
        return entry["kind"]
    ext = Path(str(entry.get("file_path") or "")).suffix.lower()
    if not ext:
        ext = "." + str(entry.get("format") or "").strip().lower().lstrip(".")
    if ext in AMBIGUOUS_EXTENSIONS:
        return "video"
    if ext in VIDEO_EXTENSIONS:
        return "video"
    if ext in AUDIO_EXTENSIONS:
        return "audio"
    return "other"


def entry_datetime(entry: dict) -> Optional[datetime]:
    text = str(entry.get("date") or "").strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:len(time.strftime(fmt))], fmt)
        except ValueError:
            continue
    return None


_SIZE_RE = re.compile(r"^\s*([\d.,]+)\s*(B|KB|MB|GB|TB)\s*$", re.IGNORECASE)


def parse_size_text(text) -> int:
    match = _SIZE_RE.match(str(text or ""))
    if not match:
        return 0
    units = {"B": 1, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3, "TB": 1024 ** 4}
    try:
        number = match.group(1)
        if "," in number:                      # "1,5" is a decimal comma, "1,234.5" has thousands commas
            number = number.replace(",", "") if "." in number else number.replace(",", ".")
        return int(float(number) * units[match.group(2).upper()])
    except (ValueError, KeyError):
        return 0


def entry_size_bytes(entry: dict, check_file: bool = True) -> int:
    """Real size on disk when the file is there, else what history recorded."""
    path = entry.get("file_path")
    if check_file and path:
        try:
            return os.path.getsize(path)
        except OSError:
            pass
    try:
        recorded = int(entry.get("size_bytes") or 0)
    except (TypeError, ValueError):
        recorded = 0
    return recorded or parse_size_text(entry.get("size"))


def entry_minutes(entry: dict) -> Optional[float]:
    try:
        seconds = float(entry.get("duration") or 0) if entry.get("duration") is not None else None
        if seconds is None:
            return None
    except (TypeError, ValueError):
        return None
    return seconds / 60 if seconds >= 0 else None


# -------------------------------------------------------------------- filtering
def filter_entries(entries: Iterable[dict], *, query: str = "", status: Optional[str] = None,
                   site: Optional[str] = None, kind: Optional[str] = None,
                   days: int = 0, length: Optional[str] = None, tag: Optional[str] = None,
                   favorites_only: bool = False, watch_later_only: bool = False,
                   now: Optional[datetime] = None) -> List[dict]:
    """Newest first. Every criterion is optional; all given ones must match."""
    query = query.strip().lower()
    now = now or datetime.now()
    cutoff = now - timedelta(days=days) if days else None
    if length and length not in LENGTH_BUCKETS:
        return []                                  # an unknown length bucket matches nothing (not everything)
    low, high = LENGTH_BUCKETS.get(length or "", (0, 0))
    wanted_tag = (tag or "").strip().lower()
    rows = []
    for entry in reversed(list(entries)):
        if status is not None:
            entry_status = str(entry.get("status") or "")
            if not (entry_status == status or (status == "Failed" and entry_status.startswith("Failed:"))):
                continue
        if site is not None and str(entry.get("website") or "Unknown") != site:
            continue
        if kind and entry_kind(entry) != kind:
            continue
        if cutoff is not None:
            moment = entry_datetime(entry)
            if moment is None or moment < cutoff:
                continue
        if length:
            minutes = entry_minutes(entry)
            if minutes is None or (low and minutes < low) or (high and minutes >= high):
                continue
        if wanted_tag and wanted_tag not in entry_tags(entry):
            continue
        if favorites_only and not is_favorite(entry):
            continue
        if watch_later_only and not is_watch_later(entry):
            continue
        if query:
            haystack = " ".join(
                [str(entry.get(k, "")) for k in ("title", "description", "website", "url", "format", "folder")]
                + entry_tags(entry)
            ).lower()
            if query not in haystack:
                continue
        rows.append(entry)
    return rows


# ------------------------------------------------------------- storage dashboard
# ---------------------------------------------------------------- saved searches
SAVED_SEARCHES_PATH = APP_DATA_DIR / ".mdu_saved_searches.json"
MAX_SAVED_SEARCHES = 40
_SEARCH_TEXT_KEYS = ("query", "status", "site", "kind", "length", "tag")


def clean_saved_search(raw) -> Optional[dict]:
    """A named set of History filters, or None when it is not one."""
    if not isinstance(raw, dict):
        return None
    name = str(raw.get("name") or "").strip()[:60]
    if not name:
        return None
    out: Dict[str, Any] = {"name": name}
    for key in _SEARCH_TEXT_KEYS:
        value = raw.get(key)
        out[key] = str(value)[:200] if isinstance(value, (str, int)) and str(value) else ""
    try:
        out["days"] = max(0, min(36500, int(raw.get("days") or 0)))
    except (TypeError, ValueError):
        out["days"] = 0
    out["favorites"] = raw.get("favorites") is True
    out["watch_later"] = raw.get("watch_later") is True
    return out


def load_saved_searches(path: Optional[Path] = None) -> List[dict]:
    try:
        data = json.loads(Path(path or SAVED_SEARCHES_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = data.get("searches") if isinstance(data, dict) else None
    return [r for r in (clean_saved_search(x) for x in (rows or [])) if r][:MAX_SAVED_SEARCHES]


def save_saved_searches(searches: List[dict], path: Optional[Path] = None) -> bool:
    cleaned = [r for r in (clean_saved_search(x) for x in searches) if r][:MAX_SAVED_SEARCHES]
    return _atomic_write_json(Path(path or SAVED_SEARCHES_PATH), {"version": 1, "searches": cleaned})


def upsert_saved_search(searches: List[dict], search: dict) -> List[dict]:
    """Add the search, replacing one with the same name (case-insensitive)."""
    cleaned = clean_saved_search(search)
    if cleaned is None:
        return list(searches)
    kept = [s for s in searches if s["name"].lower() != cleaned["name"].lower()]
    return (kept + [cleaned])[-MAX_SAVED_SEARCHES:]


def monthly_totals(entries: Iterable[dict], months: int = 12, now: Optional[datetime] = None) -> List[Tuple[str, int, int]]:
    """Finished downloads per calendar month for the last ``months`` months, oldest first, as (YYYY-MM, bytes, count).
    Months with nothing are included so a chart has no gaps."""
    now = now or datetime.now()
    keys = []
    year, month = now.year, now.month
    for _ in range(max(1, months)):
        keys.append(f"{year:04d}-{month:02d}")
        year, month = (year, month - 1) if month > 1 else (year - 1, 12)
    keys.reverse()
    totals = {key: [0, 0] for key in keys}
    for entry in entries:
        if entry.get("status") != "Completed":
            continue
        key = str(entry.get("date") or "")[:7]
        if key in totals:
            totals[key][0] += entry_size_bytes(entry, check_file=False)
            totals[key][1] += 1
    return [(key, totals[key][0], totals[key][1]) for key in keys]


def storage_breakdown(entries: Iterable[dict], largest: int = 15) -> dict:
    """Sizes of files that still exist, grouped by site and folder.

    Returns {"total_bytes", "files", "missing", "by_site", "by_folder",
    "largest"}; the group lists are (name, bytes, count) biggest first and
    ``largest`` holds (entry, bytes)."""
    sites: Dict[str, List[int]] = {}
    folders: Dict[str, List[int]] = {}
    sized: List[Tuple[dict, int]] = []
    total = files = missing = 0
    seen = set()
    for entry in entries:
        if entry.get("status") != "Completed":
            continue
        path = entry.get("file_path")
        if not path:
            continue
        key = os.path.normcase(os.path.abspath(str(path)))      # one file, however its path was spelled
        if key in seen:
            continue
        seen.add(key)
        try:
            size = os.path.getsize(path)
        except OSError:
            missing += 1
            continue
        total += size
        files += 1
        sized.append((entry, size))
        site = str(entry.get("website") or "Unknown")
        folder = str(Path(path).parent)
        for table, key in ((sites, site), (folders, folder)):
            slot = table.setdefault(key, [0, 0])
            slot[0] += size
            slot[1] += 1
    def ordered(table):
        return [(name, v[0], v[1]) for name, v in sorted(table.items(), key=lambda kv: -kv[1][0])]
    sized.sort(key=lambda pair: -pair[1])
    return {"total_bytes": total, "files": files, "missing": missing,
            "by_site": ordered(sites), "by_folder": ordered(folders), "largest": sized[:largest]}


def cleanup_candidates(entries: Iterable[dict], older_than_days: int = 0, min_bytes: int = 0,
                       only_watched: bool = False, keep_favorites: bool = True,
                       now: Optional[datetime] = None) -> List[Tuple[dict, int]]:
    """Existing completed files that match a clean-up rule, biggest first.
    Favourites and "watch later" items are protected unless asked otherwise."""
    now = now or datetime.now()
    cutoff = now - timedelta(days=older_than_days) if older_than_days else None
    out = []
    for entry in entries:
        if entry.get("status") != "Completed" or not entry.get("file_path"):
            continue
        if entry.get("imported") is True:
            continue            # the path came from a file someone else wrote, so it is never offered for deletion
        if keep_favorites and (is_favorite(entry) or is_watch_later(entry)):
            continue
        if only_watched and entry.get("watched") is not True:
            continue
        size = entry_size_bytes(entry)
        if not os.path.isfile(entry["file_path"]):
            continue
        folder = entry.get("folder")
        if folder:
            try:
                if os.path.commonpath([os.path.normcase(os.path.abspath(folder)),
                                       os.path.normcase(os.path.abspath(entry["file_path"]))]) != os.path.normcase(os.path.abspath(folder)):
                    continue        # the file is outside the folder the download was saved to
            except ValueError:
                continue
        if min_bytes and size < min_bytes:
            continue
        if cutoff is not None:
            moment = entry_datetime(entry)
            if moment is None or moment > cutoff:
                continue
        out.append((entry, size))
    out.sort(key=lambda pair: -pair[1])
    return out


# ------------------------------------------------------------------ export/import
def _export_rows(entries: Iterable[dict]) -> List[dict]:
    rows = []
    for entry in entries:
        row = {k: entry[k] for k in EXPORT_KEYS if k in entry and entry[k] not in (None, "")}
        rows.append(row)
    return rows


def _write_text_atomic(path: str, text: str) -> None:
    """Write to a temp file next to the target and rename, so a failed write leaves no half file."""
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def export_history_json(entries: Iterable[dict], path: str) -> int:
    rows = _export_rows(entries)
    payload = {"format": EXPORT_FORMAT, "version": EXPORT_VERSION,
               "exported_at": time.strftime("%Y-%m-%d %H:%M"), "entries": rows}
    _write_text_atomic(path, json.dumps(payload, ensure_ascii=False, indent=2))
    return len(rows)


def export_history_html(entries: Iterable[dict], path: str, title: str = "Download history") -> int:
    rows = list(entries)
    esc = html.escape
    body = []
    for entry in rows:
        url = str(entry.get("url") or "")
        link = f'<a href="{esc(url, quote=True)}">{esc(url)}</a>' if url.startswith(("http://", "https://")) else esc(url)
        flags = ("★ " if is_favorite(entry) else "") + ("⏰ " if is_watch_later(entry) else "")
        body.append(
            "<tr>"
            f"<td>{esc(str(entry.get('date', '')))}</td>"
            f"<td>{esc(flags)}{esc(str(entry.get('title', '')))}</td>"
            f"<td>{esc(str(entry.get('website', '')))}</td>"
            f"<td>{esc(str(entry.get('size', '')))}</td>"
            f"<td>{esc(str(entry.get('format', '')))}</td>"
            f"<td>{esc(str(entry.get('status', '')))}</td>"
            f"<td>{esc(', '.join(entry_tags(entry)))}</td>"
            f"<td>{link}</td></tr>"
        )
    document = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>{esc(title)}</title><style>"
        "body{font-family:system-ui,sans-serif;margin:2rem;color:#222}"
        "table{border-collapse:collapse;width:100%}th,td{border-bottom:1px solid #ddd;padding:6px 8px;text-align:left;font-size:14px}"
        "th{background:#f4f4f4}tr:hover td{background:#fafafa}a{color:#0a58ca}</style></head><body>"
        f"<h1>{esc(title)}</h1><p>{len(rows)} item(s) · exported {esc(time.strftime('%Y-%m-%d %H:%M'))}</p>"
        "<table><thead><tr><th>Date</th><th>Title</th><th>Site</th><th>Size</th><th>Format</th>"
        "<th>Status</th><th>Tags</th><th>Link</th></tr></thead><tbody>"
        + "".join(body) + "</tbody></table></body></html>"
    )
    _write_text_atomic(path, document)
    return len(rows)


def _clean_imported(raw) -> Optional[dict]:
    if not isinstance(raw, dict):
        return None
    entry: dict = {}
    for key in IMPORT_KEYS:
        if key not in raw:
            continue
        value = raw[key]
        if key == "tags":
            tags = normalize_tags(value)
            if tags:
                entry["tags"] = tags
        elif key in ("favorite", "watch_later"):
            if value in (True, "True", "true", "1", 1):
                entry[key] = True
        elif key in ("size_bytes", "duration"):
            try:
                number = float(value)
                if number >= 0:
                    entry[key] = int(number) if key == "size_bytes" else number
            except (TypeError, ValueError):
                pass
        elif isinstance(value, (str, int, float)) and not isinstance(value, bool):
            entry[key] = str(value)[:2000]
    if not (entry.get("title") or entry.get("url")):
        return None
    entry.setdefault("status", "Completed")
    entry["id"] = uuid.uuid4().hex[:12]
    entry["imported"] = True
    return entry


def _entry_key(entry: dict) -> tuple:
    return (str(entry.get("url") or ""), str(entry.get("date") or ""), str(entry.get("title") or ""))


def read_history_file(path: str) -> List[dict]:
    """Raw rows from a JSON export (wrapped or bare list) or one of our CSVs."""
    if os.path.getsize(path) > MAX_IMPORT_BYTES:
        raise ValueError("The file is too large to be a history export.")
    if path.lower().endswith(".csv"):
        with open(path, "r", encoding="utf-8-sig", newline="") as handle:
            import itertools
            return list(itertools.islice(csv.DictReader(handle), MAX_IMPORT_ENTRIES))
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if isinstance(data, dict):
        if data.get("format") not in (None, EXPORT_FORMAT):
            raise ValueError("This is not a Media Downloader history file.")
        try:
            version = int(data.get("version") or 1)
        except (TypeError, ValueError):
            raise ValueError("This is not a Media Downloader history file.") from None
        if version > EXPORT_VERSION:
            raise ValueError("This history file was made by a newer version.")
        data = data.get("entries")
    if not isinstance(data, list):
        raise ValueError("No history entries were found in this file.")
    return data[:MAX_IMPORT_ENTRIES]


def import_history(path: str, existing: Iterable[dict]) -> Tuple[List[dict], int]:
    """Return (new entries to append, number skipped as duplicates/invalid).
    Entries already present (same url, date and title) are not added again."""
    have = {_entry_key(e) for e in existing}
    fresh: List[dict] = []
    skipped = 0
    for raw in read_history_file(path):
        entry = _clean_imported(raw)
        if entry is None or _entry_key(entry) in have:
            skipped += 1
            continue
        have.add(_entry_key(entry))
        fresh.append(entry)
    return fresh, skipped


def _hash_file(path: str, whole: bool, size: int) -> str:
    """SHA-256 of the whole file, or (quick mode) of its first and last megabyte plus its size."""
    digest = hashlib.sha256()
    chunk = 1024 * 1024
    with open(path, "rb") as handle:
        if whole or size <= 2 * chunk:
            for block in iter(lambda: handle.read(chunk), b""):
                digest.update(block)
        else:
            digest.update(handle.read(chunk))
            handle.seek(size - chunk)
            digest.update(handle.read(chunk))
            digest.update(str(size).encode())
    return digest.hexdigest()


def find_duplicate_files(entries: Iterable[dict], abort_event=None) -> List[List[Tuple[dict, int]]]:
    """Groups of finished downloads whose files have identical content, oldest first in each group.

    Files are compared by size, then by a quick hash of their ends, and only then by a full hash, so
    big files that merely share a size are never read in full. Imported history is ignored, and two
    rows that point at the same file are not duplicates of each other."""
    by_size: Dict[int, Dict[str, Tuple[dict, str]]] = {}
    for entry in entries:
        path = entry.get("file_path")
        if entry.get("status") != "Completed" or entry.get("imported") is True or not isinstance(path, str) or not path:
            continue
        try:
            if not os.path.isfile(path):
                continue
            size = os.path.getsize(path)
            real = os.path.normcase(os.path.realpath(path))
        except OSError:
            continue
        if size > 0:
            by_size.setdefault(size, {}).setdefault(real, (entry, path))
    groups: List[List[Tuple[dict, int]]] = []
    for size, same_size in by_size.items():
        if len(same_size) < 2:
            continue
        quick: Dict[str, List[Tuple[dict, str]]] = {}
        for entry, path in same_size.values():
            if abort_event is not None and abort_event.is_set():
                return groups
            try:
                quick.setdefault(_hash_file(path, False, size), []).append((entry, path))
            except OSError:
                continue
        for similar in quick.values():
            if len(similar) < 2:
                continue
            full: Dict[str, List[Tuple[dict, str]]] = {}
            for entry, path in similar:
                if abort_event is not None and abort_event.is_set():
                    return groups
                try:
                    full.setdefault(_hash_file(path, True, size), []).append((entry, path))
                except OSError:
                    continue
            for same in full.values():
                if len(same) > 1:
                    same.sort(key=lambda pair: str(pair[0].get("date") or ""))
                    groups.append([(entry, size) for entry, _path in same])
    groups.sort(key=lambda group: -(len(group) - 1) * group[0][1])
    return groups


# --------------------------------------------------------------- integrity re-check
MEDIA_EXTENSIONS = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS
PARTIAL_SUFFIXES = (".part", ".ytdl", ".temp", ".tmp")


def list_media_files(folder: str, recursive: bool = True, abort_event=None) -> Tuple[List[str], List[str]]:
    """(media files, leftover partial downloads) under ``folder``."""
    media, partial = [], []
    root = Path(folder)
    walker = root.rglob("*") if recursive else root.glob("*")
    for path in walker:
        if abort_event is not None and abort_event.is_set():
            break
        try:
            if not path.is_file():
                continue
        except OSError:
            continue
        name = path.name.lower()
        if name.endswith(PARTIAL_SUFFIXES):
            partial.append(str(path))
        elif path.suffix.lower() in MEDIA_EXTENSIONS and ".converting." not in name:
            media.append(str(path))
    return sorted(media), sorted(partial)


def scan_folder_integrity(folder: str, recursive: bool = True, abort_event=None,
                          progress: Optional[Callable[[int, int, str], None]] = None,
                          verify: Optional[Callable] = None) -> dict:
    """Run the decode check over every media file in ``folder``.

    Returns {"results": [{path, size, status, error}], "partial": [...],
    "checked", "aborted"}; status is passed / failed / unavailable. Empty
    files are reported as failed without running the decoder."""
    if verify is None:
        from core.media import verify_media_file as verify  # type: ignore[assignment]
    media, partial = list_media_files(folder, recursive, abort_event)
    results = []
    aborted = False
    for index, path in enumerate(media, 1):
        if abort_event is not None and abort_event.is_set():
            aborted = True
            break
        if progress:
            try:
                progress(index, len(media), path)
            except Exception:  # noqa: BLE001 - a broken progress callback must not stop the scan
                LOG.debug("scan progress callback failed", exc_info=True)
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        if size == 0:
            results.append({"path": path, "size": 0, "status": "failed", "error": "The file is empty.",
                            "sha256": None})
            continue
        try:
            outcome = verify(path)  # type: ignore[misc]
        except Exception as exc:  # noqa: BLE001 - report this file and carry on with the rest
            LOG.debug("integrity check crashed on %s", path, exc_info=True)
            outcome = {"ok": False, "available": False, "error": f"{type(exc).__name__}: {exc}"}
        status = "passed" if outcome.get("ok") else ("failed" if outcome.get("available") else "unavailable")
        results.append({"path": path, "size": size, "status": status,
                        "error": None if status == "passed" else outcome.get("error"),
                        "sha256": outcome.get("sha256")})
    return {"results": results, "partial": partial, "checked": len(results), "aborted": aborted}


def apply_scan_to_history(entries: Iterable[dict], scan: dict) -> int:
    """Write scan results onto the history entries whose file was checked."""
    from core.media import apply_verification_result
    by_path = {os.path.normcase(r["path"]): r for r in scan.get("results", [])}
    changed = 0
    for entry in entries:
        path = entry.get("file_path")
        result = by_path.get(os.path.normcase(path)) if path else None
        if not result or result["status"] == "unavailable":
            continue
        apply_verification_result(entry, {"ok": result["status"] == "passed", "available": True,
                                          "sha256": result.get("sha256"), "error": result.get("error")})
        changed += 1
    return changed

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


def thumb_path_for(file_path: str, directory: Optional[Path] = None) -> Optional[Path]:
    """Cache location for ``file_path``; changes when the file changes."""
    if not is_local_media_path(file_path):
        return None
    try:
        stat = os.stat(file_path)
    except OSError:
        return None
    key = f"{os.path.normcase(os.path.abspath(file_path))}|{stat.st_size}|{int(stat.st_mtime)}"
    digest = hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()[:20]
    return (directory or THUMB_DIR) / f"{digest}.jpg"


_PROBE_CACHE: "OrderedDict[tuple, dict]" = OrderedDict()
_PROBE_CACHE_SIZE = 512


def probe_facts(file_path: str) -> dict:
    """{"duration": seconds|None, "kind": "video"|"audio"|None} via ffprobe.
    Remembered by file path, size and modification time, so scrolling a long library again does not start
    ffprobe again for files that have not changed."""
    try:
        stat = os.stat(file_path)
        key: Optional[tuple] = (os.path.abspath(file_path), stat.st_size, stat.st_mtime_ns)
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
    from core.media import find_ffprobe
    exe = find_ffprobe()
    facts: Dict[str, Any] = {"duration": None, "kind": None}
    if not exe or not is_local_media_path(file_path):
        return facts
    from core.utils import _subprocess_creation_flags
    try:
        result = subprocess.run(
            [exe, "-v", "error", "-show_entries", "format=duration:stream=codec_type,disposition",
             "-of", "json", os.path.abspath(file_path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
            **_subprocess_creation_flags())
        import json
        data = json.loads(result.stdout or "{}")
    except Exception:  # noqa: BLE001 - a bad file just has no facts
        return facts
    try:
        facts["duration"] = float((data.get("format") or {}).get("duration") or "x")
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
        cmd = [exe, "-v", "error", "-y", "-ss", f"{position:.2f}", "-i", os.path.abspath(file_path),
               "-frames:v", "1", "-vf", f"scale={width}:-2", "-an", str(tmp)]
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
    if dest is None:                                  # missing file or not a local path: nothing is opened at all
        return {"path": None, "duration": None, "kind": None}
    facts = probe_facts(file_path)
    if not dest.is_file():
        if not make_thumbnail(file_path, dest, facts.get("duration")):
            return {"path": None, **facts}
    return {"path": str(dest), **facts}

# ============================================================================
# stats_analytics - Pure analytics over the persisted download history.
# ============================================================================

def parse_time(entry: dict) -> Optional[datetime]:
    """Parse a stats entry's "time" field. Returns None if it can't be
    understood, so a single bad row never kills a whole aggregation."""
    raw = entry.get("time")
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is not None:
        # V2: everything else here is naive local time; comparing an
        # aware value with it raised TypeError.
        try:
            parsed = parsed.astimezone().replace(tzinfo=None)
        except (OverflowError, OSError, ValueError):
            return None
    return parsed


def entries_in_range(entries: list, days: Optional[int]) -> list:
    """Filter to the last N days. days=None means "all time"."""
    if days is None:
        return list(entries)
    cutoff = datetime.now() - timedelta(days=days)
    return [e for e in entries if (t := parse_time(e)) and t >= cutoff]


# ----------------------------------------------------------------------
# KPI aggregation
# ----------------------------------------------------------------------

def _number(value) -> float:
    """A number from a history field that may be missing, None or text; anything unusable counts as 0."""
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def kpis(entries: list) -> dict:
    """Top-of-page numbers, all derived from the given entries."""
    total = len(entries)
    successful = sum(1 for e in entries if e.get("success"))
    failed = total - successful
    total_bytes = sum(_number(e.get("size")) for e in entries if e.get("success"))
    total_time = sum(_number(e.get("duration")) for e in entries if e.get("success"))

    success_rate = (successful / total * 100) if total else 0.0
    avg_speed = (total_bytes / total_time) if total_time > 0 else 0.0
    avg_size = (total_bytes / successful) if successful else 0.0
    avg_duration = (total_time / successful) if successful else 0.0

    return {
        "total": total,
        "successful": successful,
        "failed": failed,
        "total_bytes": total_bytes,
        "total_time": total_time,
        "success_rate": success_rate,
        "avg_speed": avg_speed,
        "avg_size": avg_size,
        "avg_duration": avg_duration,
    }


# ----------------------------------------------------------------------
# Time-series aggregation
# ----------------------------------------------------------------------

def daily_series(entries: list, days: int = 30) -> List[Tuple[str, dict]]:
    """[(YYYY-MM-DD, {count, success, failed, bytes}), ...] for the last
    `days` days, including empty days so the x-axis is continuous."""
    today = datetime.now().date()
    buckets: Dict[str, dict] = OrderedDict()
    for offset in range(days - 1, -1, -1):
        key = (today - timedelta(days=offset)).isoformat()
        buckets[key] = {"count": 0, "success": 0, "failed": 0, "bytes": 0}

    for entry in entries:
        t = parse_time(entry)
        if t is None:
            continue
        key = t.date().isoformat()
        if key not in buckets:
            continue
        buckets[key]["count"] += 1
        if entry.get("success"):
            buckets[key]["success"] += 1
            buckets[key]["bytes"] += _number(entry.get("size"))
        else:
            buckets[key]["failed"] += 1
    return list(buckets.items())


def weekly_series(entries: list, weeks: int = 12) -> List[Tuple[str, dict]]:
    """Weekly buckets, ISO week starting Monday. Key is the ISO date of
    the Monday that starts each week."""
    today = datetime.now().date()
    this_monday = today - timedelta(days=today.weekday())
    buckets: Dict[str, dict] = OrderedDict()
    for offset in range(weeks - 1, -1, -1):
        monday = this_monday - timedelta(weeks=offset)
        buckets[monday.isoformat()] = {"count": 0, "success": 0, "failed": 0, "bytes": 0}

    for entry in entries:
        t = parse_time(entry)
        if t is None:
            continue
        d = t.date()
        monday = d - timedelta(days=d.weekday())
        key = monday.isoformat()
        if key not in buckets:
            continue
        buckets[key]["count"] += 1
        if entry.get("success"):
            buckets[key]["success"] += 1
            buckets[key]["bytes"] += _number(entry.get("size"))
        else:
            buckets[key]["failed"] += 1
    return list(buckets.items())


def monthly_series(entries: list, months: int = 12) -> List[Tuple[str, dict]]:
    """Monthly buckets, key is "YYYY-MM"."""
    today = datetime.now().date()
    buckets: Dict[str, dict] = OrderedDict()
    for offset in range(months - 1, -1, -1):
        m = today.month - offset
        y = today.year
        while m <= 0:
            m += 12
            y -= 1
        buckets[f"{y:04d}-{m:02d}"] = {"count": 0, "success": 0, "failed": 0, "bytes": 0}

    for entry in entries:
        t = parse_time(entry)
        if t is None:
            continue
        key = f"{t.year:04d}-{t.month:02d}"
        if key not in buckets:
            continue
        buckets[key]["count"] += 1
        if entry.get("success"):
            buckets[key]["success"] += 1
            buckets[key]["bytes"] += _number(entry.get("size"))
        else:
            buckets[key]["failed"] += 1
    return list(buckets.items())


def _months_covered(entries: list) -> int:
    """Number of calendar months spanned by the entries, inclusive.
    Falls back to 12 for an empty or unparseable history, and caps at
    120 (10 years) so a single ancient row doesn't force the chart to
    render hundreds of empty buckets."""
    times = [t for t in (parse_time(e) for e in entries) if t]
    if not times:
        return 12
    earliest = min(times).date()
    latest = max(times).date()
    months = (latest.year - earliest.year) * 12 + (latest.month - earliest.month) + 1
    return max(1, min(months, 120))


def auto_series(entries: list, days: Optional[int]) -> Tuple[str, List[Tuple[str, dict]]]:
    """Pick a granularity appropriate for the range and return
    (granularity_name, series).

    The bucket count has to cover the requested range, not approximate
    it. The previous implementation used `days // 7` for weeks and
    `days // 30` for months, which under-covered both: "Last 90 days"
    got 12 weeks (84 days) and the chart ended 6 days short of the KPIs
    next to it. Because the series is built oldest-first, the missing
    days were the most recent ones - the right edge of the chart was
    chopped off, which looked like a rendering bug. `math.ceil`
    guarantees the last bucket extends at least to "now".

    "All time" was worse: it always charted the last 24 months
    regardless of how far back the user's history went, so a user with
    five years of downloads saw a two-year chart next to five-year
    KPIs."""
    if days is None:
        return "month", monthly_series(entries, months=_months_covered(entries))
    if days <= 31:
        return "day", daily_series(entries, days=days)
    if days <= 120:
        return "week", weekly_series(entries, weeks=max(4, math.ceil(days / 7)))
    return "month", monthly_series(entries, months=max(4, math.ceil(days / 30)))


# ----------------------------------------------------------------------
# Categorical aggregation
# ----------------------------------------------------------------------

def by_website(entries: list, limit: Optional[int] = None) -> List[Tuple[str, int]]:
    """[(website, count), ...] sorted by count descending. limit=None
    returns every website; a limit returns the top-N."""
    counts: Dict[str, int] = defaultdict(int)
    for entry in entries:
        site = entry.get("website") or "Unknown"
        counts[site] += 1
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return ordered[:limit] if limit is not None else ordered


def by_format(entries: list, limit: Optional[int] = None) -> List[Tuple[str, int]]:
    """Successful downloads grouped by their reported format, sorted by
    count descending."""
    counts: Dict[str, int] = defaultdict(int)
    for entry in entries:
        if not entry.get("success"):
            continue
        fmt = entry.get("format") or "Unknown"
        counts[fmt] += 1
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return ordered[:limit] if limit is not None else ordered


def by_website_bytes(entries: list, limit: int = 10) -> List[Tuple[str, float]]:
    """Same as by_website but aggregating file size instead of count,
    so the "where is my disk going" question has its own answer."""
    totals: Dict[str, float] = defaultdict(float)
    for entry in entries:
        if not entry.get("success"):
            continue
        site = entry.get("website") or "Unknown"
        totals[site] += _number(entry.get("size"))
    ordered = sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))
    return ordered[:limit]


def website_stats(entries: list, limit: int = 10) -> List[dict]:
    """Per-website rows carrying count, total bytes, average size, and
    average duration, so the Performance tab can rank sites by speed or
    by total data used. Sorted by count desc, then by name."""
    by_site: Dict[str, dict] = {}
    for entry in entries:
        site = entry.get("website") or "Unknown"
        row = by_site.setdefault(site, {"website": site, "count": 0,
                                        "bytes": 0, "duration": 0.0,
                                        "successful": 0})
        row["count"] += 1
        if entry.get("success"):
            row["successful"] += 1
            row["bytes"] += _number(entry.get("size"))
            row["duration"] += _number(entry.get("duration"))
    rows = list(by_site.values())
    for row in rows:
        row["avg_size"] = (row["bytes"] / row["successful"]) if row["successful"] else 0
        row["avg_duration"] = (row["duration"] / row["successful"]) if row["successful"] else 0
        row["avg_speed"] = (row["bytes"] / row["duration"]) if row["duration"] > 0 else 0
    rows.sort(key=lambda r: (-r["count"], r["website"]))
    return rows[:limit]


# ----------------------------------------------------------------------
# Small formatting helpers (kept here so analytics stays Qt-free)
# ----------------------------------------------------------------------

def nice_ceiling(value: float) -> float:
    """Round `value` up to a "nice" number for a chart y-axis: 1, 2, 5,
    or 10 multiplied by a power of ten. `nice_ceiling(0)` -> 1 so
    charts with all-zero data still show a valid axis."""
    if value <= 0:
        return 1.0
    exp = math.floor(math.log10(value))
    base = 10 ** exp
    for mult in (1, 2, 5, 10):
        if value <= mult * base:
            return float(mult * base)
    return float(10 * base)


def format_bytes_short(value: float) -> str:
    """'1.2 MB' / '3.4 GB' / '512 B' - compact form for axis ticks and
    KPI cards.

    Uses 1024-based (binary) units to match utils.format_size and
    utils.format_speed, so the same file reads the same number on its
    stats KPI card as on its queue card and its history row. The
    previous implementation used 1000-based units and its docstring
    claimed that matched "Windows and macOS" - Windows Explorer uses
    1024 and macOS Finder switched to 1000 in 10.6, so the docstring
    was wrong about Windows and the dashboard disagreed with the rest
    of the app.

    The 'KB'/'MB' labels are technically inaccurate for 1024-based
    values (those are KiB/MiB), but this is the label convention
    Windows Explorer uses, and switching to KiB/MiB would introduce a
    unit the user has to reconcile against every other app on their
    machine."""
    if value <= 0:
        return "0 B"
    units = ["B", "KB", "MB", "GB", "TB"]
    idx = 0
    v = float(value)
    while v >= 1024 and idx < len(units) - 1:
        v /= 1024.0
        idx += 1
    if idx == 0:
        return f"{int(v)} B"
    return f"{v:.1f} {units[idx]}"


def format_speed_short(bytes_per_sec: float) -> str:
    if bytes_per_sec <= 0:
        return "-"
    return format_bytes_short(bytes_per_sec) + "/s"


def format_duration_short(seconds: float) -> str:
    if seconds <= 0:
        return "-"
    s = int(seconds)
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m}m"
    if m:
        return f"{m}m {s}s"
    return f"{s}s"

# ============================================================================
# comprehensive_export - Phase 7 item 13: export/import the complete user state.
# ============================================================================

EXPORT_SCHEMA_VERSION = 1


def _redact_cookie_profiles(profiles: list) -> list:
    """Strip the file_path from each cookie profile.

    A cookie profile's file_path is an absolute path under the
    exporter's home directory; on the recipient's machine it points
    nowhere useful, and on a shared systems the path itself may be
    sensitive (e.g. "/home/alice/.secrets/...").

    Everything else - name, source, browser, browser_profile - is
    preserved so the recipient can re-point the profile at their own
    cookie source without retyping the rest.
    """
    out = []
    for profile in profiles or []:
        if not isinstance(profile, dict):
            continue
        clean = dict(profile)
        clean.pop("file_path", None)
        out.append(clean)
    return out


def _scrub_download_profiles(profiles: list) -> list:
    """BUG-49: profiles hold full settings dicts (proxy, webhook, cookie
    file, post-download command, raw yt-dlp flags, folders). They get the
    same scrubbing as the main settings before leaving the machine."""
    out = []
    for profile in profiles or []:
        if not isinstance(profile, dict):
            continue
        clean = dict(profile)
        if isinstance(clean.get("settings"), dict):
            clean["settings"] = scrub_settings_for_export(clean["settings"])
        out.append(clean)
    return out


def merge_download_profiles(existing: list, incoming: list) -> list:
    """BUG-50: merge imported profiles into the local ones by id.

    Local profiles that are not in the file are kept; a profile with the
    same id is replaced; new ones are added. Entries that don't normalise
    are skipped. An imported profile can never bring a post-download
    command with it (same rule as the settings import)."""
    from core.base import normalize_download_profile
    merged = [p for p in (existing or []) if isinstance(p, dict)]
    index = {p.get("id"): i for i, p in enumerate(merged)}
    for raw in incoming or []:
        profile = normalize_download_profile(raw)
        if profile is None:
            continue
        if isinstance(profile.get("settings"), dict):
            profile["settings"] = _without_commands(profile["settings"])      # no command, raw yt-dlp flag or webhook, at any depth
        if profile["id"] in index:
            merged[index[profile["id"]]] = profile
        else:
            index[profile["id"]] = len(merged)
            merged.append(profile)
    return merged


def build_export_payload(settings: dict) -> dict:
    """Assemble the export dict from the current state."""
    return {
        "schema_version": EXPORT_SCHEMA_VERSION,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "app_version": __version__,
        "settings": scrub_settings_for_export(settings),
        "download_profiles": _scrub_download_profiles(load_download_profiles()),
        "cookie_profiles": _redact_cookie_profiles(load_cookie_profiles()),
        "url_rules": load_url_rules(),
        "site_profiles": _safe_load_site_profiles(),
        "ignored_urls": load_ignored_urls(),
    }


def _safe_load_site_profiles() -> dict:
    """Load site profiles defensively. Missing module (shouldn't
    happen), missing file, or JSON error all yield {} so an export
    never fails because of this one auxiliary store."""
    try:
        from core.base import load_site_profiles
        return load_site_profiles()
    except Exception:  # noqa: BLE001
        return {}


def export_all(settings: dict, path: str) -> Tuple[bool, str]:
    """Write the full export file. Returns (ok, message)."""
    payload = build_export_payload(settings)
    try:
        # Write to a temp file and replace, so a failed export can't leave
        # a half-written file at the chosen path.
        import tempfile
        fd, tmp_path = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp",
                                        dir=os.path.dirname(os.path.abspath(path)))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
            os.replace(tmp_path, path)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
    except (OSError, TypeError, ValueError) as e:
        return False, f"Could not write export file: {e}"
    return True, f"Exported to {path}"


_IMPORT_NEVER_KEYS = frozenset({"post_download_command", "raw_ydl_options", "webhook_url", "command"})


def _without_commands(value):
    """Drop what can run a program or send data away (a command after each download, raw yt-dlp flags such
    as --exec, a webhook address) from imported settings, at any depth. The export never contains them, so
    they can only come from a file somebody edited by hand."""
    if isinstance(value, dict):
        return {k: _without_commands(v) for k, v in value.items() if k not in _IMPORT_NEVER_KEYS}
    if isinstance(value, list):
        return [_without_commands(v) for v in value]
    return value


def load_export_file(path: str) -> Tuple[bool, str, Optional[dict]]:
    """Read and validate an export file. Returns (ok, message, payload).

    Rejects files whose schema_version is missing or greater than this
    build understands - forward-compatibility beats silently
    misapplying a future format.

    Does NOT check the payload's contents beyond top-level shape;
    individual sections are normalized by the caller before applying,
    so a hand-edited or partial file doesn't crash the app.
    """
    try:
        if os.path.getsize(path) > MAX_IMPORT_BYTES:
            return False, "Could not read export file: the file is too large.", None
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError) as e:                # ValueError covers bad JSON and non-UTF-8 files
        return False, f"Could not read export file: {e}", None

    if not isinstance(raw, dict):
        return False, "Export file must be a JSON object.", None

    version = raw.get("schema_version")
    if not isinstance(version, int) or version > EXPORT_SCHEMA_VERSION:
        return False, (
            f"Export file has unsupported schema_version {version!r} "
            f"(this build understands up to {EXPORT_SCHEMA_VERSION})."
        ), None

    # Normalize shape so callers can assume presence.
    payload = {
        "settings": _without_commands(raw.get("settings")) if isinstance(raw.get("settings"), dict) else {},
        "download_profiles": raw.get("download_profiles") if isinstance(raw.get("download_profiles"), list) else [],
        "cookie_profiles": raw.get("cookie_profiles") if isinstance(raw.get("cookie_profiles"), list) else [],
        "url_rules": raw.get("url_rules") if isinstance(raw.get("url_rules"), dict) else {"allowlist": [], "blocklist": []},
        "site_profiles": raw.get("site_profiles") if isinstance(raw.get("site_profiles"), dict) else {},
        "ignored_urls": raw.get("ignored_urls") if isinstance(raw.get("ignored_urls"), list) else [],
    }
    return True, "", payload


def describe_payload(payload: dict) -> str:
    """Human-readable summary for the import preview dialog."""
    return (
        f"Settings: {len(payload['settings'])} keys\n"
        f"Download profiles: {len(payload['download_profiles'])}\n"
        f"Cookie profiles: {len(payload['cookie_profiles'])} "
        f"(file paths will be missing — re-point them after import)\n"
        f"URL rules: "
        f"{len(payload['url_rules'].get('allowlist', []))} allow, "
        f"{len(payload['url_rules'].get('blocklist', []))} block\n"
        f"Site profiles: {len(payload['site_profiles'])}\n"
        f"Ignored URLs: {len(payload['ignored_urls'])}"
    )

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
_WIN_USER_RE = re.compile(r"([A-Za-z]:[\\/]+Users[\\/]+)[^\\/'\"\r\n]+", re.IGNORECASE)   # a name may contain a space
_UNIX_USER_RE = re.compile(r"(/(?:home|Users)/)[^/'\"\r\n]+")


def redact_log_text(text: str) -> str:
    """Remove web, FTP and magnet addresses, network paths and user-folder names from log text.

    Titles of downloaded videos can still appear in log lines; the bundle
    description says so."""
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
        f"  • logs/ ({len(logs)} file(s) — rotated log history)\n\n"
        "Web addresses and user-folder names are removed from the logs. "
        "Video titles can still appear in log lines, so skim them before sharing."
    )


def create_bundle(destination: str, settings: dict,
                  queue_items: Optional[dict] = None) -> tuple:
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
        options["postprocessors"] = [
            step for step in steps if isinstance(step, dict)
            and not str(step.get("key", "")).lower().startswith("exec")
            and "exec_cmd" not in step and "exec_cmd" not in (step.get("args") or {})
        ] if isinstance(steps, list) else []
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


def setup_check_lines(folder: str, ffmpeg_path: Optional[str]) -> List[Tuple[str, str]]:
    """(level, message) rows for the wizard's last page. ``level`` is
    "ok" or "warn". Pure so it can be tested without a window."""
    rows: List[Tuple[str, str]] = []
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
        rows.append(("warn", tr("{folder} can't be written to - pick another folder.", "Onboarding").format(folder=folder)))
    if ffmpeg_path:
        rows.append(("ok", tr("FFmpeg found - merging video and audio and converting formats will work.", "Onboarding")))
    else:
        rows.append(("warn", tr(
            "FFmpeg not found. Downloads still work, but merging the best video and "
            "audio, and converting to MP3, need it. Settings \u2192 Dependencies can help.",
            "Onboarding",
        )))
    return rows


def describe_status(sub: dict, now: Optional[float] = None) -> str:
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
