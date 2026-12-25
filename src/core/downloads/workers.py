"""Background work primitives, Qt-free (split out of services.py)."""

import math
import os
import re
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlparse

import yt_dlp
from yt_dlp.postprocessor import PostProcessor

from core.base import (
    Event,
    Scheduler,
)
from core.net.logins import login_for
from core.net.ydl_guard import guard_ydl
from core.utils import (
    HOST_LIMITER,
    CancelledError,
    PauseException,
    QuietLogger,
    _subprocess_creation_flags,
    clean_error_text,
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
    from yt_dlp.downloader.external import _BY_NAME, Aria2cFD

    _ARIA2_ADAPTER_AVAILABLE = True
except ImportError:
    Aria2cFD = None
    _BY_NAME = None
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
    max_workers=4,
    thread_name_prefix="mdu-helper",
)
# quick_pool is for the checks a person waits on (update and dependency checks). It is separate so twenty slow link
# extractions on helper_pool cannot make them wait 15 to 50 seconds (measured; see Changelog.md).
quick_pool = ThreadPoolExecutor(
    max_workers=2,
    thread_name_prefix="mdu-quick",
)
heavy_pool = ThreadPoolExecutor(
    max_workers=2,
    thread_name_prefix="mdu-heavy",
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
    "B": 1,
    "KB": 1000,
    "KIB": 1024,
    "MB": 1000**2,
    "MIB": 1024**2,
    "GB": 1000**3,
    "GIB": 1024**3,
    "TB": 1000**4,
    "TIB": 1024**4,
}


def parse_aria2c_progress(line: str) -> dict | None:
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
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
                **_subprocess_creation_flags(),
            )
            stderr_chunks = deque(maxlen=64)
            callback_errors = []
            callback_lock = threading.Lock()
            last_progress = None
            last_status: dict | None = None

            def consume(line: bytes) -> None:
                nonlocal last_progress
                text = line.decode("utf-8", errors="replace")
                progress = parse_aria2c_progress(text)
                if progress is None or callback_errors:
                    return
                nonlocal last_status
                status = {"status": "downloading", **progress, "info_dict": info_dict}
                last_status = status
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
                        signature = tuple(
                            progress[key]
                            for key in (
                                "downloaded_bytes",
                                "total_bytes",
                                "speed",
                                "eta",
                            )
                        )
                        if signature == last_progress:
                            return
                        if (
                            last_progress is not None
                            and progress["total_bytes"] == last_progress[1]
                            and progress["downloaded_bytes"] < last_progress[0]
                        ):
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
                    lines = re.split(rb"[\r\n]+", pending)
                    pending = lines.pop()
                    for line in lines:
                        if line:
                            on_line(line)
                if pending and on_line is not None:
                    on_line(pending)

            stdout_thread = threading.Thread(
                target=read_stream,
                args=(process.stdout, consume),
                daemon=True,
            )
            stderr_thread = threading.Thread(
                target=read_stream,
                args=(process.stderr, consume, stderr_chunks),
                daemon=True,
            )
            stdout_thread.start()
            stderr_thread.start()
            while True:
                try:
                    returncode = process.wait(timeout=1.0)
                    break
                except subprocess.TimeoutExpired:
                    # aria2c can go quiet for a long time; Pause/Cancel must still be noticed.
                    if last_status is not None and not callback_errors:
                        try:
                            with callback_lock:
                                self._hook_progress(last_status, info_dict)
                        except BaseException as error:  # noqa: BLE001
                            callback_errors.append(error)
                            try:
                                process.terminate()
                            except OSError:
                                pass
            stdout_thread.join()
            stderr_thread.join()
            for pipe in (process.stdout, process.stderr):
                if pipe is not None:
                    pipe.close()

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
        ffmpeg,
        "-y",
        "-i",
        str(video),
        "-map",
        "0:v:0",
        "-map",
        "0:a?",
        "-vf",
        f"subtitles=filename={sub_for_filter}",
        "-c:a",
        "copy",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "18",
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
                self.report_warning(f"BurnSubtitles: no subtitle at {sub.name}; skipping")
                return [], info

            ffmpeg = find_ffmpeg()
            if not ffmpeg:
                self.report_warning("BurnSubtitles: ffmpeg not found")
                return [], info

            burned = video.with_name(f"{video.stem}.burned{video.suffix}")
            cmd = burn_subtitles_command(ffmpeg, video, sub, burned)
            try:
                result = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=3600,
                    **_subprocess_creation_flags(),
                )
            except (OSError, subprocess.TimeoutExpired) as e:
                self.report_error(f"BurnSubtitles: {e}")
                try:
                    burned.unlink(missing_ok=True)  # partial output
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

    def __init__(self, fn: Callable[..., Any], *args, on_done=None, on_error=None, **kwargs) -> None:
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


