"""
Qt-based background work primitives.

QObject signals emitted from a worker thread are automatically queued
onto the thread that owns the receiving QObject (the GUI thread) - so
"signal emitted in a worker -> slot runs on GUI thread" needs no manual
re-dispatch.

QRunnable + QThreadPool (rather than one QThread per job) suits both
one-shot helper jobs (link/dependency/update checks) and downloads,
whose own concurrency limit is still enforced explicitly by
DownloadManager (queue_manager.py) so pausing/priority/scheduling can
intervene.
"""

import threading
import time
import math
import re
import subprocess
from collections import deque
from typing import Callable, Optional

from PySide6.QtCore import QObject, QRunnable, Signal, QThreadPool

import yt_dlp
# L19: _BY_NAME is a private yt-dlp symbol with no stability guarantee.
# Before this guard, a future yt-dlp release that renamed or removed
# it made the import fail at module load — the whole app refused to
# start, with a traceback pointing at this line. Now the import is
# best-effort: if it fails, aria2c downloads still work (using yt-dlp's
# stock Aria2cFD), only the per-byte aria2c progress adapter is
# unavailable. Aria2cProgressFD becomes None so callers can skip the
# install step.
try:
    from yt_dlp.downloader.external import Aria2cFD, _BY_NAME
    _ARIA2_ADAPTER_AVAILABLE = True
except ImportError:
    Aria2cFD = None  # type: ignore[assignment,misc]
    _BY_NAME = None  # type: ignore[assignment]
    _ARIA2_ADAPTER_AVAILABLE = False

from utils import (
    CancelledError, PauseException, QuietLogger, clean_error_text,
    _subprocess_creation_flags,
)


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
# The PP is registered in yt-dlp's private _BY_NAME dict the same way
# Aria2cProgressFD is - guarded by the same _ARIA2_ADAPTER_AVAILABLE
# sentinel for future yt-dlp versions that might rename the dict.

_burn_subtitles_lock = threading.Lock()
_burn_subtitles_installed = False


