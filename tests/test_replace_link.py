"""P3 #33: a failed download can be retried with a fresh link (expired signed URLs)."""

import unittest
from unittest import mock

import _testkit  # noqa: F401
from core.base import SynchronousScheduler
from core.downloads.queue_manager import QueueManager


class ReplaceLinkTests(unittest.TestCase):
    def test_retry_with_a_new_url_keeps_the_item_and_swaps_the_link(self):
        manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(manager.shutdown, 200)
        with mock.patch.object(manager, "_try_start_next"):
            old = manager.enqueue("https://a.test/expired?sig=1", {}, "T", "/tmp")
            manager.queue_items[old]["status"] = "Failed"
            new = manager.retry_item(old, new_url="https://a.test/fresh?sig=2")
        self.assertTrue(new)
        self.assertEqual(manager.queue_items[new]["url"], "https://a.test/fresh?sig=2")
        self.assertEqual(manager.queue_items[new]["folder"], "/tmp")
        self.assertNotIn(old, manager.queue_items)


if __name__ == "__main__":
    unittest.main()