def run_in_background(
    fn: Callable,
    *args,
    on_done: Callable | None = None,
    on_error: Callable[[str], None] | None = None,
    pool: ThreadPoolExecutor | None = None,
    scheduler: Scheduler | None = None,
    **kwargs,
) -> _FunctionTask:
    """Run `fn(*args, **kwargs)` on a background thread.

    When `scheduler` is supplied, `on_done` and `on_error` are
    marshalled through it (QtScheduler in the app, SynchronousScheduler
    in tests and CLI mode). Without a scheduler the callbacks fire on
    the worker thread, which is correct for callers that don't have an
    event loop to return to."""
    if scheduler is not None and on_done is not None:
        _done: Callable[..., Any] | None = lambda r: scheduler.post(on_done, r)  # noqa: E731
    else:
        _done = on_done
    if scheduler is not None and on_error is not None:
        _err: Callable[..., Any] | None = lambda e: scheduler.post(on_error, e)  # noqa: E731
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
        self.debug_message = Event()  # item_id, message
        self.progress = Event()  # item_id, pct, title, status, speed, eta
        self.progress_detail = Event()  # item_id, downloaded, total, frag_i, frag_n
        self.metrics = Event()  # item_id, metrics_dict
        self.postprocessor_progress = Event()  # item_id, pp_hook_dict
        self.file_ready = Event()  # item_id, filename
        self.finished = Event()  # item_id, ok, err, canceled, duration
        self.paused = Event()  # item_id


class _SavedFilesReporter(PostProcessor):
    """F34: for a subtitles-only or thumbnail-only job yt-dlp never reports a finished media file, so this
    notes where the files it writes will end up (its move list). The worker reports the ones that really
    exist once the job is over."""

    def __init__(self) -> None:
        super().__init__(None)
        self.paths: list[str] = []

    def run(self, information):
        for final in dict(information.get("__files_to_move") or {}).values():
            if final and final not in self.paths:
                self.paths.append(final)
        return [], information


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
        "thumbnail",
        "embed",
        "cover",
        "attached_pic",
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
            self._item_id,
            f"yt-dlp: {text.strip()[:300]}",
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

    def __init__(
        self, getter: Callable[[], int | None], initial: int | None = None, clock: Callable[[], float] = time.monotonic
    ):
        self._getter, self._clock = getter, clock
        self.limit: int | None = int(initial) if initial else None
        self._last_check = clock()
        self._bucket: tuple[float, int] | None = None  # (time, bytes) when the lowered limit began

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

    def __init__(
        self,
        item_id: str,
        url: str,
        options: dict,
        cancel_event: threading.Event,
        pause_flag_getter: Callable[[], bool],
    ):
        self.item_id = item_id
        self.url = url
        self.options = dict(options)
        self.cancel_event = cancel_event
        self.pause_flag_getter = pause_flag_getter
        self.signals = DownloadSignals()
        self._last_progress_update = 0.0
        self._progress_throttle_seconds = 0.2
        self._download_started_at: float | None = None
        self._peak_speed = 0.0
        # Set by the queue manager: asks for the speed limit that applies right now (see LiveSpeedFollower).
        self.speed_limit_getter: Callable[[], int | None] | None = None
        self._ydl: Any = None
        self._follower: LiveSpeedFollower | None = None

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

    _started_bytes = False

    def _progress_hook(self, d: dict) -> None:
        status = d.get("status")
        if status == "downloading":
            self._started_bytes = True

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
            self.signals.metrics.emit(
                self.item_id,
                {
                    "average_speed": downloaded / elapsed if elapsed > 0 and downloaded else None,
                    "peak_speed": self._peak_speed or None,
                    "downloaded_time": elapsed,
                    "connection_count": d.get("connection_count"),
                },
            )
            self.signals.progress_detail.emit(
                self.item_id,
                downloaded,
                total,
                d.get("fragment_index"),
                d.get("fragment_count"),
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

    def _download_from_cache_or_site(self) -> None:
        """Download, starting from what the link check just learned when that is still good. Any trouble before
        the first byte falls back to the usual route, which looks the link up again."""
        from core.net import info_cache

        info = info_cache.take(self.url, self.options)
        if info is not None:
            self._started_bytes = False
            try:
                self._ydl.process_ie_result(info, download=True)
                return
            except (PauseException, CancelledError):
                raise
            except Exception:  # noqa: BLE001 - an expired address or a changed page: ask the site again
                if self._started_bytes or self.cancel_event.is_set():
                    raise
                self._ydl = guard_ydl(yt_dlp.YoutubeDL(self._ydl.params), self.url)
        self._ydl.download([self.url])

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
            self.item_id,
            self.signals.debug_message,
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
                    options["username"], options["password"] = saved  # for sites whose extractor logs in
                self._ydl = guard_ydl(yt_dlp.YoutubeDL(options), self.url)
                reporter = None
                if options.get("skip_download"):
                    reporter = _SavedFilesReporter()
                    self._ydl.add_post_processor(reporter, when="before_dl")
                self._download_from_cache_or_site()
                for written in reporter.paths if reporter else ():
                    if os.path.isfile(written):
                        self.signals.file_ready.emit(self.item_id, written)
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
                self.item_id,
                False,
                "Canceled by user",
                True,
                duration,
            )
        except Exception as e:  # noqa: BLE001
            msg = clean_error_text(str(e))
            canceled = "canceled by user" in msg.lower()
            duration = time.time() - start_time
            self.signals.finished.emit(
                self.item_id,
                False,
                msg,
                canceled,
                duration,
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
                    self.item_id,
                    False,
                    "Canceled by user",
                    True,
                    duration,
                )
            elif self.pause_flag_getter():
                self.signals.paused.emit(self.item_id)
            else:
                self.signals.finished.emit(
                    self.item_id,
                    True,
                    "",
                    False,
                    duration,
                )
