import tempfile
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


class UrlValidationTests(unittest.TestCase):
    def test_ipv6_literals_are_valid_and_unsafe_schemes_are_not(self):
        from core.utils import validate_url

        for good in ("http://[::1]:8080/x", "https://[2001:db8::1]/a", "HTTPS://EXAMPLE.com/Path?q=1#f"):
            self.assertTrue(validate_url(good)[0], good)
        for bad in ("javascript:alert(1)", "file:///etc/passwd", "http://", "http://exa mple.com"):
            self.assertFalse(validate_url(bad)[0], bad)


if __name__ == "__main__":
    unittest.main()
