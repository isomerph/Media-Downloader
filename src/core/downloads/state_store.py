"""Saving and restoring the queue between runs, plus the history snapshot used for duplicate checks (split out of QueueManager)."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

from core.base import (
    clear_queue_state,
    load_queue_state,
    save_queue_state,
)

DROP_REASONS = {
    "private": "private download (private items are never saved to disk)",
    "no_url": "no link was saved for it",
    "malformed": "the saved entry was damaged",
    "error": "the saved entry could not be read",
    "status": "it had already finished or failed",
}


@dataclass
class RestoreReport:
    """What the last restore did: what came back, what was dropped and why, and warnings about restored items."""

    restored: list[str] = field(default_factory=list)
    dropped: list[tuple[str, str]] = field(default_factory=list)  # (title or link, reason code)
    warnings: list[str] = field(default_factory=list)
    private_dropped_earlier: int = 0  # dropped when the file was written, so only a count is known

    def __bool__(self) -> bool:
        return bool(self.restored or self.dropped or self.warnings or self.private_dropped_earlier)

    def lines(self) -> list[str]:
        """Plain-text summary for a dialog or a log; empty when there is nothing to say."""
        out: list[str] = []
        for title, reason in self.dropped:
            out.append(f"Not restored: {title or 'an item'} - {DROP_REASONS.get(reason, reason)}")
        if self.private_dropped_earlier:
            out.append(f"Not restored: {self.private_dropped_earlier} private download(s) - {DROP_REASONS['private']}")
        out.extend(self.warnings)
        return out


class StateStore:
    """Saving and restoring the queue between runs, plus the history snapshot used for duplicate checks (split out of QueueManager)."""

    def __init__(self, manager):
        self._m = manager
        self.last_report = RestoreReport()

    def _history_snapshot(self) -> list:
        """History for the duplicate check, reloaded at most every ``history_cache_seconds``:
        adding a thousand links must not read the database a thousand times."""
        provider = self._m.history_provider
        if provider is None:
            return []
        now = time.monotonic()
        cached = self._m._history_cache
        if cached is not None and cached[0] is provider and now - cached[1] < self._m.history_cache_seconds:
            return cached[2]
        try:
            history = list(provider())
        except Exception:  # noqa: BLE001
            history = []
        self._m._history_cache = (provider, now, history)
        return history

    def save_state(self) -> bool:
        """Write the queue file; False when it could not be written."""
        return bool(save_queue_state(self._m.queue_items, list(self._m.pending_ids)))

    @staticmethod
    def load_saved_state() -> dict | None:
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

    def restore_state(self, state: dict, on_item_restored=None) -> tuple[int, int]:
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
        report = RestoreReport(private_dropped_earlier=skipped)
        self.last_report = report
        for item_id in ordered_ids:
            saved = items[item_id]
            # R7: this check runs *before* the try/except below because
            # an empty URL isn't an exception to recover from - it's the
            # signal that the entry can't be restored and should be
            # counted, not enqueued.
            if not isinstance(saved, dict):
                skipped += 1
                report.dropped.append(("", "malformed"))
                continue
            if saved.get("private") or not saved.get("url"):
                skipped += 1
                report.dropped.append(
                    (
                        "" if saved.get("private") else str(saved.get("title") or ""),
                        "private" if saved.get("private") else "no_url",
                    )
                )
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
                    new_id = self._m.enqueue(
                        saved["url"],
                        options,
                        saved.get("title", saved["url"]),
                        saved.get("folder"),
                        group_id=saved.get("group_id"),
                        group_title=saved.get("group_title") or None,
                        priority=saved.get("priority"),
                        video_id=saved.get("video_id"),
                        download_settings=saved.get("download_settings"),
                        retry_policy=saved.get("retry_policy"),
                        reserved_folder=saved_reserved_folder,
                        reserved_title=saved_reserved_title,
                        estimated_size_bytes=saved.get("estimated_size_bytes"),
                        queue=saved.get("queue"),
                        auto_start=False,
                    )
                    if saved_reserved_folder and saved_reserved_title:
                        self._m.add_reservation(saved_reserved_folder, saved_reserved_title)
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
                        item = self._m.queue_items.get(new_id)
                        if item is not None:
                            try:
                                self._m.pending_ids.remove(new_id)
                            except ValueError:
                                pass
                            item["status"] = "Paused"
                            item.pop("_status_text_override", None)
                            self._m.item_changed.emit(new_id)
                    elif saved["status"] == "Verifying":
                        # M12: a Verifying item was interrupted after its
                        # bytes landed. Restore it as Queued so it
                        # re-enters the normal pipeline; yt-dlp sees the
                        # output file already on disk and skips straight
                        # to verification.
                        item = self._m.queue_items.get(new_id)
                        if item is not None:
                            item["status"] = "Queued"
                            item.pop("_status_text_override", None)
                            self._m.item_changed.emit(new_id)
                    restored += 1
                    report.restored.append(str(saved.get("title") or saved["url"]))
                    folder = saved.get("folder")
                    if folder and not Path(str(folder)).exists() and not Path(str(folder)).parent.exists():
                        report.warnings.append(
                            f"Restored, but its folder is missing: {saved.get('title') or saved['url']} -> {folder}"
                        )
                else:
                    report.dropped.append((str(saved.get("title") or saved["url"]), "status"))
            except (KeyError, TypeError) as e:
                report.dropped.append((str(saved.get("title") or saved.get("url") or ""), "error"))
                # persistence.load_queue_state() already normalizes every
                # entry before this runs, so this should be unreachable in
                # practice - but restore_state can also be called directly
                # (tests, or a future caller) with a hand-built dict, and
                # one malformed entry shouldn't take the rest of a restore
                # down with it the way an uncaught KeyError would.
                self._m.log.emit(f"Skipped a queue-state entry that couldn't be restored: {e}")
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
            self._m._try_start_next()

        if skipped:
            # Plain-text log line to match the other log.emit() calls in
            # this file (the tr() calls are reserved for the user-facing
            # notification signals main.py wires up to dialogs).
            self._m.log.emit(f"{skipped} private download(s) were not restored (private items aren't saved to disk).")
        return restored, skipped
