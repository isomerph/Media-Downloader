"""
Unit tests for QueueManager.restore_state's skip logic (R7) - the code
path that decides which entries in a loaded state dict actually become
queue items, and reports the ones that can't be.

QueueManager.__init__ creates QTimers, which require a QApplication;
the offscreen platform plugin keeps this headless. The tests stub out
_start_worker on each instance so that enqueue()'s auto-start path
doesn't try to open a real network connection to the fake URLs used
here.
"""
import tempfile
import os
import sys
import unittest
import threading
from pathlib import Path

# Ensure a QApplication exists before any QueueManager is constructed.
# QT_QPA_PLATFORM=offscreen makes this work in headless CI without a
# real display. setdefault so an outer environment can override it.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from PySide6.QtWidgets import QApplication  # noqa: E402

_app = QApplication.instance() or QApplication([])

from queue_manager import QueueManager  # noqa: E402

import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

# ...existing imports...

import queue_manager  # noqa: E402
from utils import categorize_error  # noqa: E402

class _FakeClock:
    """Stand-in for the `datetime` class in queue_manager so tests can
    pin "now" to a fixed instant. Only `now()` and `fromisoformat()`
    need to behave differently from the real class; everything else
    (including `timedelta` arithmetic, which is a separate class)
    falls through to the real datetime via inheritance.

    Tests set `_FakeClock._now` to the desired instant before calling
    set_scheduled_start / _is_within_schedule, and advance it to assert
    how the pin behaves across time."""

    _now = datetime(2026, 1, 1, 9, 0, 0)

    @classmethod
    def now(cls, tz=None):
        return cls._now

    @classmethod
    def fromisoformat(cls, text):
        return datetime.fromisoformat(text)


class ScheduleTargetTests(unittest.TestCase):
    """R1: the schedule must be pinned to an absolute datetime, so a
    value set in the morning doesn't unblock the queue until the
    evening."""

    def setUp(self):
        self._mgr = QueueManager()
        # _try_start_next → _start_worker would open a real network
        # connection for the fake URLs used here; scheduling logic is
        # what's under test, not the worker.
        self._mgr._start_worker = lambda item_id: None  # type: ignore[method-assign]
        self._patch = patch.object(queue_manager, "datetime", _FakeClock)
        self._patch.start()

    def tearDown(self):
        self._patch.stop()

    def test_22_00_set_at_09_00_is_blocked_until_22_00(self):
        _FakeClock._now = datetime(2026, 1, 1, 9, 0, 0)
        self._mgr.set_scheduled_start("22:00")
        # Pin is tonight at 22:00, not "12 hours ago or later".
        self.assertEqual(self._mgr._schedule_target, datetime(2026, 1, 1, 22, 0, 0))
        self.assertFalse(self._mgr._is_within_schedule())

        # Still blocked at 15:00, 21:59, and one second before 22:00.
        for t in (datetime(2026, 1, 1, 15, 0, 0),
                  datetime(2026, 1, 1, 21, 59, 59)):
            _FakeClock._now = t
            self.assertFalse(self._mgr._is_within_schedule(), msg=str(t))

        # Allowed exactly at 22:00.
        _FakeClock._now = datetime(2026, 1, 1, 22, 0, 0)
        self.assertTrue(self._mgr._is_within_schedule())

        # And stays allowed afterwards (one-shot semantics: the target
        # does not re-arm for tomorrow).
        _FakeClock._now = datetime(2026, 1, 2, 3, 0, 0)
        self.assertTrue(self._mgr._is_within_schedule())

    def test_22_00_set_at_23_00_targets_tomorrow(self):
        """A value whose time-of-day has already passed today must
        target tomorrow, not "today, which already passed" - otherwise
        the pin would be satisfied immediately and the queue would run
        the moment it was set."""
        _FakeClock._now = datetime(2026, 1, 1, 23, 0, 0)
        self._mgr.set_scheduled_start("22:00")
        self.assertEqual(self._mgr._schedule_target, datetime(2026, 1, 2, 22, 0, 0))
        self.assertFalse(self._mgr._is_within_schedule())

        _FakeClock._now = datetime(2026, 1, 2, 21, 59, 0)
        self.assertFalse(self._mgr._is_within_schedule())
        _FakeClock._now = datetime(2026, 1, 2, 22, 0, 0)
        self.assertTrue(self._mgr._is_within_schedule())

    def test_08_00_set_in_afternoon_is_blocked_until_tomorrow(self):
        """The old 12-hour lookback allowed this; the pin must not."""
        _FakeClock._now = datetime(2026, 1, 1, 14, 0, 0)
        self._mgr.set_scheduled_start("08:00")
        self.assertEqual(self._mgr._schedule_target, datetime(2026, 1, 2, 8, 0, 0))
        self.assertFalse(self._mgr._is_within_schedule())

        _FakeClock._now = datetime(2026, 1, 1, 20, 0, 0)
        self.assertFalse(self._mgr._is_within_schedule())

        _FakeClock._now = datetime(2026, 1, 2, 8, 0, 0)
        self.assertTrue(self._mgr._is_within_schedule())

    def test_blank_clears_the_pin_and_allows(self):
        _FakeClock._now = datetime(2026, 1, 1, 9, 0, 0)
        self._mgr.set_scheduled_start("22:00")
        self.assertFalse(self._mgr._is_within_schedule())

        self._mgr.set_scheduled_start("")
        self.assertIsNone(self._mgr._schedule_target)
        self.assertTrue(self._mgr._is_within_schedule())

    def test_invalid_still_fails_closed(self):
        _FakeClock._now = datetime(2026, 1, 1, 9, 0, 0)
        self._mgr.set_scheduled_start("22:")
        self.assertIsNone(self._mgr._schedule_target)
        self.assertFalse(self._mgr._is_within_schedule())

    def test_same_value_does_not_recompute_the_pin(self):
        """A setText("22:00") fired at 23:00 - e.g. from a settings
        reload - must not push an already-fired schedule forward to
        tomorrow."""
        _FakeClock._now = datetime(2026, 1, 1, 9, 0, 0)
        self._mgr.set_scheduled_start("22:00")
        target = self._mgr._schedule_target
        self.assertEqual(target, datetime(2026, 1, 1, 22, 0, 0))

        _FakeClock._now = datetime(2026, 1, 1, 23, 0, 0)
        self._mgr.set_scheduled_start("22:00")
        self.assertEqual(self._mgr._schedule_target, target)

    def test_restore_schedule_target_honors_a_past_pin(self):
        """Simulates an overnight restart: the queue was armed last
        evening, was closed at 21:00, and the app reopens at 02:00. The
        pin saved from the previous session is in the past, so the
        schedule is treated as fired and the queue runs."""
        _FakeClock._now = datetime(2026, 1, 2, 2, 0, 0)
        # setText during startup: fresh pin would be tonight at 22:00.
        self._mgr.set_scheduled_start("22:00")
        self.assertEqual(self._mgr._schedule_target, datetime(2026, 1, 2, 22, 0, 0))
        self.assertFalse(self._mgr._is_within_schedule())

        # restore_schedule_target then overrides with the saved pin.
        self._mgr.restore_schedule_target("2026-01-01T22:00:00")
        self.assertEqual(self._mgr._schedule_target, datetime(2026, 1, 1, 22, 0, 0))
        self.assertTrue(self._mgr._is_within_schedule())

    def test_restore_schedule_target_ignores_malformed_value(self):
        _FakeClock._now = datetime(2026, 1, 1, 9, 0, 0)
        self._mgr.set_scheduled_start("22:00")
        fresh = self._mgr._schedule_target
        self._mgr.restore_schedule_target("not-a-datetime")
        self.assertEqual(self._mgr._schedule_target, fresh)

    def test_get_schedule_target_iso_round_trips(self):
        _FakeClock._now = datetime(2026, 1, 1, 9, 0, 0)
        self._mgr.set_scheduled_start("22:00")
        iso = self._mgr.get_schedule_target_iso()
        self.assertEqual(iso, "2026-01-01T22:00:00")

        # The other direction: a fresh manager restoring that string
        # ends up with the same pin.
        other = QueueManager()
        other._start_worker = lambda item_id: None  # type: ignore[method-assign]
        other.set_scheduled_start("22:00")
        other.restore_schedule_target(iso)
        self.assertEqual(other._schedule_target, self._mgr._schedule_target)

    def test_get_schedule_target_iso_empty_when_unarmed(self):
        self.assertEqual(self._mgr.get_schedule_target_iso(), "")
        _FakeClock._now = datetime(2026, 1, 1, 9, 0, 0)
        self._mgr.set_scheduled_start("22:")
        self.assertEqual(self._mgr.get_schedule_target_iso(), "")

