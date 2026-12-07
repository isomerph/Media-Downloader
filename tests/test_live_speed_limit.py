"""A speed limit that changes while a download runs (time-of-day schedule starting or ending)."""
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from core.base import SynchronousScheduler  # noqa: E402
from core.downloads.queue_manager import QueueManager  # noqa: E402
from core.downloads.services import DirectWorker, DownloadWorker, LiveSpeedFollower, _RateLimiter  # noqa: E402


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class LiveSpeedFollowerTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.value = 1000

    def follower(self, initial=1000):
        return LiveSpeedFollower(lambda: self.value, initial, clock=self.clock)

    def test_no_change_means_no_action(self):
        f = self.follower()
        self.clock.now = 11
        self.assertFalse(f.check(0))
        self.assertEqual(f.delay(10_000), 0.0)

    def test_asks_at_most_every_check_interval(self):
        f = self.follower()
        self.value = 500
        self.clock.now = 5
        self.assertFalse(f.check(0))            # too soon
        self.clock.now = 11
        self.assertTrue(f.check(0))
        self.assertEqual(f.limit, 500)

    def test_lowered_limit_makes_the_caller_wait(self):
        f = self.follower(initial=None)
        self.value = 100
        self.clock.now = 11
        self.assertTrue(f.check(5_000))
        # 300 bytes since the change at 100 B/s is 3 s of budget; no time has passed
        self.assertEqual(f.delay(5_300), 2.0)    # capped so cancel and pause stay responsive
        self.assertEqual(f.delay(5_050), 0.5)

    def test_unlimited_removes_the_wait(self):
        f = self.follower()
        self.value = None
        self.clock.now = 11
        self.assertTrue(f.check(0))
        self.assertIsNone(f.limit)
        self.assertEqual(f.delay(10**9), 0.0)

    def test_broken_getter_keeps_the_current_limit(self):
        def boom():
            raise RuntimeError("provider failed")
        f = LiveSpeedFollower(boom, 1000, clock=self.clock)
        self.clock.now = 11
        self.assertFalse(f.check(0))
        self.assertEqual(f.limit, 1000)

    def test_junk_values_mean_unlimited_not_a_crash(self):
        for junk in (0, -5, float("nan")):
            self.value = junk
            f = self.follower()
            self.clock.now += 11
            try:
                f.check(0)
            except Exception as error:  # noqa: BLE001
                self.fail(f"{junk!r}: {error}")


class WorkerHookupTests(unittest.TestCase):
    def test_ytdlp_worker_drops_its_own_throttle_after_a_change(self):
        worker = DownloadWorker("i", "http://x/y", {"ratelimit": 1000}, threading.Event(), lambda: False)
        worker.speed_limit_getter = lambda: 50
        worker._ydl = MagicMock()
        worker._ydl.params = {"ratelimit": 1000}
        clock = FakeClock()
        worker._follower = LiveSpeedFollower(worker.speed_limit_getter, 1000, clock=clock)
        clock.now = 11
        worker.cancel_event.set()                 # so the wait returns at once
        worker._follow_speed_limit(0)
        self.assertNotIn("ratelimit", worker._ydl.params)
        self.assertEqual(worker._follower.limit, 50)

    def test_worker_without_a_getter_is_untouched(self):
        worker = DownloadWorker("i", "http://x/y", {"ratelimit": 1000}, threading.Event(), lambda: False)
        worker._ydl = MagicMock()
        worker._ydl.params = {"ratelimit": 1000}
        worker._follow_speed_limit(0)
        self.assertEqual(worker._ydl.params, {"ratelimit": 1000})

    def test_direct_worker_changes_its_rate_limiter(self):
        worker = DirectWorker("i", "http://x/y", {"ratelimit": 1000}, threading.Event(), lambda: False)
        worker._engine = MagicMock()
        worker._engine.limiter = _RateLimiter(1000)
        clock = FakeClock()
        worker.speed_limit_getter = lambda: 250
        worker._follower = LiveSpeedFollower(worker.speed_limit_getter, 1000, clock=clock)
        clock.now = 11
        worker._follow_speed_limit(0)
        self.assertEqual(worker._engine.limiter.rate, 250)
        worker.speed_limit_getter = lambda: None
        worker._follower._getter = lambda: None
        clock.now = 22
        worker._follow_speed_limit(0)
        self.assertEqual(worker._engine.limiter.rate, 0)


