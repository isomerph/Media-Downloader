"""What happens when a download ends: verify, scan, post-processing rules, history entry, notifications and retry (split out of QueueManager)."""

from __future__ import annotations

import os
import re
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from core.base import (
    ERROR_CATEGORIES,
    RETRY_CATEGORY_KEYS,
    _history_safe_options,
    _scrub_download_settings,
    tr,
)
from core.downloads.services import heavy_pool, run_in_background
from core.system import suppressed
from core.utils import categorize_error

# One full-decode check at a time: several at once saturate every core for as long as the longest one takes.
_VERIFY_SLOT = threading.Semaphore(1)


def _verify_downloaded_media(path: str, abort_event=None) -> dict:
    """Runs on the helper pool. `abort_event` (optional threading.Event)
    lets the verification subprocess be killed mid-decode - see
    media_tools.verify_media_file's docstring."""
    from core.processing.media import verify_media_file

    while not _VERIFY_SLOT.acquire(timeout=0.25):
        if abort_event is not None and abort_event.is_set():
            return {"available": True, "ok": False, "aborted": True, "error": "Verification was canceled."}
    try:
        return verify_media_file(path, abort_event=abort_event)
    finally:
        _VERIFY_SLOT.release()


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
    options = item.get("options") or {}
    if options.get("skip_download") and item.get("saved_files"):
        return "Subtitles" if options.get("writesubtitles") else "Thumbnail"
    path = item.get("file_path") or ""
    ext = Path(path).suffix.lstrip(".").upper()
    if ext:
        return ext
    merge = (item.get("options") or {}).get("merge_output_format")
    if isinstance(merge, str) and merge.strip():
        return merge.strip().upper()
    return "Unknown"


def _requested_video_format_id(selector: str) -> str | None:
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
        "best",
        "bestvideo",
        "bestaudio",
        "worst",
        "worstvideo",
        "worstaudio",
        "bestvideo*",
        "bestaudio*",
        "worstvideo*",
        "worstaudio*",
    }
    if video_side.lower() in generic:
        return None
    return video_side


def _log_safe(item: Mapping[str, Any] | None, value: str) -> str:
    """Return `value` for public items, "<private>" for private ones.
    For None or an empty dict, returns `value` unchanged (defensive
    call sites where the item may already have been popped)."""
    if item and item.get("private"):
        return "<private>"
    return value or ""