class RestoreStateTests(unittest.TestCase):
    """R7: restore_state must (a) return a skipped count alongside the
    restored count and (b) refuse to enqueue any entry that has no URL
    or is marked private, even if a caller hands it an un-migrated
    state dict."""

    def _make_manager(self) -> QueueManager:
        mgr = QueueManager()
        # enqueue() calls _try_start_next() when auto_start is True
        # (the default). In production that eventually calls
        # _start_worker() and spins up a DownloadWorker on a real
        # thread pool against a real URL. In tests the URLs are fake,
        # so stub the worker start out entirely - the restore logic is
        # what's under test, not scheduling.
        mgr._start_worker = lambda item_id: None  # type: ignore[method-assign]
        return mgr

    def test_restore_state_returns_restored_and_skipped_counts(self):
        mgr = self._make_manager()
        state = {
            "items": {
                "ok": {
                    "url": "https://ok.test/v", "options": {"format": "best"},
                    "title": "OK", "status": "Queued",
                },
            },
            "pending_ids": ["ok"],
            "skipped_private": 3,
        }
        restored, skipped = mgr.restore_state(state)
        self.assertEqual(restored, 1)
        # The count carried over from persistence.migrate_queue_state
        # (via state["skipped_private"]) is preserved in the return.
        self.assertEqual(skipped, 3)

    def test_restore_state_skips_empty_url_and_private_entries(self):
        """Defensive: a hand-built state dict that bypasses
        persistence.migrate_queue_state can't trick the restore loop
        into enqueueing an empty URL or restoring a private entry as a
        public download."""
        mgr = self._make_manager()
        state = {
            "items": {
                "empty": {"url": "", "options": {}, "title": "", "status": "Queued"},
                "private": {
                    "url": "https://x.test/v", "options": {},
                    "title": "X", "status": "Queued", "private": True,
                },
                "ok": {
                    "url": "https://ok.test/v", "options": {"format": "best"},
                    "title": "OK", "status": "Queued",
                },
            },
            "pending_ids": ["empty", "private", "ok"],
        }
        restored, skipped = mgr.restore_state(state)
        self.assertEqual(restored, 1)
        self.assertEqual(skipped, 2)

        # Only the OK item landed in the queue, with its URL intact and
        # private set to False (the default for a public item).
        self.assertEqual(len(mgr.queue_items), 1)
        only = next(iter(mgr.queue_items.values()))
        self.assertEqual(only["url"], "https://ok.test/v")
        self.assertFalse(only["private"])

    def test_restore_state_returns_zero_skipped_for_clean_state(self):
        mgr = self._make_manager()
        state = {
            "items": {
                "a": {"url": "https://a.test/v", "options": {}, "title": "A", "status": "Queued"},
                "b": {"url": "https://b.test/v", "options": {}, "title": "B", "status": "Paused"},
            },
            "pending_ids": ["a", "b"],
        }
        restored, skipped = mgr.restore_state(state)
        self.assertEqual(restored, 2)
        self.assertEqual(skipped, 0)

class RestoreStateDefersStartTests(unittest.TestCase):
    """Regression: restored items must have their session options
    applied BEFORE the worker is created. Before the fix, enqueue
    auto-started the worker inside the loop, and DownloadWorker's
    dict(options) snapshot missed the proxy/cookies that
    on_item_restored installs on the very next line.

    N4: this test used to be module-level (and `self`-typed), so it
    was collected by nothing and never ran."""

    def _make_manager(self):
        mgr = QueueManager()
        mgr._start_worker = lambda item_id: None
        return mgr

    def test_restore_state_defers_start_until_after_session_options(self):
        mgr = self._make_manager()
        started = []
        mgr._start_worker = lambda item_id: started.append(item_id)
        seen_options_at_start = {}

        def on_restored(item_id):
            # The item must still be queued at callback time - if the
            # worker had already started, _start_worker would have
            # appended first.
            self.assertNotIn(item_id, started)
            mgr.apply_session_options(
                item_id, {"proxy": "http://user:pw@proxy.test"},
            )

        def capture_start(item_id):
            seen_options_at_start[item_id] = dict(mgr.queue_items[item_id]["options"])
            started.append(item_id)

        mgr._start_worker = capture_start
        state = {
            "items": {
                "a": {"url": "https://a.test/v", "options": {"format": "best"},
                      "title": "A", "status": "Queued"},
            },
            "pending_ids": ["a"],
        }
        restored, _ = mgr.restore_state(state, on_item_restored=on_restored)
        self.assertEqual(restored, 1)
        # The worker must have been started exactly once, with the
        # proxy already present in the options it will actually use.
        self.assertEqual(len(started), 1)
        self.assertEqual(
            seen_options_at_start[started[0]].get("proxy"),
            "http://user:pw@proxy.test",
        )

class LowDiskRetryTests(unittest.TestCase):
    """Regression: a low-disk deferred item must be retried by the
    periodic scheduler, without any other event having to fire
    _try_start_next first. Before this, the scheduler only ran while
    scheduled_start was set, so a queue with no schedule and one
    deferred item could sit indefinitely."""

    def test_pending_work_arms_the_scheduler(self):
        mgr = QueueManager()
        mgr.max_concurrent = 0
        self.assertFalse(mgr._schedule_timer.isActive())
        item_id = mgr.enqueue("https://x.test/v", {}, "Example", auto_start=False)
        self.assertTrue(mgr._schedule_timer.isActive())
        mgr.remove_item(item_id)
        self.assertFalse(mgr._schedule_timer.isActive())

    def test_armed_schedule_alone_keeps_the_scheduler_running(self):
        mgr = QueueManager()
        mgr.set_scheduled_start("22:00")
        self.assertTrue(mgr._schedule_timer.isActive())
        mgr.set_scheduled_start("")
        self.assertFalse(mgr._schedule_timer.isActive())

    def test_low_disk_item_starts_after_disk_frees_up(self):
        """Full end-to-end: enqueue under low disk, confirm the item is
        deferred and the timer is armed, free the disk, call the
        scheduler once, confirm the item starts."""
        mgr = QueueManager()
        mgr.max_concurrent = 1

        # Simulate a full disk for the first tick.
        with patch.object(mgr, "_free_disk_bytes", return_value=0):
            item_id = mgr.enqueue("https://x.test/v", {}, "Example")

        # The item is deferred, not started.
        self.assertIn(item_id, mgr.pending_ids)
        self.assertEqual(mgr.queue_items[item_id]["status"], "Queued")
        # And the scheduler is armed so it will be retried.
        self.assertTrue(mgr._schedule_timer.isActive())

        # Disk has space now; the next _try_start_next call picks it up.
        with patch.object(mgr, "_free_disk_bytes", return_value=10 ** 12), \
             patch.object(mgr, "_start_worker"):  # don't actually download
            mgr._try_start_next()

        self.assertNotIn(item_id, mgr.pending_ids)
        self.assertEqual(mgr.queue_items[item_id]["status"], "Downloading")

class VerificationAbortTests(unittest.TestCase):
    """Phase 6.2: cancel and pause during verification must kill the
    ffmpeg decode and move the item to the right terminal state.

    The verification pass runs on the helper thread pool with an
    optional abort threading.Event. Setting that event makes
    media_tools.verify_media_file terminate the running ffmpeg within
    ~250 ms. These tests exercise the QueueManager wiring: cancel_item,
    pause_item, and remove_item must set the event when the item's
    status is "Verifying", and _on_verified must route the resulting
    `aborted` result to the correct terminal state."""

    def _setup_verifying_item(self):
        """Build a manager with one item in the "Verifying" state,
        a registered abort event, and no worker. Clears the item from
        pending_ids because in real life a Verifying item is already
        out of the pending list."""
        manager = QueueManager()
        manager.max_concurrent = 0
        item_id = manager.enqueue("https://example.test/v", {}, "Example", ".")
        item = manager.queue_items[item_id]
        item["status"] = "Verifying"
        item["verification_status"] = "running"
        manager.active_count = 0
        # A Verifying item has already been pulled off pending_ids by
        # _try_start_next; keep the state consistent with production.
        if item_id in manager.pending_ids:
            manager.pending_ids.remove(item_id)
        abort = threading.Event()
        manager._verification_aborts[item_id] = abort
        return manager, item_id, abort

    def test_cancel_during_verification_sets_abort_event(self):
        manager, item_id, abort = self._setup_verifying_item()
        manager.cancel_item(item_id)
        self.assertTrue(abort.is_set())
        self.assertEqual(
            manager.queue_items[item_id].get("_verification_action"), "cancel",
        )

    def test_pause_during_verification_sets_abort_event(self):
        manager, item_id, abort = self._setup_verifying_item()
        manager.pause_item(item_id)
        self.assertTrue(abort.is_set())
        self.assertEqual(
            manager.queue_items[item_id].get("_verification_action"), "pause",
        )

    def test_remove_during_verification_defers_and_sets_abort(self):
        manager, item_id, abort = self._setup_verifying_item()
        snapshot = manager.remove_item(item_id)
        self.assertIsNotNone(snapshot)
        self.assertTrue(abort.is_set())
        self.assertTrue(manager.queue_items[item_id].get("_pending_removal"))

    def test_on_verified_cancel_marks_completed_with_unavailable_status(self):
        manager, item_id, _abort = self._setup_verifying_item()
        item = manager.queue_items[item_id]
        item["_verification_action"] = "cancel"
        with patch("persistence.update_stats"):
            manager._on_verified(
                item_id, 5.0,
                {"available": True, "ok": False, "aborted": True,
                 "error": "canceled"},
            )
        self.assertEqual(item["status"], "Done")
        self.assertEqual(item["verification_status"], "unavailable")
        self.assertNotIn(item_id, manager._verification_aborts)

    def test_on_verified_pause_marks_paused_and_allows_resume(self):
        manager, item_id, _abort = self._setup_verifying_item()
        item = manager.queue_items[item_id]
        item["_verification_action"] = "pause"
        with patch("persistence.update_stats"):
            manager._on_verified(
                item_id, 5.0,
                {"available": True, "ok": False, "aborted": True,
                 "error": "paused"},
            )
        self.assertEqual(item["status"], "Paused")
        # _verification_finished must stay unset so resume re-runs
        # verification (see _on_verified's pause branch).
        self.assertFalse(item.get("_verification_finished"))
        self.assertNotIn(item_id, manager._verification_aborts)

    def test_on_verified_removed_item_finishes_deferred_removal(self):
        """The deferred-removal path: remove_item marked the item
        _pending_removal and set the abort; when the abort lands and
        _on_verified runs, the item should be fully removed rather than
        transitioned to a terminal state."""
        manager, item_id, _abort = self._setup_verifying_item()
        manager.remove_item(item_id)
        with patch("persistence.update_stats"):
            manager._on_verified(
                item_id, 5.0,
                {"available": True, "ok": False, "aborted": True,
                 "error": "removed"},
            )
        self.assertNotIn(item_id, manager.queue_items)
        self.assertNotIn(item_id, manager._verification_aborts)