class ManagerProviderTests(unittest.TestCase):
    def test_live_limit_is_answered_from_the_scheduler_thread(self):
        manager = QueueManager(scheduler=SynchronousScheduler())
        calls = []
        manager.set_speed_limit_provider(lambda url="": calls.append(url) or 4096)
        self.assertEqual(manager._live_speed_limit("http://a/b"), 4096)   # the synchronous scheduler answers at once
        self.assertEqual(calls, ["http://a/b"])
        manager._live_limits.clear()
        manager.scheduler = MagicMock()                 # a real scheduler answers later: no opinion yet
        with self.assertRaises(KeyError):
            manager._live_speed_limit("http://a/b")
        manager.scheduler.post.assert_called_once()

    def test_broken_provider_never_raises_into_the_worker(self):
        manager = QueueManager(scheduler=SynchronousScheduler())

        def boom(url=""):
            raise RuntimeError("x")
        manager.set_speed_limit_provider(boom)
        with self.assertRaises(KeyError):                # no answer is stored, so the worker keeps its limit
            manager._live_speed_limit("http://a/b")


class ScheduleDaysTests(unittest.TestCase):
    def test_parse_days(self):
        from core.base import parse_days
        self.assertEqual(parse_days(""), [])
        self.assertEqual(parse_days("Mon-Fri"), [0, 1, 2, 3, 4])
        self.assertEqual(parse_days("sat, sun"), [5, 6])
        self.assertEqual(parse_days("Friday-Monday"), [0, 4, 5, 6])
        self.assertEqual(parse_days("mon-sun"), [])
        self.assertEqual(parse_days([6, 5]), [5, 6])
        for bad in ("funday", "mo", "mon-", [7], [True], 5, "\u0661\u0662\u0663"):
            self.assertIsNone(parse_days(bad), bad)

    def test_format_days_round_trips(self):
        from core.base import format_days, parse_days
        for days in ([0, 1, 2, 3, 4], [5, 6], [0, 2], [1, 2, 3, 6]):
            self.assertEqual(parse_days(format_days(days)), days)
        self.assertEqual(format_days([0, 1, 2, 3, 4]), "Mon-Fri")
        self.assertEqual(format_days([]), "")

    def test_current_schedule_honours_days(self):
        from datetime import datetime

        from core.base import current_schedule
        rule = [{"start": "09:00", "end": "17:00", "limit_kbps": 100, "days": [0, 1, 2, 3, 4]}]
        monday = datetime(2026, 12, 7, 12, 0)          # a Monday
        saturday = datetime(2026, 12, 12, 12, 0)
        self.assertEqual(current_schedule(rule, monday), (True, 100 * 1024))
        self.assertEqual(current_schedule(rule, saturday), (False, None))

    def test_overnight_window_belongs_to_the_day_it_started(self):
        from datetime import datetime

        from core.base import current_schedule
        rule = [{"start": "22:00", "end": "06:00", "limit_kbps": 0, "days": [4]}]      # Friday night
        self.assertEqual(current_schedule(rule, datetime(2026, 12, 11, 23, 0)), (True, None))   # Fri 23:00
        self.assertEqual(current_schedule(rule, datetime(2026, 12, 12, 3, 0)), (True, None))    # Sat 03:00
        self.assertEqual(current_schedule(rule, datetime(2026, 12, 11, 3, 0)), (False, None))   # Fri 03:00
        self.assertEqual(current_schedule(rule, datetime(2026, 12, 12, 23, 0)), (False, None))  # Sat 23:00

    def test_rule_without_days_still_runs_every_day(self):
        from datetime import datetime

        from core.base import current_schedule
        rule = [{"start": "00:00", "end": "00:00", "limit_kbps": 50}]
        self.assertEqual(current_schedule(rule, datetime(2026, 12, 13, 5, 0)), (True, 50 * 1024))


if __name__ == "__main__":
    unittest.main()
