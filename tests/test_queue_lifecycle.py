import tempfile
import threading
import unittest
from unittest.mock import patch

import _testkit  # noqa: F401
from core.base import SynchronousScheduler, save_queue_state
from core.downloads.queue_manager import DEFAULT_QUEUE, QueueManager


def _item(status, **extra):
    base = {
        "status": status,
        "url": "https://example.com/v",
        "title": "T",
        "folder": tempfile.gettempdir(),
        "options": {},
        "website": "x",
        "priority": 0,
    }
    base.update(extra)
    return base


class LifecycleTests(unittest.TestCase):
    def _manager(self):
        manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(manager.shutdown, 200)
        return manager

    def test_pause_all_holds_the_queue_even_when_nothing_is_downloading(self):
        manager = self._manager()
        manager.queue_items["a"] = _item("Queued")
        self.assertEqual(manager.pause_all(), 0)
        self.assertTrue(manager.queue_paused)
        self.assertEqual(manager.queue_items["a"]["status"], "Queued")

    def test_cancel_all_takes_queued_and_paused_items(self):
        manager = self._manager()
        manager.queue_paused = True
        manager.queue_items["a"] = _item("Queued")
        manager.queue_items["b"] = _item("Paused")
        active, removed = manager.cancel_all()
        self.assertEqual((active, removed), (0, 2))
        self.assertEqual([i for i in manager.queue_items.values() if i["status"] in ("Queued", "Paused")], [])

    def test_saved_queue_keeps_verifying_and_skips_done(self):
        saved = {}
        with patch("core.base._store_queue_state", side_effect=lambda state: saved.update(state) or True):
            save_queue_state(
                {"a": _item("Verifying"), "b": _item("Done"), "c": _item("Paused"), "d": _item("Canceled")}, []
            )
        self.assertEqual(sorted(saved.get("items", {})), ["a", "c"])


class RetryKeepsTheJobTests(unittest.TestCase):
    def test_retry_keeps_private_priority_queue_and_policy(self):
        manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(manager.shutdown, 200)
        manager.queue_paused = True
        new_id = manager.enqueue(
            "https://example.com/v",
            {"format": "best"},
            "T",
            tempfile.gettempdir(),
            private=True,
            video_id="abc",
            retry_policy={"max_retries": 7},
            queue=DEFAULT_QUEUE,
            auto_start=False,
        )
        manager.queue_items[new_id]["status"] = "Failed"
        again = manager.retry_item(new_id)
        item = manager.queue_items[again]
        self.assertTrue(item["private"])
        self.assertEqual(item["video_id"], "abc")
        self.assertEqual(item["retry_policy"]["max_retries"], 7)
        self.assertEqual(item["options"]["format"], "best")


class VerificationLifecycleTests(unittest.TestCase):
    def _verifying(self):
        manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(manager.shutdown, 200)
        item = _item("Verifying", file_path=str(__import__("pathlib").Path(tempfile.gettempdir()) / "v.mp4"), title="T")
        manager.queue_items["a"] = item
        manager._verification_aborts["a"] = threading.Event()
        return manager, item

    def test_cancel_during_verification_signals_ffmpeg_and_keeps_the_file_as_done(self):
        manager, item = self._verifying()
        manager.cancel_item("a")
        self.assertTrue(manager._verification_aborts["a"].is_set())
        self.assertEqual(item["status"], "Verifying")  # still true until the worker reports back
        manager._completion._on_verified("a", 1.0, {"aborted": True})
        self.assertEqual(item["status"], "Done")
        self.assertEqual(item["verification_status"], "unavailable")
        self.assertNotIn("a", manager._verification_aborts)

    def test_pause_during_verification_ends_paused(self):
        manager, item = self._verifying()
        manager.pause_item("a")
        self.assertTrue(manager._verification_aborts["a"].is_set())
        manager._completion._on_verified("a", 1.0, {"aborted": True})
        self.assertEqual(item["status"], "Paused")

    def test_a_result_that_arrives_after_removal_is_ignored(self):
        manager, _ = self._verifying()
        manager.queue_items.pop("a")
        manager._completion._on_verified("a", 1.0, {"ok": True})  # must not raise or resurrect the item
        self.assertNotIn("a", manager.queue_items)

    def test_remove_during_verification_is_deferred_until_ffmpeg_stops(self):
        manager, item = self._verifying()
        manager.remove_item("a")
        self.assertIn("a", manager.queue_items)
        self.assertTrue(manager._verification_aborts["a"].is_set())
        manager._completion._on_verified("a", 1.0, {"aborted": True})
        self.assertNotIn("a", manager.queue_items)

    def test_a_failed_verification_is_not_retried_automatically(self):
        manager, item = self._verifying()
        manager._completion._on_verified(
            "a", 1.0, {"ok": False, "available": True, "error": "connection reset timeout"}
        )
        self.assertEqual(item["status"], "Failed")
        self.assertEqual(item.get("error_category"), "verification")
        self.assertFalse(manager.has_pending_retry("a"))


class UrlValidationTests(unittest.TestCase):
    def test_ipv6_literals_are_valid_and_unsafe_schemes_are_not(self):
        from core.utils import validate_url

        for good in ("http://[::1]:8080/x", "https://[2001:db8::1]/a", "HTTPS://EXAMPLE.com/Path?q=1#f"):
            self.assertTrue(validate_url(good)[0], good)
        for bad in ("javascript:alert(1)", "file:///etc/passwd", "http://", "http://exa mple.com"):
            self.assertFalse(validate_url(bad)[0], bad)


if __name__ == "__main__":
    unittest.main()
