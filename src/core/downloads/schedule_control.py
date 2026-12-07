"""Scheduled start: the time window, the wake-up timer and re-arming it (split out of QueueManager)."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from core.base import (
    tr,
)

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


def _parse_schedule(raw: str) -> tuple[tuple[int, int] | None, set[int] | None, str]:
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
                       weekdays: set[int] | None,
                       after: datetime | None = None) -> datetime:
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


class ScheduleControl:
    """Scheduled start: the time window, the wake-up timer and re-arming it (split out of QueueManager)."""

    def __init__(self, manager):
        self._m = manager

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
        if new_value == self._m.scheduled_start:
            # Same value: keep the existing target. Notably, this is
            # what keeps a fired schedule ("now >= target") from
            # re-arming every time the widget re-emits the same text.
            self._refresh_schedule_timer()
            self._m._try_start_next()
            return

        self._m.scheduled_start = new_value
        parsed_time, parsed_weekdays, _normalized = _parse_schedule(new_value)
        if parsed_time is not None:
            self._m._schedule_time = parsed_time
            self._m._schedule_weekdays = parsed_weekdays
            self._m._schedule_target = _compute_next_fire(
                *parsed_time, parsed_weekdays,
            )
        else:
            # Blank or invalid. _is_within_schedule() handles both
            # (allow for blank, block for invalid); the pin itself must
            # not survive a change to a non-scheduled value, or a later
            # call that goes back to a valid value without recomputing
            # (impossible in practice, but cheap to guarantee) would
            # compare against a stale target.
            self._m._schedule_time = None
            self._m._schedule_weekdays = None
            self._m._schedule_target = None

        self._refresh_schedule_timer()
        self._m._try_start_next()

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
                        and self._m._schedule_weekdays is not None
                        and self._m._schedule_time is not None):
                    hh, mm = self._m._schedule_time
                    self._m._schedule_target = _compute_next_fire(hh, mm, self._m._schedule_weekdays)
                else:
                    self._m._schedule_target = restored
        # Even on the empty-input or malformed-input paths, run the
        # scheduler once: whichever pin is in effect (fresh or
        # restored), it should be evaluated against any already-queued
        # work. No-op if pending_ids is empty.
        self._refresh_schedule_timer()
        self._m._try_start_next()

    def get_schedule_target_iso(self) -> str:
        """The pinned schedule target as an ISO-8601 string, or "" when
        no schedule is armed. Exposed for persistence - see
        main._current_settings_dict and persistence.validate_settings's
        "scheduled_start_at" field."""
        if self._m._schedule_target is None:
            return ""
        return self._m._schedule_target.isoformat()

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
        raw = (self._m.scheduled_start or "").strip()
        if not raw:
            # No schedule configured: always allowed.
            self._m._last_invalid_schedule = None
            return True
        if _parse_schedule(raw)[0] is None:
            self._report_invalid_schedule(raw)
            return False
        if self._m._schedule_target is None:
            # A valid HH:MM was set but no pin exists: this can only
            # happen if something bypassed set_scheduled_start (direct
            # attribute write, or a caller that forgot to go through
            # restore_schedule_target). Defaulting to allowed is the
            # safe choice - a missing pin can't be "the schedule the
            # user wanted", and blocking would leave them stuck with a
            # queue that never starts and no visible reason why.
            return True
        return datetime.now() >= self._m._schedule_target

    def _report_invalid_schedule(self, raw: str) -> None:
        """Logs a malformed scheduled-start value once per distinct bad
        string, so a per-keystroke set_scheduled_start doesn't spam the
        log. The user-facing notification is emitted from
        _try_start_next only when the bad value is actually holding
        queued work back - see _last_invalid_schedule_notified."""
        if self._m._last_invalid_schedule == raw:
            return
        self._m._last_invalid_schedule = raw
        self._m.log.emit(
            f"Scheduled start time {raw!r} is not valid; holding the "
            "queue until it is corrected or cleared. Use HH:MM, or "
            "HH:MM followed by daily / weekdays / weekend / a "
            "comma-separated day list (e.g. \"22:00 daily\")."
        )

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
        should_run = bool(self._m.pending_ids) or bool(self._m.scheduled_start)
        if should_run and not self._m._schedule_timer.isActive():
            self._m._schedule_timer.start()
        elif not should_run and self._m._schedule_timer.isActive():
            self._m._schedule_timer.stop()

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
        if not self._m._wake_timer.isActive():
            self._m._wake_timer.start()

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

        Only re-arms when `now >= self._m._schedule_target`, i.e. the
        current pin has already fired. Before that the pin is either
        still upcoming (blocked) or freshly set (nothing to re-arm
        yet)."""
        if self._m._schedule_weekdays is None:
            return  # one-shot or no schedule
        if self._m._schedule_time is None or self._m._schedule_target is None:
            return
        if datetime.now() < self._m._schedule_target:
            return  # fire hasn't happened yet
        if self._m.pending_ids or self._m.active_count > 0:
            return  # current fire still processing
        if any(it.get("status") == "Verifying" for it in self._m.queue_items.values()):
            return
        hh, mm = self._m._schedule_time
        next_fire = _compute_next_fire(hh, mm, self._m._schedule_weekdays)
        if next_fire > self._m._schedule_target:
            self._m._schedule_target = next_fire
            self._m.log.emit(
                f"Recurring schedule re-armed for "
                f"{next_fire.strftime('%Y-%m-%d %H:%M')}"
            )
            self._m.notify.emit(
                tr("Schedule Re-armed", "QueueManager"),
                tr(
                    "The next scheduled download start is {when}.",
                    "QueueManager",
                ).format(when=next_fire.strftime("%Y-%m-%d %H:%M")),
                True,
            )