class RestoreStateNonClippedTests(unittest.TestCase):
    """Regression: restore_state must enqueue items that *don't* have a
    clip_range. Before this, the self.enqueue(...) call was accidentally
    nested inside `if clip_range:`, so a plain queued item was never
    re-enqueued and the following on_item_restored(new_id) call raised
    NameError."""

    def test_restores_item_without_clip_range(self):
        mgr = QueueManager()
        mgr.max_concurrent = 0
        mgr._start_worker = lambda item_id: None

        restored_ids = []
        state = {
            "items": {
                "ok": {
                    "url": "https://ok.test/v",
                    "options": {"format": "best"},
                    "title": "OK",
                    "status": "Queued",
                },
            },
            "pending_ids": ["ok"],
        }
        restored, skipped = mgr.restore_state(
            state, on_item_restored=restored_ids.append,
        )
        self.assertEqual(restored, 1)
        self.assertEqual(skipped, 0)
        self.assertEqual(len(restored_ids), 1)
        self.assertEqual(len(mgr.queue_items), 1)

class DownloadSettingsSecretTests(unittest.TestCase):
    """Regression: proxy credentials, cookie file paths, and user-agent
    strings must never appear in the queue-state file or in history
    entries via the download_settings snapshot. The R2 filter
    (_QUEUE_SECRET_OPTION_KEYS) covers item["options"]; download_settings
    carries its own copy under download_settings["panel"], and that's
    what leaked before this fix."""

    def test_scrub_download_settings_removes_credentials(self):
        from persistence import _scrub_download_settings
        settings = {
            "panel": {
                "proxy": "http://user:secretpw@proxy.test:8080",
                "cookiefile": "/home/user/.secrets/cookies.txt",
                "cookie_file": "/home/user/.secrets/cookies.txt",
                "cookiesfrombrowser": ("firefox",),
                "username": "someuser",
                "password": "hunter2",
                "videopassword": "vp-secret",
                "twofactor": "2fa-secret",
                "http_headers": {"Authorization": "Bearer very-secret-token"},
                "user_agent": "Mozilla/5.0 (custom)",
                "cookie_profile_id": "abc123",
                "cookie_source": "Chrome",
                # Fields that must survive.
                "media_type": "video",
                "preferred_quality": "1080p",
                "container": "MKV",
            },
            "folder": "/downloads",
            "quality": "1080p",
        }
        scrubbed = _scrub_download_settings(settings)
        panel = scrubbed["panel"]
        for secret_key in (
            "proxy", "cookiefile", "cookie_file", "cookiesfrombrowser",
            "username", "password", "videopassword", "twofactor",
            "http_headers", "user_agent", "cookie_profile_id", "cookie_source",
        ):
            self.assertNotIn(secret_key, panel, secret_key)
        # Non-secret fields pass through.
        self.assertEqual(panel["media_type"], "video")
        self.assertEqual(panel["preferred_quality"], "1080p")
        self.assertEqual(panel["container"], "MKV")
        self.assertEqual(scrubbed["folder"], "/downloads")
        self.assertEqual(scrubbed["quality"], "1080p")

    def test_scrub_download_settings_is_a_noop_for_non_dict(self):
        from persistence import _scrub_download_settings
        self.assertEqual(_scrub_download_settings(None), {})
        self.assertEqual(_scrub_download_settings("nope"), {})
        # Missing panel: other fields still pass through.
        self.assertEqual(
            _scrub_download_settings({"folder": "/x"}), {"folder": "/x"},
        )

    def test_queue_state_file_does_not_contain_download_settings_secrets(self):
        """End-to-end: enqueue an item whose download_settings snapshot
        contains a credential-bearing proxy, save state, read the file
        back as raw text, and confirm no secret leaks through."""
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        import persistence

        with tempfile.TemporaryDirectory() as tmpdir:
            original_path = persistence.QUEUE_STATE_PATH
            persistence.QUEUE_STATE_PATH = Path(tmpdir) / "queue_state.json"
            try:
                manager = QueueManager()
                manager.max_concurrent = 0

                snapshot = {
                    "panel": {
                        "proxy": "http://user:secretpw@proxy.test:8080",
                        "cookie_file": "/home/user/.secrets/cookies.txt",
                        "user_agent": "Mozilla/5.0 (custom)",
                        "cookie_profile_id": "abc123",
                        "media_type": "video",
                    },
                    "folder": "/downloads",
                    "quality": "1080p",
                }
                manager.enqueue(
                    "https://example.test/v", {"format": "best"}, "Example",
                    folder="/downloads",
                    auto_start=False,
                    download_settings=snapshot,
                )
                manager.save_state()

                raw_text = persistence.QUEUE_STATE_PATH.read_text(encoding="utf-8")
                for secret in (
                    "secretpw", "cookies.txt", "abc123",
                    "Mozilla/5.0 (custom)",
                ):
                    self.assertNotIn(
                        secret, raw_text,
                        f"secret {secret!r} leaked into the queue-state file",
                    )
                # Sanity: the file was actually written and parsed.
                parsed = json.loads(raw_text)
                self.assertTrue(parsed["items"])
            finally:
                persistence.QUEUE_STATE_PATH = original_path

class AutoRetryRespectsRetryableTests(unittest.TestCase):
    """Regression: auto-retry must consult categorize_error()'s
    per-error retryable flag, not just the category's checkbox.

    The "http" category alone mixes permanent (400/401/403/404/410/451)
    and transient (408/429/5xx) statuses behind one toggle. Before this
    fix, `_complete_download` and `_auto_retry_item` only checked the
    category, so a 404 could burn every configured retry attempt -
    re-requesting the same URL with backoff, popping a "Download
    Failed" notification on each attempt, and writing a Failed history
    row and failed stat each time. utils._CATEGORY_RULES documents
    ("the queue no longer burns retry attempts on 404/403") - these
    tests are what actually enforce it."""

    def _make_manager_with_failed_item(self, error_message: str,
                                       *, retry_http: bool = True,
                                       max_retries: int = 3,
                                       retry_count: int = 1):
        """Create a manager, put one item into the Failed state with the
        given error message, and return (manager, item_id). Uses the
        queue_manager's own categorize_error via _auto_retry_item's
        re-derivation, so the item's error_category matches what the
        production path would have set."""
        manager = QueueManager()
        manager.max_concurrent = 0
        item_id = manager.enqueue(
            "https://example.test/v", {}, "Example", ".",
            auto_start=False,
        )
        item = manager.queue_items[item_id]
        error_info = categorize_error(error_message)
        item["status"] = "Failed"
        item["error"] = error_message
        item["error_category"] = error_info["category"]
        item["error_title"] = error_info["title"]
        item["retry_count"] = retry_count
        item["retry_policy"] = {
            "max_retries": max_retries,
            "retry_http": retry_http,
            "retry_network": True,
            "retry_timeout": True,
            "retry_extraction": True,
            "retry_fragments": True,
            "retry_postprocessing": False,
        }
        return manager, item_id

    # ------------------------------------------------------------------
    # _auto_retry_item guards
    # ------------------------------------------------------------------

    def test_auto_retry_skips_http_404(self):
        manager, item_id = self._make_manager_with_failed_item(
            "HTTP Error 404: Not Found",
        )
        with patch.object(manager, "retry_item") as retry_item:
            manager._auto_retry_item(item_id)
        retry_item.assert_not_called()

    def test_auto_retry_skips_http_403(self):
        manager, item_id = self._make_manager_with_failed_item(
            "HTTP Error 403: Forbidden",
        )
        with patch.object(manager, "retry_item") as retry_item:
            manager._auto_retry_item(item_id)
        retry_item.assert_not_called()

    def test_auto_retry_skips_http_410(self):
        manager, item_id = self._make_manager_with_failed_item(
            "HTTP Error 410: Gone",
        )
        with patch.object(manager, "retry_item") as retry_item:
            manager._auto_retry_item(item_id)
        retry_item.assert_not_called()

    def test_auto_retry_skips_unsupported_url(self):
        """Non-http categories are non-retryable too; the fixture's
        category is 'unsupported', which no policy key maps to, so this
        is really exercising the second guard (retry_key lookup fails
        first). Kept as a boundary check that the new retryable test
        doesn't accidentally permit a retry for a non-category case."""
        manager, item_id = self._make_manager_with_failed_item(
            "Unsupported URL: https://unsupported.test/",
        )
        with patch.object(manager, "retry_item") as retry_item:
            manager._auto_retry_item(item_id)
        retry_item.assert_not_called()

    # ------------------------------------------------------------------
    # _auto_retry_item permits transient errors
    # ------------------------------------------------------------------

    def test_auto_retry_allows_http_503(self):
        manager, item_id = self._make_manager_with_failed_item(
            "HTTP Error 503: Service Unavailable",
        )
        with patch.object(manager, "retry_item") as retry_item:
            manager._auto_retry_item(item_id)
        retry_item.assert_called_once_with(item_id, is_auto=True)

    def test_auto_retry_allows_http_429(self):
        manager, item_id = self._make_manager_with_failed_item(
            "HTTP Error 429: Too Many Requests",
        )
        with patch.object(manager, "retry_item") as retry_item:
            manager._auto_retry_item(item_id)
        retry_item.assert_called_once_with(item_id, is_auto=True)

    def test_auto_retry_allows_network_error(self):
        manager, item_id = self._make_manager_with_failed_item(
            "Connection reset by peer",
        )
        with patch.object(manager, "retry_item") as retry_item:
            manager._auto_retry_item(item_id)
        retry_item.assert_called_once_with(item_id, is_auto=True)

    # ------------------------------------------------------------------
    # Policy still gates: a disabled category never retries, even for a
    # retryable error.
    # ------------------------------------------------------------------

    def test_disabled_http_category_blocks_a_transient_error(self):
        manager, item_id = self._make_manager_with_failed_item(
            "HTTP Error 503: Service Unavailable",
            retry_http=False,
        )
        with patch.object(manager, "retry_item") as retry_item:
            manager._auto_retry_item(item_id)
        retry_item.assert_not_called()

    def test_max_retries_reached_blocks_a_transient_error(self):
        manager, item_id = self._make_manager_with_failed_item(
            "HTTP Error 503: Service Unavailable",
            max_retries=2,
            retry_count=3,  # already past the cap
        )
        with patch.object(manager, "retry_item") as retry_item:
            manager._auto_retry_item(item_id)
        retry_item.assert_not_called()

    # ------------------------------------------------------------------
    # _complete_download doesn't schedule a retry for a permanent error
    # ------------------------------------------------------------------

    def test_complete_download_does_not_schedule_retry_for_404(self):
        """End-to-end through the failure path: a permanent error must
        not arm a retry timer.

        M9 changed how retries are scheduled - they're now real QTimers
        in manager._retry_timers (so cancel can stop them), not
        QTimer.singleShot calls. Assert on the registry, not on the
        now-unused singleShot interception (which would pass trivially
        because singleShot is never called for any reason)."""
        manager, item_id = self._make_manager_with_failed_item(
            "HTTP Error 404: Not Found",
        )
        item = manager.queue_items[item_id]
        item["status"] = "Downloading"
        manager.active_count = 1
        manager.active_by_domain[item["domain"]] = 1

        with patch("persistence.update_stats"):
            manager._on_finished(item_id, False, item["error"], False, 1.0)

        # No retry was registered for a 404.
        self.assertNotIn(item_id, manager._retry_timers)

    def test_complete_download_schedules_retry_for_503(self):
        """Companion: a transient error must still schedule the retry.
        Without this test, the guard could accidentally over-restrict
        and silently disable auto-retry for everything.

        The retry is registered as a real QTimer in manager._retry_timers
        (M9), not via QTimer.singleShot, so a later Cancel can actually
        stop it. Assert on that registry."""
        manager, item_id = self._make_manager_with_failed_item(
            "HTTP Error 503: Service Unavailable",
        )
        item = manager.queue_items[item_id]
        item["status"] = "Downloading"
        manager.active_count = 1
        manager.active_by_domain[item["domain"]] = 1

        with patch("persistence.update_stats"):
            manager._on_finished(item_id, False, item["error"], False, 1.0)

        self.assertIn(item_id, manager._retry_timers)
        timer = manager._retry_timers[item_id]
        self.assertTrue(timer.isActive())
        self.assertGreater(timer.interval(), 0)