def _install_burn_subtitles_pp() -> None:
    """Register the BurnSubtitles postprocessor with yt-dlp.

    yt-dlp resolves postprocessor `key` values through
    ``yt_dlp.postprocessor.postprocessors.value``, not through
    ``downloader.external._BY_NAME``. It also appends "PP" to the
    key when looking up the class (``{"key": "BurnSubtitles"}`` ->
    ``value["BurnSubtitlesPP"]``), so the registry key must include
    the suffix. Registering in `_BY_NAME` put the class in the wrong
    table entirely; the download failed at YoutubeDL construction
    time with KeyError: 'BurnSubtitlesPP'.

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

    from utils import find_ffmpeg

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
            # ffmpeg's filter parser treats ":" as an option separator
            # and backslashes as escapes; forward slashes are safe on
            # Windows too, so normalize and escape colons.
            sub_for_filter = str(sub).replace("\\", "/").replace(":", "\\:")
            cmd = [
                ffmpeg, "-y", "-i", str(video),
                "-vf", f"subtitles='{sub_for_filter}'",
                "-c:a", "copy", "-c:v", "libx264",
                "-preset", "fast", "-crf", "18",
                str(burned),
            ]
            try:
                result = subprocess.run(
                    cmd, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=3600,
                    **_subprocess_creation_flags(),
                )
            except (OSError, subprocess.TimeoutExpired) as e:
                self.report_error(f"BurnSubtitles: {e}")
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

class _FunctionSignals(QObject):
    finished = Signal(object)   # emits the function's return value
    failed = Signal(str)        # emits str(exception) if the function raised


class FunctionRunnable(QRunnable):
    """Runs `fn(*args, **kwargs)` on a worker thread; emits `finished`
    with the result, or `failed` with the error text, back on the GUI
    thread. Use for link checks, dependency checks, update checks."""

    def __init__(self, fn: Callable, *args, **kwargs):
        super().__init__()
        self.setAutoDelete(True)
        self._fn = fn
        self._args = args
        self._kwargs = kwargs
        self.signals = _FunctionSignals()

    def run(self):
        try:
            result = self._fn(*self._args, **self._kwargs)
        except Exception as e:  # noqa: BLE001 - surface any failure to the UI
            self._safe_emit(self.signals.failed, clean_error_text(str(e)) or repr(e))
            return
        self._safe_emit(self.signals.finished, result)

    @staticmethod
    def _safe_emit(signal, *args) -> None:
        """A job can finish on its worker thread while the app is
        shutting down; if the GUI thread already tore down the
        receiving QObject, PySide raises RuntimeError on emit() - a
        normal shutdown race, not worth crashing the worker over."""
        try:
            signal.emit(*args)
        except RuntimeError:
            pass


# Shared pool for short-lived helper jobs (link checks, dependency checks,
# update checks). Downloads get their own pool in DownloadManager so a
# burst of link-checks can never starve/queue behind active downloads.
helper_pool = QThreadPool.globalInstance()

# M27.4: dedicated pool for long-running subprocess work (post-download
# verification, media probe, metadata writes, duplicate-file scanning,
# post-download command). Without this, a burst of link checks could
# queue behind (or starve) a verification that's needed to unblock a
# finished download. Two workers is a deliberate cap: verification
# spawns ffmpeg/ffprobe subprocesses, and running more than a couple at
# once pegs the CPU without improving throughput.
heavy_pool = QThreadPool()
heavy_pool.setMaxThreadCount(2)

# QThreadPool owns the QRunnable's C++ object (autoDelete), but nothing
# else keeps the Python wrapper (or its `.signals` QObject) alive
# between run() finishing and its queued signal actually being
# delivered on the GUI thread - without a reference it can be (and
# reliably is) garbage-collected in that window, silently dropping the
# signal. This set keeps every in-flight job alive until its signal fires.
_inflight_jobs: set = set()


def run_in_background(fn: Callable, *args, on_done: Optional[Callable] = None,
                       on_error: Optional[Callable[[str], None]] = None,
                       pool: Optional[QThreadPool] = None,
                       **kwargs) -> FunctionRunnable:
    """Convenience wrapper: fire-and-forget a function on a worker pool,
    wiring up on_done/on_error slots. Returns the runnable in case the
    caller wants to keep a reference (not required for it to run - see
    _inflight_jobs above for why one isn't required).

    `pool` selects the destination QThreadPool. Defaults to
    helper_pool (fast jobs: link checks, dependency checks). Pass
    heavy_pool for slow subprocess work (verification, probe,
    metadata writes) so it can't be starved by a link-check burst."""
    job = FunctionRunnable(fn, *args, **kwargs)
    _inflight_jobs.add(job)

    def _release(*_a):
        _inflight_jobs.discard(job)

    if on_done is not None:
        job.signals.finished.connect(on_done)
    if on_error is not None:
        job.signals.failed.connect(on_error)
    job.signals.finished.connect(_release)
    job.signals.failed.connect(_release)
    (pool or helper_pool).start(job)
    return job


# ---------------------------------------------------------------------------
# Download worker
# ---------------------------------------------------------------------------

class DownloadSignals(QObject):
    """Signals for a single queue item's download lifecycle. All of
    these are safe to connect directly to widget slots - Qt marshals
    the call onto the GUI thread automatically since the receiving
    QObject (e.g. the main window) lives there."""

    # Phase 7: raw yt-dlp log lines worth surfacing to the Developer
    # console (currently just thumbnail/embed warnings — see
    # _ThumbnailAwareLogger).
    debug_message = Signal(str, str)
    # item_id, message

    progress = Signal(str, float, object, object, object, object)
    # item_id, percentage, title_or_None, status_text_or_None, speed_or_None, eta_or_None

    progress_detail = Signal(str, object, object, object, object)
    # item_id, downloaded_bytes, total_bytes_or_None, fragment_index_or_None, fragment_count_or_None.
    # Emitted just *before* `progress` on each tick so that the single
    # item_changed refresh `progress` triggers already sees these values.

    metrics = Signal(str, dict)
    # item_id, average/peak speed, elapsed time, and optional connection count.

    postprocessor_progress = Signal(str, dict)
    # item_id, yt-dlp postprocessor hook dict (used to learn the final file path)

    file_ready = Signal(str, str)
    # item_id, final filename from the terminal download progress event

    finished = Signal(str, bool, str, bool, float)
    # item_id, success, error_message, canceled, duration_seconds

    paused = Signal(str)
    # item_id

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

    Takes the debug_message signal directly rather than a callable, so
    the class owns its own emit and its own shutdown-race guard. The
    previous version took a callable and called it with (item_id,
    message), which didn't match _safe_emit's (signal, *args) shape —
    that's what produced "'str' object has no attribute 'emit'".
    """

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
        # Same shutdown-race guard as DownloadWorker._safe_emit: if the
        # receiving QObject has already been torn down by the GUI
        # thread, PySide raises RuntimeError on emit(); that's a normal
        # shutdown race, not worth crashing the worker over.
        try:
            self._debug_signal.emit(
                self._item_id, f"yt-dlp: {text.strip()[:300]}",
            )
        except RuntimeError:
            pass

    def warning(self, msg):
        self._maybe_forward(msg)

    def error(self, msg):
        self._maybe_forward(msg)

class DownloadWorker(QRunnable):
    """One yt-dlp download job. Reports back via Qt signals.

    cancel_event / pause_flag are plain threading primitives (not Qt)
    because yt-dlp's progress_hooks callback runs on this worker thread
    with no knowledge of Qt - raising an exception when a flag is set
    is the cheapest way to ask it to stop.
    """

    def __init__(self, item_id: str, url: str, options: dict,
                 cancel_event: threading.Event, pause_flag_getter: Callable[[], bool]):
        super().__init__()
        self.setAutoDelete(True)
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

    @staticmethod
    def _safe_emit(signal, *args) -> None:
        """See FunctionRunnable._safe_emit - same shutdown-race guard,
        needed here too since a download's progress hook can still fire
        from inside yt-dlp when the app closes."""
        try:
            signal.emit(*args)
        except RuntimeError:
            pass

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
            self._safe_emit(self.signals.metrics, self.item_id, {
                "average_speed": downloaded / elapsed if elapsed > 0 and downloaded else None,
                "peak_speed": self._peak_speed or None,
                "downloaded_time": elapsed,
                "connection_count": d.get("connection_count"),
            })
            self._safe_emit(
                self.signals.progress_detail, self.item_id, downloaded, total,
                d.get("fragment_index"), d.get("fragment_count"),
            )
            self._safe_emit(self.signals.progress, self.item_id, percentage, title, None, speed, eta)
        elif d["status"] == "finished":
            info = d.get("info_dict") or {}
            filename = d.get("filename") or info.get("filepath") or info.get("_filename")
            if filename:
                self._safe_emit(self.signals.file_ready, self.item_id, filename)
            # ("processing", None) is a marker, not baked English text -
            # queue_widget._status_display() renders it in whatever
            # language is active.
            self._safe_emit(self.signals.progress, self.item_id, 100, None, ("processing", None), None, None)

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
        self._safe_emit(self.signals.postprocessor_progress, self.item_id, d)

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
            yt_dlp.YoutubeDL(options).download([self.url])
        except PauseException:
            self._safe_emit(self.signals.paused, self.item_id)
        except CancelledError:
            duration = time.time() - start_time
            self._safe_emit(self.signals.finished, self.item_id, False, "Canceled by user", True, duration)
        except Exception as e:  # noqa: BLE001
            msg = clean_error_text(str(e))
            canceled = "canceled by user" in msg.lower()
            duration = time.time() - start_time
            self._safe_emit(self.signals.finished, self.item_id, False, msg, canceled, duration)
        else:
            duration = time.time() - start_time
            # M10: a cancel (or pause) request can arrive between the
            # last progress-hook check and download() returning. The
            # pipeline ran to completion anyway, but the user asked to
            # stop it, so honour that intent. The file path emitted via
            # file_ready is kept so the completed file is still
            # discoverable in the queue state.
            if self.cancel_event.is_set():
                self._safe_emit(
                    self.signals.finished, self.item_id, False,
                    "Canceled by user", True, duration,
                )
            elif self.pause_flag_getter():
                self._safe_emit(self.signals.paused, self.item_id)
            else:
                self._safe_emit(self.signals.finished, self.item_id, True, "", False, duration)