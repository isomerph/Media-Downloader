"""Queue Manager: queue_manager, group_tracker, download_job, job_files, output_paths.

Merged from separate modules; each section keeps its original name in the banner."""

from __future__ import annotations
import copy
import glob
import itertools
import json
import math
import os
import re
import shutil
import threading
import time
import yt_dlp
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, MutableSet, Optional, Set, Tuple
from urllib.parse import urlparse
from core.utils import DIRECT, classify_url, direct_filename
from core.base import (
    _history_safe_options,
    _scrub_download_settings,
    clear_queue_state,
    ERROR_CATEGORIES,
    Event,
    DEFAULT_QUEUE,
    load_queue_settings,
    load_queue_state,
    normalize_queue_name,
    normalize_queue_settings,
    save_queue_settings,
    MAX_CONCURRENT_DOWNLOADS_CAP,
    MIN_FREE_DISK_BYTES,
    OneShotTimer,
    PeriodicTimer,
    PRIORITY_RANK,
    RETRY_BACKOFF_BASE_SECONDS,
    RETRY_CATEGORY_KEYS,
    save_queue_state,
    Scheduler,
    SynchronousScheduler,
    tr,
)
from core.services import DIRECT_KIND, DirectWorker, DownloadWorker, heavy_pool, run_in_background
from core.utils import categorize_error, sanitize_filename


# ============================================================================
# queue_manager - Queue engine (no UI): item/group lifecycle, scheduling, concurrency
# ============================================================================

# Strict 24-hour HH:MM. Used both by the runtime "is it time yet?" check
# and by the public is_valid_schedule_time() that settings validation /
# the scheduled-start line edit's editingFinished handler call. Kept
# deliberately stricter than datetime.strptime("%H:%M") - strptime
# accepts "2:30", "2:3", etc., which would let a half-typed value be
# treated as a real schedule.
_SCHEDULE_TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")

# Item 42: recurring schedules. The scheduled-start field now accepts
# "HH:MM" (one-shot, unchanged) or "HH:MM <recurrence>" where
# <recurrence> is one of:
#   daily / all          every day
#   weekdays             Mon-Fri
#   weekend              Sat-Sun
#   mon,tue,...          explicit 3-letter day names (case-insensitive)
# The pin stays an absolute datetime - "next fire" - but for a
# recurring rule it is *re-armed* after each fire (see
# _maybe_rearm_schedule) rather than staying permanently satisfied.
_WEEKDAY_NAMES = {
    "mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6,
}


def queue_window_open(spec: dict, now: Optional[datetime] = None) -> bool:
    """Is this named queue allowed to start downloads at ``now``? (Paused is checked by the caller.)

    With no start or end the queue is always open. A start after the end means the window crosses midnight;
    the listed days are the days the window *starts* on.
    """
    start, end = spec.get("start") or "", spec.get("end") or ""
    if not start and not end:
        return True
    now = now or datetime.now()
    minutes = now.hour * 60 + now.minute
    try:
        begin = int(start[:2]) * 60 + int(start[3:]) if start else 0
        finish = int(end[:2]) * 60 + int(end[3:]) if end else 24 * 60
    except (TypeError, ValueError):
        return True     # an unreadable window must not block the queue forever
    days_spec = spec.get("days") or "daily"
    if days_spec in ("daily", "all"):
        days = set(range(7))
    elif days_spec == "weekdays":
        days = {0, 1, 2, 3, 4}
    elif days_spec == "weekend":
        days = {5, 6}
    else:
        days = {_WEEKDAY_NAMES[d] for d in days_spec.split(",") if d in _WEEKDAY_NAMES}
    today, yesterday = now.weekday(), (now.weekday() - 1) % 7
    if begin < finish:
        return today in days and begin <= minutes < finish
    if begin == finish:
        return today in days                    # a window as long as the day
    return (today in days and minutes >= begin) or (yesterday in days and minutes < finish)


def _parse_schedule(raw: str) -> "Tuple[Optional[Tuple[int, int]], Optional[Set[int]], str]":
    """Parse a scheduled-start string.

    Returns (time, weekdays, normalized):
      * (time, None, "HH:MM")     for a one-shot rule
      * (time, {0..6}, "HH:MM x") for a recurring rule
      * (None, None, raw)         for invalid or empty input

    `time` is (hour, minute); `weekdays` is a set of Python weekday
    indices (Mon=0 .. Sun=6), or None for one-shot. `normalized` is a
    canonical form of the input, or the input unchanged when invalid.
    """
    text = (raw or "").strip()
    if not text:
        return None, None, ""
    parts = text.split()
    if not parts or not _SCHEDULE_TIME_RE.match(parts[0]):
        return None, None, text
    hh = int(parts[0][:2])
    mm = int(parts[0][3:])
    if len(parts) == 1:
        return (hh, mm), None, text
    if len(parts) != 2:
        return None, None, text
    spec = parts[1].lower()
    if spec in ("daily", "all"):
        weekdays = set(range(7))
    elif spec == "weekdays":
        weekdays = {0, 1, 2, 3, 4}
    elif spec == "weekend":
        weekdays = {5, 6}
    else:
        weekdays = set()
        for name in spec.split(","):
            if name not in _WEEKDAY_NAMES:
                return None, None, text
            weekdays.add(_WEEKDAY_NAMES[name])
        if not weekdays:
            return None, None, text
    return (hh, mm), weekdays, f"{parts[0]} {spec}"


def _compute_next_fire(hh: int, mm: int,
                       weekdays: Optional[Set[int]],
                       after: Optional[datetime] = None) -> datetime:
    """Next datetime strictly after `after` (default: now) that
    matches `hh:mm` and (if weekdays is not None) falls on one of those
    weekday indices.

    For weekdays=None this is "today at hh:mm if still upcoming, else
    tomorrow" - the original one-shot behaviour. For a weekday set it
    walks forward day by day, stopping on the first matching weekday
    whose hh:mm is still in the future. A full week guarantees a hit;
    the final `+ timedelta(days=7)` return is unreachable in practice
    but keeps the function total."""
    now = after or datetime.now()
    base = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if weekdays is None:
        if base <= now:
            base += timedelta(days=1)
        return base
    for delta in range(8):
        candidate = base + timedelta(days=delta)
        if candidate > now and candidate.weekday() in weekdays:
            return candidate
    return base + timedelta(days=7)
# M7: how long a deferred item can sit before _try_start_next is woken
# again to retry it. "Deferred" means the item couldn't be started in
# this pass because its domain was at the per-site concurrency limit
# or its folder was below the free-space floor. Either condition can
# clear without any event firing (the competing download from the
# same domain finishes, or the user frees disk space), so a timer
# guarantees a retry instead of relying on a wake-up that might never
# come.
_WAKE_INTERVAL_MS = 30_000

def _verify_downloaded_media(path: str, abort_event=None) -> dict:
    """Runs on the helper pool. `abort_event` (optional threading.Event)
    lets the verification subprocess be killed mid-decode - see
    media_tools.verify_media_file's docstring."""
    from core.media import verify_media_file
    return verify_media_file(path, abort_event=abort_event)

def _container_label(item: dict) -> str:
    """A short container label for stats and history - "MP4", "MKV",
    "M4A", etc.

    The item's format_info is yt-dlp's full format string
    ("137+140 - 1920x1080 (1080p)"), which is useful on the queue card
    but useless as a stats grouping key: every download ended up its
    own bar in "Top formats", and the chart was unreadable past about
    five rows.

    The file extension is the authoritative answer for a successful
    download - yt-dlp reports the actual output path after merging,
    remuxing, and conversion. Failures have no file_path, so we fall
    back to whatever the container option said, then to "Unknown"."""
    path = item.get("file_path") or ""
    ext = Path(path).suffix.lstrip(".").upper()
    if ext:
        return ext
    merge = (item.get("options") or {}).get("merge_output_format")
    if isinstance(merge, str) and merge.strip():
        return merge.strip().upper()
    return "Unknown"

def _normalized_domain(url: str) -> str:
    """Domain for per-site concurrency limits. Empty string for a URL
    whose host can't be parsed, which is treated as its own bucket by
    the caller - two unparseable URLs shouldn't be forced to share a
    slot, since we have no way to know whether they're the same site."""
    try:
        host = (urlparse(url).hostname or "").lower().rstrip(".")
    except (ValueError, AttributeError):
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


def _requested_video_format_id(selector: str) -> Optional[str]:
    """Item 6: extract the specific video format_id the user asked for
    from a yt-dlp format selector, if any.

    Returns None for generic selectors (best, bestvideo, worst, etc.)
    or for selectors whose video side is just a filter - those don't
    specify a *specific* format, so a mismatch against what yt-dlp
    actually picked isn't meaningful.

    Examples:

        "137+bestaudio/best"         -> "137"
        "137"                        -> "137"
        "137/best"                   -> "137"
        "bestvideo+bestaudio/best"   -> None
        "bestvideo[height<=1080]+bestaudio/best" -> None
        "137[height=1080]+bestaudio" -> "137"
    """
    if not selector:
        return None
    # Video side is the leftmost token before "+" or "/".
    video_side = re.split(r"[+/]", selector, maxsplit=1)[0].strip()
    # Strip bracket filters to expose the underlying format spec.
    video_side = re.sub(r"\[.*?\]", "", video_side).strip()
    if not video_side:
        return None
    generic = {
        "best", "bestvideo", "bestaudio", "worst", "worstvideo",
        "worstaudio", "bestvideo*", "bestaudio*", "worstvideo*",
        "worstaudio*",
    }
    if video_side.lower() in generic:
        return None
    return video_side

# R-Private: redaction helper for log lines that would otherwise leak
# a private item's title or file path into the on-disk log file (which
# is on the user's home directory, may be world-readable on systems
# where $HOME is traversable, and is never cleared by private mode).
# Private mode's contract is "no trace"; the log is a trace. The log
# line still fires - it's useful for diagnosing failures - but the
# identifying payload is replaced.
def _log_safe(item: Optional[dict], value: str) -> str:
    """Return `value` for public items, "<private>" for private ones.
    For None or an empty dict, returns `value` unchanged (defensive
    call sites where the item may already have been popped)."""
    if item and item.get("private"):
        return "<private>"
    return value or ""