class StatsFailureDoesNotStallQueueTests(unittest.TestCase):
    """Regression: an exception inside update_stats must not prevent
    _try_start_next() from running. Before this fix, a malformed stats
    file made _complete_download raise, skipping the mid-body
    _try_start_next() call and stalling the queue."""

    def test_stats_failure_does_not_stall_queue(self):
        manager = QueueManager()
        manager.max_concurrent = 1
        manager._start_worker = lambda item_id: None  # type: ignore[method-assign]

        first = manager.enqueue(
            "https://a.test/v", {}, "First", ".", auto_start=False,
        )
        second = manager.enqueue(
            "https://b.test/v", {}, "Second", ".", auto_start=False,
        )

        # Simulate "first" as already in flight: it must not remain in
        # pending_ids, or _try_start_next will pick it up again after
        # _on_finished and re-start it (setting status back to
        # "Downloading" and calling _start_worker on the wrong id). In
        # production _try_start_next pops the id before calling
        # _start_worker; the test bypasses that by mutating status
        # directly, so we have to pop it ourselves.
        item = manager.queue_items[first]
        item["status"] = "Downloading"
        manager.active_count = 1
        manager.active_by_domain[item["domain"]] = 1
        if first in manager.pending_ids:
            manager.pending_ids.remove(first)

        started = []
        manager._start_worker = lambda iid: started.append(iid)

        # update_stats raising is now caught by the inner guard in
        # _complete_download's success branch (M11(c)), so _on_finished
        # returns normally. The regression this test guards against is
        # that the queue still moves on to the next item - which the
        # "started == [second]" assertion below checks. The old
        # assertRaises(RuntimeError) reflected the pre-guard behavior,
        # when the exception escaped _on_finished entirely.
        with patch("persistence.update_stats", side_effect=RuntimeError("boom")), \
             patch("persistence.save_queue_state", return_value=True):
            manager._on_finished(first, True, "", False, 1.0)

        self.assertEqual(started, [second])
        self.assertEqual(manager.queue_items[second]["status"], "Downloading")

