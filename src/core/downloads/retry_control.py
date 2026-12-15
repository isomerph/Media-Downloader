"""Automatic retries: policy, backoff delay and the retry timers (split out of QueueManager)."""

from __future__ import annotations

from core.base import (
    RETRY_BACKOFF_BASE_SECONDS,
    RETRY_CATEGORY_KEYS,
    OneShotTimer,
)
from core.utils import categorize_error


class RetryControl:
    """Automatic retries: policy, backoff delay and the retry timers (split out of QueueManager)."""

    def __init__(self, manager):
        self._m = manager

    def has_pending_retry(self, item_id: str) -> bool:
        """True when an auto-retry timer is armed for this item.

        Public so queue_widget can offer a "Cancel Retry" menu action
        on a Failed row that would otherwise be retried automatically."""
        return item_id in self._m._retry_timers

    def _schedule_retry(self, item_id: str, delay_seconds: float) -> None:
        self._cancel_retry_timer(item_id)
        timer = OneShotTimer(
            max(0.001, float(delay_seconds)),
            lambda iid=item_id: self._auto_retry_item(iid),  # type: ignore[misc]
            self._m.scheduler,
        )
        self._m._retry_timers[item_id] = timer
        timer.start()

    def _cancel_retry_timer(self, item_id: str) -> None:
        timer = self._m._retry_timers.pop(item_id, None)
        if timer is not None:
            timer.stop()

    def set_max_retries(self, value: int) -> None:
        try:
            value = max(0, min(10, int(value)))
        except (TypeError, ValueError):
            value = 3
        self._m.max_retries = value
        self._m.retry_policy["max_retries"] = value

    def set_retry_policy(self, policy: dict) -> None:
        self._m.retry_policy = dict(self._m.retry_policy, **(policy or {}))
        try:
            self._m.max_retries = max(0, min(10, int(self._m.retry_policy.get("max_retries", 3))))
        except (TypeError, ValueError):
            self._m.max_retries = 3
        self._m.retry_policy["max_retries"] = self._m.max_retries

    def _auto_retry_item(self, item_id: str) -> None:
        # M9: pop this item's timer from the registry first. The timer
        # has just fired (single-shot) and we are its only consumer.
        # Removing it here keeps the registry from growing across many
        # retries, and means a subsequent cancel_item / remove_item on
        # the same id doesn't try to stop an already-fired timer.
        timer = self._m._retry_timers.pop(item_id, None)
        if timer is not None:
            timer.deleteLater()

        item = self._m.queue_items.get(item_id)
        if not item or item["status"] != "Failed":
            return
        policy = item.get("retry_policy") or self._m.retry_policy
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
        if attempt > int(policy.get("max_retries", self._m.max_retries)):
            return
        self._m.retry_item(item_id, is_auto=True)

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
        delay = max(1.0, delay)
        if policy.get("retry_exponential"):
            # Doubles each attempt (5, 10, 20, 40 ...). The exponent is capped so a huge attempt number cannot overflow.
            delay *= 2 ** min(max(0, attempt - 1), 20)
        return min(delay, 3600.0)