class QueueManager :
    #: Default retry policy. ``__init__`` copies this into
    #: ``self.retry_policy``, so the class attribute is never mutated
    #: by running code — but tests and documentation can read it
    #: without constructing a full manager, which pulls in QTimers
    #: that need a QApplication to start.
    DEFAULT_RETRY_POLICY: Dict[str, Any] = {
        "max_retries": 3, "retry_network": True, "retry_http": True,
        "retry_timeout": True, "retry_extraction": True, "retry_fragments": True,
        "retry_postprocessing": False, "retry_stalled": True,
        "retry_delay_seconds": 5,
        "retry_delay_schedule": "", "resume_partial_downloads": True,
    }

    def __init__(self, scheduler: Optional[Scheduler] = None):
        super().__init__()
        self.scheduler: Scheduler = scheduler or SynchronousScheduler()

        # Public events (previously Qt Signals).
        self.item_added = Event()
        self.item_changed = Event()
        self.item_removed = Event()
        self.group_added = Event()
        self.group_changed = Event()
        self.group_removed = Event()
        self.queue_reordered = Event()
        self.log = Event()
        self.summary_changed = Event()
        self.overall_progress_changed = Event()
        self.queue_paused_changed = Event()
        self.notify = Event()
        self.queue_complete = Event()
        self.webhook_event = Event()
        self.storage_warning = Event()
        self.duplicate_skipped = Event()      # (url, reason): enqueue refused a repeat under the "skip" policy
        self.history_entry = Event()
        # (old_path, new_path): a post-download rule moved or converted a
        # finished file, so history entries pointing at the old path should follow.
        self.file_relocated = Event()
        self._rules_abort = threading.Event()

        # Shutdown coordination.
        self._inflight_done_cond = threading.Condition()

        self.queue_items: Dict[str, Dict[str, Any]] = {}
        self.pending_ids: Deque[str] = deque()
        self.active_count = 0
        self.active_by_domain: Dict[str, int] = {}
        self.cancel_events: Dict[str, threading.Event] = {}
        self.pause_flags: Dict[str, bool] = {}
        self._id_counter = itertools.count(1)
        self._reserved_titles: Dict[str, Set[str]] = {}
        self._groups = GroupTracker(self.queue_items, self.cancel_item, self.remove_item)

        self.max_concurrent = 2
        self.max_concurrent_per_domain = 2
        self.queue_settings: Dict[str, dict] = {}     # named queues: limit, pause switch and weekly window
        self.scheduled_start = ""  # "HH:MM" or ""
        # Absolute datetime at which the schedule should fire, or None
        # when no schedule is armed. Computed by set_scheduled_start()
        # and restore_schedule_target() from the wall-clock at the
        # moment the value was set, then fixed until the value changes.
        # This is what makes "22:00" set at 09:00 stay blocked at 09:00
        # - a purely time-of-day comparison ("now.time() >= 22:00", or
        # the previous 12-hour lookback window) can't tell the
        # difference between "yesterday's 22:00" and "tonight's 22:00".
        self._schedule_target: Optional[datetime] = None
        # Global "hold the whole queue" flag, set by pause_all() and
        # cleared by resume_all(). While True, _try_start_next() refuses
        # to pull anything off pending_ids, so pausing the last active
        # download can't silently start a queued one in the slot it just
        # freed. Individual pause_item()/resume_item() deliberately do
        # NOT touch this flag - pausing one row is not the same as
        # pausing the queue, and the scheduler is still free to fill
        # that row's slot from the queue.
        self.queue_paused = False
        self._schedule_blocked = False
        self._queue_had_work = False
        # Item 42: parsed form of the current schedule, kept alongside
        # `scheduled_start` so the re-arm path can recompute the next
        # fire without re-parsing. None when no recurring rule is set
        # (one-shot, blank, or invalid).
        self._schedule_time: Optional[Tuple[int, int]] = None
        self._schedule_weekdays: Optional[Set[int]] = None
        # Item 43: independent from `queue_paused`. Set by main.py when
        # the OS reports a metered connection and the user opted into
        # pausing on metered. `resume_all` clears it because the user
        # clicking "Resume All" is an explicit override.
        self.metered_hold = False
        self.battery_hold = False
        # H17: set True by shutdown() before it cancels any active
        # worker. _complete_download reads it to record an in-flight
        # cancel as "Paused" (resumable on next launch) instead of
        # "Canceled" (deliberately not persisted, see
        # persistence.save_queue_state) - without this, closing the app
        # mid-download would silently drop the item even though the
        # .part file is still on disk.
        self._shutting_down = False
        # Dedup caches for the malformed-scheduled-time warning: the log
        # line fires once per distinct bad value (so a per-keystroke
        # set_scheduled_start doesn't spam), and the user-facing
        # notification fires once per distinct bad value that is
        # actually holding queued work back (see _try_start_next).
        self._last_invalid_schedule: Optional[str] = None
        self._last_invalid_schedule_notified: Optional[str] = None
        self.max_retries = 3
        # Copy the class-level default so per-instance mutations don't
        # leak across managers. The class attribute itself stays the
        # canonical "what the app ships with", which is what
        # test_utils.py reads (avoiding a QueueManager construction in
        # a file that has no QApplication).
        self.retry_policy = dict(self.DEFAULT_RETRY_POLICY)
        # Automatic verification rules (see media_tools.should_auto_verify).
        # When set, the provider is called at completion time so the rules
        # always reflect the user's current settings; verification_rules is
        # the fallback (and what headless/test use gets).
        self.verification_rules = {"enabled": True, "max_size_mb": 0, "scope": "All media"}
        self.verification_rules_provider = None
        # Virus scan of finished downloads (core/scanner.py). Same pattern: a provider reads the live settings.
        self.scan_rules = {"mode": "Risky files", "delete": False}
        self.scan_rules_provider: Optional[Callable[[], Any]] = None
        # Guards shared by every kind of download.
        self.min_free_bytes = MIN_FREE_DISK_BYTES      # reserve; 0 turns the disk check off
        self.duplicate_policy = "allow"                # "skip" refuses a repeat (the window asks the user instead)
        self.history_cache_seconds = 5.0               # how long the duplicate check reuses one read of the history
        self._history_cache: Optional[Tuple[Any, float, List[Any]]] = None
        self.history_provider: Optional[Callable[[], Any]] = None                   # () -> list of history entries, for the duplicate check
        self.guard_settings_provider = None            # () -> {"min_free_space_mb", "duplicate_action"}; the window supplies live settings
        self.site_rules_provider = None                # () -> list of site rules; None reads the saved file
        # M27.2: optional zero-arg callable returning the user's
        # configured post-download shell command (or ""). Consulted
        # after each successful download so a config-file edit takes
        # effect on the next completion without restart. Provider is
        # the only sane way to reach settings from QueueManager, which
        # is Qt-only and doesn't own the settings dict.
        self.post_download_command_provider = None
        self.post_download_rules_provider = None
        # Optional callable returning the user's current speed limit in
        # bytes/s (or None for "unlimited"). Consulted at _start_worker
        # time rather than at enqueue time, so a limit change made
        # while an item is queued is honoured when that item actually
        # starts. See set_speed_limit_provider for why this can't also
        # affect an already-running download.
        self.speed_limit_provider = None
        self.proxy_pool = None        # a ProxyPool when the proxy box holds several proxies
        self._live_limits: Dict[str, Optional[int]] = {}
        # Item 8: stalled-download detection.
        # stall_timeout_provider is the preferred way to read the
        # user's configured timeout - it's consulted on every tick, so
        # changing the setting takes effect within 30 s with no restart.
        # The stored attribute is only a fallback for headless tests
        # and for the brief window before main.py wires the provider.
        self.stall_timeout_provider = None
        self.stall_timeout_seconds = 90
        # #17: per-site request delay provider. Set by main.py to a
        # callable returning (min_ms, max_ms) for a URL.
        self.request_delay_provider = None
        self._disk_warn_at = 0.0
        # Mirrors the Tk app's two notification settings: by default a
        # popup fires per completed download; if notify_only_when_all_done
        # is turned on instead, only one popup fires once the whole queue
        # drains. Neither the original nor this port expose a UI toggle
        # for these (they're settings-file-only), but the *logic* still
        # has to respect them - see _on_finished.
        self.notify_on_complete = True
        self.notify_only_when_all_done = False

        self._schedule_timer = PeriodicTimer(
            15.0, self._try_start_next, self.scheduler,
        )
        self._wake_timer = OneShotTimer(
            _WAKE_INTERVAL_MS / 1000.0, self._try_start_next, self.scheduler,
        )
        self._stall_timer = PeriodicTimer(
            30.0, self._check_for_stalls, self.scheduler,
        )
        self._stall_timer.start()

        # Keep worker objects alive until their signals fire (see
        # workers.py's _inflight_jobs for why this is necessary).
        self._inflight_workers: Dict[str, DownloadWorker] = {}
        # Domain recorded at worker-start time, kept until the worker
        # reports finished/paused. _on_finished/_on_paused decrement
        # active_by_domain using THIS, not the queue_items entry: the
        # entry can be gone (see remove_item's deferred-removal path)
        # and relying on it would leak the per-domain slot forever,
        # silently stalling every future download from that site.
        self._inflight_domains: Dict[str, str] = {}
        # Verification abort events, keyed by item_id, alive only while
        # the item's status is "Verifying". Set by cancel_item /
        # pause_item / remove_item / shutdown so the running ffmpeg
        # decode terminates within ~250ms. See _on_verified for how the
        # result is routed back into the item's terminal state.
        self._verification_aborts: Dict[str, threading.Event] = {}
        # M9: single-shot QTimers for pending auto-retries, keyed by
        # item_id. Replaces the previous QTimer.singleShot call, whose
        # handle we couldn't keep - so cancel_item / remove_item had no
        # way to stop an in-flight retry. A "Failed" item with an
        # entry here is not a terminal state; it's a scheduled one, and
        # Cancel must be able to reach it.
        self._retry_timers: Dict[str, OneShotTimer] = {}
    # ==================================================================
    # Configuration
    # ==================================================================

    def set_max_concurrent(self, value: int) -> None:
        self.max_concurrent = max(1, min(MAX_CONCURRENT_DOWNLOADS_CAP, value))
        self._try_start_next()

    # --- named queues ---------------------------------------------------------------------------
    def queue_names(self) -> List[str]:
        names = {DEFAULT_QUEUE, *self.queue_settings}
        names.update(item.get("queue", DEFAULT_QUEUE) for item in self.queue_items.values())
        return sorted(names, key=lambda n: (n != DEFAULT_QUEUE, n.lower()))

    def load_queue_settings(self) -> None:
        self.queue_settings = load_queue_settings()

    def set_queue_settings(self, settings: dict) -> None:
        """Replace every named queue's rules (limit, pause switch, weekly window) and save them."""
        self.queue_settings = normalize_queue_settings(settings)
        save_queue_settings(self.queue_settings)
        self._try_start_next()

    def set_item_queue(self, item_id: str, name: str) -> bool:
        item = self.queue_items.get(item_id)
        if not item or item["status"] not in ("Queued", "Paused"):
            return False
        item["queue"] = normalize_queue_name(name)
        self.item_changed.emit(item_id)
        self._try_start_next()
        return True

    def queue_summary(self) -> List[dict]:
        """One row per queue: name, settings, how many items are waiting and downloading, and whether it may start now."""
        rows = []
        for name in self.queue_names():
            spec = self.queue_settings.get(name, {})
            items = [i for i in self.queue_items.values() if i.get("queue", DEFAULT_QUEUE) == name]
            rows.append({
                "name": name, "settings": dict(spec),
                "queued": sum(1 for i in items if i["status"] == "Queued"),
                "downloading": sum(1 for i in items if i["status"] == "Downloading"),
                "open": self._queue_may_start(name, {}),
            })
        return rows

    def _queue_may_start(self, name: str, running: Dict[str, int]) -> bool:
        spec = self.queue_settings.get(name)
        if not spec:
            return True
        if spec.get("paused") or not queue_window_open(spec):
            return False
        try:
            limit = int(spec.get("max_concurrent") or 0)
        except (TypeError, ValueError, OverflowError):
            limit = 0
        return not limit or running.get(name, 0) < limit

    def set_max_concurrent_per_domain(self, value: int) -> None:
        self.max_concurrent_per_domain = max(1, value)
        self._try_start_next()

    def set_post_download_command_provider(self, provider) -> None:
        """Register a zero-argument callable returning the user's
        configured post-download command string. The command runs
        (shlex-split, shell=False, 60s timeout) after each successful
        non-private download. See utils.run_post_download_command."""
        self.post_download_command_provider = provider

    def set_post_download_rules_provider(self, provider) -> None:
        """Register a zero-argument callable returning the user's list of
        post-download rules (see core.media). They run, in order, on
        each finished non-private download before the post-download command."""
        self.post_download_rules_provider = provider

    def set_speed_limit_provider(self, provider) -> None:
        """Register a zero-argument callable that returns the current
        speed limit in bytes/s, or None for "unlimited".

        Called once by DownloaderWindow.__init__ with a bound method on
        the QueueWidget. Read at _start_worker time so a limit change
        made while an item is queued is honoured when that item starts.

        Running downloads keep whatever limit they started with: yt-dlp
        reads the ratelimit option once during YoutubeDL construction
        and doesn't expose a public API to change it mid-download. A
        pause-and-resume cycle re-enters _start_worker and does pick up
        the new value, which is the workaround the UI implies without
        having to say so explicitly."""
        self.speed_limit_provider = provider

    def _pick_pool_proxy(self, item: dict) -> None:
        """With several proxies configured, each download (and each retry) takes the next healthy one. Only items
        whose proxy is one of the pool's are touched: "retry without proxy" and per-item choices stay as they are."""
        pool = self.proxy_pool
        options = item.get("options")
        if pool is None or not isinstance(options, dict):
            return
        if options.get("proxy") not in pool.proxies:
            return
        chosen = pool.pick()
        if chosen:
            options["proxy"] = chosen
            item["_pool_proxy"] = chosen
            from core.proxy_pool import mask_proxy
            self.log.emit(f"Proxy for this download: {mask_proxy(chosen)}")

    def _live_speed_limit(self, url: str) -> Optional[int]:
        """Called from a running worker's thread every few seconds. The provider reads widgets, so it runs on the
        scheduler's thread; the worker gets the answer from the previous round (a few seconds behind)."""
        self.scheduler.post(self._refresh_live_speed_limit, url)
        return self._live_limits[url]            # KeyError before the first answer: the worker keeps its limit

    def _refresh_live_speed_limit(self, url: str) -> None:
        if len(self._live_limits) > 500:               # finished downloads leave entries behind; keep it small
            self._live_limits.clear()
        provider = self.speed_limit_provider
        if provider is None:
            return
        try:
            try:
                self._live_limits[url] = provider(url)
            except TypeError:
                self._live_limits[url] = provider()
        except Exception:  # noqa: BLE001 - a broken provider must never affect a download
            self._live_limits.pop(url, None)

    def set_stall_timeout_provider(self, provider) -> None:
        """Item 8: register a zero-argument callable returning the
        stall timeout in seconds. Consulted on every stall-check tick
        so a settings change takes effect within 30 s without restart.

        Provider exceptions fall back to the stored default rather
        than disabling stall detection - a broken provider shouldn't
        silently disable a safety mechanism."""
        self.stall_timeout_provider = provider

    def _current_stall_timeout(self) -> int:
        if self.stall_timeout_provider is not None:
            try:
                value = self.stall_timeout_provider()
                if value and int(value) > 0:
                    return int(value)
            except Exception:  # noqa: BLE001
                pass
        return self.stall_timeout_seconds

    def set_request_delay_provider(self, provider) -> None:
        """#17: register a callable taking a URL and returning
        (min_ms, max_ms). Both may be None, meaning "no per-site
        override; use the global sleep_interval".

        Read once at _start_worker time, same as the speed-limit
        provider, so a per-site change applies to downloads that
        start afterwards (a running download keeps its pacing)."""
        self.request_delay_provider = provider

    def _current_request_delay(self, url: str):
        if self.request_delay_provider is not None:
            try:
                result = self.request_delay_provider(url)
                if isinstance(result, tuple) and len(result) == 2:
                    return result
            except Exception:  # noqa: BLE001 - never let a settings read block a download start
                pass
        return None, None    

    def _check_for_stalls(self) -> None:
        """Item 8: detect downloads with no byte progress for
        `stall_timeout_seconds` and cancel them so auto-retry can start
        a fresh attempt.

        Distinguishes stall from "slow": only fires when zero bytes
        have arrived (or zero fragments have been processed) for the
        whole timeout window. A slow-but-alive download is never
        touched.

        When a stall is detected:
          1. `_stall_kill_pending` is set on the item (checked in
             _on_finished, which converts the canceled-event into a
             "stalled" failure rather than a "Canceled" outcome).
          2. The cancel_event is set. DownloadWorker's progress hook
             raises CancelledError at the next hook invocation.
          3. The user sees a "Download Stalled" Failed row and the
             auto-retry logic takes over (if retry_stalled is on).

        Safe to call repeatedly - items already flagged
        `_stall_kill_pending` are skipped, so a burst of timer ticks
        can't stack redundant kills."""
        if self.active_count == 0:
            return
        now = time.monotonic()
        timeout = self._current_stall_timeout()
        for item_id in list(self.queue_items.keys()):
            item = self.queue_items.get(item_id)
            if item is None or item.get("status") != "Downloading":
                continue
            if item.get("_stall_kill_pending"):
                continue
            last = item.get("_last_progress_at")
            if last is None:
                # Not yet tracked (item just started). Give the first
                # progress hook one tick to set it.
                continue
            stalled_for = now - last
            if stalled_for < timeout:
                continue
            self.log.emit(
                f"Stalled: {_log_safe(item, item['title'])} - no progress "
                f"for {int(stalled_for)}s, restarting"
            )
            item["_stall_kill_pending"] = True
            event = self.cancel_events.get(item_id)
            if event is not None:
                try:
                    event.set()
                except Exception:  # noqa: BLE001
                    pass

    def has_pending_retry(self, item_id: str) -> bool:
        """True when an auto-retry timer is armed for this item.

        Public so queue_widget can offer a "Cancel Retry" menu action
        on a Failed row that would otherwise be retried automatically."""
        return item_id in self._retry_timers

    def _schedule_retry(self, item_id: str, delay_seconds: float) -> None:
        self._cancel_retry_timer(item_id)
        timer = OneShotTimer(
            max(0.001, float(delay_seconds)),
            lambda iid=item_id: self._auto_retry_item(iid),  # type: ignore[misc]
            self.scheduler,
        )
        self._retry_timers[item_id] = timer
        timer.start()

    def _cancel_retry_timer(self, item_id: str) -> None:
        timer = self._retry_timers.pop(item_id, None)
        if timer is not None:
            timer.stop()

    def set_scheduled_start(self, hhmm: str) -> None:
        """Sets the scheduled start time.

        A blank string disables scheduling (downloads are always
        allowed). A malformed non-blank value is stored as-is and
        treated as "not allowed" by _is_within_schedule() - i.e. the
        queue is held until the value is either corrected to a valid
        HH:MM or cleared. This is deliberately fail-closed: the old
        behavior of treating "not parseable" as "no schedule" meant
        typing 22:00 started downloads the moment "2" was on screen.

        A valid HH:MM is turned into an *absolute* datetime: today at
        that time, or tomorrow if that time has already passed today.
        That datetime is what _is_within_schedule() compares against,
        so setting 22:00 at 09:00 blocks until tonight's 22:00 - the
        previous time-of-day-only check couldn't distinguish "tonight"
        from "yesterday", which is why it let the queue run
        immediately.

        The target is only recomputed when the value actually changes.
        Every keystroke in the line edit calls this method, so an
        unconditional recompute would push the target forward every
        time Qt delivered the same string back (e.g. a settings
        reload), silently re-arming an already-fired schedule for
        tomorrow."""
        new_value = (hhmm or "").strip()
        if new_value == self.scheduled_start:
            # Same value: keep the existing target. Notably, this is
            # what keeps a fired schedule ("now >= target") from
            # re-arming every time the widget re-emits the same text.
            self._refresh_schedule_timer()
            self._try_start_next()
            return

        self.scheduled_start = new_value
        parsed_time, parsed_weekdays, _normalized = _parse_schedule(new_value)
        if parsed_time is not None:
            self._schedule_time = parsed_time
            self._schedule_weekdays = parsed_weekdays
            self._schedule_target = _compute_next_fire(
                *parsed_time, parsed_weekdays,
            )
        else:
            # Blank or invalid. _is_within_schedule() handles both
            # (allow for blank, block for invalid); the pin itself must
            # not survive a change to a non-scheduled value, or a later
            # call that goes back to a valid value without recomputing
            # (impossible in practice, but cheap to guarantee) would
            # compare against a stale target.
            self._schedule_time = None
            self._schedule_weekdays = None
            self._schedule_target = None

        self._refresh_schedule_timer()
        self._try_start_next()

    def restore_schedule_target(self, iso_timestamp: str) -> None:
        """Restores the pinned target from persistence.

        Called from main.py *after* the scheduled-start line edit has
        been re-populated, because setting that text already calls
        set_scheduled_start() and computes a fresh target from "now".
        This method then overrides it with the pin that was saved when
        the value was originally entered.

        This is what makes an overnight schedule survive a restart.
        Without it, closing the app at 21:00 with "22:00" armed and
        reopening at 02:00 would recompute the target as *tomorrow's*
        22:00 (today's already passed), blocking for another 20 hours.
        With it, the persisted pin (yesterday 22:00) is in the past, so
        the schedule is treated as already fired.

        A malformed persisted value is ignored: set_scheduled_start's
        fresh target stays in effect, which is the safer default than
        an unparseable datetime.

        Additionally kicks the scheduler after overriding the pin.
        This makes the method self-contained: an already-fired schedule
        (past pin) should start queued work immediately, regardless of
        what a caller does afterwards. Today's callers happen to fire
        `_try_start_next` on their own (set_scheduled_start earlier,
        and restore_state at the end of the restore loop), so this is
        belt-and-braces — but it removes the dependency on caller
        sequencing, which is exactly the kind of thing a future
        refactor quietly breaks.
        """
        text = (iso_timestamp or "").strip()
        if text:
            try:
                restored = datetime.fromisoformat(text)
            except ValueError:
                restored = None
            if restored is not None:
                # Item 42: a recurring rule whose saved pin is in the
                # past means the fire happened while the app was
                # closed. Treat it as *missed* and re-arm for the next
                # occurrence, so work queued while the app was off
                # waits for the next scheduled slot rather than
                # starting immediately at whatever time the user
                # happened to reopen the app. A fresh one-shot pin
                # (weekdays is None) keeps the original behaviour: it
                # fires the moment the app starts, which is what a
                # one-shot schedule set to "run at 22:00 once"
                # implies after reopening.
                if (restored < datetime.now()
                        and self._schedule_weekdays is not None
                        and self._schedule_time is not None):
                    self._schedule_target = _compute_next_fire(
                        *self._schedule_time, self._schedule_weekdays,
                    )
                else:
                    self._schedule_target = restored
        # Even on the empty-input or malformed-input paths, run the
        # scheduler once: whichever pin is in effect (fresh or
        # restored), it should be evaluated against any already-queued
        # work. No-op if pending_ids is empty.
        self._refresh_schedule_timer()
        self._try_start_next()

    def get_schedule_target_iso(self) -> str:
        """The pinned schedule target as an ISO-8601 string, or "" when
        no schedule is armed. Exposed for persistence - see
        main._current_settings_dict and persistence.validate_settings's
        "scheduled_start_at" field."""
        if self._schedule_target is None:
            return ""
        return self._schedule_target.isoformat()
    
    @staticmethod
    def is_valid_schedule_time(hhmm: str) -> bool:
        """True for blank ("no schedule") or a valid schedule string.

        Item 42: accepts both the one-shot "HH:MM" form and the
        recurring "HH:MM <recurrence>" form documented on
        _parse_schedule. Public so the settings-validation layer and
        the scheduled-start line edit's editingFinished handler can
        reject a typo at the source instead of persisting it and
        silently disabling the schedule at runtime."""
        text = (hhmm or "").strip()
        if not text:
            return True
        return _parse_schedule(text)[0] is not None
    
    def set_max_retries(self, value: int) -> None:
        try:
            value = max(0, min(10, int(value)))
        except (TypeError, ValueError):
            value = 3
        self.max_retries = value
        self.retry_policy["max_retries"] = value

    def set_retry_policy(self, policy: dict) -> None:
        self.retry_policy = dict(self.retry_policy, **(policy or {}))
        try:
            self.max_retries = max(0, min(10, int(self.retry_policy.get("max_retries", 3))))
        except (TypeError, ValueError):
            self.max_retries = 3
        self.retry_policy["max_retries"] = self.max_retries

    def set_notify_settings(self, on_complete: bool, only_when_all_done: bool) -> None:
        self.notify_on_complete = on_complete
        self.notify_only_when_all_done = only_when_all_done

    # ==================================================================
    # Shutdown (H17)
    # ==================================================================

    def shutdown(self, graceful_timeout_ms: int = 5000) -> bool:
        """Cancel every active download and wait for the download worker
        pool to actually drain before returning.

        Why this exists: before this, closing the app just hid the
        window and saved state; the QThreadPool owned by this manager
        was left to its own devices, and its destructor blocks until
        every queued worker finishes. The result was one of two bad
        outcomes depending on timing:

          * the process stayed alive for the full duration of a
            multi-GB download, invisible because the window was gone;
          * or, if the pool outlived the process's normal teardown in
            some way, the download kept writing to its .part file while
            a *new* instance of the app was already starting - and that
            new instance would re-queue the same URL from saved state
            and try to write the same output file, since the two
            processes had no idea about each other.

        The single-instance lock in main.py closes the second door; this
        method closes the first. It's called from main.closeEvent after
        the user confirms the "N downloads active, stop them?" prompt,
        on the GUI thread.

        Steps (order matters):
          1. Set `_shutting_down` and `queue_paused` so the scheduler
             refuses to start anything new, and so any worker that
             finishes during the drain records itself as "Paused"
             (resumable next launch) instead of "Canceled" (dropped
             from the saved state).
          2. Stop the schedule timer so a scheduled-start wake-up can't
             fire mid-shutdown.
          3. Set every active item's cancel event. DownloadWorker's
             progress hook polls this on the worker thread and raises
             DownloadCancelled at the next chunk boundary; yt-dlp's
             partial-file handling leaves whatever was already written
             on disk.
          4. Clear `pending_ids`. Queued-but-not-yet-started items have
             never touched the disk, so they can just be left for the
             next launch; pulling them out now stops the scheduler from
             starting a fresh download as the current workers finish.
          5. `waitForDone(graceful_timeout_ms)`. This is the call that
             actually blocks the process from exiting with a worker
             still writing to a file. Bounded so a worker stuck in a
             long socket read can't hang the app forever.
          6. Force the status of any still-"Downloading"/"Verifying"
             item to "Paused". `waitForDone` blocked the GUI thread, so
             the `finished` signals the workers emitted are still
             queued and won't run until we return to the event loop -
             i.e. until *after* main.py's save_state call. Without this
             fixup, save_state would see "Downloading" and write a
             state file that the next launch would try to resume while
             the old worker is (in the timeout case) still running.

        Returns True if the pool drained within the timeout, False if
        workers were still running when it expired. False isn't fatal -
        the QThreadPool destructor will keep waiting anyway - but
        main.py logs it so a hung download is visible in the log."""
        self._shutting_down = True
        self._rules_abort.set()       # stop any ffmpeg a rule is running
        # Belt-and-braces: even if some future code path calls
        # _try_start_next during the drain, the paused flag stops it.
        self.queue_paused = True
        self._schedule_timer.stop()
        # Item 8: stop stall detection. Firing during the drain would
        # set _stall_kill_pending on already-canceling items, which
        # would then be recorded as "stalled" failures instead of
        # "Paused" (resumable next launch).
        self._stall_timer.stop()
        # M9: stop any pending auto-retry timers so none of them fire
        # after the pool has been told to drain. Their callbacks call
        # retry_item -> enqueue -> _try_start_next, which is a no-op
        # while queue_paused is set, but the timers themselves would
        # still be alive in the QObject tree until the process exits.
        for timer in self._retry_timers.values():
            timer.stop()
            timer.deleteLater()
        self._retry_timers.clear()
        # M7: the wake timer's only job is to re-run the scheduler. Its
        # emit lands on the GUI thread after the pool has been told to
        # stop, so it must be stopped alongside _schedule_timer.
        self._wake_timer.stop()

        active = [
            item_id for item_id, item in self.queue_items.items()
            if item.get("status") in ("Downloading", "Verifying")
        ]
        if active:
            self.log.emit(
                tr("Stopping {count} active download(s) before exit...", "QueueManager")
                .format(count=len(active))
            )

        for item_id in active:
            event = self.cancel_events.get(item_id)
            if event is not None:
                try:
                    event.set()
                except Exception:  # noqa: BLE001 - never let shutdown fail on a bad event
                    pass
            # Verifying items have no cancel_event (it was popped in
            # _on_finished); they have a verification abort event
            # instead. Set it so the ffmpeg decode terminates before
            # the 5-second shutdown grace expires.
            abort = self._verification_aborts.get(item_id)
            if abort is not None:
                try:
                    abort.set()
                except Exception:  # noqa: BLE001
                    pass
        # Queued-but-not-yet-started items have never touched the disk.
        # They stay in queue_items (status "Queued") so the state save
        # below records them; clearing pending_ids just stops the
        # scheduler from picking them up as active workers finish.
        self.pending_ids.clear()

        with self._inflight_done_cond:
            drained = self._inflight_done_cond.wait_for(
                lambda: not self._inflight_workers,
                timeout=max(0.0, graceful_timeout_ms / 1000.0),
            )

        # See docstring step 6 for why this fixup is necessary.
        for item_id in active:
            item = self.queue_items.get(item_id)
            if item is None:
                continue
            if item.get("status") in ("Downloading", "Verifying"):
                item["status"] = "Paused"
                item.pop("_status_text_override", None)

        if active:
            if drained:
                self.log.emit(
                    tr("All in-flight downloads stopped.", "QueueManager")
                )
            else:
                self.log.emit(
                    tr(
                        "One or more downloads didn't stop within {seconds}s; "
                        "their partial files are left as-is and the queue "
                        "state records them as Paused so they can be resumed "
                        "next time.",
                        "QueueManager",
                    ).format(seconds=max(1, graceful_timeout_ms // 1000))
                )
        return drained

    # ==================================================================
    # Title-collision avoidance (ported from _apply_unique_outtmpl /
    # _release_reserved_title)
    # ==================================================================

    def reserve_unique_title(self, folder: Path, outtmpl: str, title: str,
                              avoid_overwrite: bool) -> Tuple[str, Optional[str]]:
        """If avoid_overwrite is on and a file matching this title already
        exists in folder (any extension), rewrite outtmpl to
        "<title> (1).<ext>" etc. Also checks/updates an in-memory
        reservation set so two videos queued back-to-back with the same
        title don't race to write the same filename. Returns
        (possibly-renumbered outtmpl, reserved title token or None)."""
        if not avoid_overwrite or "%(title)s" not in outtmpl:
            return outtmpl, None

        try:
            safe_title = yt_dlp.utils.sanitize_filename(title or "untitled", restricted=False)
        except Exception:
            safe_title = sanitize_filename(title or "untitled")

        folder_key = str(folder)
        reserved = self._reserved_titles.setdefault(folder_key, set())

        def _on_disk(name: str) -> bool:
            """M27.5: a file "belongs to this title" only when its
            *stem* matches — not when its name merely starts with
            "<name>.". The old glob-only check treated
            Song.backup.mp4, Song.mp4.part, Song.notes.txt and a
            directory named Song.mp4 as "already taken", and
            needlessly renumbered the new download to Song (1).mp4."""
            try:
                if not folder.exists():
                    return False
                name_cf = name.casefold()
                partial_suffixes = (".part", ".ytdl", ".aria2", ".tmp")
                for path in folder.glob(f"{glob.escape(name)}.*"):
                    try:
                        if not path.is_file():
                            continue
                        if path.suffix.lower() in partial_suffixes:
                            continue
                        if path.stem.casefold() == name_cf:
                            return True
                    except OSError:
                        continue
                return False
            except OSError:
                return False

        if not _on_disk(safe_title) and safe_title not in reserved:
            reserved.add(safe_title)
            return outtmpl, safe_title

        counter = 1
        while True:
            candidate = f"{safe_title} ({counter})"
            if not _on_disk(candidate) and candidate not in reserved:
                reserved.add(candidate)
                return outtmpl.replace("%(title)s", candidate), candidate
            counter += 1

    def release_reserved_title(self, folder: Optional[str], title: Optional[str]) -> None:
        if not folder or not title:
            return
        reserved = self._reserved_titles.get(folder)
        if reserved is not None:
            reserved.discard(title)
            if not reserved:
                self._reserved_titles.pop(folder, None)

    def add_reservation(self, folder: Optional[str], title: Optional[str]) -> None:
        """Re-claim a title (used when undoing a removal / retrying, to
        keep the same reservation across the remove+re-enqueue)."""
        if folder and title:
            self._reserved_titles.setdefault(folder, set()).add(title)

    def reserve_exact_title(self, folder: Path, title: str) -> str:
        try:
            safe_title = yt_dlp.utils.sanitize_filename(title or "untitled", restricted=False)
        except Exception:
            safe_title = sanitize_filename(title or "untitled")
        self.add_reservation(str(folder), safe_title)
        return safe_title

    # ==================================================================
    # Enqueue
    # ==================================================================

    def new_group_id(self) -> str:
        return f"group{next(self._id_counter)}"

    def is_already_queued(self, url: str) -> bool:
        """True if the same URL is already in the queue in an
        in-flight state. "Verifying" is included: the download part
        has finished but the file is still being processed, and
        enqueueing the same URL again would race the verification
        pass and start writing the same output path."""
        from core.utils import normalize_url
        normalized = normalize_url(url)
        active_states = ("Queued", "Downloading", "Verifying", "Paused")
        return any(
            normalize_url(item["url"]) == normalized and item["status"] in active_states
            for item in self.queue_items.values()
        )

    def queued_item_for_video_id(self, video_id: Optional[str]) -> Optional[dict]:
        if not video_id:
            return None
        return next((
            item for item in self.queue_items.values()
            if item.get("video_id") == video_id
            and item.get("status") in ("Queued", "Downloading", "Verifying", "Paused")
        ), None)

    def title_is_reserved(self, folder: Path, title: str) -> bool:
        try:
            safe_title = yt_dlp.utils.sanitize_filename(title or "untitled", restricted=False)
        except Exception:
            safe_title = sanitize_filename(title or "untitled")
        return safe_title in self._reserved_titles.get(str(folder), set())

    def reserve_unique_output_template(self, folder: Path, outtmpl: str) -> Tuple[str, str]:
        template_path = Path(outtmpl)
        is_absolute = template_path.is_absolute()
        full_path = template_path if is_absolute else folder / template_path
        suffix = full_path.suffix
        filename_stem = full_path.name[:-len(suffix)] if suffix else full_path.name
        folder_key = str(folder)
        reserved = self._reserved_titles.setdefault(folder_key, set())
        for counter in itertools.count(1):
            candidate_name = f"{filename_stem} ({counter}){suffix}"
            token = candidate_name
            if token in reserved:
                continue
            candidate = full_path.with_name(candidate_name)
            wildcard = "__YTDLP_GLOB_WILDCARD__"
            pattern = re.sub(r"%\([^)]+\)(?:0?\d+)?[a-zA-Z]", wildcard, str(candidate))
            pattern = glob.escape(pattern).replace(wildcard, "*")
            if glob.glob(pattern):
                continue
            reserved.add(token)
            returned = str(candidate) if is_absolute else str(candidate.relative_to(folder))
            return returned, token
        raise RuntimeError("unreachable")        # itertools.count never ends

    @staticmethod
    def existing_files_for_title(folder: Path, outtmpl: str, title: str) -> List[Path]:
        if "%(title)s" not in outtmpl:
            return []
        try:
            safe_title = yt_dlp.utils.sanitize_filename(title or "untitled", restricted=False)
        except Exception:
            safe_title = sanitize_filename(title or "untitled")
        wildcard = "__YTDLP_GLOB_WILDCARD__"
        pattern = str(folder / outtmpl.replace("%(title)s", safe_title))
        pattern = re.sub(r"%\([^)]+\)(?:0?\d+)?[a-zA-Z]", wildcard, pattern)
        pattern = glob.escape(pattern).replace(wildcard, "*")
        matches = []
        for filename in glob.glob(pattern):
            path = Path(filename)
            if not path.is_file():
                continue
            if path.name.endswith((".part", ".ytdl", ".aria2")) or ".part-Frag" in path.name:
                continue
            matches.append(path)
        return sorted(matches)

    def enqueue(self, url: str, options: dict, title: Optional[str] = None,
                folder: Optional[str] = None, group_id: Optional[str] = None,
                website: Optional[str] = None, reserved_folder: Optional[str] = None,
                reserved_title: Optional[str] = None, priority: Optional[str] = None,
                retry_count: int = 0, group_title: Optional[str] = None,
                group_total_hint: Optional[int] = None, private: bool = False, queue: Optional[str] = None,
                auto_start: bool = True, video_id: Optional[str] = None,
                download_settings: Optional[dict] = None,
                retry_policy: Optional[dict] = None,
                estimated_size_bytes: Optional[int] = None) -> str:
        from core.logins import adopt_url_credentials
        url = adopt_url_credentials(url)         # user:pass@ in an address goes to the login store, not the queue file
        options = dict(options or {})
        rule = self._site_rule(url)
        if rule:
            if rule.get("queue") and not queue:
                queue = rule["queue"]
            if rule.get("priority") and priority in (None, "Normal"):
                priority = rule["priority"]
            if rule.get("limit_kbps") and not options.get("ratelimit"):
                try:
                    options["ratelimit"] = int(rule["limit_kbps"]) * 1024
                except (TypeError, ValueError, OverflowError):
                    pass
            if rule.get("scan"):
                options["_scan"] = rule["scan"]
        self._refresh_guard_settings()
        if self.duplicate_policy == "skip" and not options.get("_allow_duplicate"):
            reason = self._duplicate_reason(url, folder, options)
            if reason:
                self.log.emit(f"Skipped a repeat ({reason}): {url}")
                self.duplicate_skipped.emit(url, reason)
                return ""
        if not estimated_size_bytes and options.get("_expected_bytes"):
            try:
                estimated_size_bytes = int(options["_expected_bytes"])
            except (TypeError, ValueError, OverflowError):
                estimated_size_bytes = 0
        item_id = f"item{next(self._id_counter)}"
        # M12: resolve the group title now, at insert time, so it
        # travels with the item through save/restore. Without this the
        # persistence layer had nothing to write, and restore recreated
        # every group as the default "Playlist" name.
        if group_id:
            existing_group = self._groups.get(group_id)
            resolved_group_title = group_title or (existing_group.get("title") if existing_group else "") or "Playlist"
        else:
            resolved_group_title = ""
        self.queue_items[item_id] = {
            "url": url, "options": options, "title": title or url,
            "status": "Queued", "error": None, "folder": folder,
            "priority": priority if priority in PRIORITY_RANK else "Normal",
            "queue": normalize_queue_name(queue),
            "retry_count": retry_count,
            "percentage": 0, "speed": None, "eta": None,
            "group_id": group_id, "group_title": resolved_group_title,
            "average_speed": None, "peak_speed": None, "downloaded_time": 0.0,
            "connection_count": None,
            "website": website or "Unknown", "format_info": "Unknown",
            "file_path": None, "file_size_bytes": 0,
            # Normalized domain for the per-site concurrency limiter:
            # strip "www.", strip port, strip userinfo. urlparse's
            # netloc alone would treat "www.youtube.com" and
            # "youtube.com" as different sites - they're not, and a
            # site-specific limit that only fires on one of them is
            # trivially bypassed by the site redirecting to the other.
            "domain": _normalized_domain(url),
            "reserved_folder": reserved_folder, "reserved_title": reserved_title,
            "video_id": video_id,
            "download_settings": dict(download_settings or {}),
            "retry_policy": dict(self.retry_policy, **(retry_policy or {})),
            # B2: rough per-item byte estimate from the tab's size_label,
            # captured at enqueue time. Used only to feed the queue-wide
            # "N GB left" figure; the real total_bytes takes over as soon
            # as the downloader reports it.
            "estimated_size_bytes": estimated_size_bytes,
            # Private/incognito items never get a history_entry emitted
            "private": private,
        }
        self.cancel_events[item_id] = threading.Event()
        self.pause_flags[item_id] = False

        if group_id:
            is_new_group = self._groups.add_child(group_id, item_id, group_title or "Playlist")
            if is_new_group:
                self.group_added.emit(group_id)
            else:
                self.group_changed.emit(group_id)

        self.pending_ids.append(item_id)
        self._queue_had_work = True
        self.item_added.emit(item_id)
        self.log.emit(
            f"Queued: {_log_safe(self.queue_items[item_id], self.queue_items[item_id]['title'])}"
        )
        self.summary_changed.emit()
        # Arm the periodic scheduler, since the item just became pending
        # work. Needed even when auto_start=True (because _try_start_next
        # refreshes it anyway) but essential when auto_start=False.
        self._refresh_schedule_timer()
        if auto_start:
            self._try_start_next()
        return item_id

    # ==================================================================
    # Scheduler
    # ==================================================================

    def _is_within_schedule(self) -> bool:
        """True if a queued item may start right now.

        Fail-CLOSED on a non-empty malformed schedule: an invalid value
        holds the queue until it's corrected or cleared, rather than
        being silently treated as "no schedule" (which, because
        set_scheduled_start is wired to a per-keystroke textChanged,
        meant typing 22:00 kicked off downloads at "2", "22", "22:" -
        the exact opposite of what the user asked for).

        A valid HH:MM is answered against the *pinned* target computed
        when the value was set (or restored from persistence), not
        against the time-of-day alone. This is the whole point of the
        pin: "22:00" set at 09:00 has a pin of *tonight's* 22:00, and
        the queue stays blocked until then. Once the pin passes, the
        schedule has fired and remains satisfied - it is a one-shot
        trigger per value, not a recurring daily window, so a queue
        that's been running overnight doesn't spontaneously re-block
        at midnight or the next morning."""
        raw = (self.scheduled_start or "").strip()
        if not raw:
            # No schedule configured: always allowed.
            self._last_invalid_schedule = None
            return True
        if _parse_schedule(raw)[0] is None:
            self._report_invalid_schedule(raw)
            return False
        if self._schedule_target is None:
            # A valid HH:MM was set but no pin exists: this can only
            # happen if something bypassed set_scheduled_start (direct
            # attribute write, or a caller that forgot to go through
            # restore_schedule_target). Defaulting to allowed is the
            # safe choice - a missing pin can't be "the schedule the
            # user wanted", and blocking would leave them stuck with a
            # queue that never starts and no visible reason why.
            return True
        return datetime.now() >= self._schedule_target

    def _report_invalid_schedule(self, raw: str) -> None:
        """Logs a malformed scheduled-start value once per distinct bad
        string, so a per-keystroke set_scheduled_start doesn't spam the
        log. The user-facing notification is emitted from
        _try_start_next only when the bad value is actually holding
        queued work back - see _last_invalid_schedule_notified."""
        if self._last_invalid_schedule == raw:
            return
        self._last_invalid_schedule = raw
        self.log.emit(
            f"Scheduled start time {raw!r} is not valid; holding the "
            "queue until it is corrected or cleared. Use HH:MM, or "
            "HH:MM followed by daily / weekdays / weekend / a "
            "comma-separated day list (e.g. \"22:00 daily\")."
        )

    def _refresh_guard_settings(self) -> None:
        if not self.guard_settings_provider:
            return
        try:
            values = self.guard_settings_provider() or {}
        except Exception:  # noqa: BLE001
            return
        if "min_free_space_mb" in values:
            from core import guards
            self.min_free_bytes = guards.reserve_bytes(values["min_free_space_mb"]) if values["min_free_space_mb"] else 0
        if "duplicate_action" in values:
            self.duplicate_policy = "allow" if values["duplicate_action"] == "Allow" else "skip"

    def _site_rule(self, url: str) -> Optional[dict]:
        from core import siterules
        try:
            rules = self.site_rules_provider() if self.site_rules_provider else None
            return siterules.rule_for(url, rules)
        except Exception:  # noqa: BLE001 - a bad rules file must never stop a download being added
            return None

    def _history_snapshot(self) -> list:
        """History for the duplicate check, reloaded at most every ``history_cache_seconds``:
        adding a thousand links must not read the database a thousand times."""
        provider = self.history_provider
        if provider is None:
            return []
        now = time.monotonic()
        cached = self._history_cache
        if cached is not None and cached[0] is provider and now - cached[1] < self.history_cache_seconds:
            return cached[2]
        try:
            history = list(provider())
        except Exception:  # noqa: BLE001
            history = []
        self._history_cache = (provider, now, history)
        return history

    def _duplicate_reason(self, url: str, folder: Optional[str], options: dict) -> str:
        from core import guards
        return guards.find_duplicate(url, "", "", self.queue_items, self._history_snapshot())

    def _free_disk_bytes(self, folder: str) -> Optional[int]:
        path = Path(folder)
        while not path.exists():
            if path.parent == path:
                return None
            path = path.parent
        try:
            return shutil.disk_usage(path).free
        except OSError:
            return None

    def _warn_low_disk(self, folder: str, free: int) -> None:
        now = time.time()
        # A persistent low-disk condition used to produce a toast every
        # 30 seconds. `_show_notification` routes this through the toast
        # manager, whose max-4 visible slots cycled continuously — the
        # user learned to dismiss reflexively, and a genuinely new
        # warning would be lost in the noise. A 5-minute window lets the
        # warning fire when it matters (once, on entry to the low-disk
        # state, then every 5 min as a reminder) without becoming a
        # background nuisance.
        #
        # Log line rate is unchanged in spirit — still bounded by the
        # same window — because the developer console can hold many
        # lines without scrolling anything important off-screen.
        if now - self._disk_warn_at < 300:
            return
        self._disk_warn_at = now
        free_text = f"{free / (1024 ** 3):.1f} GB free"
        self.log.emit(
            f"Low disk space on {folder}: {free_text} - "
            f"queue starts paused until at least {self.min_free_bytes / (1024 ** 3):.1f} GB is available."
        )
        self.notify.emit(
            tr("Storage Warning", "QueueManager"),
            tr("Low disk space at {folder}: {free}", "QueueManager").format(folder=folder, free=free_text),
            False,
        )
        # Item 44: emit the actionable variant. main.py turns this into
        # a toast with a "Clean up..." action that opens the storage
        # cleanup dialog. The generic `notify` above is still emitted
        # so headless callers / future listeners that don't handle
        # `storage_warning` still get a signal; main.py suppresses the
        # duplicate toast in _show_notification.
        self.storage_warning.emit(folder, int(free))

    def _refresh_schedule_timer(self) -> None:
        """Keep the periodic scheduler running whenever there's queued
        work OR an armed schedule.

        Before this existed, the timer was started and stopped only by
        set_scheduled_start, so a queue with no schedule and one item
        deferred for low disk could sit indefinitely: nothing would fire
        _try_start_next again until the user added another link, paused
        and resumed, or changed the concurrency.

        Two consequences of the new rule:
          * A queue with pending work keeps the timer alive, so a
            low-disk item is re-evaluated every tick and starts on its
            own the moment space becomes available.
          * A genuinely idle queue (no pending items, no schedule) stops
            the timer, so an empty app doesn't burn a timer callback
            every 15 seconds.

        Cheap either way: _try_start_next short-circuits in O(1) when
        pending_ids is empty, and the timer stops as soon as both
        conditions go false."""
        should_run = bool(self.pending_ids) or bool(self.scheduled_start)
        if should_run and not self._schedule_timer.isActive():
            self._schedule_timer.start()
        elif not should_run and self._schedule_timer.isActive():
            self._schedule_timer.stop()

    def _arm_wake_timer(self) -> None:
        """M7: schedule a retry for deferred items.

        Called from _try_start_next when it left at least one item in
        pending_ids because the item's domain was at its per-site limit
        or its folder was below the free-space floor. Idempotent: if
        the timer is already pending, this is a no-op, so a burst of
        deferred passes does not keep extending the deadline.

        Distinct from _schedule_timer, which exists to keep the
        scheduler generally re-checking whenever there is queued work.
        This timer exists specifically to guarantee a retry for items
        whose *start condition* is currently blocked but might clear
        with no event to tell us - a competing same-domain download
        finishing, disk space being freed."""
        if not self._wake_timer.isActive():
            self._wake_timer.start()

    def _maybe_rearm_schedule(self) -> None:
        """Item 42: after a recurring fire has drained, re-arm the pin
        for the next occurrence.

        Called at the top of _try_start_next, so the re-arm fires the
        moment the last queued item finishes (the worker's finished
        signal triggers _try_start_next via _complete_download's
        finally block) rather than waiting for the 15-second tick.

        Deliberately does *not* re-arm while work is in flight or
        queued:
          * `pending_ids` non-empty - the current fire still has
            queued work to start.
          * `active_count > 0` - a worker is running.
          * any item "Verifying" - bytes have landed but the decode
            pass is still running, and re-arming now would leave a
            failed verification with nothing to retry against
            (though it would still fall into the next fire).

        Only re-arms when `now >= self._schedule_target`, i.e. the
        current pin has already fired. Before that the pin is either
        still upcoming (blocked) or freshly set (nothing to re-arm
        yet)."""
        if self._schedule_weekdays is None:
            return  # one-shot or no schedule
        if self._schedule_time is None or self._schedule_target is None:
            return
        if datetime.now() < self._schedule_target:
            return  # fire hasn't happened yet
        if self.pending_ids or self.active_count > 0:
            return  # current fire still processing
        if any(it.get("status") == "Verifying" for it in self.queue_items.values()):
            return
        next_fire = _compute_next_fire(*self._schedule_time, self._schedule_weekdays)
        if next_fire > self._schedule_target:
            self._schedule_target = next_fire
            self.log.emit(
                f"Recurring schedule re-armed for "
                f"{next_fire.strftime('%Y-%m-%d %H:%M')}"
            )
            self.notify.emit(
                tr("Schedule Re-armed", "QueueManager"),
                tr(
                    "The next scheduled download start is {when}.",
                    "QueueManager",
                ).format(when=next_fire.strftime("%Y-%m-%d %H:%M")),
                True,
            )

    def set_battery_hold(self, on: bool) -> None:
        """Hold the queue while the computer runs on battery (the "pause on battery" setting). Like the metered hold,
        Resume All clears it."""
        on = bool(on)
        if on == self.battery_hold:
            return
        self.battery_hold = on
        self.log.emit(tr("Queue held: running on battery.", "QueueManager") if on
                      else tr("Queue released: plugged in.", "QueueManager"))
        self.summary_changed.emit()
        self._try_start_next()

    def set_metered_hold(self, on: bool) -> None:
        """Item 43: hold the queue while the OS reports a metered
        connection.

        Independent from `queue_paused`: the two flags serve different
        purposes (user-initiated vs. condition-detected), and a user
        can pause the queue for their own reasons while metered is
        also set. `_try_start_next` blocks if either is True.

        `resume_all` clears this flag, because "Resume All" is an
        explicit user decision to run downloads on the current
        connection *regardless* of what the OS thinks of it."""
        on = bool(on)
        if on == self.metered_hold:
            return
        self.metered_hold = on
        if on:
            self.log.emit(
                tr("Queue held: metered connection detected.", "QueueManager")
            )
        else:
            self.log.emit(
                tr("Queue released: connection is not metered.", "QueueManager")
            )
        self.summary_changed.emit()
        self._try_start_next()

    def _try_start_next(self) -> None:
        # Refresh the periodic scheduler first, so a low-disk deferred
        # item is guaranteed to be re-evaluated on the next tick even if
        # this invocation ends up early-returning (paused queue, no
        # work, all slots busy). Putting this at the top rather than at
        # the end covers every early-return path in one place.
        self._refresh_schedule_timer()
        self._refresh_guard_settings()
        # Item 42: re-arm the recurring pin *before* checking the
        # paused / metered gates, so a drained recurring fire moves to
        # the next occurrence even while the queue is held. The re-arm
        # itself bails when work is queued or active, so this is safe
        # to run every call.
        self._maybe_rearm_schedule()

        # A paused queue (or a metered-connection hold) refuses to pull
        # anything off pending_ids - this is what makes "Pause All"
        # actually hold the queue instead of just pausing the
        # currently-active rows and immediately refilling their slots
        # from the pending list. Individual pause_item()/resume_item()
        # do NOT touch either flag, so pausing one row still lets the
        # scheduler backfill normally.
        if self.queue_paused or self.metered_hold or self.battery_hold:
            self.summary_changed.emit()
            return

        any_deferred = False
        within_schedule = self._is_within_schedule()
        if self.pending_ids and not within_schedule:
            self._schedule_blocked = True
            # If a malformed scheduled-start value is what's holding the
            # queue back, tell the user once per distinct bad value -
            # otherwise a typo silently stalls every download with no
            # visible explanation. (The per-keystroke log line in
            # _report_invalid_schedule isn't enough for a user who
            # never opens the log.)
            if self._last_invalid_schedule and \
                    self._last_invalid_schedule_notified != self._last_invalid_schedule:
                self._last_invalid_schedule_notified = self._last_invalid_schedule
                self.notify.emit(
                    tr("Invalid Scheduled Time", "QueueManager"),
                    tr(
                        "Downloads are on hold because \"{value}\" isn't a "
                        "valid schedule. Use 24-hour HH:MM (e.g. 22:30), "
                        "or HH:MM followed by daily, weekdays, weekend, or "
                        "a comma-separated day list (mon,wed,fri) - e.g. "
                        "\"22:30 daily\". Clear the field to disable "
                        "scheduling.",
                        "QueueManager",
                    ).format(value=self._last_invalid_schedule),
                    False,
                )
        elif self._schedule_blocked and within_schedule and self.pending_ids:
            self._schedule_blocked = False
            self._last_invalid_schedule_notified = None
            self.notify.emit(
                tr("Scheduled Downloads Starting", "QueueManager"),
                tr("The scheduled start time has arrived.", "QueueManager"),
                True,
            )

        # M7: each pass starts at most one item, then re-snapshots
        # pending_ids. Deferred candidates are *never* popped - they
        # stay in the deque, in their original position, so the next
        # pass (whether triggered by a finishing download, by
        # _schedule_timer's 15 s tick, or by _wake_timer's 30 s tick)
        # sees them where they were. The previous implementation popped
        # every candidate before checking, then re-appended deferred
        # ones at the tail, which silently reshuffled the FIFO order on
        # every pass.
        started_any = True
        while (started_any
               and self.active_count < self.max_concurrent
               and self.pending_ids
               and within_schedule):
            started_any = False
            waiting = [i for i in self.pending_ids if i in self.queue_items]
            if not waiting:
                self.pending_ids.clear()
                break

            # Deterministic priority order, with the item's current
            # deque position as the tie-breaker, so two same-priority
            # items keep their original FIFO order.
            order = {item_id: idx for idx, item_id in enumerate(self.pending_ids)}
            waiting.sort(key=lambda i: (
                PRIORITY_RANK.get(self.queue_items[i].get("priority", "Normal"), 1),
                order[i],
            ))

            running_by_queue: Dict[str, int] = {}
            for other in self.queue_items.values():
                if other.get("status") == "Downloading":
                    running_by_queue[other.get("queue", DEFAULT_QUEUE)] = running_by_queue.get(other.get("queue", DEFAULT_QUEUE), 0) + 1
            for item_id in waiting:
                item = self.queue_items[item_id]
                if not self._queue_may_start(item.get("queue", DEFAULT_QUEUE), running_by_queue):
                    any_deferred = True            # its queue is paused, closed or full; try again on the next tick
                    continue
                domain = item.get("domain", "")
                if self.active_by_domain.get(domain, 0) >= self.max_concurrent_per_domain:
                    # Deferred: leave it in pending_ids. See the M7
                    # comment above the outer loop.
                    any_deferred = True
                    continue

                folder = item.get("folder") or str(Path.home())
                free = self._free_disk_bytes(folder)
                if self.min_free_bytes and free is not None:
                    needed = int(item.get("estimated_size_bytes") or 0)
                    if free < self.min_free_bytes or (needed and free - self.min_free_bytes < needed):
                        self._warn_low_disk(folder, free)
                        item["error"] = None
                        item["waiting_for"] = "disk space"
                        any_deferred = True
                        continue
                item.pop("waiting_for", None)

                # This one can start. Pop it *now*, and only now.
                try:
                    self.pending_ids.remove(item_id)
                except ValueError:
                    # Defensive: another signal could have removed it
                    # between the snapshot and here. Skip and try the
                    # next candidate.
                    continue

                self.active_count += 1
                self.active_by_domain[domain] = self.active_by_domain.get(domain, 0) + 1
                self.pause_flags[item_id] = False
                item["status"] = "Downloading"
                self.item_changed.emit(item_id)
                if item.get("group_id"):
                    self.group_changed.emit(item["group_id"])
                try:
                    self._start_worker(item_id)
                except Exception as exc:  # noqa: BLE001 - give the slot back instead of leaking it
                    self.log.emit(f"Could not start {_log_safe(item, item.get('title', item_id))}: {exc}")
                    self._on_finished(item_id, False, f"Could not start the download: {exc}", False, 0.0)
                    return
                started_any = True
                break

        if any_deferred:
            self._arm_wake_timer()
        self.summary_changed.emit()

    def _start_worker(self, item_id: str) -> None:
        item = self.queue_items[item_id]
        # Record the domain alongside the worker so the per-domain slot
        # can be released even if this item is later removed from
        # queue_items while the worker is still running (see
        # remove_item's deferred-removal path). The queue_items entry's
        # own "domain" field is gone by then.
        self._inflight_domains[item_id] = item.get("domain", "")
        # A retry/resume shouldn't briefly show the previous attempt's counts.
        for stale in ("downloaded_bytes", "total_bytes", "fragment_index", "fragment_count"):
            item.pop(stale, None)
        # Item 8: reset stall tracking for the fresh attempt. Clearing
        # _stall_kill_pending here means a stall-killed item that gets
        # auto-retried starts clean.
        item["_last_downloaded_bytes"] = 0
        item["_last_fragment_index"] = 0
        item["_last_progress_at"] = time.monotonic()
        item.pop("_stall_kill_pending", None)

        # Refresh the speed limit from the current settings before
        # building the worker. DownloadWorker.__init__ snapshots the
        # options dict (dict(options)) and YoutubeDL reads ratelimit
        # once during construction, so this is the last point at which
        # a value change actually affects the download. Do it here
        # rather than in _build_base_options (which runs at enqueue
        # time) so an item queued under one limit but started under a
        # different one uses the limit that was active when it started.
        #
        # Provider exceptions are swallowed and treated as "no limit":
        # the alternative is that a bug in the provider crashes every
        # download start, which is far worse than the download running
        # without a rate cap.
        if self.speed_limit_provider is not None:
            try:
                # Phase 5: provider signature changed to accept the
                # item's URL so per-site overrides and time-of-day
                # schedules can consult it. Backward-compatible: if
                # the provider is still a zero-arg callable (an old
                # caller), TypeError falls through to the fallback.
                try:
                    current_limit = self.speed_limit_provider(item["url"])
                except TypeError:
                    current_limit = self.speed_limit_provider()
            except Exception:  # noqa: BLE001
                current_limit = None
            self._pick_pool_proxy(item)
            self._live_limits[item["url"]] = current_limit or None
            if current_limit:
                item["options"]["ratelimit"] = current_limit
            else:
                item["options"].pop("ratelimit", None)

        # #17: per-site request pacing. The provider returns
        # (min_ms, max_ms) for this URL, or (None, None) when no
        # per-site override exists. When set, override the global
        # sleep_interval / max_sleep_interval that _build_base_options
        # wrote, matching the speed-limit override above. 0 in the
        # per-site setting means "explicitly no delay".
        per_site_min, per_site_max = self._current_request_delay(item["url"])
        if per_site_min is not None:
            if per_site_min > 0:
                item["options"]["sleep_interval"] = per_site_min / 1000.0
                item["options"]["max_sleep_interval"] = (
                    (per_site_max or per_site_min) / 1000.0
                )
            else:
                # Explicit "no delay" - remove both, matching a
                # global "Unlimited" (0 in options_panel is treated
                # as "not set").
                item["options"].pop("sleep_interval", None)
                item["options"].pop("max_sleep_interval", None)

        # Job kinds share one worker interface: plain files use the direct
        # engine, everything else goes through yt-dlp.
        worker_class = DirectWorker if item["options"].get("_job_kind") == DIRECT_KIND else DownloadWorker
        worker: Any = worker_class(
            item_id, item["url"], item["options"],
            self.cancel_events[item_id], lambda iid=item_id: self.pause_flags.get(iid, False),  # type: ignore[misc]
        )
        self._inflight_workers[item_id] = worker
        if self.speed_limit_provider is not None:
            # A running download follows the limit that applies now (a time-of-day window starting or ending).
            worker.speed_limit_getter = lambda url=item["url"]: self._live_speed_limit(url)
        worker.signals.progress_detail.connect(
            lambda *a: self.scheduler.post(self._on_progress_detail, *a)
        )
        worker.signals.metrics.connect(
            lambda *a: self.scheduler.post(self._on_metrics, *a)
        )
        worker.signals.file_ready.connect(
            lambda *a: self.scheduler.post(self._on_file_ready, *a)
        )
        worker.signals.progress.connect(
            lambda *a: self.scheduler.post(self._on_progress, *a)
        )
        worker.signals.postprocessor_progress.connect(
            lambda *a: self.scheduler.post(self._on_postprocessor, *a)
        )
        worker.signals.debug_message.connect(
            lambda *a: self.scheduler.post(self._on_debug_message, *a)
        )
        # Release the worker on the worker's own thread so shutdown()
        # can observe completion without depending on the scheduler
        # thread being free.
        worker.signals.finished.connect(
            lambda iid, *_: self._release_worker(iid)
        )
        worker.signals.paused.connect(
            lambda iid, *_: self._release_worker(iid)
        )
        worker.signals.finished.connect(
            lambda *a: self.scheduler.post(self._on_finished, *a)
        )
        worker.signals.paused.connect(
            lambda iid: self.scheduler.post(self._on_paused, iid)
        )
        threading.Thread(target=worker.run, daemon=True).start()
    # ==================================================================
    # Worker signal handlers
    # ==================================================================

    def _on_progress_detail(self, item_id: str, downloaded, total, fragment_index, fragment_count) -> None:
        """Byte and fragment counts for the detail panel. Only stores them -
        the `progress` signal that follows immediately triggers the one
        item_changed refresh, so emitting here too would just double it."""
        item = self.queue_items.get(item_id)
        if item is None:
            return
        item["downloaded_bytes"] = downloaded
        item["total_bytes"] = total
        item["fragment_index"] = fragment_index
        item["fragment_count"] = fragment_count
        # Item 8: update the stall-detection timestamp only when bytes
        # (or fragments) have actually moved. Checking downloaded_bytes
        # *and* fragment_index matters for HLS/DASH streams where
        # fragment_index advances between byte-count reports. A
        # "progress event with no movement" (which yt-dlp emits on
        # throttled reporters) must NOT reset the timer, or a
        # genuinely stalled download would never be flagged.
        if isinstance(downloaded, (int, float)):
            prev_bytes = item.get("_last_downloaded_bytes") or 0
            prev_frag = item.get("_last_fragment_index") or 0
            frag_moved = (
                isinstance(fragment_index, int) and fragment_index > prev_frag
            )
            # "!=": a smaller number than before means the next stream (audio after video) has started.
            if downloaded != prev_bytes or frag_moved:
                item["_last_downloaded_bytes"] = downloaded
                item["_last_fragment_index"] = fragment_index or 0
                item["_last_progress_at"] = time.monotonic()

    def _on_metrics(self, item_id: str, metrics: dict) -> None:
        item = self.queue_items.get(item_id)
        if item is None:
            return
        item.update(metrics)

    def _on_file_ready(self, item_id: str, filename: str) -> None:
        item = self.queue_items.get(item_id)
        if item is None:
            return
        item["file_path"] = filename
        try:
            item["file_size_bytes"] = os.path.getsize(filename)
        except OSError:
            pass

    def _on_progress(self, item_id: str, percentage: float, title, status_text, speed, eta) -> None:
        item = self.queue_items.get(item_id)
        if item is None:
            return
        if title and item["title"] != title:
            item["title"] = title
        from core.progress_view import push_speed
        push_speed(item, speed, time.monotonic())
        # Clamp at the source. yt-dlp's total_bytes_estimate can be
        # under the actual downloaded amount (the estimate is derived
        # from the manifest before segments are fetched, and some
        # sites pad segments), which used to surface as "103.2%" in
        # the detail text and could overflow the overall-progress
        # arithmetic. Clamping here means every consumer downstream -
        # the queue card, the detail text, the tray progress badge -
        # sees a bounded value without each having to re-clamp.
        try:
            pct = float(percentage or 0.0)
        except (TypeError, ValueError):
            pct = 0.0
        if not math.isfinite(pct):
            pct = 0.0
        item["percentage"] = max(0.0, min(100.0, pct))
        item["speed"] = speed
        item["eta"] = eta
        if status_text:
            item["_status_text_override"] = status_text
            if isinstance(status_text, tuple) and status_text and status_text[0] == "processing":
                # Merging / converting moves no bytes and can take minutes: not a stall.
                # The clock starts again when the next stream's bytes arrive.
                item["_last_progress_at"] = None
        else:
            item.pop("_status_text_override", None)
        self.item_changed.emit(item_id)

    def _on_postprocessor(self, item_id: str, d: dict) -> None:
        item = self.queue_items.get(item_id)
        if item is None:
            return
        info = d.get("info_dict") or {}
        filepath = info.get("filepath") or (info.get("__files_to_move") or {})
        if isinstance(filepath, dict):
            filepath = next(iter(filepath.values()), None)
        if not filepath:
            filepath = info.get("_filename")
        if not filepath:
            return
        item["file_path"] = filepath
        try:
            item["file_size_bytes"] = os.path.getsize(filepath)
        except OSError:
            item["file_size_bytes"] = info.get("filesize") or info.get("filesize_approx") or 0
        item["website"] = info.get("extractor_key") or info.get("extractor") or item.get("website", "Unknown")
        fmt_note = info.get("format") or info.get("ext") or ""
        item["format_info"] = fmt_note or item.get("format_info", "Unknown")
        # Item 6: capture the format yt-dlp *actually* downloaded (as
        # opposed to the selector we asked for). The fallback chain in
        # a format selector is silent; logging the actual ID lets the
        # user see if the exact requested format wasn't available.
        actual_format = info.get("format_id")
        if actual_format:
            item["actual_format_id"] = str(actual_format)

    def _on_debug_message(self, item_id: str, message: str) -> None:
        """Raw yt-dlp warnings worth showing the user. Currently just
        the thumbnail/embed ones forwarded by _ThumbnailAwareLogger.
        Cheap and unconditional: the logger already filters. The title
        prefix is redacted for private items - the message itself may
        also embed a title, so private items get a fully sanitized
        line rather than a partial one."""
        item = self.queue_items.get(item_id)
        if item and item.get("private"):
            self.log.emit(f"[private] yt-dlp: {message.split(':')[-1].strip()[:120]}")
            return
        title = item.get("title", item_id) if item else item_id
        self.log.emit(f"[{title}] {message}")

    def _release_worker(self, item_id: str) -> None:
        with self._inflight_done_cond:
            self._inflight_workers.pop(item_id, None)
            self._inflight_done_cond.notify_all()

    def _on_paused(self, item_id: str) -> None:
        # Read the domain from the in-flight record BEFORE releasing it
        # (see the _inflight_domains comment in __init__): the
        # queue_items entry may already be gone if the user removed this
        # item while it was Downloading.
        domain = self._inflight_domains.pop(item_id, "")
        self._release_worker(item_id)
        self.active_count -= 1
        self.cancel_events.pop(item_id, None)
        if domain and self.active_by_domain.get(domain, 0) > 0:
            self.active_by_domain[domain] -= 1
        item = self.queue_items.get(item_id)
        if item:
            # If the user removed this item while it was Downloading,
            # remove_item marked it and returned early; finish the job
            # now that the worker has actually stopped.
            if item.pop("_pending_removal", False):
                self._remove_item_impl(item_id)
                self.summary_changed.emit()
                self._try_start_next()
                return
            # Race guard: the worker raised PauseException, but before
            # this slot ran the user clicked Resume All — `resume_all`
            # cleared `pause_flags[id]` and `queue_paused`, and the
            # user's intent is "don't pause this after all". Re-queue
            # instead of pausing so the item keeps downloading rather
            # than requiring a second Resume All click.
            if not self.pause_flags.get(item_id, False) and not self.queue_paused:
                item["status"] = "Queued"
                item.pop("_status_text_override", None)
                self.pending_ids.append(item_id)
                self.item_changed.emit(item_id)
                self.log.emit(
                    f"Pause was rescinded before it took effect: {item['title']}"
                )
                self.summary_changed.emit()
                self._try_start_next()
                return
            item["status"] = "Paused"
            item.pop("_status_text_override", None)
            self.item_changed.emit(item_id)
            self.log.emit(
                f"Paused: {_log_safe(item, item['title'])} "
                "(resume to continue from where it left off)"
            )
            if item.get("group_id"):
                self.group_changed.emit(item["group_id"])
        self.summary_changed.emit()
        # _try_start_next is safe to call unconditionally here: it
        # returns immediately if queue_paused is True, so pausing the
        # last active download during a "Pause All" no longer backfills
        # the freed slot from the queue.
        self._try_start_next()

    def _on_finished(self, item_id: str, success: bool, error_message: str,
                      canceled: bool, duration: float) -> None:
        # Read the domain from the in-flight record BEFORE releasing it
        # (see the _inflight_domains comment in __init__): the
        # queue_items entry may already be gone if the user removed this
        # item while it was Downloading, and reading the domain from
        # there would skip the decrement and leak the per-domain slot
        # forever - silently stalling every future download from that
        # site until the app is restarted.
        domain = self._inflight_domains.pop(item_id, "")
        self._release_worker(item_id)
        self.active_count -= 1
        self.cancel_events.pop(item_id, None)
        self.pause_flags.pop(item_id, None)
        if domain and self.active_by_domain.get(domain, 0) > 0:
            self.active_by_domain[domain] -= 1

        item = self.queue_items.get(item_id)
        if item is None:
            self._try_start_next()
            return

        # If the user removed this item while it was Downloading,
        # remove_item marked it and returned early; finish the job now
        # that the worker has actually stopped. This is checked before
        # the success/failure branches below because a deferred removal
        # takes precedence: the user explicitly asked for the item to
        # go away, so we don't emit a history entry or popup for it.
        if item.pop("_pending_removal", False):
            self._remove_item_impl(item_id)
            self._try_start_next()
            return

        # The attempt is over one way or another - the reservation (if
        # any) is no longer needed; a successful file is now on disk and
        # will be caught by the filesystem check next time.
        self.release_reserved_title(item.get("reserved_folder"), item.get("reserved_title"))
        # Clear any transient label ("Canceling...") now that the
        # attempt has actually concluded - the item dict below always
        # sets `status` to a terminal value, but a stale override would
        # otherwise keep showing in its place (see also _on_paused).
        item.pop("_status_text_override", None)
        # The attempt is over (success, cancel, or failure) - clear
        # per-attempt byte/fragment counters here, once, rather than in
        # each of the three branches below, so a Failed/Canceled/Done
        # item's detail panel doesn't keep showing the last attempt's
        # in-flight numbers.
        for stale in ("downloaded_bytes", "total_bytes", "fragment_index", "fragment_count"):
            if stale == "downloaded_bytes" and item.get(stale) is not None:
                item["final_downloaded_bytes"] = item.get(stale)
            elif stale == "total_bytes" and item.get(stale) is not None:
                item["final_total_bytes"] = item.get(stale)
            item.pop(stale, None)

        if duration > 0:
            item["downloaded_time"] = duration
            final_size = item.get("file_size_bytes", 0) or item.get("downloaded_bytes", 0)
            if final_size > 0:
                item["average_speed"] = final_size / duration

        if item.pop("_restart_requested", False):
            self._restart_item_now(item_id)
            return

        if success and item.get("file_path") and not item.pop("_verification_finished", False):
            from core.media import should_auto_verify
            allowed, skip_reason = should_auto_verify(
                self._current_verification_rules(), item["file_path"], item.get("file_size_bytes") or None,
            )
            if not allowed:
                item["verification_status"] = "skipped"
                item["verification_error"] = skip_reason
                self.log.emit(
                    f"Verification skipped for "
                    f"{_log_safe(item, item['title'])}: {skip_reason}"
                )
                self._complete_download(item_id, success, error_message, canceled, duration)
                return
            # Phase 6.2: an abort event for the verification subprocess.
            # Registration happens BEFORE the async call so that a user
            # click landing between run_in_background's dispatch and the
            # slot running still finds the event and can set it.
            abort_event = threading.Event()
            self._verification_aborts[item_id] = abort_event
            item["status"] = "Verifying"
            item["verification_status"] = "running"
            self.item_changed.emit(item_id)
            self.log.emit(
                f"Verifying downloaded media: {_log_safe(item, item['file_path'])}"
            )
            run_in_background(
                _verify_downloaded_media, item["file_path"], abort_event,
                on_done=lambda result, iid=item_id, elapsed=duration: self._on_verified(
                    iid, elapsed, result,
                ),
                on_error=lambda message, iid=item_id, elapsed=duration: self._on_verification_error(  # type: ignore[misc]
                    iid, elapsed, message,
                ),
                # M27.4: run on the dedicated heavy pool so a burst of
                # link checks can't delay verification past the point
                # where the download's slot is already free.
                pool=heavy_pool,
                scheduler=self.scheduler,
            )
            self._try_start_next()
            return

        if success and not item.get("file_path"):
            item["verification_status"] = "unavailable"
            item["verification_error"] = tr(
                "The downloader did not report a final file path, so the output could not be verified.",
                "QueueManager",
            )
            self.log.emit(f"Media verification unavailable for {item['title']}: {item['verification_error']}")
            self.notify.emit(
                tr("Download Complete (not verified)", "QueueManager"),
                item["verification_error"],
                False,
            )

        # Item 8: stalled-download recovery. A stalled download gets
        # its cancel_event set by _check_for_stalls, which causes the
        # worker to raise CancelledError. That arrives here as
        # canceled=True, but the user didn't ask to cancel - the
        # download stalled. Convert it to a retryable "stalled"
        # failure so the auto-retry logic kicks in. The .part file is
        # kept (continuedl is still on), so the retry resumes rather
        # than restarting from byte 0.
        stall_category: Optional[str] = None
        if canceled and item.pop("_stall_kill_pending", False):
            success = False
            canceled = False
            error_message = (
                f"Download stalled for more than "
                f"{int(self._current_stall_timeout())}s"
            )
            stall_category = "stalled"

        self._complete_download(
            item_id, success, error_message, canceled, duration,
            category_override=stall_category,
        )

    def _on_verified(self, item_id: str, duration: float, result: dict) -> None:
        item = self.queue_items.get(item_id)
        if item is None:
            # Verification finished after the item was removed; the
            # abort event (if any) was cleaned up by remove_item.
            return
        # Always clear the abort event registration first, since we're
        # the only consumer and every code path below finishes with it
        # dead. If _on_verified never fires (e.g. worker crashed), the
        # event leaks until shutdown - acceptable, since shutdown's
        # final cleanups also clear it.
        self._verification_aborts.pop(item_id, None)

        # Deferred removal: the user removed this item while
        # verification was running; the abort event killed ffmpeg and
        # we now finish the removal that remove_item deferred.
        if item.pop("_pending_removal", False):
            self._remove_item_impl(item_id)
            self.summary_changed.emit()
            self._try_start_next()
            return

        # Aborted by user click (cancel or pause).
        if result.get("aborted"):
            action = item.pop("_verification_action", "cancel")
            if action == "pause":
                # Always pause. The previous "if not self.queue_paused:
                # re-queue" guard was wrong: a single-item pause via
                # pause_item() never sets queue_paused (that flag is
                # only set by pause_all), so a user pausing one
                # Verifying row was silently re-queued instead of
                # paused - the exact opposite of what they asked for.
                # The race with Resume All is benign: if Resume All
                # lands between the pause request and this slot
                # running, resume_all's targets list doesn't include
                # this item yet (its status is still "Verifying"), so
                # it lands in Paused and the user clicks Resume once
                # more - annoying, but correct.
                item["status"] = "Paused"
                item.pop("_status_text_override", None)
                item.pop("verification_status", None)
                item.pop("verification_error", None)
                self.item_changed.emit(item_id)
                self.log.emit(f"Paused during verification: {item.get('title', '')}")
                self.summary_changed.emit()
                self._try_start_next()
                return
            # Cancel: the file is on disk, so treat the download as
            # successful but record that verification was skipped. This
            # keeps the item out of the "Failed" bucket (the download
            # did complete) while making it clear that no verification
            # ran. History entry is emitted as Completed.
            item["_verification_finished"] = True
            item["verification_status"] = "unavailable"
            item["verification_error"] = tr("Verification was canceled.", "QueueManager")
            self.log.emit(f"Verification canceled: {item.get('title', '')}")
            self._complete_download(item_id, True, "", False, duration)
            return

        item["_verification_finished"] = True
        item["verification_status"] = "passed" if result.get("ok") else (
            "failed" if result.get("available") else "unavailable"
        )
        if result.get("sha256"):
            item["file_sha256"] = result["sha256"]
        if result.get("ok"):
            self.log.emit(
                f"Media verification passed: "
                f"{_log_safe(item, item.get('file_path') or '')}"
            )
            self._complete_download(item_id, True, "", False, duration)
        elif result.get("available"):
            message = tr("Post-download media verification failed: {error}", "QueueManager").format(
                error=result.get("error", tr("Unknown media decode error.", "QueueManager")),
            )
            self.log.emit(
                f"{_log_safe(item, item.get('title') or '')}: {message}"
                if item.get("private")
                else message
            )
            # category_override="verification": the ffmpeg decode error
            # text underneath `message` routinely contains substrings
            # ("timeout", "connection reset", "invalid data") that would
            # otherwise categorize this as network / timeout / ffmpeg.
            # Two of those are retryable, which is wrong here - see
            # _complete_download's docstring for why verification
            # failures must not auto-retry.
            self._complete_download(
                item_id, False, message, False, duration,
                category_override="verification",
            )
        else:
            message = result.get("error", tr("Media verification could not run.", "QueueManager"))
            item["verification_error"] = message
            self.log.emit(
                f"Media verification unavailable for "
                f"{_log_safe(item, item.get('file_path') or '')}: {message}"
            )
            self.notify.emit(
                tr("Download Complete (not verified)", "QueueManager"),
                f"{item.get('title', '')[:45]}: {message[:100]}",
                False,
            )
            self._complete_download(item_id, True, "", False, duration)

    def _current_scan_rules(self) -> dict:
        if self.scan_rules_provider is not None:
            try:
                return self.scan_rules_provider()
            except Exception:  # noqa: BLE001 - never let a settings read block a download finishing
                pass
        return self.scan_rules

    def _start_virus_scan(self, item_id: str, item: dict, error_message: str, canceled: bool, duration: float) -> bool:
        """Scan the finished file in the background. True when a scan was started (completion resumes in
        _on_scanned); False when no scan applies and the caller should finish the download as usual."""
        from core.scanner import find_scanner, scan_file, should_scan
        path = item.get("file_path")
        rules = dict(self._current_scan_rules())
        override = (item.get("options") or {}).get("_scan")
        if override == "never":
            return False
        if override == "always" and rules.get("mode", "Off") == "Off":
            rules["mode"] = "All files"
        if not path or not should_scan(rules, path):
            return False
        scanner = find_scanner()
        item["_scan_done"] = True
        if scanner is None:
            item["scan_status"] = "unavailable"
            return False
        abort_event = threading.Event()
        self._verification_aborts[item_id] = abort_event
        item["status"] = "Verifying"
        item["scan_status"] = "running"
        self.item_changed.emit(item_id)
        self.log.emit(f"Scanning with {scanner.label}: {_log_safe(item, path)}")
        run_in_background(
            scan_file, path, abort_event,
            on_done=lambda result, iid=item_id: self._on_scanned(iid, error_message, canceled, duration, result),
            on_error=lambda message, iid=item_id: self._on_scanned(  # type: ignore[misc]
                iid, error_message, canceled, duration, {"status": "error", "scanner": scanner.label, "detail": message}),
            pool=heavy_pool,
            scheduler=self.scheduler,
        )
        self._try_start_next()
        return True

    def _on_scanned(self, item_id: str, error_message: str, canceled: bool, duration: float, result: dict) -> None:
        item = self.queue_items.get(item_id)
        if item is None:
            return
        self._verification_aborts.pop(item_id, None)
        if item.pop("_pending_removal", False):
            self._remove_item_impl(item_id)
            self.summary_changed.emit()
            self._try_start_next()
            return
        status = result.get("status", "error")
        item["scan_status"] = status
        item["scan_detail"] = result.get("detail", "")
        item["scanner"] = result.get("scanner", "")
        if status in ("infected", "removed"):
            message = tr("Virus scan ({scanner}): {detail}", "QueueManager").format(
                scanner=result.get("scanner") or "scanner", detail=result.get("detail") or status)
            path = item.get("file_path")
            if status == "infected" and self._current_scan_rules().get("delete") and path:
                try:
                    os.remove(path)
                    item["scan_detail"] += " " + tr("The file was deleted.", "QueueManager")
                    message += " " + tr("The file was deleted.", "QueueManager")
                except OSError:
                    pass
            self.log.emit(f"{_log_safe(item, item.get('title', ''))}: {message}")
            self.notify.emit(tr("Virus found", "QueueManager"), f"{item.get('title', '')[:45]}: {message[:140]}", True)
            self._complete_download(item_id, False, message, False, duration, category_override="virus")
            return
        if status == "error":
            self.log.emit(f"Virus scan could not finish for {_log_safe(item, item.get('title', ''))}: "
                          f"{result.get('detail', '')}")
        self._complete_download(item_id, True, error_message, canceled, duration)

    def _current_verification_rules(self) -> dict:
        if self.verification_rules_provider is not None:
            try:
                return self.verification_rules_provider()
            except Exception:  # noqa: BLE001 - never let a settings read block a download finishing
                pass
        return self.verification_rules

    def _on_verification_error(self, item_id: str, duration: float, message: str) -> None:
        self._on_verified(item_id, duration, {
            "available": False, "ok": False, "error": message,
        })

    def _complete_download(self, item_id: str, success: bool, error_message: str,
                           canceled: bool, duration: float,
                           *, category_override: Optional[str] = None) -> None:
        """Finalize a download attempt.

        `category_override`, when set, replaces whatever categorize_error
        would have inferred from the raw error text with a specific
        category from constants.ERROR_CATEGORIES. Overridden failures
        are unconditionally non-retryable: the override exists to say
        "the caller knows better than the pattern matcher," and the
        only reason to override is to prevent a wrong auto-retry.

        Currently used only by the verification-failure path in
        _on_verified, where ffmpeg's decode error text often contains
        substrings that match the network or timeout categories and
        would otherwise trigger auto-retry on a file that already
        failed one decode pass."""
        item = self.queue_items.get(item_id)
        if item is None:
            self._try_start_next()
            return

        if success and not item.get("_scan_done") and self._start_virus_scan(item_id, item, error_message, canceled, duration):
            return

        from core.base import update_stats
        from core.utils import format_size

        try:
            if success:
                if self.proxy_pool is not None:
                    self.proxy_pool.report_success(item.get("_pool_proxy"))
                item["status"] = "Done"
                item["percentage"] = 100
                item["speed"] = None
                item["eta"] = None
                # Item 6: detect a silent format fallback. yt-dlp's
                # format selector falls back to "the next best" without
                # any signal to the caller. When the user requested a
                # *specific* format_id (via Advanced mode, the Format
                # Explorer, or a custom selector) and the file that
                # landed has a different video format_id, record a
                # warning the queue card and history entry will show.
                requested_selector = (item.get("options") or {}).get("format", "")
                requested_video = _requested_video_format_id(requested_selector)
                actual_format = item.get("actual_format_id")
                if requested_video and actual_format:
                    # yt-dlp reports actual_format as the merge result:
                    # "137" for a video-only format, "137+140" for a
                    # merged stream. Take the video component.
                    actual_video = str(actual_format).split("+")[0].split("-")[0]
                    if actual_video and actual_video != requested_video:
                        item["format_warning"] = tr(
                            "Requested format {wanted}, got {got}",
                            "QueueManager",
                        ).format(wanted=requested_video, got=actual_video)
                        self.log.emit(
                            f"Format fallback: {_log_safe(item, item['title'])} - "
                            f"{item['format_warning']}"
                        )
                self.item_changed.emit(item_id)
                # Item 6: surface the actual downloaded format. yt-dlp's
                # format selector falls back silently if the requested
                # format isn't available; logging the actual format_id
                # lets the user see when that happened (e.g. "requested
                # 1080p H.264, downloaded 720p H.264 because the 1080p
                # stream was region-locked").
                actual_format = item.get("actual_format_id")
                requested_selector = (item.get("options") or {}).get("format", "")
                if actual_format and requested_selector:
                    self.log.emit(
                        f"Finished: {_log_safe(item, item['title'])} "
                        f"(format {actual_format}; selector: {requested_selector!r})"
                    )
                else:
                    self.log.emit(f"Finished: {_log_safe(item, item['title'])}")
                if not item.get("private"):
                    self.history_entry.emit({
                        "title": item["title"], "website": item.get("website", "Unknown"),
                        "size": format_size(item.get("file_size_bytes", 0)),
                        "size_bytes": int(item.get("file_size_bytes") or 0),
                        # Container/extension, not the yt-dlp format
                        # string - see _container_label. The format
                        # string made every download its own "Top
                        # formats" bar in the stats dashboard.
                        "format": _container_label(item), "status": "Completed",
                        "folder": item.get("folder", ""), "file_path": item.get("file_path"),
                        "url": item["url"], "video_id": item.get("video_id"),
                        "file_sha256": item.get("file_sha256"),
                        "verification_status": item.get("verification_status", "unavailable"),
                        "scan_status": item.get("scan_status"),
                        "scan_detail": item.get("scan_detail", ""),
                        "verification_error": item.get("verification_error"),
                        "download_settings": _scrub_download_settings(
                            item.get("download_settings")
                        ),
                        "download_options": _history_safe_options(
                            item.get("options", {}), item.get("title", ""), item_id,
                        ),
                        # Item 6: carry the format warning into history
                        # so the entry can show a hint later.
                        "format_warning": item.get("format_warning"),
                    })
                    try:
                        update_stats(True, item.get("file_size_bytes", 0), duration,
                                     item.get("website", ""), item.get("format_info", ""))
                    except Exception as e:  # noqa: BLE001
                        # Belt-and-braces: update_stats already swallows
                        # its own internal failures, but a future change
                        # to it (or an unexpected input) shouldn't be
                        # allowed to skip the rest of the completion
                        # bookkeeping below.
                        self.log.emit(f"Stats update failed: {e}")
                    # M27.2: run the user-configured post-download
                    # command (config-file only — no UI yet). Gated on
                    # "not private" to match the private-mode contract
                    # that private downloads leave no trace and never
                    # touch external processes. Asynchronous so a slow
                    # command (up to 60 s) can't block the GUI.
                    self._run_post_download_actions(item_id, item)
                if self.notify_on_complete and not self.notify_only_when_all_done:
                    # R-Private: a tray balloon or toast bearing a
                    # private download's title defeats the point of
                    # private mode. The user opted into "leave no
                    # trace"; the OS notification center is a trace,
                    # and a system tray balloon can sit on screen for
                    # seconds with the title visible to anyone nearby.
                    if item.get("private"):
                        # No webhook for private items.
                        self.notify.emit(
                            tr("Private Download Complete", "QueueManager"),
                            tr("A private download finished.", "QueueManager"),
                            True,
                        )
                    else:
                        self.notify.emit(tr("Download Complete", "QueueManager"), item["title"][:50], True)
                        # Phase 7 item 11: fire the webhook signal.
                        # Private items skip this branch entirely; the
                        # webhook's payload would leak the title.
                        self.webhook_event.emit(
                            "per_download", item["title"], True,
                        )
            elif canceled:
                is_paused_for_shutdown = self._shutting_down
                item["status"] = "Paused" if is_paused_for_shutdown else "Canceled"
                self.item_changed.emit(item_id)
                self.log.emit(f"Canceled: {_log_safe(item, item['title'])}")
                # M11(a): emit a history row for user-cancelled items,
                # so the History tab's "Canceled" filter has something
                # to show. Skipped when the cancel is really a
                # shutdown-driven pause - that item is resumable and
                # will get a real terminal history row on the next run.
                if not is_paused_for_shutdown and not item.get("private"):
                    self.history_entry.emit({
                        "title": item["title"],
                        "website": item.get("website", "Unknown"),
                        "size": "Canceled",
                        "format": _container_label(item),
                        "status": "Canceled",
                        "folder": item.get("folder", ""),
                        "file_path": item.get("file_path"),
                        "file_sha256": item.get("file_sha256"),
                        "verification_status": item.get("verification_status"),
                        "scan_status": item.get("scan_status"),
                        "scan_detail": item.get("scan_detail", ""),
                        "url": item["url"],
                        "video_id": item.get("video_id"),
                        "download_settings": _scrub_download_settings(
                            item.get("download_settings")
                        ),
                        "download_options": _history_safe_options(
                            item.get("options", {}), item.get("title", ""), item_id,
                        ),
                    })
            else:
                error_info = categorize_error(error_message)
                if category_override:
                    # The caller knows better than the pattern matcher.
                    # A category_override is set when the failure came
                    # from a code path whose classification shouldn't be
                    # inferred from the raw error text.
                    #
                    # Respect the category's own retryable flag rather
                    # than unconditionally forcing False. Two current
                    # users:
                    #   * "verification" declares retryable=False - the
                    #     ffmpeg decode error text often contains
                    #     "timeout" or "connection reset" substrings
                    #     that would otherwise burn retry attempts
                    #     re-downloading a file that already failed
                    #     to decode.
                    #   * "stalled" declares retryable=True - a stalled
                    #     connection usually resolves on retry, and
                    #     because .part is kept the retry resumes
                    #     rather than restarting from byte 0.
                    #
                    # Manual retry from the queue (retry_item) never
                    # consults the retryable flag either way.
                    meta = ERROR_CATEGORIES.get(category_override) or {}
                    error_info = {
                        "icon": meta.get("icon", "?"),
                        "title": meta.get("title", category_override),
                        "suggestion": meta.get("suggestion", ""),
                        "category": category_override,
                        "retryable": bool(meta.get("retryable", False)),
                    }
                item["status"] = "Failed"
                item["error"] = error_message
                item["error_category"] = error_info["category"]
                item["error_title"] = error_info["title"]
                self.item_changed.emit(item_id)
                self.log.emit(
                    f"Failed: {_log_safe(item, item['title'])} - "
                    f"{error_info['icon']} {error_info['title']}: {error_message}"
                )

                if error_info["category"] == "proxy" and self.proxy_pool is not None:
                    # Set this proxy aside for a while; the retry (or the next download) uses another one.
                    self.proxy_pool.report_failure(item.get("_pool_proxy"))

                attempt = item.get("retry_count", 0) + 1
                item["retry_count"] = attempt

                policy = item.get("retry_policy") or self.retry_policy
                retry_key = RETRY_CATEGORY_KEYS.get(error_info["category"])
                max_retries = max(0, int(policy.get("max_retries", self.max_retries)))
                will_retry = (
                    error_info.get("retryable", False)
                    and retry_key
                    and policy.get(retry_key, False)
                    and attempt <= max_retries
                )

                # Only record the failure once we know this is the
                # final attempt. Every transient failure used to write
                # a history row, a stats entry, and pop a "Download
                # Failed" notification - so a download that eventually
                # succeeded on the third try showed two failed history
                # rows and one completed one, three stats entries, and
                # three popups. Retrying attempts are logged (below)
                # but not recorded; the stats/history/notify block
                # runs exactly once per logical download, whether that
                # ends in success or in a final failure.
                if will_retry:
                    delay = self._retry_delay(policy, attempt)
                    self.log.emit(f"  -> Transient error, auto-retry {attempt}/{max_retries} in {delay:.0f}s")
                    item["_status_text_override"] = ("retry_in", delay)
                    self.item_changed.emit(item_id)
                    # M9: register the timer so a subsequent Cancel can
                    # actually stop it. See _schedule_retry.
                    self._schedule_retry(item_id, delay)
                else:
                    if item.get("private"):
                        self.notify.emit(
                            tr("Private Download Failed", "QueueManager"),
                            tr("A private download failed. Open the queue for details.", "QueueManager"),
                            False,
                        )
                    else:
                        self.notify.emit(
                            tr("Download Failed", "QueueManager"), item["title"][:80], False,
                        )
                        # Phase 7 item 11: per-download failure webhook.
                        self.webhook_event.emit(
                            "queue_failed", item["title"], False,
                        )
                    if not item.get("private"):
                        try:
                            update_stats(False, 0, duration, item.get("website", ""))
                        except Exception as e:  # noqa: BLE001
                            self.log.emit(f"Stats update failed: {e}")
                        self.history_entry.emit({
                            "title": item["title"], "website": item.get("website", "Unknown"),
                            "size": "Failed", "format": _container_label(item),
                            "status": "Failed", "error_category": error_info["category"],
                            "folder": item.get("folder", ""),
                            "file_path": item.get("file_path"),
                            "file_sha256": item.get("file_sha256"),
                            "verification_status": item.get("verification_status"),
                            "scan_status": item.get("scan_status"),
                            "scan_detail": item.get("scan_detail", ""),
                            "url": item["url"],
                            "video_id": item.get("video_id"),
                            "download_settings": _scrub_download_settings(
                                item.get("download_settings")
                            ),
                            "download_options": _history_safe_options(
                                item.get("options", {}), item.get("title", ""), item_id,
                            ),
                        })

            if item.get("group_id"):
                self.group_changed.emit(item["group_id"])
            self.summary_changed.emit()
            self.overall_progress_changed.emit()

            if (
                self._queue_had_work
                and not self.queue_paused
                and not self.metered_hold
                and not self.battery_hold
                and self._queue_is_complete()
            ):
                self._queue_had_work = False
                if self.notify_on_complete:
                    self.notify.emit(
                        tr("Queue Complete", "QueueManager"),
                        tr("All queued downloads have finished.", "QueueManager"),
                        True,
                    )
                # Phase 5 item 8: separate signal so main.py can drive
                # a completion action without depending on notify's
                # message content. Never fires while the queue is
                # paused or held - a hold is "waiting to run", not
                # "finished".
                self.queue_complete.emit()
                # Phase 7 item 11: queue-complete webhook. Fired here
                # (not from the notify branch) so it doesn't depend on
                # notify_on_complete being enabled - the webhook has
                # its own subscriber list.
                self.webhook_event.emit(
                    "queue_complete", "", True,
                )
        finally:
            # Safety net: whatever happens inside the block above - a
            # malformed stats file, a Qt signal with a broken receiver,
            # an unexpected bug in a notification handler - the queue's
            # scheduler must still be told that a slot just freed up.
            # Before this was a finally, an exception anywhere in the
            # body skipped the existing _try_start_next() call and left
            # the queue stalled: no queued item would start until some
            # unrelated event (a new enqueue, a pause/resume click, the
            # 15-second timer if it happened to be armed) fired the
            # scheduler again.
            self._try_start_next()

    def _run_post_download_actions(self, item_id: str, item: dict) -> None:
        """Rules first (convert / remux / move), then the command, so the
        command sees the file where it finally ended up."""
        rules: List[Any] = []
        provider = self.post_download_rules_provider
        if provider is not None:
            try:
                from core.media import normalize_rules
                rules = normalize_rules(provider())
            except Exception as e:  # noqa: BLE001
                self.log.emit(f"Post-download rules provider failed: {e}")
        file_path = item.get("file_path")
        if not rules or not file_path or self._shutting_down:
            self._maybe_run_post_download_command(item)
            return
        from core.media import run_rules
        run_in_background(
            run_rules, rules, file_path, item.get("website", ""), self._rules_abort,
            on_done=lambda result: self._on_post_rules_done(item_id, item, result),
            on_error=lambda message: self._on_post_rules_error(item, message),
            pool=heavy_pool,
            scheduler=self.scheduler,
        )

    def _on_post_rules_error(self, item: dict, message: str) -> None:
        self.log.emit(f"Post-download rules failed for {item.get('title', '')!r}: {message}")
        self._maybe_run_post_download_command(item)

    def _on_post_rules_done(self, item_id: str, item: dict, result: dict) -> None:
        title = item.get("title", "")
        for step in result.get("steps", []):
            if not step["ok"]:
                self.log.emit(f"Rule '{step['rule']}' failed for {title!r}: {step['error']}")
            elif not step["skipped"]:
                self.log.emit(f"Rule '{step['rule']}' applied to {title!r}.")
        old_path = item.get("file_path")
        final = result.get("final_path")
        if result.get("changed") and final and old_path and not os.path.exists(old_path):
            item["file_path"] = final
            try:
                item["file_size_bytes"] = os.path.getsize(final)
            except OSError:
                pass
            if item_id in self.queue_items:
                self.item_changed.emit(item_id)
            self.file_relocated.emit(old_path, final)
        self._maybe_run_post_download_command(item)

    def _maybe_run_post_download_command(self, item: dict) -> None:
        """M27.2: run the user-configured post-download command (if any)
        on a completed file. Called only from the success branch of
        _complete_download, only for non-private items. Runs in the
        background so a long-running command can't freeze the GUI."""
        provider = self.post_download_command_provider
        if provider is None:
            return
        try:
            command = (provider() or "").strip()
        except Exception as e:  # noqa: BLE001
            self.log.emit(f"Post-download command provider failed: {e}")
            return
        if not command:
            return
        file_path = item.get("file_path")
        if not file_path:
            return
        title = item.get("title", "")
        self.log.emit(f"Running post-download command for {title!r}")
        from core.utils import run_post_download_command
        run_in_background(
            run_post_download_command, command, file_path, 60.0,
            on_done=lambda result, t=title: self._on_post_download_command_done(t, result),
            pool=heavy_pool,
            scheduler=self.scheduler,                # the log line is written on the event thread, like the rest
        )

    def _on_post_download_command_done(self, title: str, result) -> None:
        ok, message = result
        if ok:
            self.log.emit(f"Post-download command completed for {title!r}.")
        else:
            self.log.emit(f"Post-download command failed for {title!r}: {message}")

    def _auto_retry_item(self, item_id: str) -> None:
        # M9: pop this item's timer from the registry first. The timer
        # has just fired (single-shot) and we are its only consumer.
        # Removing it here keeps the registry from growing across many
        # retries, and means a subsequent cancel_item / remove_item on
        # the same id doesn't try to stop an already-fired timer.
        timer = self._retry_timers.pop(item_id, None)
        if timer is not None:
            timer.deleteLater()

        item = self.queue_items.get(item_id)
        if not item or item["status"] != "Failed":
            return
        policy = item.get("retry_policy") or self.retry_policy
        retry_key = RETRY_CATEGORY_KEYS.get(item.get("error_category", ""))
        if not retry_key or not policy.get(retry_key, False):
            return
        # Re-derive retryable from the item's stored error message.
        # The scheduled callback runs on a later event-loop turn, and
        # the item could have been re-categorised (or a future code
        # path could schedule this without going through
        # _complete_download's guard first) - so trusting only the
        # category here would silently re-open the "404 retried three
        # times" bug. categorize_error() is deterministic and cheap,
        # so re-running it is safer than snapshotting a flag on the
        # item just for this one check.
        error_info = categorize_error(item.get("error", "") or "")
        if not error_info.get("retryable", False):
            return
        attempt = item.get("retry_count", 0)
        if attempt > int(policy.get("max_retries", self.max_retries)):
            return
        self.retry_item(item_id, is_auto=True)

    @staticmethod
    def _retry_delay(policy: dict, attempt: int) -> float:
        raw_schedule = policy.get("retry_delay_schedule", "")
        if isinstance(raw_schedule, str) and raw_schedule.strip():
            delays = []
            for value in raw_schedule.split(","):
                try:
                    delay = float(value.strip())
                except ValueError:
                    continue
                if delay > 0:
                    delays.append(delay)
            if delays:
                return min(delays[min(max(0, attempt - 1), len(delays) - 1)], 3600.0)
        try:
            delay = float(policy.get("retry_delay_seconds", RETRY_BACKOFF_BASE_SECONDS))
        except (TypeError, ValueError):
            delay = RETRY_BACKOFF_BASE_SECONDS
        return min(max(1.0, delay), 3600.0)

    # ==================================================================
    # Item actions
    # ==================================================================

    def get_item(self, item_id: str) -> Optional[dict]:
        return self.queue_items.get(item_id)

    def apply_session_options(self, item_id: str, session_options: dict) -> None:
        """Splices credential-bearing yt-dlp options into a restored item.

        R2: proxy/cookies/etc. are filtered out of the on-disk queue-state
        file (see persistence._QUEUE_SECRET_OPTION_KEYS), so an item
        restored at startup is missing them. main.py calls this for each
        restored item with whatever the live settings/panel currently has,
        so the download can still authenticate. A later proxy change is
        therefore picked up by the next restore, rather than a stale
        credential sitting on disk from whenever the item was queued."""
        item = self.queue_items.get(item_id)
        if item is None:
            return
        # source_address / force_ipv4 / force_ipv6 are exclusively
        # controlled by the *current* session - they survive the
        # queue-state scrub (persistence only strips credentials), so
        # a restored item still carries whatever value the previous
        # session had. _current_session_options() omits them when the
        # user hasn't set them (its "pop-then-set" comment describes
        # the intent), but a plain .update() would leave the stale
        # value on the item - i.e. a user who clears source_address
        # in Options would find restored items still using the old
        # address. Clear the three keys first so an empty current
        # setting genuinely clears them.
        #
        # The empty-session_options case is deliberately NOT short-
        # circuited: "the user cleared every credential" is exactly
        # the situation where the exclusive-key clear has to run, so
        # returning early on `not session_options` would leave the
        # stale value in place for the one caller that most needs it
        # removed. A caller with nothing to splice in still needs the
        # clear to happen, and .update({}) is a no-op.
        for _exclusive_key in ("source_address", "force_ipv4", "force_ipv6"):
            item["options"].pop(_exclusive_key, None)
        item["options"].update(session_options)
        self.item_changed.emit(item_id)

    def get_group(self, group_id: str) -> Optional[dict]:
        return self._groups.get(group_id)

    def _group_title_for(self, group_id: Optional[str]) -> Optional[str]:
        """Looks up the current title of a group, so callers about to
        remove an item can remember it across the removal. Needed because
        removing the *last* child of a group tears the group down
        entirely (GroupTracker.remove_child returns "removed"), and a
        subsequent enqueue with the same group_id would recreate it with
        the default "Playlist" name - silently losing whatever the user
        had named it (the real playlist title, or a batch they'd
        renamed)."""
        if not group_id:
            return None
        group = self._groups.get(group_id)
        if isinstance(group, dict):
            return group.get("title") or group.get("name")
        return None

    def pause_item(self, item_id: str) -> None:
        """Pauses an item.

        Two valid states:
          * Downloading - the pause flag is set and the download worker's
            progress hook raises PauseException at the next chunk
            boundary. Partial bytes are kept for later resume.
          * Verifying - the download is done but a (potentially long)
            ffmpeg decode is running. Pause here aborts the decode via
            the item's verification abort event; resume re-runs it
            (the download itself is a no-op on the second pass because
            yt-dlp sees the output file already on disk).

        Deliberately does NOT set self.queue_paused for either case:
        pausing a single row is a per-row action, and the scheduler is
        still free to fill the paused row's slot from the queue."""
        item = self.queue_items.get(item_id)
        if not item:
            return

        # Verify-pause path: signal the running ffmpeg decode to stop.
        # We set a per-item action hint so _on_verified knows which
        # terminal state to move the item to when the abort lands.
        if item["status"] == "Verifying":
            abort = self._verification_aborts.get(item_id)
            if abort is not None:
                item["_verification_action"] = "pause"
                item["_status_text_override"] = ("pausing", None)
                self.item_changed.emit(item_id)
                self.log.emit(f"Pausing verification: {_log_safe(item, item['title'])}")
                abort.set()
            return

        # Download-pause path. The pause flag is consulted by BOTH the
        # progress hook (fires during download) and the postprocessor
        # hook (fires between FFmpeg steps). The behaviour differs:
        #
        #   * During download: pause takes effect at the next chunk
        #     boundary - typically sub-second.
        #   * During post-processing (merge, remux, embed): FFmpeg's
        #     subprocess can't be interrupted mid-encode, so pause
        #     takes effect at the NEXT step boundary. For a stream-copy
        #     merge that's still sub-second; for a full re-encode it's
        #     the remaining runtime.
        #
        # Users staring at a "Pausing..." label during a long merge
        # have no way to know whether the pause is stuck or deferred.
        # Detect "we're in PP" (status override is ("processing", None),
        # set by the progress hook when the download phase finished)
        # and surface a distinct message.
        if item["status"] != "Downloading" or item_id not in self.pause_flags:
            return
        current_override = item.get("_status_text_override")
        # Item C.11 follow-up: a second pause click while the first is
        # still pending must not downgrade the message. If we're already
        # showing "Pausing..." (plain or after-PP), we've already done
        # the work of setting pause_flags and picking the message;
        # repeating it would only lose information (the after-PP variant
        # downgrades to plain "Pausing..." because the override is no
        # longer "processing").
        if isinstance(current_override, tuple) and len(current_override) >= 1:
            if current_override[0] in ("pausing", "pausing_after_pp"):
                return
        self.pause_flags[item_id] = True
        in_postprocessing = (
            isinstance(current_override, tuple)
            and len(current_override) >= 1
            and current_override[0] == "processing"
        )
        item["_status_text_override"] = (
            ("pausing_after_pp", None) if in_postprocessing else ("pausing", None)
        )
        self.item_changed.emit(item_id)
        if in_postprocessing:
            self.log.emit(
                f"Pausing: {_log_safe(item, item['title'])} - will take effect "
                "after the current post-processing step finishes (FFmpeg "
                "can't be interrupted mid-encode)"
            )
        else:
            self.log.emit(f"Pausing: {_log_safe(item, item['title'])}")

    def resume_item(self, item_id: str) -> None:
        item = self.queue_items.get(item_id)
        if not item or item["status"] != "Paused":
            return
        # _on_paused() pops this item's cancel_event (the download that
        # just stopped no longer needs one); a fresh one is required
        # before this item can run again, or _start_worker's lookup
        # raises KeyError. (The original Tk app had the same gap, but
        # its progress hook used dict.get() instead of indexing, which
        # silently no-opped cancellation for resumed items rather than
        # crashing - recreating the event here is strictly better than
        # reproducing that silent loss of functionality.)
        self.cancel_events[item_id] = threading.Event()
        self.pause_flags[item_id] = False
        item["status"] = "Queued"
        item.pop("_status_text_override", None)
        self.pending_ids.append(item_id)
        self.item_changed.emit(item_id)
        self.log.emit(f"Resuming: {_log_safe(item, item['title'])}")
        if item.get("group_id"):
            self.group_changed.emit(item["group_id"])
        self.summary_changed.emit()
        # Note: this does NOT clear self.queue_paused. If the whole queue
        # was paused, individual resumes leave the queue held until the
        # user clicks "Resume All" - that's the intended contract of a
        # global pause, and clearing it here would silently un-pause the
        # queue behind the user's back.
        self._try_start_next()

    def cancel_item(self, item_id: str) -> None:
        """Cancels an item.

        Five non-terminal states are cancellable:
          * Downloading - the cancel event is set and the progress hook
            raises CancelledError at the next chunk boundary.
          * Verifying - the download is done; the running ffmpeg decode
            is aborted via the item's verification abort event. The
            resulting file is treated as a successful download with
            verification "unavailable" (see _on_verified).
          * Queued - there is no worker yet, so there is nothing to
            signal. Remove the item outright. The old code fell through
            to "set the cancel event and paint Canceling…", but a
            Queued item has no worker running its progress hook to
            observe the event - the label stuck forever and the row
            stayed in the queue.
          * Paused - the worker already stopped; remove the item
            outright, which is what the user means by "cancel".
          * Failed with an auto-retry timer pending - cancel the timer
            first, then remove the item. Without this branch the retry
            fired unconditionally a few seconds later (its callback
            only checked that status was still "Failed", and nothing
            during a cancel changes it) and the user's Cancel appeared
            to have done nothing.

        Terminal states (Done, Canceled, plain Failed) are no-ops: no
        in-flight work, nothing scheduled. Use remove_item for the
        "take it off the list" case in those states."""
        item = self.queue_items.get(item_id)
        if item is None:
            return

        status = item["status"]

        if status == "Verifying":
            abort = self._verification_aborts.get(item_id)
            if abort is not None:
                item["_verification_action"] = "cancel"
                item["_status_text_override"] = ("canceling", None)
                self.item_changed.emit(item_id)
                self.log.emit(f"Canceling verification: {_log_safe(item, item['title'])}")
                abort.set()
            return

        if status == "Downloading":
            event = self.cancel_events.get(item_id)
            if event:
                event.set()
                item["_status_text_override"] = ("canceling", None)
                self.item_changed.emit(item_id)
                self.log.emit(f"Canceling: {_log_safe(item, item['title'])}")
            return

        if status in ("Queued", "Paused"):
            # No worker to signal; remove immediately. remove_item
            # handles group teardown, reservation release, and the
            # item_removed signal the widget needs to drop the card.
            self.remove_item(item_id)
            return

        if item_id in self._retry_timers:
            # Failed with an auto-retry pending: kill the timer, then
            # remove the item. _remove_item_impl also calls
            # _cancel_retry_timer (belt-and-braces), but being explicit
            # here makes the "Cancel is final" guarantee obvious in
            # this method.
            self._cancel_retry_timer(item_id)
            self.remove_item(item_id)
            return

        # Done / Canceled / plain Failed: no in-flight work, nothing
        # scheduled. No-op.

    def restart_item(self, item_id: str) -> bool:
        item = self.queue_items.get(item_id)
        if not item:
            return False
        if item["status"] == "Downloading":
            item["_restart_requested"] = True
            self.cancel_item(item_id)
            self.log.emit(f"Restart requested: {_log_safe(item, item['title'])}")
            return True
        if item["status"] not in ("Queued", "Paused", "Failed", "Canceled", "Done"):
            return False
        if item["status"] == "Done" and item.get("file_path") and Path(item["file_path"]).exists():
            return False
        self._restart_item_now(item_id)
        return True

    def _restart_item_now(self, item_id: str) -> None:
        item = self.queue_items.get(item_id)
        if item is None:
            return
        if item_id in self.pending_ids:
            self.pending_ids.remove(item_id)
        self._clear_partial_download_files(item)
        self.release_reserved_title(item.get("reserved_folder"), item.get("reserved_title"))
        self.add_reservation(item.get("reserved_folder"), item.get("reserved_title"))

        for key in (
            "error", "error_category", "error_title", "_status_text_override",
            "downloaded_bytes", "total_bytes", "final_downloaded_bytes", "final_total_bytes",
            "fragment_index", "fragment_count", "connection_count",
            "speed_history", "_speed_last", "segments", "segments_total",
        ):
            item.pop(key, None)
        item.update({
            "status": "Queued", "percentage": 0, "speed": None, "eta": None,
            "average_speed": None, "peak_speed": None, "downloaded_time": 0.0,
            "retry_count": 0,
        })
        item.pop("_restart_requested", None)
        # A fresh run must be scanned and verified again, and must not inherit the last run's results.
        for stale in ("_scan_done", "_verification_finished", "scan_status", "scan_detail", "scanner",
                      "verification_status", "verification_error", "file_sha256", "format_warning",
                      "actual_format_id", "_stall_kill_pending", "waiting_for"):
            item.pop(stale, None)
        item["file_path"] = None
        item["file_size_bytes"] = 0
        self.cancel_events[item_id] = threading.Event()
        self.pause_flags[item_id] = False
        self.pending_ids.append(item_id)
        self.item_changed.emit(item_id)
        if item.get("group_id"):
            self.group_changed.emit(item["group_id"])
        self.log.emit(f"Restarted from the beginning: {_log_safe(item, item['title'])}")
        self.summary_changed.emit()
        self.overall_progress_changed.emit()
        self._try_start_next()

    def cleanup_partial_files(self, item_id: str) -> None:
        """Public entry point for the queue-widget's "Clean Up Partial
        Files" action. Safe to call on any item; the underlying helper
        is a no-op when there's no anchor to work from."""
        item = self.queue_items.get(item_id)
        if item is None:
            return
        self._clear_partial_download_files(item)

    def find_orphaned_partials(self, folder: str) -> list:
        """Item 12: find .part / .ytdl / .aria2 files in `folder` that
        don't belong to any queue item.

        Ownership is determined the same way
        _clear_partial_download_files determines it, just in bulk:
        each item contributes its recorded file_path (with partial
        suffixes attached) and its title-anchored outtmpl matches.
        Any partial file on disk that no item claims is considered
        orphaned.

        Safety: if an item's outtmpl has no %(title)s anchor and no
        file_path is recorded, that item contributes nothing to the
        owned set - which means files that would have belonged to it
        are never flagged as orphaned. That's the right failure mode:
        leaving a stray .part behind is recoverable, but deleting a
        live download's partial is not.

        Returns a sorted list of Path objects. Non-recursive: only
        scans the immediate folder, matching the safety scope of
        _clear_partial_download_files (which never touches anything
        outside the item's own folder either)."""
        folder_path = Path(folder).resolve()
        if not folder_path.is_dir():
            return []

        owned: set = set()

        for item in self.queue_items.values():
            # Path-based ownership: file_path + partial suffixes.
            fp = item.get("file_path")
            if fp:
                try:
                    fp_resolved = Path(fp).resolve()
                except OSError:
                    fp_resolved = None
                if fp_resolved is not None:
                    for suffix in (".part", ".ytdl", ".aria2"):
                        owned.add(str(fp_resolved) + suffix)
                    try:
                        for match in fp_resolved.parent.glob(
                            glob.escape(fp_resolved.name) + ".part-Frag*",
                        ):
                            try:
                                owned.add(str(match.resolve()))
                            except OSError:
                                pass
                    except (OSError, ValueError):
                        pass

            # A direct download writes "<name>.part" before it has any recorded file_path; while it is still
            # active, that file is not an orphan, whatever number was added to the name.
            if (item.get("options") or {}).get("_job_kind") == "direct" and item.get("status") not in (
                    "Done", "Failed", "Canceled"):
                name = str((item.get("options") or {}).get("direct_filename") or item.get("title") or "")
                stem = Path(name).stem
                where = Path(item.get("folder") or folder_path)
                if stem:
                    try:
                        for match in where.glob(glob.escape(stem) + "*.part"):
                            owned.add(str(match.resolve()))
                    except (OSError, ValueError):
                        pass
            # Outtmpl-based ownership: expand the pattern, match siblings.
            outtmpl = (item.get("options") or {}).get("outtmpl")
            if isinstance(outtmpl, dict):
                outtmpl = outtmpl.get("default")
            if not isinstance(outtmpl, str) or "%(title)s" not in outtmpl:
                continue
            try:
                safe_title = yt_dlp.utils.sanitize_filename(
                    item.get("title") or "untitled", restricted=False,
                )
            except Exception:
                safe_title = sanitize_filename(item.get("title") or "untitled")

            wildcard = "__YTDLP_GLOB_WILDCARD__"
            pattern = outtmpl.replace("%(title)s", safe_title)
            pattern = re.sub(r"%\([^)]+\)(?:0?\d+)?[a-zA-Z]", wildcard, pattern)
            pattern = glob.escape(pattern).replace(wildcard, "*")

            pattern_path = Path(pattern)
            if pattern_path.is_absolute():
                search_root = pattern_path.parent
                base_pattern = pattern_path.name
            else:
                item_folder = item.get("folder")
                search_root = Path(item_folder) if item_folder else folder_path
                base_pattern = pattern_path.name

            # Refuse a pattern that's nothing but wildcards - the same
            # belt-and-braces guard _clear_partial_download_files uses.
            if not re.search(r"[A-Za-z0-9]", base_pattern):
                continue

            for suffix in (
                ".part", ".part.*", ".ytdl", ".aria2",
                ".part-Frag*", ".part-Frag*.ytdl",
            ):
                try:
                    for match in search_root.glob(base_pattern + suffix):
                        try:
                            owned.add(str(match.resolve()))
                        except OSError:
                            pass
                except (OSError, ValueError):
                    continue

        # Scan the target folder for partials.
        candidates: set = set()
        for suffix in ("*.part", "*.ytdl", "*.aria2", "*.part-Frag*"):
            try:
                candidates.update(folder_path.glob(suffix))
            except (OSError, ValueError):
                continue

        orphaned = []
        for candidate in candidates:
            try:
                resolved = candidate.resolve()
            except OSError:
                continue
            if not resolved.is_file():
                continue
            if str(resolved) in owned:
                continue
            orphaned.append(resolved)
        return sorted(orphaned)

    def delete_orphaned_partials(self, paths: list) -> tuple:
        """Item 12: delete the given orphaned partial files. Returns
        (deleted_count, error_messages). Errors are non-fatal - one
        locked file shouldn't stop the rest of the sweep."""
        deleted = 0
        errors: list = []
        for p in paths:
            try:
                if p.is_file():
                    p.unlink()
                    deleted += 1
            except OSError as e:
                errors.append(f"{p}: {e}")
        return deleted, errors

    def _clear_partial_download_files(self, item: dict) -> None:
        """Remove this item's leftover partial files from disk.

        Called before re-starting an item so a fresh download doesn't
        silently resume a corrupted .part that was left by the previous
        attempt. Getting this wrong is worse than doing nothing, so the
        function is deliberately conservative:

          * It prefers the item's own recorded output path
            (item["file_path"], set by _on_file_ready /
            _on_postprocessor) whenever it's present. That's the exact
            filename yt-dlp reported, so no template expansion or
            wildcard inference is needed to identify it.

          * It only falls back to expanding the output template when
            the template contains %(title)s. That field is what anchors
            the pattern to *this* item; without it, every other yt-dlp
            field in the template becomes a wildcard and the resulting
            pattern can match any file in the folder. The old
            implementation did exactly that and would happily delete
            every ".part" file in the directory when asked to restart
            an item whose template was, say, "%(id)s.%(ext)s".

          * Even with an anchor, it refuses to proceed if the derived
            pattern contains no literal alphanumeric character. A
            pattern like "*.*" or "*" is a signal that the anchor was
            lost somewhere upstream - deleting on it would be
            collateral damage with extra steps.

          * Every candidate is resolved and checked to lie inside the
            item's own folder (or the pattern's own parent, when the
            template was absolute) before being unlinked, and only
            regular files are removed. A template like
            "../../%(title)s.%(ext)s" therefore can't reach outside
            where it should.

        A skipped cleanup is logged but not treated as an error: a
        stale .part on disk is annoying, but deleting a stranger's
        partial download because we guessed at a filename is not
        recoverable."""
        options = item.get("options") or {}
        output_template = options.get("outtmpl")
        if isinstance(output_template, dict):
            output_template = output_template.get("default")

        # Prefer the exact path yt-dlp reported. When present this is
        # all we need, and it's the common case for anything that got
        # far enough along to have a file_path set.
        known_path = item.get("file_path")
        base_pattern: Optional[str] = None
        folder_path: Optional[Path] = None

        if isinstance(known_path, str) and known_path:
            known = Path(known_path)
            base_pattern = known.name
            folder_path = known.parent

        if base_pattern is None:
            if not isinstance(output_template, str) or "%(title)s" not in output_template:
                # No usable anchor: nothing tells us which files on
                # disk belong to this item. Leave them alone.
                self.log.emit(
                    "Not removing leftover partial files for "
                    f"{item.get('title', 'item')!r}: no recorded output path, "
                    "and its filename template has no %(title)s field to "
                    "anchor a safe pattern on."
                )
                return

            try:
                safe_title = yt_dlp.utils.sanitize_filename(
                    item.get("title") or "untitled", restricted=False,
                )
            except Exception:
                safe_title = sanitize_filename(item.get("title") or "untitled")

            wildcard = "__YTDLP_GLOB_WILDCARD__"
            pattern = output_template.replace("%(title)s", safe_title)
            pattern = re.sub(r"%\([^)]+\)(?:0?\d+)?[a-zA-Z]", wildcard, pattern)
            pattern = glob.escape(pattern).replace(wildcard, "*")

            pattern_path = Path(pattern)
            base_pattern = pattern_path.name
            if pattern_path.is_absolute():
                folder_path = pattern_path.parent
            else:
                folder = item.get("folder")
                folder_path = Path(folder) if isinstance(folder, str) and folder else Path.cwd()

        # Refuse a pattern that's nothing but wildcards and punctuation.
        # This is the belt to the %(title)s brace above: if a future
        # edit lets an unanchored pattern through, this is the last
        # line of defence before it becomes a `*.*` delete.
        if not re.search(r"[A-Za-z0-9]", base_pattern or ""):
            self.log.emit(
                "Not removing leftover partial files for "
                f"{item.get('title', 'item')!r}: derived pattern "
                f"{base_pattern!r} has no literal characters and would "
                "match every file in the folder."
            )
            return

        if folder_path is None:
            # Shouldn't happen given the branches above, but keep the
            # contract honest rather than crashing.
            return

        partial_suffixes = (
            ".part", ".part.*", ".ytdl", ".aria2", ".part-Frag*", ".part-Frag*.ytdl",
        )
        roots = [base_pattern]
        # yt-dlp names partials "<final>.<ext>.part" and similar, so a
        # ".*"-suffixed template pattern also needs the bare form
        # ("<title>.part" without an extension) tried.
        if base_pattern.endswith(".*"):
            roots.append(base_pattern[:-2])

        candidates: Set[Path] = set()
        for root in roots:
            for suffix in partial_suffixes:
                try:
                    candidates.update(folder_path.glob(root + suffix))
                except (OSError, ValueError):
                    continue

        try:
            scope_resolved = folder_path.resolve()
        except OSError:
            return

        for candidate in candidates:
            try:
                resolved = candidate.resolve()
            except OSError:
                continue
            # Scope guard: never touch anything that resolves outside
            # the item's own folder. Path.resolve() collapses symlinks,
            # so a candidate that points elsewhere is skipped rather
            # than followed. `resolved == scope_resolved` is rejected
            # too - we delete files, not the folder itself.
            if resolved == scope_resolved or scope_resolved not in resolved.parents:
                continue
            try:
                if resolved.is_file():
                    resolved.unlink()
            except OSError as error:
                self.log.emit(f"Could not remove partial file {resolved}: {error}")

    def delete_downloaded_file(self, item_id: str) -> bool:
        item = self.queue_items.get(item_id)
        if not item or item["status"] != "Done" or not item.get("file_path"):
            return False
        path = Path(item["file_path"])
        try:
            path.unlink()
        except OSError as error:
            self.log.emit(f"Could not delete {path}: {error}")
            return False
        item["file_path"] = None
        item["file_size_bytes"] = 0
        self.item_changed.emit(item_id)
        self.log.emit(f"Deleted downloaded file: {path}")
        return True

    def remove_item(self, item_id: str, keep_partials: bool = False) -> Optional[dict]:
        """Removes the item and returns a snapshot dict (for undo), or
        None if it didn't exist.

        For an item whose status is not "Downloading", the removal
        happens immediately - pending_ids/cancel_events/pause_flags are
        cleaned up, item_removed fires, summary_changed fires.

        For a Downloading item, the worker is still running and its
        signals will fire later. Rather than pop the item out from under
        the worker (which is what used to leak the per-domain slot:
        _on_finished found item is None and skipped the active_by_domain
        decrement, so after one such removal every later download from
        that site stayed Queued until the app was restarted), this
        defers: the item is marked _pending_removal, cancel_item is
        called, and the snapshot is returned immediately (a copy, since
        the live dict is still going to be mutated by the worker's
        handlers). The actual removal happens in _on_finished/_on_paused
        once the worker has actually stopped, at which point
        item_removed fires and the widget drops the row.

        A second call on an item that's already pending removal returns
        None (idempotent - nothing new to undo)."""
        item = self.queue_items.get(item_id)
        if item is None:
            return None

        if item["status"] in ("Downloading", "Verifying"):
            if item.get("_pending_removal"):
                # Already deferred; nothing new to do or to hand back.
                return None
            item["_pending_removal"] = True
            # Abort whichever worker is running. cancel_item handles the
            # two cases internally (cancel event for Downloading, abort
            # event for Verifying); the result will arrive at
            # _on_finished or _on_verified respectively, both of which
            # check for _pending_removal and finish the removal.
            self.cancel_item(item_id)
            # Shallow copy: the caller's undo snapshot shouldn't be
            # mutated by the worker's progress handlers between now and
            # when the row actually disappears.
            return dict(item)

        return self._remove_item_impl(item_id, keep_partials)

    def _remove_item_impl(self, item_id: str, keep_partials: bool = False) -> Optional[dict]:
        """The unconditional removal path. Callers must have already
        decided this item is safe to remove right now (not Downloading,
        or the worker has already stopped and _on_finished/_on_paused
        has run its cleanup)."""
        # M9: drop any pending auto-retry timer for this item. A direct
        # remove_item on a Failed-with-retry-pending row (from the
        # widget's Remove action, cancel_all, or remove_group) must
        # also stop the timer; otherwise it fires a few seconds later
        # on an item that's no longer in queue_items. _auto_retry_item
        # guards against that, but the timer object leaks and "remove"
        # is supposed to be final.
        self._cancel_retry_timer(item_id)
        if item_id in self.pending_ids:
            try:
                self.pending_ids.remove(item_id)
            except ValueError:
                pass
        item = self.queue_items.pop(item_id, None)
        self.cancel_events.pop(item_id, None)
        self.pause_flags.pop(item_id, None)
        if item is not None:
            self.release_reserved_title(item.get("reserved_folder"), item.get("reserved_title"))
            # Sweep leftovers when the user removes a dead row.
            # Retry and Restart are the "try again" paths — those keep
            # partials so a resume is possible. Remove on a Canceled/
            # Failed row means "I'm done with this", and the user is
            # about to lose all UI reference to the file. Without this
            # sweep, every cancelled download leaks its .part / .ytdl /
            # .aria2 control file for the lifetime of the filesystem.
            # Done items are excluded: their file is the output, not a
            # temp, and deleting it here would surprise a user who
            # meant only "hide this row".
            # (retry_item passes keep_partials: it re-queues the same download and decides itself.)
            if item.get("status") in ("Canceled", "Failed") and not keep_partials:
                self._clear_partial_download_files(item)

        group_id = item.get("group_id") if item else None
        if group_id:
            result = self._groups.remove_child(item_id, group_id)
            if result == "removed":
                self.group_removed.emit(group_id)
            elif result == "changed":
                self.group_changed.emit(group_id)

        if item is not None:
            self.item_removed.emit(item_id)
            self.summary_changed.emit()
        # Pending work may have just dropped to zero; stop the timer if
        # nothing else is keeping it alive.
        self._refresh_schedule_timer()
        return item

    EDITABLE_STATUSES_EXCLUDED = ("Downloading", "Verifying", "Done")

    def edit_item(self, item_id: str, url: Optional[str] = None, option_overrides: Optional[dict] = None) -> Optional[str]:
        """Change an item's address and/or options, then start it again (a partial file is kept, so a refreshed
        link for the same file resumes). Returns the new item id, or None when the item is running, finished or gone."""
        item = self.queue_items.get(item_id)
        if not item or item.get("status") in self.EDITABLE_STATUSES_EXCLUDED:
            return None
        return self.retry_item(item_id, option_overrides=option_overrides, new_url=url, keep_partial=True)

    def retry_item(self, item_id: str, is_auto: bool = False,
                   option_overrides: Optional[dict] = None, new_url: Optional[str] = None,
                   keep_partial: Optional[bool] = None) -> Optional[str]:
        """Re-enqueues a fresh copy of this item, preserving every
        per-item attribute that enqueue() understands.

        The forwarding list is deliberately explicit rather than
        letting enqueue() default a field or (worse) calling remove_item
        then enqueue with only the "main" fields - the original bug here
        was that priority, private and (via the group teardown)
        group_title were silently dropped, so:
          - a Failed private download came back as a public one and
            landed in history/stats on retry,
          - a Low/High-priority item reverted to Normal and could be
            jumped by items it had been ahead of,
          - removing the last child of a renamed group destroyed the
            group, and the retried item recreated it as "Playlist".

        group_title in particular has to be read BEFORE remove_item()
        runs: if this is the last child, remove_child tears the group
        down and self._groups.get(group_id) returns None afterwards, so
        there would be nothing left to read the title off of."""
        old = self.queue_items.get(item_id)
        if not old:
            return None

        old_options = dict(old.get("options") or {})
        retry_policy = old.get("retry_policy") or self.retry_policy
        if keep_partial is None:
            resume_partial = bool(is_auto and retry_policy.get("resume_partial_downloads", True))
        else:
            resume_partial = bool(keep_partial)
        if not resume_partial:
            self._clear_partial_download_files(old)
            old_options["continuedl"] = False

        group_id = old.get("group_id")
        # Snapshot the group title while the group still exists (see
        # docstring): the retried enqueue() must recreate the group with
        # the same name it had, not the default "Playlist".
        group_title = self._group_title_for(group_id)
        reserved_folder = old.get("reserved_folder")
        reserved_title = old.get("reserved_title")
        options = copy.deepcopy(old_options)
        if option_overrides:
            # "Retry with..." (see core.utils): None deletes a key.
            from core.utils import apply_overrides
            options = apply_overrides(options, copy.deepcopy(option_overrides))
        title = old["title"]
        url = old["url"]
        if new_url and new_url.strip() and new_url.strip() != url:
            from core.logins import adopt_url_credentials
            url = adopt_url_credentials(new_url.strip())
            if options.get("_job_kind") == DIRECT_KIND and title == direct_filename(old["url"]):
                title = direct_filename(url)         # the name followed the address; a renamed item keeps its name
        folder = old.get("folder")
        website = old.get("website")
        priority = old.get("priority")
        private = bool(old.get("private", False))
        self.remove_item(item_id, keep_partials=True)       # cleared above when this retry must start from scratch
        if reserved_folder and reserved_title:
            self.add_reservation(reserved_folder, reserved_title)
        retry_count = old.get("retry_count", 0) if is_auto else 0
        new_id = self.enqueue(
            url, options, title, folder, group_id=group_id, website=website,
            reserved_folder=reserved_folder, reserved_title=reserved_title,
            priority=priority, group_title=group_title, private=private,
            retry_count=retry_count, video_id=old.get("video_id"),
            download_settings=old.get("download_settings"),
            retry_policy=retry_policy,
            estimated_size_bytes=old.get("estimated_size_bytes"),
            queue=old.get("queue"),
            auto_start=False,
        )
        self.scheduler.post(self._try_start_next)
        return new_id

    def redownload_item(self, item_id: str, new_options: dict, reserved_folder: Optional[str],
                         reserved_title: Optional[str]) -> Optional[str]:
        """Same shape of fix as retry_item - see its docstring. Priority,
        private and the group title have to be read off the old item (and
        the group, before it's torn down) and forwarded explicitly, or a
        redownload silently resets them to the defaults."""
        old = self.queue_items.get(item_id)
        if not old:
            return None
        group_id = old.get("group_id")
        group_title = self._group_title_for(group_id)
        return self.enqueue(
            old["url"], new_options, old["title"], old.get("folder"), group_id=group_id,
            website=old.get("website"), reserved_folder=reserved_folder, reserved_title=reserved_title,
            priority=old.get("priority"), group_title=group_title,
            private=bool(old.get("private", False)),
            video_id=old.get("video_id"), download_settings=old.get("download_settings"),
            retry_policy=old.get("retry_policy"),
            estimated_size_bytes=old.get("estimated_size_bytes"),
            queue=old.get("queue"),
        )

    # ==================================================================
    # Priority + reordering
    # ==================================================================

    def set_item_priority(self, item_id: str, level: str) -> bool:
        if level not in PRIORITY_RANK:
            return False
        item = self.queue_items.get(item_id)
        if not item or item["status"] != "Queued" or item_id not in self.pending_ids:
            return False
        item["priority"] = level
        self.item_changed.emit(item_id)
        self.log.emit(f"Priority set to {level}: {item['title']}")
        self._try_start_next()
        return True

    def move_item(self, item_id: str, direction: str) -> bool:
        item = self.queue_items.get(item_id)
        if not item or item["status"] != "Queued" or item_id not in self.pending_ids:
            return False

        pending_list = list(self.pending_ids)
        idx = pending_list.index(item_id)

        if direction == "up" and idx > 0:
            pending_list[idx - 1], pending_list[idx] = pending_list[idx], pending_list[idx - 1]
        elif direction == "down" and idx < len(pending_list) - 1:
            pending_list[idx], pending_list[idx + 1] = pending_list[idx + 1], pending_list[idx]
        elif direction == "top":
            pending_list.insert(0, pending_list.pop(idx))
        elif direction == "bottom":
            pending_list.append(pending_list.pop(idx))
        else:
            return False

        self.pending_ids = deque(pending_list)
        self.queue_reordered.emit()
        return True

    def get_pending_order(self) -> List[str]:
        return list(self.pending_ids)

    # ==================================================================
    # Bulk actions
    # ==================================================================

    def pause_all(self) -> int:
        """Pauses every currently-Downloading item AND holds the queue
        (via self.queue_paused) so no queued item gets pulled into the
        slot the pause just freed. Without the flag, pausing the last
        active download from a max-2 / 5-item queue would immediately
        promote a Queued item to Downloading - "Pause All" could never
        actually leave the queue idle, which is what the user asked
        for (and needed for things like reclaiming the bandwidth for
        another app).

        Emits queue_paused_changed(True) at the end *regardless of how
        many items were paused*, and emits a summary_changed even when
        nothing was. Both are needed to make a "held but empty" queue
        visible: the previously-item-count-based Resume-All enablement
        in the tray stayed disabled in exactly that case, so a user
        who clicked Pause All when nothing was downloading saw a
        greyed-out Resume All, no banner, no status text - and any new
        links they added sat Queued forever with no explanation."""
        # Set the flag FIRST, before any pause_item() call: pause_item
        # only raises the per-worker flag, but the worker fires `paused`
        # asynchronously via a queued Qt signal, and each _on_paused()
        # ends with _try_start_next(). If the flag weren't already set
        # by the time the first worker actually paused, that call would
        # backfill the slot we just freed.
        self.queue_paused = True
        targets = [i for i, it in self.queue_items.items() if it["status"] == "Downloading"]
        for item_id in targets:
            self.pause_item(item_id)
        self.queue_paused_changed.emit(True)
        # pause_item()'s effects are delivered via async Qt signals
        # (_on_paused), so when there's nothing to pause, no
        # summary_changed fires and every widget showing queue state -
        # the status bar, the tray icon, the QueueWidget summary line -
        # would keep showing the pre-pause numbers. Emitting here
        # covers that path.
        if not targets:
            self.summary_changed.emit()
        return len(targets)

    def resume_all(self) -> int:
        """Clears the global paused flag and requeues every Paused item.

        Emits queue_paused_changed(False) even when there were no
        Paused items to requeue - the flag change is what unblocks a
        held-but-empty queue, and a listener that shows a "queue is
        held" banner needs to know the flag went down regardless of
        item counts.

        Also re-fires _try_start_next() once at the end: if the user
        had individually resumed some Paused rows while the queue was
        held (they're "Queued" now, not "Paused", so they're not in
        `targets` and resume_item() never ran for them), the flag being
        cleared is the only thing that unblocks them.
        Also un-pauses items that were *mid-pause* — status still
        "Downloading" but `pause_flags[id]` set because the worker's
        progress hook hasn't run yet. Without this, a rapid
        Pause All → Resume All left those items transitioning into
        Paused anyway: `resume_all`'s Paused-only `targets` list was
        empty at the time, and `_on_paused` then flipped the status to
        Paused unconditionally. The user's only clue was a queue that
        said "not paused" but wouldn't advance; they had to click
        Resume All a second time to fix it.
        """
        self.queue_paused = False
        # Item 43: "Resume All" is the user's explicit override of the
        # metered-connection hold. The OS still reports metered=True,
        # but the user has said "I want to download anyway" - so we
        # clear the hold and let the queue run. A subsequent
        # metered=True transition (from unmetered) will hold again.
        self.metered_hold = False
        self.battery_hold = False
        targets = [i for i, it in self.queue_items.items() if it["status"] == "Paused"]
        # In-flight pauses: status still "Downloading" but the pause flag
        # is set. Clearing the flag stops the worker from raising
        # PauseException on its next progress tick; the `_on_paused`
        # handler below additionally guards against a pause that had
        # already been raised but not yet delivered.
        in_flight_pausing = [
            i for i, it in self.queue_items.items()
            if it["status"] == "Downloading" and self.pause_flags.get(i, False)
        ]
        for item_id in in_flight_pausing:
            self.pause_flags[item_id] = False
            item = self.queue_items[item_id]
            item.pop("_status_text_override", None)
            self.item_changed.emit(item_id)
        for item_id in targets:
            self.resume_item(item_id)
        self.queue_paused_changed.emit(False)
        self._try_start_next()
        return len(targets) + len(in_flight_pausing)

    def cancel_all(self) -> Tuple[int, int]:
        """Cancel every item that has something to cancel.

        Covers every non-terminal state - Downloading, Verifying,
        Queued, Paused, and Failed-with-retry-pending. Done and
        Canceled items are already terminal and are left alone.

        Returns (active_count, removed_count): active items were
        signalled to stop and will land in their terminal state via
        the normal finished / paused / verified signal path; removed
        items were dropped from the queue immediately."""
        active = 0
        removed = 0
        for item_id, item in list(self.queue_items.items()):
            status = item["status"]
            if status in ("Downloading", "Verifying"):
                self.cancel_item(item_id)
                active += 1
            elif status in ("Queued", "Paused") or item_id in self._retry_timers:
                self.cancel_item(item_id)
                removed += 1
        return active, removed

    def failed_by_reason(self) -> Dict[str, List[str]]:
        """Failed item ids grouped by their error category (an empty key means the reason is not known)."""
        groups: Dict[str, List[str]] = {}
        for item_id, item in self.queue_items.items():
            if item["status"] == "Failed":
                groups.setdefault(str(item.get("error_category") or ""), []).append(item_id)
        return groups

    def retry_all_failed(self, category: Optional[str] = None) -> int:
        """Retry every failed download, or only those whose error category is ``category`` ("" = unknown)."""
        failed_ids = [i for i, it in self.queue_items.items()
                      if it["status"] == "Failed"
                      and (category is None or str(it.get("error_category") or "") == category)]
        for item_id in failed_ids:
            self.retry_item(item_id)
        return len(failed_ids)

    def ids_with_status(self, *statuses: str) -> List[str]:
        return [i for i, it in self.queue_items.items() if it["status"] in statuses]

    def cancel_group(self, group_id: str) -> None:
        self._groups.cancel_group(group_id)

    def clear_group_finished(self, group_id: str) -> None:
        self._groups.clear_finished(group_id)

    def remove_group(self, group_id: str) -> List[dict]:
        return self._groups.remove_group(group_id)

    # ==================================================================
    # Summary / progress
    # ==================================================================

    def summary_counts(self) -> dict:
        statuses = [item["status"] for item in self.queue_items.values()]
        return {
            "active": statuses.count("Downloading") + statuses.count("Verifying"),
            "queued": statuses.count("Queued"),
            "paused": statuses.count("Paused"),
            "done": statuses.count("Done"),
            "failed": statuses.count("Failed") + statuses.count("Canceled"),
        }

    def has_unfinished_work(self) -> bool:
        """True when any item in the queue is in a non-terminal state.

        Terminal states are Done, Canceled, and Failed-with-no-retry-
        pending. Everything else (Queued, Downloading, Verifying,
        Paused, Failed-with-retry-pending) counts as unfinished.

        Public because the close-button handler in main.py uses it:
        with "close_behavior = tray_if_active", the X button hides to
        tray while the queue has work, and quits when it's empty.
        Kept as a thin wrapper so that behavior is exactly the same
        predicate that decides whether "Queue Complete" fires - one
        definition of "still working", not two that can drift.
        """
        return not self._queue_is_complete()

    def _queue_is_complete(self) -> bool:
        """True when nothing is left to do - i.e. no item is in a
        non-terminal state.

        M11(b): the previous completion check counted only
        Downloading, Verifying, and Queued. That missed:
          * Paused items - a queue whose every remaining item was
            Paused was reported complete even though the user could
            hit Resume All and keep going.
          * Failed items with an auto-retry timer pending - those
            become Queued again a few seconds later, so "Queue
            Complete" was misleading.

        Terminal states are Done, Canceled, and Failed-with-no-retry-
        pending. Everything else is non-terminal."""
        for item_id, item in self.queue_items.items():
            status = item["status"]
            if status in ("Done", "Canceled"):
                continue
            if status == "Failed" and item_id not in self._retry_timers:
                continue
            return False
        return True

    def overall_progress(self) -> dict:
        statuses = [item["status"] for item in self.queue_items.values()]
        total = len(statuses)
        done = statuses.count("Done")
        downloading = statuses.count("Downloading")
        queued = statuses.count("Queued")
        pct = (done / total * 100) if total else 0
        return {"done": done, "total": total, "downloading": downloading, "queued": queued, "pct": pct}

    def queue_total_eta(self) -> Optional[int]:
        active = [item for item in self.queue_items.values() if item["status"] == "Downloading"]
        queued_count = sum(item["status"] == "Queued" for item in self.queue_items.values())
        active_etas = [item["eta"] for item in active if isinstance(item.get("eta"), (int, float)) and math.isfinite(item["eta"])]
        active_eta = max(active_etas) if active_etas else None
        if not queued_count:
            return math.ceil(active_eta) if active_eta is not None else None

        duration_samples = [
            item["downloaded_time"] for item in self.queue_items.values()
            if item["status"] == "Done" and item.get("downloaded_time", 0) > 0
        ]
        if not duration_samples:
            for item in active:
                percentage = item.get("percentage", 0)
                elapsed = item.get("downloaded_time", 0)
                if percentage >= 5 and elapsed > 0:
                    duration_samples.append(elapsed / (percentage / 100))
        if not duration_samples:
            return math.ceil(active_eta) if active_eta is not None else None

        average_duration = sum(duration_samples) / len(duration_samples)
        queued_eta = math.ceil(queued_count * average_duration / max(1, self.max_concurrent))
        return math.ceil(active_eta or 0) + queued_eta

    def group_summary(self, group_id: str) -> Optional[dict]:
        return self._groups.summary(group_id)

    # ==================================================================
    # Persistence (state save/restore across app restarts)
    # ==================================================================

    def save_state(self) -> bool:
        """Write the queue file; False when it could not be written."""
        return bool(save_queue_state(self.queue_items, list(self.pending_ids)))

    @staticmethod
    def load_saved_state() -> Optional[dict]:
        return load_queue_state()

    @staticmethod
    def clear_saved_state() -> None:
        clear_queue_state()

    @staticmethod
    def _restore_option_types(options: dict) -> dict:
        """M12: yt-dlp options that are sets get serialized to JSON as
        lists by persistence._json_safe_options. This rebuilds them on
        restore so yt-dlp's set-membership checks (sponsorblock
        removal, etc.) still work.

        Covered fields: sponsorblock_remove, sponsorblock_mark,
        sponsorblock_categories, and the "categories" field inside
        SponsorBlock postprocessor dicts. A future set-valued option
        needs adding here."""
        for key in ("sponsorblock_remove", "sponsorblock_mark", "sponsorblock_categories"):
            value = options.get(key)
            if isinstance(value, list):
                options[key] = set(value)
        pps = options.get("postprocessors")
        if isinstance(pps, list):
            for pp in pps:
                if isinstance(pp, dict):
                    value = pp.get("categories")
                    if isinstance(value, list):
                        pp["categories"] = set(value)
        return options

    def restore_state(self, state: dict, on_item_restored=None) -> Tuple[int, int]:
        """Re-enqueues items from a saved state dict (see
        persistence.save_queue_state's shape), preserving order and
        priority. Returns ``(restored_count, skipped_private_count)``.

        R7: private items are no longer written to the state file at
        all (persistence.save_queue_state drops them and records the
        count in state["skipped_private"]). But a state file written by
        an older version - the H7-era code that wrote redacted
        placeholders, or a hand-edited file - can still contain entries
        with the private flag set or with an empty URL. Both are
        skipped here:

          * a redacted placeholder has no URL to restore, so enqueue()
            would produce a broken empty-URL download that failed
            immediately and wrote a *public* "Failed" row to history;
          * a non-redacted private entry would restore as a *public*
            download, defeating the point of private mode.

        The returned skipped count is the total the user should be told
        about: it starts from state["skipped_private"] (what
        persistence already dropped at save or migration time) and adds
        anything this loop itself skips.
        """
        items = state.get("items", {})
        saved_order = state.get("pending_ids", [])
        ordered_ids = [i for i in saved_order if i in items] + [i for i in items if i not in saved_order]

        # R7: pick up the count persistence already computed. Guard
        # against a hand-built state dict that omits the key or puts
        # something non-integer there.
        raw_skipped = state.get("skipped_private", 0)
        skipped = raw_skipped if isinstance(raw_skipped, int) and raw_skipped >= 0 else 0

        restored = 0
        for item_id in ordered_ids:
            saved = items[item_id]
            # R7: this check runs *before* the try/except below because
            # an empty URL isn't an exception to recover from - it's the
            # signal that the entry can't be restored and should be
            # counted, not enqueued.
            if not isinstance(saved, dict):
                skipped += 1
                continue
            if saved.get("private") or not saved.get("url"):
                skipped += 1
                continue
            try:
                if saved["status"] in ("Queued", "Paused", "Downloading", "Verifying"):
                    options = self._restore_option_types(dict(saved["options"]))
                    # Reverse of persistence._json_safe_options: a saved
                    # "clip_range" dict is turned back into the same shape
                    # of download_ranges lambda options_panel.build_media_options
                    # builds, so a clip-mode item resumed after an app
                    # restart still downloads just the clip instead of the
                    # full video.
                    clip_range = options.pop("clip_range", None)
                    if isinstance(clip_range, dict) and clip_range:
                        end_time = clip_range.get("end_time")
                        span = {
                            "start_time": clip_range.get("start_time", 0.0),
                            "end_time": end_time if end_time is not None else float("inf"),
                        }
                        options["download_ranges"] = lambda info, ydl, _s=span: [dict(_s)]
                    # auto_start=False: do NOT dispatch the worker here.
                    # on_item_restored fires on the *next* line and is what
                    # splices the current session's proxy/cookies/user-agent
                    # back into item["options"] (the R2 filter stripped them
                    # from the state file, so an item restored without this
                    # callback would run unauthenticated). If we let enqueue
                    # call _try_start_next now, DownloadWorker.__init__ would
                    # snapshot dict(options) *before* those credentials are
                    # present and the worker would never see them. Deferring
                    # the actual start to a single _try_start_next after the
                    # loop guarantees every item has its session options in
                    # place before any worker is created.
                    # Reclaim the title reservation the original session
                    # held. The reservation is not re-computed by
                    # enqueue(): enqueue only records the reserved_*
                    # fields onto the item, it does not populate
                    # _reserved_titles. Without this, a same-title
                    # enqueue during the restored item's first run
                    # could pick the same path (see _duplicate_action
                    # and title_is_reserved).
                    saved_reserved_folder = saved.get("reserved_folder")
                    saved_reserved_title = saved.get("reserved_title")
                    new_id = self.enqueue(
                        saved["url"], options, saved.get("title", saved["url"]),
                        saved.get("folder"), group_id=saved.get("group_id"),
                        group_title=saved.get("group_title") or None,
                        priority=saved.get("priority"), video_id=saved.get("video_id"),
                        download_settings=saved.get("download_settings"),
                        retry_policy=saved.get("retry_policy"),
                        reserved_folder=saved_reserved_folder,
                        reserved_title=saved_reserved_title,
                        estimated_size_bytes=saved.get("estimated_size_bytes"),
                        queue=saved.get("queue"),
                        auto_start=False,
                    )
                    if saved_reserved_folder and saved_reserved_title:
                        self.add_reservation(saved_reserved_folder, saved_reserved_title)
                    if on_item_restored is not None:
                        on_item_restored(new_id)
                    # Preserve a saved "Paused" status. enqueue() always
                    # creates the item as "Queued" and appends to
                    # pending_ids, so a Paused item would silently become
                    # eligible to auto-start on the next scheduler tick -
                    # surprising for a user who paused it deliberately
                    # before closing the app. Pull it back out of the
                    # pending queue and restore "Paused"; the user must
                    # click Resume to restart it.
                    if saved["status"] == "Paused":
                        item = self.queue_items.get(new_id)
                        if item is not None:
                            try:
                                self.pending_ids.remove(new_id)
                            except ValueError:
                                pass
                            item["status"] = "Paused"
                            item.pop("_status_text_override", None)
                            self.item_changed.emit(new_id)
                    elif saved["status"] == "Verifying":
                        # M12: a Verifying item was interrupted after its
                        # bytes landed. Restore it as Queued so it
                        # re-enters the normal pipeline; yt-dlp sees the
                        # output file already on disk and skips straight
                        # to verification.
                        item = self.queue_items.get(new_id)
                        if item is not None:
                            item["status"] = "Queued"
                            item.pop("_status_text_override", None)
                            self.item_changed.emit(new_id)
                    restored += 1
            except (KeyError, TypeError) as e:
                # persistence.load_queue_state() already normalizes every
                # entry before this runs, so this should be unreachable in
                # practice - but restore_state can also be called directly
                # (tests, or a future caller) with a hand-built dict, and
                # one malformed entry shouldn't take the rest of a restore
                # down with it the way an uncaught KeyError would.
                self.log.emit(f"Skipped a queue-state entry that couldn't be restored: {e}")
                continue

        # Kick the scheduler exactly once, after every restored item has
        # had its session options spliced in. Deferring all starts to
        # this single call closes the ordering window: by the time
        # _start_worker runs for any item, item["options"] already
        # contains the current session's proxy/cookies/user-agent. It
        # also avoids firing _try_start_next N times for a batch of N
        # restored items.
        #
        # Paused items were just pulled out of pending_ids above, so they
        # remain Paused and are not affected by this call.
        if restored:
            self._try_start_next()

        if skipped:
            # Plain-text log line to match the other log.emit() calls in
            # this file (the tr() calls are reserved for the user-facing
            # notification signals main.py wires up to dialogs).
            self.log.emit(
                f"{skipped} private download(s) were not restored "
                "(private items aren't saved to disk)."
            )
        return restored, skipped

# ============================================================================
# group_tracker - Playlist/group bookkeeping for QueueManager, split out so grouped-download
# ============================================================================

class GroupTracker:
    def __init__(self, queue_items: Dict[str, Dict[str, Any]],
                 cancel_item_fn: Callable[[str], None],
                 remove_item_fn: Callable[[str], Optional[dict]]):
        self._groups: Dict[str, Dict[str, Any]] = {}
        self._queue_items = queue_items
        self._cancel_item = cancel_item_fn
        self._remove_item = remove_item_fn

    def add_child(self, group_id: str, item_id: str, default_title: str) -> bool:
        """Adds item_id under group_id, creating the group if needed.
        Returns True if the group was just created (caller should emit
        group_added), False if it already existed (group_changed)."""
        existing = self._groups.get(group_id)
        is_new = existing is None
        if existing is None:
            group: Dict[str, Any] = {"title": default_title, "child_ids": []}
            self._groups[group_id] = group
        else:
            group = existing
        if item_id not in group["child_ids"]:
            group["child_ids"].append(item_id)
        return is_new

    def remove_child(self, item_id: str, group_id: str) -> Optional[str]:
        """Removes item_id from group_id. Returns "removed" if the group
        is now empty and was deleted, "changed" if children remain, or
        None if group_id isn't tracked."""
        group = self._groups.get(group_id)
        if not group:
            return None
        try:
            group["child_ids"].remove(item_id)
        except ValueError:
            pass
        if not group["child_ids"]:
            self._groups.pop(group_id, None)
            return "removed"
        return "changed"

    def get(self, group_id: str) -> Optional[dict]:
        return self._groups.get(group_id)

    def cancel_group(self, group_id: str) -> None:
        """Cancel every non-terminal child of this group.

        M9: previously only Downloading (via cancel) and Queued/Paused
        (via remove) were handled - Verifying items and Failed items
        with a pending auto-retry timer were silently skipped. Now every
        non-terminal status is routed through cancel_item, which owns
        the per-state dispatch (Downloading -> cancel_event, Verifying
        -> abort event, Queued/Paused/Failed-with-retry-pending ->
        remove + timer cleanup).

        Iterating over a copy of child_ids is deliberate: cancel_item
        for the remove-family states goes through QueueManager.remove_item,
        which calls GroupTracker.remove_child and mutates this group's
        child_ids (and, if it was the last child, pops the group). The
        list(...) snapshot keeps the iteration valid through that."""
        group = self._groups.get(group_id)
        if not group:
            return
        for child_id in list(group["child_ids"]):
            item = self._queue_items.get(child_id)
            if not item:
                continue
            if item["status"] in ("Done", "Canceled"):
                # Terminal - nothing to cancel.
                continue
            self._cancel_item(child_id)

    def clear_finished(self, group_id: str) -> None:
        group = self._groups.get(group_id)
        if not group:
            return
        for child_id in list(group["child_ids"]):
            item = self._queue_items.get(child_id)
            if item and item["status"] in ("Done", "Failed", "Canceled"):
                self._remove_item(child_id)

    def remove_group(self, group_id: str) -> List[dict]:
        group = self._groups.get(group_id)
        if not group:
            return []
        removed = []
        for child_id in list(group["child_ids"]):
            snap = self._remove_item(child_id)
            if snap:
                removed.append(snap)
        return removed

    def summary(self, group_id: str) -> Optional[dict]:
        group = self._groups.get(group_id)
        if not group:
            return None
        statuses = [
            self._queue_items[c]["status"] for c in group["child_ids"] if c in self._queue_items
        ]
        total = len(statuses)
        if total == 0:
            return None
        done = statuses.count("Done")
        # M25.3: a Verifying child has finished its bytes but is still
        # actively being processed. The previous count only saw literal
        # "Downloading", so a group whose remaining items were verifying
        # folded into the `else` branch below and reported "Queued" —
        # the most misleading tag, because it looks like the scheduler
        # is stalling.
        active = statuses.count("Downloading") + statuses.count("Verifying")
        downloading = active
        failed = statuses.count("Failed")
        canceled = statuses.count("Canceled")
        paused = statuses.count("Paused")
        queued = statuses.count("Queued")
        if done == total:
            tag, status_text = "done", "Done"
        elif downloading:
            tag, status_text = "downloading", "Downloading"
        elif paused:
            tag, status_text = "paused", "Paused"
        elif (failed or canceled) and not queued:
            # Only "failed" once nothing is left waiting; a group with one
            # failed child and others still queued is not finished.
            tag, status_text = "failed", f"{done}/{total} done"
        else:
            tag, status_text = "queued", "Queued"

        pct = (done / total) * 100
        etas = [
            self._queue_items[c].get("eta") for c in group["child_ids"]
            if c in self._queue_items and self._queue_items[c]["status"] == "Downloading"
            and isinstance(self._queue_items[c].get("eta"), (int, float))
        ]
        return {
            "title": group["title"], "total": total, "done": done, "failed": failed + canceled,
            "tag": tag, "status_text": status_text, "pct": pct,
            "max_eta": max(e for e in etas if e is not None) if etas else None, "child_ids": list(group["child_ids"]),
        }

# ============================================================================
# download_job - DownloadJob: the thing the UI actually edits, instead of threading a
# ============================================================================

@dataclass
class DownloadJob:
    url: str
    options: dict
    title: str
    folder: str
    website: str = "Unknown"
    reserved_folder: Optional[str] = None
    reserved_title: Optional[str] = None
    private: bool = False
    group_id: Optional[str] = None
    group_title: Optional[str] = None
    video_id: Optional[str] = None
    download_settings: Optional[dict] = None
    retry_policy: Optional[dict] = None
    estimated_size_bytes: Optional[int] = None
    queue: str = DEFAULT_QUEUE

    def enqueue_with(self, queue_manager, auto_start: bool = True):
        """Hands this job to QueueManager.enqueue() using its existing
        keyword-argument signature - the one place a DownloadJob's
        fields get unpacked back into that call.

        L21: `auto_start` is forwarded so bulk enqueue paths can suppress
        the per-item scheduler kick and call _try_start_next() once at
        the end. Without this, a 300-video playlist ran _try_start_next
        (O(n) each) 300 times, which is O(n²) and made the UI stall for
        several seconds on large playlists."""
        kwargs = dict(
            website=self.website,
            reserved_folder=self.reserved_folder,
            reserved_title=self.reserved_title,
            private=self.private,
            video_id=self.video_id,
            download_settings=self.download_settings,
            retry_policy=self.retry_policy,
            estimated_size_bytes=self.estimated_size_bytes,
            queue=self.queue,
            auto_start=auto_start,
        )
        if self.group_id:
            kwargs["group_id"] = self.group_id
        if self.group_title:
            kwargs["group_title"] = self.group_title
        return queue_manager.enqueue(self.url, self.options, self.title, self.folder, **kwargs)

# ============================================================================
# job_files - Export/import batch job files.
# ============================================================================

JOB_FILE_SCHEMA_VERSION = 1


def export_job_file(path: str,
                     urls: List[str],
                     panel_settings: Dict) -> Tuple[bool, str]:
    """Write a job file. Returns (ok, message)."""
    if not urls:
        return False, "No URLs to export."
    payload = {
        "schema_version": JOB_FILE_SCHEMA_VERSION,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "options": _scrub_download_settings(panel_settings),
        "jobs": [{"url": u, "title": ""} for u in urls],
    }
    try:
        # V10: temp file + replace, so a crash mid-write can't leave a
        # truncated job file.
        tmp_path = f"{path}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        os.replace(tmp_path, path)
    except (OSError, TypeError, ValueError) as e:
        return False, f"Could not write job file: {e}"
    return True, f"Wrote {len(urls)} job(s) to {path}"


MAX_JOB_FILE_BYTES = 5 * 1024 * 1024


def import_job_file(path: str) -> Tuple[bool, str, Optional[Dict]]:
    """Read a job file.

    Returns (ok, message, payload).
    payload has keys: options (dict), jobs (list of {"url", "title"}).
    """
    try:
        # V10: a job file is a few KB; refuse anything absurd instead of
        # loading it into memory.
        if os.path.getsize(path) > MAX_JOB_FILE_BYTES:
            return False, "Job file is too large.", None
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError, RecursionError) as e:   # ValueError covers bad JSON and bad UTF-8
        return False, f"Could not read job file: {e}", None

    if not isinstance(raw, dict):
        return False, "Job file must be a JSON object.", None

    version = raw.get("schema_version")
    if not isinstance(version, int) or version > JOB_FILE_SCHEMA_VERSION:
        return False, (
            f"Job file has unsupported schema_version {version!r} "
            f"(this build understands up to {JOB_FILE_SCHEMA_VERSION})."
        ), None

    jobs_in = raw.get("jobs") or []
    if not isinstance(jobs_in, list):
        return False, "Job file has malformed 'jobs' field.", None

    clean_jobs = []
    for entry in jobs_in:
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url", "") or "").strip()
        if not url:
            continue
        clean_jobs.append({
            "url": url,
            "title": str(entry.get("title", "") or ""),
        })
    if not clean_jobs:
        return False, "Job file contains no usable URLs.", None

    options = raw.get("options")
    if not isinstance(options, dict):
        options = {}

    return True, f"{len(clean_jobs)} job(s) loaded.", {
        "options": options,
        "jobs": clean_jobs,
    }

# ============================================================================
# output_paths - Collision-free output paths for batch processing (audio and video dialogs).
# ============================================================================

def unique_output_path(folder, source_name: str, used: MutableSet[str]) -> Path:
    """Return ``folder/source_name`` or the first ``stem_N.ext`` that is free.

    `used` is the set of lower-cased names already assigned in this batch; the
    chosen name is added to it."""
    name = Path(source_name)
    candidate = Path(folder) / name.name
    counter = 1
    while candidate.name.lower() in used or candidate.exists():
        candidate = Path(folder) / f"{name.stem}_{counter}{name.suffix}"
        counter += 1
    used.add(candidate.name.lower())
    return candidate

# ============================================================================
# headless - job building and a Qt-free runner (no widgets, no event loop)
# ============================================================================

def site_folder(url: str, folder, use_rules: bool = True):
    """The folder a site rule sends ``url`` to, else ``folder``."""
    if use_rules:
        from core import siterules
        rule = siterules.rule_for(url)
        if rule and rule.get("folder"):
            return Path(rule["folder"]).expanduser()
    return folder


def build_direct_job(panel, folder, retry_policy: dict, url: str, website: str = "CLI"):
    """A plain-file job for the direct engine. Only headers that are safe to keep in the queue file."""
    from core.utils import parse_custom_headers
    headers = {}
    user_agent = panel.user_agent()
    if user_agent:
        headers["User-Agent"] = user_agent
    referer = panel.referer()
    if referer:
        headers["Referer"] = referer
    for key, value in parse_custom_headers(panel.custom_headers()).items():
        if key.lower() not in ("cookie", "authorization"):
            headers[key] = value
    connections = getattr(panel, "aria2c_connections", None)
    options = {
        "_job_kind": DIRECT_KIND,
        "direct_folder": str(folder),
        "direct_connections": int(connections()) if connections is not None else 8,
        "direct_headers": headers,
        "direct_sha256": "",
    }
    cookie_source = panel.cookie_ydl_options() if hasattr(panel, "cookie_ydl_options") else {}
    if cookie_source:
        # Only the source (a file path or a browser name) is stored; the cookies are read when the download starts.
        options["direct_cookies"] = {k: list(v) if isinstance(v, tuple) else v for k, v in cookie_source.items()}
    proxy = panel.proxy() if hasattr(panel, "proxy") else ""
    if proxy:
        options["proxy"] = proxy          # NetworkPolicy.from_options reads this, so plain files honour the proxy setting
    return DownloadJob(url=url, options=options, title=direct_filename(url), folder=str(folder),
                       website=website, retry_policy=retry_policy)


def build_metalink_jobs(panel, folder, retry_policy: dict, url: str, website: str = "CLI") -> list:
    """One direct job per file in the Metalink at ``url`` (best mirror first, the rest as mirrors, checksum set).
    Returns [] when ``url`` is not a Metalink; raises MetalinkError when it is one that cannot be read."""
    from core.metalink import apply_to_job, fetch_metalink, is_metalink_url
    from core.utils import NetworkPolicy
    if not is_metalink_url(url):
        return []
    proxy = panel.proxy() if hasattr(panel, "proxy") else ""
    folder = site_folder(url, folder)
    entries = fetch_metalink(url, NetworkPolicy(proxy=proxy or ""))
    jobs = []
    for entry in entries:
        job = build_direct_job(panel, folder, retry_policy, entry.urls[0], website)
        apply_to_job(job, entry)
        jobs.append(job)
    return jobs


def build_download_job(panel, folder, base_outtmpl: str, retry_policy: dict, url: str, website: str = "CLI",
                       use_site_folder: bool = True):
    folder = site_folder(url, folder, use_site_folder)
    if classify_url(url) == DIRECT:
        return build_direct_job(panel, folder, retry_policy, url, website)
    from core.utils import (
        resolve_optional_ydl_extras,
        build_aria2c_ydl_options,
        parse_custom_headers,
    )
    options = {
        **resolve_optional_ydl_extras(),
        "outtmpl": str(Path(folder) / base_outtmpl),
        "noplaylist": True,
        "quiet": True, "no_warnings": True,
        "retries": 0, "fragment_retries": 0, "extractor_retries": 0,
        "socket_timeout": 30,
        "continuedl": retry_policy["resume_partial_downloads"],
        "concurrent_fragment_downloads":
            panel.concurrent_fragment_downloads(),
        "http_chunk_size": 10 * 1024 * 1024,
    }
    # Per-site request pacing (PART 2).
    min_ms = panel.min_request_interval_ms()
    max_ms = panel.max_request_interval_ms()
    if min_ms > 0:
        options["sleep_interval"] = min_ms / 1000.0
        if max_ms >= min_ms:
            options["max_sleep_interval"] = max_ms / 1000.0
    # Format / container / audio / subtitles / thumbnail /
    # metadata / SponsorBlock / clip / chapter split all come from
    # this one call — it is the CLI's equivalent of the GUI's
    # _build_download_options media step.
    options.update(panel.build_media_options(
        panel.preferred_quality(),
        audio_formats=None,
        format_selector_override=None,
    ))
    if panel.download_archive_enabled() and panel.download_archive_path():
        options["download_archive"] = panel.download_archive_path()
    aria2c_opts = build_aria2c_ydl_options(
        panel.aria2c_enabled(), panel.aria2c_connections(),
    )
    if aria2c_opts:
        options.update(aria2c_opts)
    # Network: proxy, UA, referer, custom headers, force-IP,
    # source-address, cookies — all mirror _build_base_options so a
    # CLI download behaves identically to a GUI one.
    proxy = panel.proxy()
    if proxy:
        options["proxy"] = proxy
    user_agent = panel.user_agent()
    if user_agent:
        options.setdefault("http_headers", {})["User-Agent"] = user_agent
    referer = panel.referer()
    if referer:
        options.setdefault("http_headers", {})["Referer"] = referer
    custom_headers = parse_custom_headers(panel.custom_headers())
    if custom_headers:
        options.setdefault("http_headers", {}).update(custom_headers)
    force_ip = panel.force_ip_mode()
    if force_ip == "ipv4":
        options["force_ipv4"] = True
    elif force_ip == "ipv6":
        options["force_ipv6"] = True
    src = panel.source_address()
    if src:
        options["source_address"] = src
    options.update(panel.cookie_ydl_options())

    return DownloadJob(
        url=url, options=options, title=url, folder=str(folder),
        website=website,
        retry_policy=retry_policy,
    )


class SettingsPanel:
    """Answers the same questions as the options panel, straight from a saved-settings dict.

    ``build_download_job`` and ``core.services.build_media_options`` only ask a handful of
    getters, so the headless runner and the GUI build identical yt-dlp options.
    """

    def __init__(self, settings: Optional[dict] = None):
        from core.base import validate_settings
        self.s: dict = dict(validate_settings(dict(settings or {})))

    def apply_settings(self, extra: dict) -> None:
        self.s.update(extra or {})

    def _text(self, key: str, default: str = "") -> str:
        return str(self.s.get(key, default) or default).strip()

    def _flag(self, key: str, default: bool = False) -> bool:
        return bool(self.s.get(key, default))

    def _int(self, key: str, default: int = 0) -> int:
        try:
            return int(self.s.get(key, default))
        except (TypeError, ValueError):
            return default

    def current_settings_dict(self) -> dict:
        return dict(self.s)

    # --- media ---------------------------------------------------------------------------------
    def media_type(self): return "audio" if self.s.get("media_type", "video") == "audio" else "video"
    def preferred_quality(self): return self._text("preferred_quality", "Best")
    def container(self): return self._text("container", "Auto")
    def audio_format(self): return self._text("audio_format", "MP3")
    def mp3_quality(self): return self._text("mp3_quality", "192 kbps")
    def download_subs(self): return self._flag("download_subs")
    def include_auto_captions(self): return self._flag("include_auto_captions", True)
    def download_thumb(self): return self._flag("download_thumb")
    def sub_format(self): return self._text("sub_format", "SRT")
    def sub_langs_entered(self): return bool(str(self.s.get("sub_lang", "en") or "").strip())

    def sub_langs(self):
        from core.utils import parse_language_list
        return parse_language_list(str(self.s.get("sub_lang", "en") or "")) or ["en"]

    def subtitle_delivery_mode(self): return self._text("subtitle_delivery_mode", "sidecar")
    def thumbnail_format(self): return self._text("thumbnail_format", "Original")
    def embed_metadata(self): return self._flag("embed_metadata")
    def embed_chapters(self): return self._flag("embed_chapters")
    def embed_thumb_in_file(self): return self._flag("embed_thumb_in_file")
    def save_infojson(self): return self._flag("write_infojson")
    def save_description(self): return self._flag("write_description")
    def save_comments(self): return self._flag("save_comments")
    def clip_enabled(self): return self._flag("clip_enabled")
    def clip_start(self): return str(self.s.get("clip_start", "") or "")
    def clip_end(self): return str(self.s.get("clip_end", "") or "")
    def clip_keyframes(self): return self._flag("clip_keyframes")
    def split_chapters(self): return self._flag("split_chapters")
    def force_mkv_merge(self): return self._flag("force_mkv_merge")
    def sponsorblock_enabled(self): return self._flag("sponsorblock")

    def sponsorblock_categories(self):
        from core.base import SPONSORBLOCK_PRESET_MAP
        return SPONSORBLOCK_PRESET_MAP.get(self.s.get("sponsorblock_cats", ""), ["sponsor"])

    def max_size_bytes(self):
        mb = self._int("max_size_mb")
        return mb * 1024 * 1024 if mb > 0 else None

    # --- output name ---------------------------------------------------------------------------
    def current_outtmpl(self) -> str:
        from core.base import FILENAME_TEMPLATES
        choice = self._text("filename_format", "Title")
        if choice == "Custom":
            custom = self._text("custom_filename_template")
            if not custom:
                return FILENAME_TEMPLATES["Title"]
            custom = custom.replace("..", "").replace("/", "_").replace("\\", "_")
            return custom if "%(ext)s" in custom else custom + ".%(ext)s"
        return FILENAME_TEMPLATES.get(choice, FILENAME_TEMPLATES["Title"])

    # --- network -------------------------------------------------------------------------------
    def proxy(self): return self._text("proxy")
    def user_agent(self): return self._text("user_agent")
    def referer(self): return self._text("referer")
    def custom_headers(self): return str(self.s.get("custom_headers", "") or "")
    def force_ip_mode(self): return self._text("force_ip_mode", "auto")
    def source_address(self): return self._text("source_address")
    def min_request_interval_ms(self): return self._int("min_request_interval_ms")
    def max_request_interval_ms(self): return self._int("max_request_interval_ms")
    def concurrent_fragment_downloads(self): return self._int("concurrent_fragment_downloads", 1) or 1
    def aria2c_enabled(self): return self._flag("aria2c_enabled")
    def aria2c_requested(self): return self._flag("aria2c_enabled")
    def aria2c_connections(self): return self._int("aria2c_connections", 8) or 8
    def download_archive_enabled(self): return self._flag("download_archive_enabled")
    def download_archive_path(self): return self._text("download_archive_path")

    def cookie_ydl_options(self) -> dict:
        from core.base import load_cookie_profiles
        from core.utils import cookie_options_from_profile
        profile_id = self._text("cookie_profile_id")
        if profile_id:
            profile = next((p for p in load_cookie_profiles() if p.get("id") == profile_id), None)
            if profile:
                return cookie_options_from_profile(profile)
        source = self._text("cookie_source", "None")
        if source == "Cookies file...":
            path = self._text("cookie_file")
            return {"cookiefile": path} if path else {}
        browser = {"Chrome": "chrome", "Firefox": "firefox", "Edge": "edge", "Brave": "brave", "Safari": "safari"}.get(source)
        return {"cookiesfrombrowser": (browser,)} if browser else {}

    def retry_policy(self) -> dict:
        d = QueueManager.DEFAULT_RETRY_POLICY
        return {k: (type(v)(self.s[k]) if k in self.s and self.s[k] is not None else v) for k, v in d.items()}

    def build_media_options(self, quality_value, audio_formats=None, audio_format_id=None, video_format_info=None,
                            format_selector_override=None, fps=None, vcodec=None, acodec=None, max_vbr=None) -> dict:
        from core.services import build_media_options
        return build_media_options(self, quality_value, audio_formats, audio_format_id, video_format_info,
                                   format_selector_override=format_selector_override, fps=fps, vcodec=vcodec,
                                   acodec=acodec, max_vbr=max_vbr)


class ThreadScheduler(Scheduler):
    """Runs posted callables one at a time on a single worker thread, so manager state is never touched concurrently."""

    def __init__(self):
        import queue
        self._q: "queue.Queue" = queue.Queue()
        self._thread = threading.Thread(target=self._loop, name="mdu-core", daemon=True)
        self._thread.start()

    def post(self, fn, *args) -> None:
        self._q.put((fn, args))

    def _loop(self) -> None:
        while True:
            item = self._q.get()
            if item is None:
                return
            fn, args = item
            try:
                fn(*args)
            except Exception:  # noqa: BLE001 - one bad callback must not stop the dispatcher
                import logging
                logging.getLogger(__name__).exception("scheduled callback failed")

    def call(self, fn: Callable[[], Any], timeout: float = 30.0) -> Any:
        """Run ``fn`` on the dispatcher thread and return its result (used by the API's backend)."""
        if threading.current_thread() is self._thread:
            return fn()
        done, box = threading.Event(), {}

        def run():
            try:
                box["value"] = fn()
            except BaseException as exc:  # noqa: BLE001 - re-raised on the caller's thread
                box["error"] = exc
            done.set()
        self.post(run)
        if not done.wait(timeout):
            raise TimeoutError("core did not answer in time")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def stop(self) -> None:
        self._q.put(None)


from core.metalink import MetalinkError, is_metalink_url  # noqa: E402
import logging as _logging  # noqa: E402
LOG_ML = _logging.getLogger("MediaDownloader")


def apply_api_extras(job, sha256: str = "", queue: str = "", find_checksum: bool = False,
                     mirrors: Optional[List[str]] = None, allow_duplicates: bool = False,
                     headers: Optional[dict] = None) -> None:
    """The optional per-link settings the local API and browser extension can send, applied to one new job.

    ``headers`` holds ``referer``, ``user_agent`` and ``cookie`` from the browser that started the download, so a file
    behind a login or a referrer check downloads the same way it would in the browser. The cookie is kept in memory
    only (``direct_cookie_header`` is on the never-saved list); the other two live with the job like any header.
    """
    direct = job.options.get("_job_kind") == DIRECT_KIND
    if allow_duplicates:
        job.options["_allow_duplicate"] = True
    if queue:
        job.queue = queue
    if direct:
        if mirrors:
            job.options["direct_mirrors"] = list(mirrors)
        if find_checksum:
            job.options["direct_find_checksum"] = True
        if sha256:
            job.options["direct_sha256"] = sha256             # checked by the engine when the file is complete
    if headers:
        wanted = {"referer": "Referer", "user_agent": "User-Agent"}
        target = job.options.setdefault("direct_headers" if direct else "http_headers", {})
        for key, name in wanted.items():
            if headers.get(key):
                target[name] = headers[key]
        if direct and headers.get("cookie"):
            job.options["direct_cookie_header"] = headers["cookie"]


class HeadlessCore:
    """The whole download core without Qt: a queue manager, a dispatcher thread and the saved settings."""

    def __init__(self, settings: Optional[dict] = None):
        from core.base import load_settings
        self.scheduler = ThreadScheduler()
        self.manager = QueueManager(scheduler=self.scheduler)
        self.manager.load_queue_settings()
        self.panel = SettingsPanel(load_settings() if settings is None else settings)
        self.manager.set_retry_policy(self.panel.retry_policy())
        from core import guards
        from core.base import load_history
        settings = self.panel.current_settings_dict()
        self.manager.min_free_bytes = guards.reserve_bytes(settings.get("min_free_space_mb", guards.DEFAULT_RESERVE_MB))
        self.manager.duplicate_policy = "skip" if settings.get("duplicate_action", "Ask") != "Allow" else "allow"
        self.manager.history_provider = load_history
        try:
            from core import torrent as _torrent
            _torrent.hub().scan_rules_provider = lambda: {
                "mode": self.panel.current_settings_dict().get("virus_scan", "Risky files"),
                "delete": bool(self.panel.current_settings_dict().get("virus_scan_delete", False))}
        except ImportError:               # libtorrent is not installed: no torrents, nothing to scan
            pass
        self.last_duplicates: List[tuple] = []
        self.manager.duplicate_skipped.connect(lambda url, reason: self.last_duplicates.append((url, reason)))

    def default_folder(self) -> Path:
        return Path(self.panel.current_settings_dict().get("folder") or Path.home() / "Downloads").expanduser()

    def add_urls(self, urls: List[str], folder: Optional[str] = None, website: str = "API", sha256: str = "",
                 queue: str = "", find_checksum: bool = False, mirrors: Optional[List[str]] = None,
                 allow_duplicates: bool = False, headers: Optional[dict] = None) -> List[str]:
        target = Path(folder).expanduser() if folder else self.default_folder()
        target.mkdir(parents=True, exist_ok=True)
        explicit_folder = bool(folder)
        self.last_duplicates = []
        base, retry = self.panel.current_outtmpl(), self.panel.retry_policy()
        ids = []

        def add():
            for url in urls:
                if is_metalink_url(url):
                    try:
                        for job in build_metalink_jobs(self.panel, target, retry, url, website):
                            apply_api_extras(job, queue=queue, allow_duplicates=allow_duplicates)
                            item_id = job.enqueue_with(self.manager, auto_start=True)
                            if item_id:
                                ids.append(item_id)
                    except MetalinkError as exc:
                        LOG_ML.warning("Metalink %s: %s", url, exc)
                    continue
                job = build_download_job(self.panel, target, base, retry, url, website,
                                         use_site_folder=not explicit_folder)
                apply_api_extras(job, sha256=sha256, queue=queue, find_checksum=find_checksum, mirrors=mirrors,
                                 allow_duplicates=allow_duplicates, headers=headers)
                item_id = job.enqueue_with(self.manager, auto_start=True)
                if item_id:
                    ids.append(item_id)
        self.scheduler.call(add)
        return ids

    def run_until_done(self, timeout: float = 0.0) -> bool:
        """Block until the queue empties. Returns False when ``timeout`` seconds passed first."""
        done = threading.Event()
        self.manager.queue_complete.connect(lambda *a: done.set())
        return done.wait(timeout or None)

    def shutdown(self) -> None:
        """Stop active downloads and let the worker pool drain, save the queue, then stop the scheduler."""
        try:
            self.manager.shutdown()
        finally:
            self.scheduler.stop()