class DeferredItemWakeTests(unittest.TestCase):
    """M7: a queue item deferred by the per-domain limit or the
    free-disk floor must be retried automatically, without relying on
    another event (a download finishing, a new enqueue, a manual
    pause/resume) to call _try_start_next again.

    Before M7 the deferred item was popped, stashed, and re-appended at
    the tail of pending_ids, and nothing guaranteed a later retry: if
    the condition that caused the deferral cleared with no event to
    fire _try_start_next, the item sat in the queue indefinitely."""

    def setUp(self):
        # Neutralise the disk check so it can't defer items on a
        # machine whose free space happens to be low.
        patcher = patch.object(QueueManager, "_free_disk_bytes", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _make_manager(self, per_domain: int = 1) -> QueueManager:
        manager = QueueManager()
        # Set attributes directly rather than via the public setters -
        # the setters call _try_start_next, which would fire the
        # scheduler before the test has enqueued anything.
        manager.max_concurrent = 5
        manager.max_concurrent_per_domain = per_domain
        # Suppress the worker-thread side of starting an item; the
        # scheduler's bookkeeping (active_count, active_by_domain,
        # status) still runs.
        manager._start_worker = lambda _item_id: None
        return manager

    def test_deferred_item_stays_in_pending_ids(self):
        manager = self._make_manager(per_domain=1)
        first = manager.enqueue("https://a.test/1", {}, "First", ".", auto_start=False)
        second = manager.enqueue("https://a.test/2", {}, "Second", ".", auto_start=False)

        manager._try_start_next()

        self.assertEqual(manager.queue_items[first]["status"], "Downloading")
        self.assertEqual(manager.queue_items[second]["status"], "Queued")
        # The deferred item is still in pending_ids, in its original
        # position - it was not popped and re-appended at the tail.
        self.assertIn(second, manager.pending_ids)
        self.assertNotIn(first, manager.pending_ids)

    def test_wake_timer_is_armed_when_items_are_deferred(self):
        manager = self._make_manager(per_domain=1)
        manager.enqueue("https://a.test/1", {}, "First", ".", auto_start=False)
        manager.enqueue("https://a.test/2", {}, "Second", ".", auto_start=False)

        self.assertFalse(manager._wake_timer.isActive())
        manager._try_start_next()
        self.assertTrue(
            manager._wake_timer.isActive(),
            "leaving an item deferred must arm the wake timer",
        )

    def test_wake_timer_is_not_armed_when_nothing_is_deferred(self):
        # Two different domains, one slot each - both start, nothing
        # is deferred, so the wake timer must not be armed.
        manager = self._make_manager(per_domain=1)
        manager.enqueue("https://a.test/1", {}, "A", ".", auto_start=False)
        manager.enqueue("https://b.test/1", {}, "B", ".", auto_start=False)

        manager._try_start_next()
        self.assertFalse(manager._wake_timer.isActive())

    def test_wake_timer_tick_starts_deferred_item(self):
        """Simulate the wake timer firing after the domain slot frees
        up, without any download having finished (i.e. without
        _on_finished firing _try_start_next)."""
        manager = self._make_manager(per_domain=1)
        first = manager.enqueue("https://a.test/1", {}, "First", ".", auto_start=False)
        second = manager.enqueue("https://a.test/2", {}, "Second", ".", auto_start=False)
        manager._try_start_next()

        self.assertEqual(manager.queue_items[first]["status"], "Downloading")
        self.assertEqual(manager.queue_items[second]["status"], "Queued")

        # Free the domain slot manually; nothing in the app would fire
        # an event to re-run the scheduler at this point.
        manager.active_by_domain.clear()
        manager.active_count = 0

        # Emitting the timer signal is what a real 30 s tick does.
        manager._wake_timer.timeout.emit()

        self.assertEqual(manager.queue_items[second]["status"], "Downloading")
        self.assertNotIn(second, manager.pending_ids)

    def test_deferred_items_keep_relative_fifo_order(self):
        manager = self._make_manager(per_domain=1)
        a1 = manager.enqueue("https://a.test/1", {}, "A1", ".", auto_start=False)
        b1 = manager.enqueue("https://b.test/1", {}, "B1", ".", auto_start=False)
        a2 = manager.enqueue("https://a.test/2", {}, "A2", ".", auto_start=False)
        b2 = manager.enqueue("https://b.test/2", {}, "B2", ".", auto_start=False)

        # a1 and b1 start; a2 and b2 are both deferred.
        manager._try_start_next()

        self.assertEqual(manager.queue_items[a1]["status"], "Downloading")
        self.assertEqual(manager.queue_items[b1]["status"], "Downloading")

        pending = manager.get_pending_order()
        # a2 was enqueued before b2, so it must still come first - the
        # old pop-and-re-append logic could swap them.
        self.assertLess(pending.index(a2), pending.index(b2))

class CancelCoversAllStatesTests(unittest.TestCase):
    """M9: cancel_item must be able to stop every non-terminal state,
    and a cancelled item must not be resurrected by a pending
    auto-retry timer."""

    def setUp(self):
        # Neutralise the disk check so it can't defer items on a
        # machine whose free space happens to be low.
        patcher = patch.object(QueueManager, "_free_disk_bytes", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _manager(self) -> QueueManager:
        manager = QueueManager()
        # max_concurrent = 0 keeps _try_start_next from ever starting
        # anything, so enqueued items stay in a known state.
        manager.max_concurrent = 0
        # Suppress the worker-thread side; bookkeeping still runs.
        manager._start_worker = lambda _item_id: None
        return manager

    def _failed_with_retry(self, manager, delay=60.0):
        """Enqueue an item, mark it Failed, and arm a retry timer."""
        item_id = manager.enqueue(
            "https://example.test/v", {}, "Example", ".", auto_start=False,
        )
        item = manager.queue_items[item_id]
        item["status"] = "Failed"
        item["error"] = "Connection reset by peer"
        item["error_category"] = "network"
        item["retry_count"] = 1
        item["retry_policy"] = {"retry_network": True, "max_retries": 3}
        manager._schedule_retry(item_id, delay)
        return item_id

    def test_cancel_failed_with_retry_pending_removes_item_and_timer(self):
        manager = self._manager()
        item_id = self._failed_with_retry(manager)
        self.assertTrue(manager.has_pending_retry(item_id))
        self.assertIn(item_id, manager.queue_items)

        manager.cancel_item(item_id)

        self.assertNotIn(item_id, manager.queue_items)
        self.assertFalse(manager.has_pending_retry(item_id))

    def test_cancel_paused_removes_item(self):
        manager = self._manager()
        item_id = manager.enqueue(
            "https://example.test/v", {}, "Example", ".", auto_start=False,
        )
        manager.queue_items[item_id]["status"] = "Paused"

        manager.cancel_item(item_id)

        self.assertNotIn(item_id, manager.queue_items)

    def test_cancel_queued_removes_item(self):
        manager = self._manager()
        item_id = manager.enqueue(
            "https://example.test/v", {}, "Example", ".", auto_start=False,
        )
        manager.cancel_item(item_id)
        self.assertNotIn(item_id, manager.queue_items)

    def test_cancel_done_is_a_noop(self):
        manager = self._manager()
        item_id = manager.enqueue(
            "https://example.test/v", {}, "Example", ".", auto_start=False,
        )
        manager.queue_items[item_id]["status"] = "Done"

        manager.cancel_item(item_id)

        self.assertIn(item_id, manager.queue_items)
        self.assertEqual(manager.queue_items[item_id]["status"], "Done")

    def test_remove_item_also_cancels_pending_retry(self):
        """Direct remove_item (e.g. the widget's Remove action) on a
        Failed-with-retry-pending row must also kill the timer."""
        manager = self._manager()
        item_id = self._failed_with_retry(manager)
        self.assertTrue(manager.has_pending_retry(item_id))

        manager.remove_item(item_id)

        self.assertNotIn(item_id, manager.queue_items)
        self.assertFalse(manager.has_pending_retry(item_id))

    def test_auto_retry_firing_pops_registry_entry(self):
        manager = self._manager()
        item_id = self._failed_with_retry(manager)
        self.assertTrue(manager.has_pending_retry(item_id))

        # The timer callback fires _auto_retry_item directly; it must
        # clean up its own registry entry.
        manager._auto_retry_item(item_id)

        self.assertFalse(manager.has_pending_retry(item_id))

    def test_cancel_all_covers_every_non_terminal_state(self):
        manager = self._manager()
        downloading = manager.enqueue("https://a.test/1", {}, "D", ".", auto_start=False)
        verifying = manager.enqueue("https://a.test/2", {}, "V", ".", auto_start=False)
        queued = manager.enqueue("https://a.test/3", {}, "Q", ".", auto_start=False)
        paused = manager.enqueue("https://a.test/4", {}, "P", ".", auto_start=False)
        failed_retry = self._failed_with_retry(manager)
        done = manager.enqueue("https://a.test/6", {}, "Done", ".", auto_start=False)
        canceled = manager.enqueue("https://a.test/7", {}, "X", ".", auto_start=False)

        manager.queue_items[downloading]["status"] = "Downloading"
        manager.queue_items[verifying]["status"] = "Verifying"
        manager.queue_items[queued]["status"] = "Queued"
        manager.queue_items[paused]["status"] = "Paused"
        manager.queue_items[done]["status"] = "Done"
        manager.queue_items[canceled]["status"] = "Canceled"

        manager.cancel_events[downloading] = threading.Event()
        manager._verification_aborts[verifying] = threading.Event()

        active, removed = manager.cancel_all()

        self.assertEqual(active, 2)     # downloading + verifying
        self.assertEqual(removed, 3)    # queued + paused + failed-with-retry
        # Active items are still in queue_items, waiting for their
        # finished / verified signal.
        self.assertIn(downloading, manager.queue_items)
        self.assertIn(verifying, manager.queue_items)
        # Removed items are gone, and the retry timer went with them.
        self.assertNotIn(queued, manager.queue_items)
        self.assertNotIn(paused, manager.queue_items)
        self.assertNotIn(failed_retry, manager.queue_items)
        self.assertFalse(manager.has_pending_retry(failed_retry))
        # Terminal items were not touched.
        self.assertIn(done, manager.queue_items)
        self.assertIn(canceled, manager.queue_items)


class CancelGroupCoversAllStatesTests(unittest.TestCase):
    """M9: GroupTracker.cancel_group must reach Verifying items and
    Failed items whose auto-retry timer is armed, not just Downloading
    and Queued/Paused."""

    def setUp(self):
        patcher = patch.object(QueueManager, "_free_disk_bytes", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_cancel_group_covers_verifying_and_retry_pending(self):
        manager = QueueManager()
        manager.max_concurrent = 0
        manager._start_worker = lambda _i: None

        gid = manager.new_group_id()
        downloading = manager.enqueue(
            "https://a.test/1", {}, "D", ".", group_id=gid, auto_start=False,
        )
        verifying = manager.enqueue(
            "https://a.test/2", {}, "V", ".", group_id=gid, auto_start=False,
        )
        queued = manager.enqueue(
            "https://a.test/3", {}, "Q", ".", group_id=gid, auto_start=False,
        )
        failed = manager.enqueue(
            "https://a.test/4", {}, "F", ".", group_id=gid, auto_start=False,
        )

        manager.queue_items[downloading]["status"] = "Downloading"
        manager.queue_items[verifying]["status"] = "Verifying"
        manager.queue_items[queued]["status"] = "Queued"
        manager.queue_items[failed]["status"] = "Failed"
        manager.cancel_events[downloading] = threading.Event()
        manager._verification_aborts[verifying] = threading.Event()
        manager._schedule_retry(failed, 60.0)

        manager.cancel_group(gid)

        # Downloading / Verifying: signalled to stop, still present
        # (their terminal state arrives via the normal signal path).
        self.assertTrue(manager.cancel_events[downloading].is_set())
        self.assertTrue(manager._verification_aborts[verifying].is_set())
        # Queued and Failed-with-retry-pending: removed outright, and
        # the retry timer went with the Failed one.
        self.assertNotIn(queued, manager.queue_items)
        self.assertNotIn(failed, manager.queue_items)
        self.assertFalse(manager.has_pending_retry(failed))

class TitleReservationFalseCollisionTests(unittest.TestCase):
    def test_unrelated_prefixed_file_does_not_reserve_title(self):
        manager = QueueManager()
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            (folder / "Song.backup.mp4").write_bytes(b"x")
            (folder / "Song.mp4.part").write_bytes(b"x")
            (folder / "Song.notes.txt").write_bytes(b"x")

            outtmpl, reserved = manager.reserve_unique_title(
                folder, "%(title)s.%(ext)s", "Song", avoid_overwrite=True,
            )
            self.assertEqual(outtmpl, "%(title)s.%(ext)s")
            self.assertEqual(reserved, "Song")

    def test_exact_title_still_reserves(self):
        manager = QueueManager()
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            (folder / "Song.mp4").write_bytes(b"x")
            outtmpl, _ = manager.reserve_unique_title(
                folder, "%(title)s.%(ext)s", "Song", avoid_overwrite=True,
            )
            self.assertIn("Song (1)", outtmpl)

# ===========================================================================
# T7 gaps: recent additions that lacked direct test coverage
# ===========================================================================

class LogSafeTests(unittest.TestCase):
    """_log_safe is the redaction helper used by every log line that
    might carry a private item's title or file path."""

    def test_public_item_returns_value_unchanged(self):
        from queue_manager import _log_safe
        self.assertEqual(_log_safe({"private": False}, "hello"), "hello")
        self.assertEqual(_log_safe({}, "hello"), "hello")
        self.assertEqual(_log_safe(None, "hello"), "hello")

    def test_private_item_redacts_the_value(self):
        from queue_manager import _log_safe
        self.assertEqual(_log_safe({"private": True}, "secret title"), "<private>")
        self.assertEqual(_log_safe({"private": True}, "/home/user/.private/x.mp4"),
                         "<private>")

    def test_empty_value_returns_empty_or_marker(self):
        from queue_manager import _log_safe
        self.assertEqual(_log_safe({}, ""), "")
        self.assertEqual(_log_safe({"private": True}, ""), "<private>")


class PartialCleanupSafetyTests(unittest.TestCase):
    """_clear_partial_download_files must refuse to delete anything when
    it can't safely anchor the pattern to this item's title, and must
    honour the item's recorded file_path when present (even if the
    outtmpl has no %(title)s)."""

    def _make_manager(self):
        manager = QueueManager()
        manager.max_concurrent = 0
        manager._start_worker = lambda iid: None
        return manager

    def test_refuses_when_outtmpl_has_no_title_and_no_file_path(self):
        """An outtmpl like "%(id)s.%(ext)s" has no title anchor. The
        cleanup code must refuse to guess and leave disk alone - a
        naive glob would delete every .part in the folder."""
        manager = self._make_manager()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            item_id = manager.enqueue(
                "https://x.test/v",
                {"outtmpl": "%(id)s.%(ext)s"},
                title="Example",
                folder=str(folder),
                auto_start=False,
            )
            # Plant two unrelated .part files that a careless glob
            # would happily delete.
            a = folder / "other-video.mp4.part"
            b = folder / "unrelated.mp4.part"
            a.write_text("data", encoding="utf-8")
            b.write_text("data", encoding="utf-8")

            manager.cleanup_partial_files(item_id)

            # The safety guard skipped the cleanup entirely.
            self.assertTrue(a.exists())
            self.assertTrue(b.exists())

    def test_removes_partials_when_title_anchored(self):
        manager = self._make_manager()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            item_id = manager.enqueue(
                "https://x.test/v",
                {"outtmpl": "%(title)s.%(ext)s"},
                title="Example",
                folder=str(folder),
                auto_start=False,
            )
            # The partial that belongs to this item.
            partial = folder / "Example.mp4.part"
            partial.write_text("partial", encoding="utf-8")
            # An unrelated complete file that must NOT be removed.
            keep = folder / "Other.mp4"
            keep.write_text("done", encoding="utf-8")

            manager.cleanup_partial_files(item_id)

            self.assertFalse(partial.exists())
            self.assertTrue(keep.exists())

    def test_uses_file_path_when_template_has_no_title(self):
        """An unanchored template is fine when file_path is set - the
        path IS the anchor. Verify the fallback path works."""
        manager = self._make_manager()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            item_id = manager.enqueue(
                "https://x.test/v",
                {"outtmpl": "%(id)s.%(ext)s"},
                title="Example",
                folder=str(folder),
                auto_start=False,
            )
            manager.queue_items[item_id]["file_path"] = str(folder / "video.mp4")
            partial = folder / "video.mp4.part"
            partial.write_text("partial", encoding="utf-8")

            manager.cleanup_partial_files(item_id)

            self.assertFalse(partial.exists())


class RestoreScheduleKickTests(unittest.TestCase):
    """restore_schedule_target must call _try_start_next unconditionally,
    so a fired pin (past datetime) starts queued work regardless of
    what the caller does afterwards. This is belt-and-braces for the
    already-fired-schedule case."""

    def test_restore_schedule_target_always_kicks_scheduler(self):
        manager = QueueManager()
        manager.max_concurrent = 1
        manager._start_worker = lambda iid: None
        manager.enqueue("https://x.test/v", {}, "Example", ".", auto_start=False)

        with patch.object(manager, "_try_start_next") as kick:
            manager.restore_schedule_target("2020-01-01T00:00:00")

        kick.assert_called_once()

    def test_restore_schedule_target_kicks_even_on_malformed_input(self):
        """The malformed branch skips the target override but still
        runs the scheduler, because whatever pin is currently in
        effect should be re-evaluated."""
        manager = QueueManager()
        manager.max_concurrent = 0
        with patch.object(manager, "_try_start_next") as kick:
            manager.restore_schedule_target("not-a-datetime")
        kick.assert_called_once()

# ===========================================================================
# Item 8: stalled-download recovery
# ===========================================================================

class StallDetectionTests(unittest.TestCase):
    """Item 8: a download with no byte progress for the stall timeout
    is cancelled and, if retry_stalled is enabled, auto-retried with
    a "stalled" category."""

    def setUp(self):
        self._disk_patcher = patch.object(
            QueueManager, "_free_disk_bytes", return_value=None,
        )
        self._disk_patcher.start()
        self.addCleanup(self._disk_patcher.stop)

    def _manager(self, timeout: int = 30) -> QueueManager:
        mgr = QueueManager()
        mgr.max_concurrent = 0  # keep items Queued, don't try to download
        mgr.stall_timeout_seconds = timeout
        mgr._start_worker = lambda iid: None
        return mgr

    def test_no_stall_when_active_count_zero(self):
        mgr = self._manager()
        # No items = nothing to check.
        with patch.object(mgr, "cancel_events", {}):
            mgr._check_for_stalls()  # should not raise

    def test_fresh_progress_does_not_stall(self):
        mgr = self._manager(timeout=30)
        item_id = mgr.enqueue(
            "https://x.test/v", {}, "Example", ".", auto_start=False,
        )
        item = mgr.queue_items[item_id]
        item["status"] = "Downloading"
        mgr.active_count = 1
        # Simulate fresh progress: last_progress_at is "now".
        import time as _time
        item["_last_progress_at"] = _time.monotonic()
        with patch.object(mgr, "cancel_events", {item_id: object()}):
            mgr._check_for_stalls()
        self.assertFalse(item.get("_stall_kill_pending", False))

    def test_stale_item_gets_kill_flag_and_cancel_event(self):
        mgr = self._manager(timeout=30)
        item_id = mgr.enqueue(
            "https://x.test/v", {}, "Example", ".", auto_start=False,
        )
        item = mgr.queue_items[item_id]
        item["status"] = "Downloading"
        mgr.active_count = 1
        # Simulate stale: last_progress_at is well past the timeout.
        import time as _time
        item["_last_progress_at"] = _time.monotonic() - 60
        import threading as _threading
        event = _threading.Event()
        mgr.cancel_events[item_id] = event
        mgr._check_for_stalls()
        self.assertTrue(item.get("_stall_kill_pending"))
        self.assertTrue(event.is_set())

    def test_item_without_progress_at_is_skipped(self):
        """An item that just started (no _last_progress_at set yet)
        shouldn't be killed on the first tick."""
        mgr = self._manager(timeout=30)
        item_id = mgr.enqueue(
            "https://x.test/v", {}, "Example", ".", auto_start=False,
        )
        mgr.queue_items[item_id]["status"] = "Downloading"
        mgr.active_count = 1
        # Deliberately leave _last_progress_at unset.
        with patch.object(mgr, "cancel_events", {item_id: object()}):
            mgr._check_for_stalls()
        self.assertFalse(mgr.queue_items[item_id].get("_stall_kill_pending", False))

    def test_double_check_does_not_double_flag(self):
        mgr = self._manager(timeout=30)
        item_id = mgr.enqueue(
            "https://x.test/v", {}, "Example", ".", auto_start=False,
        )
        item = mgr.queue_items[item_id]
        item["status"] = "Downloading"
        mgr.active_count = 1
        import time as _time
        item["_last_progress_at"] = _time.monotonic() - 60
        item["_stall_kill_pending"] = True  # pre-set
        # Must not raise / re-set on the already-flagged item.
        with patch.object(mgr, "cancel_events", {item_id: object()}):
            mgr._check_for_stalls()

    def test_stall_cancel_is_converted_to_stalled_failure(self):
        mgr = self._manager(timeout=30)
        item_id = mgr.enqueue(
            "https://x.test/v", {}, "Example", ".", auto_start=False,
        )
        item = mgr.queue_items[item_id]
        item["status"] = "Downloading"
        mgr.active_count = 1
        mgr.active_by_domain[item["domain"]] = 1
        item["_stall_kill_pending"] = True
        item["_last_progress_at"] = 0
        with patch("persistence.update_stats"):
            mgr._on_finished(item_id, False, "Canceled by user", True, 30.0)
        # Converted to a Failed with the "stalled" category.
        self.assertEqual(item["status"], "Failed")
        self.assertEqual(item["error_category"], "stalled")
        self.assertIn("stalled", item["error"].lower())

    def test_stall_failure_auto_retries_when_enabled(self):
        mgr = self._manager(timeout=30)
        item_id = mgr.enqueue(
            "https://x.test/v", {}, "Example", ".", auto_start=False,
            retry_policy={"retry_stalled": True, "max_retries": 3},
        )
        item = mgr.queue_items[item_id]
        item["status"] = "Downloading"
        mgr.active_count = 1
        mgr.active_by_domain[item["domain"]] = 1
        item["_stall_kill_pending"] = True
        with patch("persistence.update_stats"):
            mgr._on_finished(item_id, False, "Canceled by user", True, 30.0)
        # A retry was scheduled.
        self.assertIn(item_id, mgr._retry_timers)

    def test_stall_failure_does_not_auto_retry_when_disabled(self):
        mgr = self._manager(timeout=30)
        item_id = mgr.enqueue(
            "https://x.test/v", {}, "Example", ".", auto_start=False,
            retry_policy={"retry_stalled": False, "max_retries": 3},
        )
        item = mgr.queue_items[item_id]
        item["status"] = "Downloading"
        mgr.active_count = 1
        mgr.active_by_domain[item["domain"]] = 1
        item["_stall_kill_pending"] = True
        with patch("persistence.update_stats"):
            mgr._on_finished(item_id, False, "Canceled by user", True, 30.0)
        self.assertEqual(item["status"], "Failed")
        self.assertNotIn(item_id, mgr._retry_timers)

    def test_stall_kill_pending_cleared_on_start_worker(self):
        mgr = self._manager(timeout=30)
        item_id = mgr.enqueue(
            "https://x.test/v", {}, "Example", ".", auto_start=False,
        )
        item = mgr.queue_items[item_id]
        item["_stall_kill_pending"] = True
        item["_last_downloaded_bytes"] = 500
        # _start_worker resets stall tracking. `_manager()` stubs
        # _start_worker on the instance for the other tests in this
        # class (so enqueue's auto-start path doesn't try a real
        # download); call the class method directly to bypass that
        # stub. Stub only `_download_pool` so the worker is created
        # but not actually dispatched - the previous version patched
        # `_start_worker` itself, which meant the real body never ran
        # and the assertions below were trivially true.
        with patch.object(mgr, "_download_pool"):
            QueueManager._start_worker(mgr, item_id)
        self.assertNotIn("_stall_kill_pending", item)
        self.assertEqual(item.get("_last_downloaded_bytes"), 0)
        self.assertIsNotNone(item.get("_last_progress_at"))

class StallTimeoutProviderTests(unittest.TestCase):
    """The provider is how main.py gives QueueManager a live view of
    the user's stall timeout setting."""

    def test_provider_used_when_present(self):
        mgr = QueueManager()
        mgr.stall_timeout_provider = lambda: 45
        self.assertEqual(mgr._current_stall_timeout(), 45)

    def test_falls_back_to_stored_default_when_no_provider(self):
        mgr = QueueManager()
        mgr.stall_timeout_seconds = 120
        self.assertEqual(mgr._current_stall_timeout(), 120)

    def test_broken_provider_falls_back(self):
        mgr = QueueManager()
        mgr.stall_timeout_seconds = 90
        def broken():
            raise RuntimeError("boom")
        mgr.stall_timeout_provider = broken
        # Must not raise; falls back to stored value.
        self.assertEqual(mgr._current_stall_timeout(), 90)

    def test_provider_returning_zero_falls_back(self):
        mgr = QueueManager()
        mgr.stall_timeout_seconds = 90
        mgr.stall_timeout_provider = lambda: 0
        self.assertEqual(mgr._current_stall_timeout(), 90)


# ===========================================================================
# Item 12: orphaned partial-file sweep
# ===========================================================================

class OrphanedPartialTests(unittest.TestCase):
    def _manager(self):
        mgr = QueueManager()
        mgr.max_concurrent = 0
        mgr._start_worker = lambda iid: None
        return mgr

    def test_no_orphans_when_queue_empty_and_folder_clean(self):
        mgr = self._manager()
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(mgr.find_orphaned_partials(tmp), [])

    def test_finds_stray_partial_when_queue_empty(self):
        mgr = self._manager()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            stray = folder / "unknown-video.mp4.part"
            stray.write_text("x", encoding="utf-8")
            orphans = mgr.find_orphaned_partials(tmp)
        self.assertEqual([p.name for p in orphans], ["unknown-video.mp4.part"])

    def test_item_with_title_anchored_outtmpl_claims_its_partial(self):
        mgr = self._manager()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            partial = folder / "Example.mp4.part"
            partial.write_text("x", encoding="utf-8")
            mgr.enqueue(
                "https://x.test/v",
                {"outtmpl": str(folder / "%(title)s.%(ext)s")},
                "Example", str(folder), auto_start=False,
            )
            orphans = mgr.find_orphaned_partials(tmp)
        self.assertEqual(orphans, [])

    def test_item_with_file_path_claims_its_partial(self):
        mgr = self._manager()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            partial = folder / "video.mp4.part"
            partial.write_text("x", encoding="utf-8")
            item_id = mgr.enqueue(
                "https://x.test/v",
                {"outtmpl": "%(id)s.%(ext)s"},  # NOT title-anchored
                "Example", str(folder), auto_start=False,
            )
            mgr.queue_items[item_id]["file_path"] = str(folder / "video.mp4")
            orphans = mgr.find_orphaned_partials(tmp)
        self.assertEqual(orphans, [])

    def test_unanchored_outtmpl_and_no_file_path_does_not_claim(self):
        """Safety: an item whose outtmpl has no %(title)s and no
        file_path contributes nothing to the owned set, so a partial
        that MIGHT belong to it isn't claimed (conservatively - it'll
        show up as orphaned, which is safer to leave/delete than to
        falsely attribute)."""
        mgr = self._manager()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            partial = folder / "video.mp4.part"
            partial.write_text("x", encoding="utf-8")
            mgr.enqueue(
                "https://x.test/v",
                {"outtmpl": "%(id)s.%(ext)s"},
                "Example", str(folder), auto_start=False,
            )
            orphans = mgr.find_orphaned_partials(tmp)
        # The partial shows up as orphaned. Safety rule: don't claim
        # ownership when we can't anchor it.
        self.assertEqual(len(orphans), 1)

    def test_returns_paths_sorted(self):
        mgr = self._manager()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "b.mp4.part").write_text("x", encoding="utf-8")
            (folder / "a.mp4.part").write_text("x", encoding="utf-8")
            (folder / "c.mp4.part").write_text("x", encoding="utf-8")
            orphans = mgr.find_orphaned_partials(tmp)
        self.assertEqual([p.name for p in orphans], [
            "a.mp4.part", "b.mp4.part", "c.mp4.part",
        ])

    def test_does_not_scan_subfolders(self):
        mgr = self._manager()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "top.mp4.part").write_text("x", encoding="utf-8")
            sub = folder / "sub"
            sub.mkdir()
            (sub / "nested.mp4.part").write_text("x", encoding="utf-8")
            orphans = mgr.find_orphaned_partials(tmp)
        self.assertEqual([p.name for p in orphans], ["top.mp4.part"])

    def test_delete_orphaned_partials_removes_files(self):
        mgr = self._manager()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            a = folder / "a.mp4.part"
            b = folder / "b.mp4.part"
            a.write_text("x", encoding="utf-8")
            b.write_text("x", encoding="utf-8")
            deleted, errors = mgr.delete_orphaned_partials([a, b])
        self.assertEqual(deleted, 2)
        self.assertEqual(errors, [])

    def test_delete_reports_errors_for_missing_files(self):
        mgr = self._manager()
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does-not-exist.part"
            # is_file() returns False, so no unlink attempt - no error.
            deleted, errors = mgr.delete_orphaned_partials([missing])
        self.assertEqual(deleted, 0)
        self.assertEqual(errors, [])

    def test_ignores_non_regular_files(self):
        mgr = self._manager()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            subdir = folder / "subdir.mp4.part"  # directory named .part
            subdir.mkdir()
            orphans = mgr.find_orphaned_partials(tmp)
        self.assertEqual(orphans, [])

# ===========================================================================
# C.11: pause during post-processing
# ===========================================================================

class PauseDuringPostProcessingTests(unittest.TestCase):
    """Item C.11: a user who pauses during FFmpeg post-processing (merge,
    remux, embed) can't interrupt the running FFmpeg subprocess. The
    pause takes effect at the next step boundary - the file is not
    corrupted, no data is lost, and the item transitions cleanly to
    Paused.

    These tests cover the QueueManager side: pause_item sets the
    distinct status override when the download phase is already done
    (detected via the ("processing", None) override emitted by the
    progress hook), and _on_paused transitions to Paused without
    touching any partial files."""

    def _manager(self) -> QueueManager:
        mgr = QueueManager()
        mgr.max_concurrent = 0  # items stay Queued unless we set status
        mgr._start_worker = lambda iid: None
        return mgr

    def _item_in_pp(self, mgr):
        """An item whose download phase has finished and whose PP is
        running: status Downloading, override ("processing", None)."""
        item_id = mgr.enqueue(
            "https://x.test/v", {}, "Example", ".", auto_start=False,
        )
        item = mgr.queue_items[item_id]
        item["status"] = "Downloading"
        item["_status_text_override"] = ("processing", None)
        mgr.pause_flags[item_id] = False
        return item_id, item

    # ------------------------------------------------------------------
    # Status override selection
    # ------------------------------------------------------------------

    def test_pause_during_pp_uses_pausing_after_pp_override(self):
        mgr = self._manager()
        item_id, item = self._item_in_pp(mgr)
        mgr.pause_item(item_id)
        self.assertTrue(mgr.pause_flags[item_id])
        self.assertEqual(
            item["_status_text_override"], ("pausing_after_pp", None),
        )

    def test_pause_during_download_uses_plain_pausing_override(self):
        mgr = self._manager()
        item_id = mgr.enqueue(
            "https://x.test/v", {}, "Example", ".", auto_start=False,
        )
        item = mgr.queue_items[item_id]
        item["status"] = "Downloading"
        # No _status_text_override at all - we're mid-download, not
        # mid-PP.
        mgr.pause_flags[item_id] = False
        mgr.pause_item(item_id)
        self.assertEqual(item["_status_text_override"], ("pausing", None))

    def test_second_pause_during_pp_does_not_change_override(self):
        """A double-click on Pause during PP should be a no-op - the
        override is already correct."""
        mgr = self._manager()
        item_id, item = self._item_in_pp(mgr)
        mgr.pause_item(item_id)
        first_override = item["_status_text_override"]
        mgr.pause_item(item_id)
        self.assertEqual(item["_status_text_override"], first_override)

    # ------------------------------------------------------------------
    # Transition to Paused (simulating the signal path)
    # ------------------------------------------------------------------

    def test_pp_finish_transitions_to_paused_cleanly(self):
        """After the PP hook raises PauseException and run() emits the
        paused signal, _on_paused moves the item to Paused. No files
        are touched - any .part files, the current output file, and
        the item's recorded file_path remain intact."""
        import threading
        mgr = self._manager()
        item_id, item = self._item_in_pp(mgr)
        item["file_path"] = "/tmp/x.mp4"  # recorded by an earlier event
        mgr.pause_item(item_id)
        # Set up the in-flight bookkeeping that _on_paused expects.
        mgr.active_count = 1
        mgr.active_by_domain[item["domain"]] = 1
        mgr._inflight_domains[item_id] = item["domain"]
        mgr._inflight_workers[item_id] = object()  # placeholder
        mgr.cancel_events[item_id] = threading.Event()

        mgr._on_paused(item_id)

        self.assertEqual(item["status"], "Paused")
        self.assertNotIn("_status_text_override", item)
        self.assertEqual(item["file_path"], "/tmp/x.mp4")
        # active_count / active_by_domain are decremented for the slot
        # the worker just freed.
        self.assertEqual(mgr.active_count, 0)
        self.assertEqual(mgr.active_by_domain.get(item["domain"], 0), 0)
        # cancel_event is cleaned up (a fresh one will be created on
        # resume_item).
        self.assertNotIn(item_id, mgr.cancel_events)

    def test_resume_after_pp_pause_requeues(self):
        """Resuming a PP-paused item puts it back in the pending queue.
        yt-dlp then sees the file already on disk, skips the download,
        and re-runs the PP pipeline - which is idempotent (stream-copy
        merges and metadata embeds are cheap repeats)."""
        mgr = self._manager()
        item_id = mgr.enqueue(
            "https://x.test/v", {}, "Example", ".", auto_start=False,
        )
        item = mgr.queue_items[item_id]
        item["status"] = "Paused"

        mgr.resume_item(item_id)

        self.assertEqual(item["status"], "Queued")
        self.assertIn(item_id, mgr.pending_ids)
        # A fresh cancel_event was created (resume_item's contract).
        self.assertIn(item_id, mgr.cancel_events)

    def test_pp_pause_does_not_delete_partial_files(self):
        """pause during PP must not run _clear_partial_download_files -
        the .part files that already exist belong to the partially-
        completed download and are the resume point."""
        import tempfile
        from pathlib import Path
        mgr = self._manager()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            partial = folder / "Example.mp4.part"
            partial.write_text("data", encoding="utf-8")
            item_id = mgr.enqueue(
                "https://x.test/v",
                {"outtmpl": str(folder / "%(title)s.%(ext)s")},
                "Example", str(folder), auto_start=False,
            )
            item = mgr.queue_items[item_id]
            item["status"] = "Downloading"
            item["_status_text_override"] = ("processing", None)
            mgr.pause_flags[item_id] = False

            mgr.pause_item(item_id)
            # Simulate _on_paused directly (worker signal has fired).
            mgr._inflight_domains[item_id] = item["domain"]
            mgr._inflight_workers[item_id] = object()
            mgr.cancel_events[item_id] = __import__("threading").Event()
            mgr.active_count = 1
            mgr.active_by_domain[item["domain"]] = 1
            mgr._on_paused(item_id)

            # The .part file is untouched.
            self.assertTrue(partial.exists())

    # ------------------------------------------------------------------
    # Race: pause during PP, then Resume All before the signal lands
    # ------------------------------------------------------------------

    def test_resume_all_during_pp_pause_clears_flag_and_override(self):
        """The user clicks Pause during PP, then clicks Resume All
        before the PP hook fires. resume_all clears the flag and the
        override, so the eventual _on_paused finds
        pause_flags[id] = False and re-queues instead of pausing -
        which is exactly the user's current intent."""
        mgr = self._manager()
        item_id, item = self._item_in_pp(mgr)
        mgr.pause_item(item_id)
        # Pause is pending; user changes their mind.
        mgr.resume_all()
        self.assertFalse(mgr.pause_flags[item_id])
        self.assertNotIn("_status_text_override", item)

    # ------------------------------------------------------------------
    # Cancel wins over pause
    # ------------------------------------------------------------------

    def test_cancel_during_pp_uses_cancel_override(self):
        """Cancel during PP is honoured the same way pause is, but with
        a distinct message. The PP hook raises CancelledError (not
        PauseException), so the item goes to Canceled, not Paused."""
        import threading
        mgr = self._manager()
        item_id, item = self._item_in_pp(mgr)
        event = threading.Event()
        mgr.cancel_events[item_id] = event
        mgr.cancel_item(item_id)
        self.assertTrue(event.is_set())
        self.assertEqual(item["_status_text_override"], ("canceling", None))

# =========================================================================
# Pause during PP leaves the item resumable via the terminal state
# =========================================================================

class PauseDuringPPResumeTests(unittest.TestCase):
    """When the verification pass is paused, the item ends in 'Paused'
    and `_verification_finished` stays unset, so `resume_item` re-runs
    the verification (the download itself is a no-op the second time -
    yt-dlp sees the file already on disk)."""

    def _manager_with_verifying_item(self):
        import threading
        mgr = QueueManager()
        mgr.max_concurrent = 0
        item_id = mgr.enqueue(
            "https://x.test/v", {}, "Example", ".", auto_start=False,
        )
        item = mgr.queue_items[item_id]
        item["status"] = "Verifying"
        item["verification_status"] = "running"
        item["file_path"] = "/tmp/fake-verify.mp4"
        if item_id in mgr.pending_ids:
            mgr.pending_ids.remove(item_id)
        mgr._verification_aborts[item_id] = threading.Event()
        return mgr, item_id

    def test_pause_action_leaves_item_paused_and_not_finished(self):
        from unittest.mock import patch
        mgr, item_id = self._manager_with_verifying_item()
        mgr.queue_items[item_id]["_verification_action"] = "pause"
        with patch("persistence.update_stats"):
            mgr._on_verified(
                item_id, 5.0,
                {"available": True, "ok": False, "aborted": True,
                 "error": "paused"},
            )
        item = mgr.queue_items[item_id]
        self.assertEqual(item["status"], "Paused")
        self.assertFalse(item.get("_verification_finished", False))
        self.assertNotIn(item_id, mgr._verification_aborts)

class PerSiteRequestDelayWiringTests(unittest.TestCase):
    def test_provider_value_overrides_global_sleep_interval(self):
        from unittest.mock import patch
        mgr = QueueManager()
        mgr.max_concurrent = 0
        mgr.speed_limit_provider = None
        mgr.request_delay_provider = lambda url: (500, 500)
        item_id = mgr.enqueue(
            "https://x.test/v", {"sleep_interval": 0.1, "max_sleep_interval": 0.2},
            "Example", ".", auto_start=False,
        )
        with patch.object(mgr, "_download_pool"):
            QueueManager._start_worker(mgr, item_id)
        item = mgr.queue_items[item_id]
        self.assertEqual(item["options"]["sleep_interval"], 0.5)
        self.assertEqual(item["options"]["max_sleep_interval"], 0.5)

    def test_no_provider_leaves_global_intact(self):
        from unittest.mock import patch
        mgr = QueueManager()
        mgr.max_concurrent = 0
        mgr.request_delay_provider = lambda url: (None, None)
        item_id = mgr.enqueue(
            "https://x.test/v", {"sleep_interval": 0.1, "max_sleep_interval": 0.2},
            "Example", ".", auto_start=False,
        )
        with patch.object(mgr, "_download_pool"):
            QueueManager._start_worker(mgr, item_id)
        item = mgr.queue_items[item_id]
        self.assertEqual(item["options"]["sleep_interval"], 0.1)
        self.assertEqual(item["options"]["max_sleep_interval"], 0.2)

    def test_zero_value_clears_global(self):
        from unittest.mock import patch
        mgr = QueueManager()
        mgr.max_concurrent = 0
        mgr.request_delay_provider = lambda url: (0, 0)
        item_id = mgr.enqueue(
            "https://x.test/v", {"sleep_interval": 0.1, "max_sleep_interval": 0.2},
            "Example", ".", auto_start=False,
        )
        with patch.object(mgr, "_download_pool"):
            QueueManager._start_worker(mgr, item_id)
        item = mgr.queue_items[item_id]
        self.assertNotIn("sleep_interval", item["options"])
        self.assertNotIn("max_sleep_interval", item["options"])

    def test_broken_provider_falls_back_gracefully(self):
        from unittest.mock import patch
        mgr = QueueManager()
        mgr.max_concurrent = 0
        def broken(url):
            raise RuntimeError("boom")
        mgr.request_delay_provider = broken
        item_id = mgr.enqueue(
            "https://x.test/v", {"sleep_interval": 0.1},
            "Example", ".", auto_start=False,
        )
        with patch.object(mgr, "_download_pool"):
            QueueManager._start_worker(mgr, item_id)
        # Global survives
        self.assertEqual(mgr.queue_items[item_id]["options"]["sleep_interval"], 0.1)

if __name__ == "__main__":
    unittest.main()