class CompletionPipeline:
    """What happens when a download ends: verify, scan, post-processing rules, history entry, notifications and retry (split out of QueueManager)."""

    def __init__(self, manager):
        self._m = manager

    def _on_finished(self, item_id: str, success: bool, error_message: str, canceled: bool, duration: float) -> None:
        # Read the domain from the in-flight record BEFORE releasing it
        # (see the _inflight_domains comment in __init__): the
        # queue_items entry may already be gone if the user removed this
        # item while it was Downloading, and reading the domain from
        # there would skip the decrement and leak the per-domain slot
        # forever - silently stalling every future download from that
        # site until the app is restarted.
        domain = self._m._inflight_domains.pop(item_id, "")
        self._m._release_worker(item_id)
        self._m.active_count -= 1
        self._m.cancel_events.pop(item_id, None)
        self._m.pause_flags.pop(item_id, None)
        if domain and self._m.active_by_domain.get(domain, 0) > 0:
            self._m.active_by_domain[domain] -= 1

        item = self._m.queue_items.get(item_id)
        if item is None:
            self._m._try_start_next()
            return

        # If the user removed this item while it was Downloading,
        # remove_item marked it and returned early; finish the job now
        # that the worker has actually stopped. This is checked before
        # the success/failure branches below because a deferred removal
        # takes precedence: the user explicitly asked for the item to
        # go away, so we don't emit a history entry or popup for it.
        if item.pop("_pending_removal", False):
            self._m._remove_item_impl(item_id)
            self._m._try_start_next()
            return

        # The attempt is over one way or another - the reservation (if
        # any) is no longer needed; a successful file is now on disk and
        # will be caught by the filesystem check next time.
        self._m.release_reserved_title(item.get("reserved_folder"), item.get("reserved_title"))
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
            self._m._restart_item_now(item_id)
            return

        if success and (item.get("options") or {}).get("skip_download"):
            # F34: no media file was asked for. Done only if a subtitle or picture file really landed.
            if not item.get("saved_files"):
                success = False
                error_message = (
                    tr("Nothing was saved: no subtitles were found for the chosen languages.", "QueueManager")
                    if (item.get("options") or {}).get("writesubtitles")
                    else tr("Nothing was saved: the site offers no thumbnail for this link.", "QueueManager")
                )
            else:
                item["verification_status"] = "skipped"
                item["verification_error"] = tr("No media file was requested.", "QueueManager")
                self._complete_download(item_id, success, error_message, canceled, duration)
                return

        if success and item.get("file_path") and not item.pop("_verification_finished", False):
            from core.processing.media import should_auto_verify

            allowed, skip_reason = should_auto_verify(
                self._current_verification_rules(),
                item["file_path"],
                item.get("file_size_bytes") or None,
            )
            if not allowed:
                item["verification_status"] = "skipped"
                item["verification_error"] = skip_reason
                self._m.log.emit(f"Verification skipped for {_log_safe(item, item['title'])}: {skip_reason}")
                self._complete_download(item_id, success, error_message, canceled, duration)
                return
            # Phase 6.2: an abort event for the verification subprocess.
            # Registration happens BEFORE the async call so that a user
            # click landing between run_in_background's dispatch and the
            # slot running still finds the event and can set it.
            abort_event = threading.Event()
            self._m._verification_aborts[item_id] = abort_event
            item["status"] = "Verifying"
            item["verification_status"] = "running"
            self._m._note(item_id, "verifying", "Checking the finished file")
            self._m.item_changed.emit(item_id)
            self._m.log.emit(f"Verifying downloaded media: {_log_safe(item, item['file_path'])}")
            run_in_background(
                _verify_downloaded_media,
                item["file_path"],
                abort_event,
                on_done=lambda result, iid=item_id, elapsed=duration: self._on_verified(
                    iid,
                    elapsed,
                    result,
                ),
                on_error=lambda message, iid=item_id, elapsed=duration: self._on_verification_error(  # type: ignore[misc]
                    iid,
                    elapsed,
                    message,
                ),
                # M27.4: run on the dedicated heavy pool so a burst of
                # link checks can't delay verification past the point
                # where the download's slot is already free.
                pool=heavy_pool,
                scheduler=self._m.scheduler,
            )
            self._m._try_start_next()
            return

        if success and not item.get("file_path"):
            item["verification_status"] = "unavailable"
            item["verification_error"] = tr(
                "The downloader did not report a final file path, so the output could not be verified.",
                "QueueManager",
            )
            self._m.log.emit(f"Media verification unavailable for {item['title']}: {item['verification_error']}")
            self._m.notify.emit(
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
        stall_category: str | None = None
        if canceled and item.pop("_stall_kill_pending", False):
            success = False
            canceled = False
            error_message = f"Download stalled for more than {int(self._m._current_stall_timeout())}s"
            stall_category = "stalled"

        self._complete_download(
            item_id,
            success,
            error_message,
            canceled,
            duration,
            category_override=stall_category,
        )

    def _on_verified(self, item_id: str, duration: float, result: dict) -> None:
        item = self._m.queue_items.get(item_id)
        if item is None:
            # Verification finished after the item was removed; the
            # abort event (if any) was cleaned up by remove_item.
            return
        # Always clear the abort event registration first, since we're
        # the only consumer and every code path below finishes with it
        # dead. If _on_verified never fires (e.g. worker crashed), the
        # event leaks until shutdown - acceptable, since shutdown's
        # final cleanups also clear it.
        self._m._verification_aborts.pop(item_id, None)

        # Deferred removal: the user removed this item while
        # verification was running; the abort event killed ffmpeg and
        # we now finish the removal that remove_item deferred.
        if item.pop("_pending_removal", False):
            self._m._remove_item_impl(item_id)
            self._m.summary_changed.emit()
            self._m._try_start_next()
            return

        # Aborted by user click (cancel or pause).
        if result.get("aborted"):
            action = item.pop("_verification_action", "cancel")
            if action == "pause":
                # Always pause. The previous "if not self._m.queue_paused:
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
                self._m.item_changed.emit(item_id)
                self._m.log.emit(f"Paused during verification: {item.get('title', '')}")
                self._m.summary_changed.emit()
                self._m._try_start_next()
                return
            # Cancel: the file is on disk, so treat the download as
            # successful but record that verification was skipped. This
            # keeps the item out of the "Failed" bucket (the download
            # did complete) while making it clear that no verification
            # ran. History entry is emitted as Completed.
            item["_verification_finished"] = True
            item["verification_status"] = "unavailable"
            item["verification_error"] = tr("Verification was canceled.", "QueueManager")
            self._m.log.emit(f"Verification canceled: {item.get('title', '')}")
            self._complete_download(item_id, True, "", False, duration)
            return

        item["_verification_finished"] = True
        item["verification_status"] = (
            "passed" if result.get("ok") else ("failed" if result.get("available") else "unavailable")
        )
        if result.get("sha256"):
            item["file_sha256"] = result["sha256"]
        if result.get("ok"):
            self._m.log.emit(f"Media verification passed: {_log_safe(item, item.get('file_path') or '')}")
            self._complete_download(item_id, True, "", False, duration)
        elif result.get("available"):
            message = tr("Post-download media verification failed: {error}", "QueueManager").format(
                error=result.get("error", tr("Unknown media decode error.", "QueueManager")),
            )
            self._m.log.emit(
                f"{_log_safe(item, item.get('title') or '')}: {message}" if item.get("private") else message
            )
            # category_override="verification": the ffmpeg decode error
            # text underneath `message` routinely contains substrings
            # ("timeout", "connection reset", "invalid data") that would
            # otherwise categorize this as network / timeout / ffmpeg.
            # Two of those are retryable, which is wrong here - see
            # _complete_download's docstring for why verification
            # failures must not auto-retry.
            self._complete_download(
                item_id,
                False,
                message,
                False,
                duration,
                category_override="verification",
            )
        else:
            message = result.get("error", tr("Media verification could not run.", "QueueManager"))
            item["verification_error"] = message
            self._m.log.emit(
                f"Media verification unavailable for {_log_safe(item, item.get('file_path') or '')}: {message}"
            )
            self._m.notify.emit(
                tr("Download Complete (not verified)", "QueueManager"),
                f"{item.get('title', '')[:45]}: {message[:100]}",
                False,
            )
            self._complete_download(item_id, True, "", False, duration)

    def _current_scan_rules(self) -> dict:
        if self._m.scan_rules_provider is not None:
            try:
                return self._m.scan_rules_provider()
            except Exception:  # noqa: BLE001 - never let a settings read block a download finishing
                suppressed.note()
        return self._m.scan_rules

    def _start_virus_scan(self, item_id: str, item: dict, error_message: str, canceled: bool, duration: float) -> bool:
        """Scan the finished file in the background. True when a scan was started (completion resumes in
        _on_scanned); False when no scan applies and the caller should finish the download as usual."""
        from core.processing.scanner import find_scanner, scan_file, should_scan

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
        self._m._verification_aborts[item_id] = abort_event
        item["status"] = "Verifying"
        item["scan_status"] = "running"
        self._m._note(item_id, "verifying", f"Scanning with {scanner.label}")
        self._m.item_changed.emit(item_id)
        self._m.log.emit(f"Scanning with {scanner.label}: {_log_safe(item, path)}")
        run_in_background(
            scan_file,
            path,
            abort_event,
            on_done=lambda result, iid=item_id: self._on_scanned(iid, error_message, canceled, duration, result),
            on_error=lambda message, iid=item_id: self._on_scanned(  # type: ignore[misc]
                iid, error_message, canceled, duration, {"status": "error", "scanner": scanner.label, "detail": message}
            ),
            pool=heavy_pool,
            scheduler=self._m.scheduler,
        )
        self._m._try_start_next()
        return True

    def _on_scanned(self, item_id: str, error_message: str, canceled: bool, duration: float, result: dict) -> None:
        item = self._m.queue_items.get(item_id)
        if item is None:
            return
        self._m._verification_aborts.pop(item_id, None)
        if item.pop("_pending_removal", False):
            self._m._remove_item_impl(item_id)
            self._m.summary_changed.emit()
            self._m._try_start_next()
            return
        status = result.get("status", "error")
        item["scan_status"] = status
        item["scan_detail"] = result.get("detail", "")
        item["scanner"] = result.get("scanner", "")
        if status in ("infected", "removed"):
            message = tr("Virus scan ({scanner}): {detail}", "QueueManager").format(
                scanner=result.get("scanner") or "scanner", detail=result.get("detail") or status
            )
            path = item.get("file_path")
            if status == "infected" and self._current_scan_rules().get("delete") and path:
                try:
                    os.remove(path)
                    item["scan_detail"] += " " + tr("The file was deleted.", "QueueManager")
                    message += " " + tr("The file was deleted.", "QueueManager")
                except OSError:
                    pass
            self._m.log.emit(f"{_log_safe(item, item.get('title', ''))}: {message}")
            self._m.notify.emit(
                tr("Virus found", "QueueManager"), f"{item.get('title', '')[:45]}: {message[:140]}", True
            )
            self._complete_download(item_id, False, message, False, duration, category_override="virus")
            return
        if status == "error":
            self._m.log.emit(
                f"Virus scan could not finish for {_log_safe(item, item.get('title', ''))}: {result.get('detail', '')}"
            )
        self._complete_download(item_id, True, error_message, canceled, duration)

    def _current_verification_rules(self) -> dict:
        if self._m.verification_rules_provider is not None:
            try:
                return self._m.verification_rules_provider()
            except Exception:  # noqa: BLE001 - never let a settings read block a download finishing
                suppressed.note()
        return self._m.verification_rules

    def _on_verification_error(self, item_id: str, duration: float, message: str) -> None:
        self._on_verified(
            item_id,
            duration,
            {
                "available": False,
                "ok": False,
                "error": message,
            },
        )

    def _complete_download(
        self,
        item_id: str,
        success: bool,
        error_message: str,
        canceled: bool,
        duration: float,
        *,
        category_override: str | None = None,
    ) -> None:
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
        item = self._m.queue_items.get(item_id)
        if item is None:
            self._m._try_start_next()
            return
        failed_text = str(error_message or "")[:200]
        self._m._note(
            item_id,
            "finished" if success else ("canceled" if canceled else "failed"),
            f"Finished in {duration:.0f} s" if success else failed_text,
            category=None if success or canceled else (category_override or categorize_error(failed_text)["category"]),
        )

        if (
            success
            and not item.get("_scan_done")
            and self._start_virus_scan(item_id, item, error_message, canceled, duration)
        ):
            return

        from core.base import update_stats
        from core.utils import format_size

        try:
            if success:
                if self._m.proxy_pool is not None:
                    self._m.proxy_pool.report_success(item.get("_pool_proxy"))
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
                        self._m.log.emit(
                            f"Format fallback: {_log_safe(item, item['title'])} - {item['format_warning']}"
                        )
                self._m.item_changed.emit(item_id)
                # Item 6: surface the actual downloaded format. yt-dlp's
                # format selector falls back silently if the requested
                # format isn't available; logging the actual format_id
                # lets the user see when that happened (e.g. "requested
                # 1080p H.264, downloaded 720p H.264 because the 1080p
                # stream was region-locked").
                actual_format = item.get("actual_format_id")
                requested_selector = (item.get("options") or {}).get("format", "")
                if actual_format and requested_selector:
                    self._m.log.emit(
                        f"Finished: {_log_safe(item, item['title'])} "
                        f"(format {actual_format}; selector: {requested_selector!r})"
                    )
                else:
                    self._m.log.emit(f"Finished: {_log_safe(item, item['title'])}")
                if not item.get("private"):
                    self._m.history_entry.emit(
                        {
                            "title": item["title"],
                            "website": item.get("website", "Unknown"),
                            "size": format_size(item.get("file_size_bytes", 0)),
                            "size_bytes": int(item.get("file_size_bytes") or 0),
                            # Container/extension, not the yt-dlp format
                            # string - see _container_label. The format
                            # string made every download its own "Top
                            # formats" bar in the stats dashboard.
                            "format": _container_label(item),
                            "status": "Completed",
                            "folder": item.get("folder", ""),
                            "file_path": item.get("file_path"),
                            "saved_files": list(item.get("saved_files") or []),
                            "url": item["url"],
                            "video_id": item.get("video_id"),
                            "file_sha256": item.get("file_sha256"),
                            "verification_status": item.get("verification_status", "unavailable"),
                            "scan_status": item.get("scan_status"),
                            "scan_detail": item.get("scan_detail", ""),
                            "verification_error": item.get("verification_error"),
                            "download_settings": _scrub_download_settings(item.get("download_settings")),
                            "download_options": _history_safe_options(
                                item.get("options", {}),
                                item.get("title", ""),
                                item_id,
                            ),
                            # Item 6: carry the format warning into history
                            # so the entry can show a hint later.
                            "format_warning": item.get("format_warning"),
                        }
                    )
                    try:
                        update_stats(
                            True,
                            item.get("file_size_bytes", 0),
                            duration,
                            item.get("website", ""),
                            item.get("format_info", ""),
                        )
                    except Exception as e:  # noqa: BLE001
                        # Belt-and-braces: update_stats already swallows
                        # its own internal failures, but a future change
                        # to it (or an unexpected input) shouldn't be
                        # allowed to skip the rest of the completion
                        # bookkeeping below.
                        self._m.log.emit(f"Stats update failed: {e}")
                    # M27.2: run the user-configured post-download
                    # command (config-file only — no UI yet). Gated on
                    # "not private" to match the private-mode contract
                    # that private downloads leave no trace and never
                    # touch external processes. Asynchronous so a slow
                    # command (up to 60 s) can't block the GUI.
                    self._run_post_download_actions(item_id, item)
                if self._m.notify_on_complete and not self._m.notify_only_when_all_done:
                    # R-Private: a tray balloon or toast bearing a
                    # private download's title defeats the point of
                    # private mode. The user opted into "leave no
                    # trace"; the OS notification center is a trace,
                    # and a system tray balloon can sit on screen for
                    # seconds with the title visible to anyone nearby.
                    if item.get("private"):
                        # No webhook for private items.
                        self._m.notify.emit(
                            tr("Private Download Complete", "QueueManager"),
                            tr("A private download finished.", "QueueManager"),
                            True,
                        )
                    else:
                        self._m.notify.emit(tr("Download Complete", "QueueManager"), item["title"][:50], True)
                        self._m.item_finished.emit(item_id)
                        # Phase 7 item 11: fire the webhook signal.
                        # Private items skip this branch entirely; the
                        # webhook's payload would leak the title.
                        self._m.webhook_event.emit(
                            "per_download",
                            item["title"],
                            True,
                        )
            elif canceled:
                is_paused_for_shutdown = self._m._shutting_down
                item["status"] = "Paused" if is_paused_for_shutdown else "Canceled"
                self._m.item_changed.emit(item_id)
                self._m.log.emit(f"Canceled: {_log_safe(item, item['title'])}")
                # M11(a): emit a history row for user-cancelled items,
                # so the History tab's "Canceled" filter has something
                # to show. Skipped when the cancel is really a
                # shutdown-driven pause - that item is resumable and
                # will get a real terminal history row on the next run.
                if not is_paused_for_shutdown and not item.get("private"):
                    self._m.history_entry.emit(
                        {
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
                            "download_settings": _scrub_download_settings(item.get("download_settings")),
                            "download_options": _history_safe_options(
                                item.get("options", {}),
                                item.get("title", ""),
                                item_id,
                            ),
                        }
                    )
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
                self._m.item_changed.emit(item_id)
                self._m.log.emit(
                    f"Failed: {_log_safe(item, item['title'])} - "
                    f"{error_info['icon']} {error_info['title']}: {error_message}"
                )

                if error_info["category"] == "proxy" and self._m.proxy_pool is not None:
                    # Set this proxy aside for a while; the retry (or the next download) uses another one.
                    self._m.proxy_pool.report_failure(item.get("_pool_proxy"))

                attempt = item.get("retry_count", 0) + 1
                item["retry_count"] = attempt

                policy = item.get("retry_policy") or self._m.retry_policy
                retry_key = RETRY_CATEGORY_KEYS.get(error_info["category"])
                max_retries = max(0, int(policy.get("max_retries", self._m.max_retries)))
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
                    delay = self._m._retry_delay(policy, attempt)
                    self._m.log.emit(f"  -> Transient error, auto-retry {attempt}/{max_retries} in {delay:.0f}s")
                    self._m._note(item_id, "retry", f"Attempt {attempt} of {max_retries} in {delay:.0f} s")
                    item["_status_text_override"] = ("retry_in", delay)
                    self._m.item_changed.emit(item_id)
                    # M9: register the timer so a subsequent Cancel can
                    # actually stop it. See _schedule_retry.
                    self._m._schedule_retry(item_id, delay)
                else:
                    if item.get("private"):
                        self._m.notify.emit(
                            tr("Private Download Failed", "QueueManager"),
                            tr("A private download failed. Open the queue for details.", "QueueManager"),
                            False,
                        )
                    else:
                        self._m.notify.emit(
                            tr("Download Failed", "QueueManager"),
                            item["title"][:80],
                            False,
                        )
                        # Phase 7 item 11: per-download failure webhook.
                        self._m.webhook_event.emit(
                            "queue_failed",
                            item["title"],
                            False,
                        )
                    if not item.get("private"):
                        try:
                            update_stats(False, 0, duration, item.get("website", ""))
                        except Exception as e:  # noqa: BLE001
                            self._m.log.emit(f"Stats update failed: {e}")
                        self._m.history_entry.emit(
                            {
                                "title": item["title"],
                                "website": item.get("website", "Unknown"),
                                "size": "Failed",
                                "format": _container_label(item),
                                "status": "Failed",
                                "error_category": error_info["category"],
                                "folder": item.get("folder", ""),
                                "file_path": item.get("file_path"),
                                "file_sha256": item.get("file_sha256"),
                                "verification_status": item.get("verification_status"),
                                "scan_status": item.get("scan_status"),
                                "scan_detail": item.get("scan_detail", ""),
                                "url": item["url"],
                                "video_id": item.get("video_id"),
                                "download_settings": _scrub_download_settings(item.get("download_settings")),
                                "download_options": _history_safe_options(
                                    item.get("options", {}),
                                    item.get("title", ""),
                                    item_id,
                                ),
                            }
                        )

            if item.get("group_id"):
                self._m.group_changed.emit(item["group_id"])
            self._m.summary_changed.emit()
            self._m.overall_progress_changed.emit()

            if (
                self._m._queue_had_work
                and not self._m.queue_paused
                and not self._m.metered_hold
                and not self._m.battery_hold
                and self._m._queue_is_complete()
            ):
                self._m._queue_had_work = False
                if self._m.notify_on_complete:
                    self._m.notify.emit(
                        tr("Queue Complete", "QueueManager"),
                        tr("All queued downloads have finished.", "QueueManager"),
                        True,
                    )
                # Phase 5 item 8: separate signal so main.py can drive
                # a completion action without depending on notify's
                # message content. Never fires while the queue is
                # paused or held - a hold is "waiting to run", not
                # "finished".
                self._m.queue_complete.emit()
                # Phase 7 item 11: queue-complete webhook. Fired here
                # (not from the notify branch) so it doesn't depend on
                # notify_on_complete being enabled - the webhook has
                # its own subscriber list.
                self._m.webhook_event.emit(
                    "queue_complete",
                    "",
                    True,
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
            self._m._try_start_next()

    def _run_post_download_actions(self, item_id: str, item: dict) -> None:
        """Rules first (convert / remux / move), then the command, so the
        command sees the file where it finally ended up."""
        rules: list[Any] = []
        provider = self._m.post_download_rules_provider
        if provider is not None:
            try:
                from core.processing.media import normalize_rules

                rules = normalize_rules(provider())
            except Exception as e:  # noqa: BLE001
                self._m.log.emit(f"Post-download rules provider failed: {e}")
        file_path = item.get("file_path")
        if not rules or not file_path or self._m._shutting_down:
            self._maybe_run_post_download_command(item)
            return
        from core.processing.media import run_rules

        run_in_background(
            run_rules,
            rules,
            file_path,
            item.get("website", ""),
            self._m._rules_abort,
            on_done=lambda result: self._on_post_rules_done(item_id, item, result),
            on_error=lambda message: self._on_post_rules_error(item, message),
            pool=heavy_pool,
            scheduler=self._m.scheduler,
        )

    def _on_post_rules_error(self, item: dict, message: str) -> None:
        self._m.log.emit(f"Post-download rules failed for {item.get('title', '')!r}: {message}")
        self._maybe_run_post_download_command(item)

    def _on_post_rules_done(self, item_id: str, item: dict, result: dict) -> None:
        title = item.get("title", "")
        for step in result.get("steps", []):
            if not step["ok"]:
                self._m.log.emit(f"Rule '{step['rule']}' failed for {title!r}: {step['error']}")
            elif not step["skipped"]:
                self._m.log.emit(f"Rule '{step['rule']}' applied to {title!r}.")
        old_path = item.get("file_path")
        final = result.get("final_path")
        if result.get("changed") and final and old_path and not os.path.exists(old_path):
            item["file_path"] = final
            try:
                item["file_size_bytes"] = os.path.getsize(final)
            except OSError:
                pass
            if item_id in self._m.queue_items:
                self._m.item_changed.emit(item_id)
            self._m.file_relocated.emit(old_path, final)
        self._maybe_run_post_download_command(item)

    def _maybe_run_post_download_command(self, item: dict) -> None:
        """Run the post-download command (if any), then the optional cloud upload, in that order."""
        if not self._start_post_download_command(item):
            self._maybe_upload_to_cloud(item)

    def _maybe_upload_to_cloud(self, item: dict) -> None:
        """Send the finished file to the rclone destination chosen in Settings, in the background. Does nothing
        unless that is switched on. Only reached for non-private items, like the command above."""
        provider = self._m.cloud_upload_provider
        if provider is None:
            return
        try:
            enabled, destination, mode = provider()
        except Exception as e:  # noqa: BLE001
            self._m.log.emit(f"Cloud upload settings could not be read: {e}")
            return
        file_path = item.get("file_path")
        if not enabled or not destination or not file_path or self._m._shutting_down:
            return
        title = item.get("title", "")
        from core.system.rclone import parse_site_folders, site_destination, upload_file

        folders_provider = self._m.cloud_site_folders_provider
        if folders_provider is not None:
            try:
                host = item.get("domain") or item.get("website") or ""
                destination = site_destination(destination, host, parse_site_folders(folders_provider() or ""))
            except Exception as e:  # noqa: BLE001
                self._m.log.emit(f"Cloud folders per site could not be read: {e}")
        self._m.log.emit(f"Uploading {title!r} to {destination}")
        self._set_cloud_state(item, "uploading", f"Uploading to {destination}")

        run_in_background(
            upload_file,
            file_path,
            destination,
            mode,
            on_done=lambda result, t=title, d=destination, it=item: self._on_cloud_upload_done(t, d, result, it),
            pool=heavy_pool,
            scheduler=self._m.scheduler,
        )

    def _set_cloud_state(self, item: dict, state: str, text: str) -> None:
        """Show the upload's state on the queue entry and in its timeline."""
        item["cloud_state"] = state
        item_id = next((k for k, v in self._m.queue_items.items() if v is item), None)
        if item_id is not None:
            self._m._note(item_id, "note", text)
            self._m.item_changed.emit(item_id)

    def _on_cloud_upload_done(self, title: str, destination: str, result, item: dict | None = None) -> None:
        ok, message = result
        if item is not None:
            self._set_cloud_state(
                item,
                "uploaded" if ok else "failed",
                f"Upload to {destination} " + ("finished" if ok else f"failed: {message}"),
            )
        if ok:
            self._m.log.emit(f"Uploaded {title!r} to {destination}.")
        else:
            self._m.log.emit(f"Cloud upload failed for {title!r}: {message}")
            self._m.notify.emit("Cloud upload failed", f"{title}: {message}", False)

    def _start_post_download_command(self, item: dict) -> bool:
        """Start the command in the background. False when there is nothing to run, so the caller goes on."""
        """M27.2: run the user-configured post-download command (if any)
        on a completed file. Called only from the success branch of
        _complete_download, only for non-private items. Runs in the
        background so a long-running command can't freeze the GUI."""
        provider = self._m.post_download_command_provider
        if provider is None:
            return False
        try:
            command = (provider() or "").strip()
        except Exception as e:  # noqa: BLE001
            self._m.log.emit(f"Post-download command provider failed: {e}")
            return False
        if not command:
            return False
        file_path = item.get("file_path")
        if not file_path:
            return False
        title = item.get("title", "")
        self._m.log.emit(f"Running post-download command for {title!r}")
        from core.utils import run_post_download_command

        run_in_background(
            run_post_download_command,
            command,
            file_path,
            60.0,
            on_done=lambda result, t=title, it=item: self._on_post_download_command_done(t, result, it),
            pool=heavy_pool,
            scheduler=self._m.scheduler,  # the log line is written on the event thread, like the rest
        )
        return True

    def _on_post_download_command_done(self, title: str, result, item: dict | None = None) -> None:
        ok, message = result
        if ok:
            self._m.log.emit(f"Post-download command completed for {title!r}.")
        else:
            self._m.log.emit(f"Post-download command failed for {title!r}: {message}")
        if item is not None:
            self._maybe_upload_to_cloud(item)
