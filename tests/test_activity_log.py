"""The per-download timeline: bounded, private-safe, filled by the queue and readable through the API."""

import unittest

import _testkit  # noqa: F401  (puts src/ on sys.path)
from core.base import SynchronousScheduler
from core.downloads.activity_log import MAX_EVENTS_PER_ITEM, MAX_ITEMS, ActivityLog
from core.downloads.queue_manager import QueueManager
from core.system.integration import ApiService
from test_integration import GOOD, TOKEN, FakeBackend


class ActivityLogTests(unittest.TestCase):
    def test_events_come_back_in_order_and_as_copies(self):
        log = ActivityLog()
        log.note("a", "queued", "x", now=1.0)
        log.note("a", "started", "y", now=2.0)
        events = log.events("a")
        self.assertEqual([e["kind"] for e in events], ["queued", "started"])
        events[0]["text"] = "changed"
        self.assertEqual(log.events("a")[0]["text"], "x")

    def test_private_items_record_the_step_but_no_text(self):
        log = ActivityLog()
        log.note("p", "failed", "https://secret.example/page failed", private=True)
        self.assertEqual(log.events("p")[0]["text"], "")

    def test_it_stays_bounded(self):
        log = ActivityLog()
        for i in range(MAX_EVENTS_PER_ITEM + 20):
            log.note("a", "retry", str(i))
        self.assertEqual(len(log.events("a")), MAX_EVENTS_PER_ITEM)
        self.assertEqual(log.events("a")[-1]["text"], str(MAX_EVENTS_PER_ITEM + 19))
        for i in range(MAX_ITEMS + 5):
            log.note(f"i{i}", "queued")
        self.assertEqual(log.events("i0"), [])
        self.assertTrue(log.events(f"i{MAX_ITEMS + 4}"))


class QueueRecordsActivityTests(unittest.TestCase):
    def setUp(self):
        self.manager = QueueManager(scheduler=SynchronousScheduler())

    def test_adding_and_failing_leave_a_timeline(self):
        self.manager.enqueue("http://h.example/a.mp4", {}, title="t", auto_start=False)
        item_id = next(iter(self.manager.queue_items))
        self.assertEqual([e["kind"] for e in self.manager.activity_for(item_id)], ["queued"])
        self.manager._complete_download(item_id, False, "HTTP Error 500", False, 3.0)
        kinds = [e["kind"] for e in self.manager.activity_for(item_id)]
        self.assertEqual(kinds[0], "queued")
        self.assertIn("failed", kinds)
        self.assertIn("HTTP Error 500", self.manager.activity_for(item_id)[kinds.index("failed")]["text"])

    def test_a_private_download_has_no_texts(self):
        self.manager.enqueue("http://h.example/b.mp4", {}, title="secret title", auto_start=False, private=True)
        item_id = next(iter(self.manager.queue_items))
        self.assertTrue(all(e["text"] == "" for e in self.manager.activity_for(item_id)))


class ApiActivityTests(unittest.TestCase):
    def test_the_api_returns_the_timeline_and_refuses_writes(self):
        manager = QueueManager(scheduler=SynchronousScheduler())
        manager.enqueue("http://h.example/a.mp4", {}, title="t", auto_start=False)
        item_id = next(iter(manager.queue_items))

        class Backend(FakeBackend):
            def manager(self):
                return manager

        service = ApiService(Backend(), TOKEN)
        status, data = service.handle("GET", f"/v1/downloads/{item_id}/activity", dict(GOOD))
        self.assertEqual(status, 200)
        self.assertEqual(data["events"][0]["kind"], "queued")
        self.assertEqual(service.handle("POST", f"/v1/downloads/{item_id}/activity", dict(GOOD), b"{}")[0], 405)
        self.assertEqual(service.handle("GET", "/v1/downloads/nope/activity", dict(GOOD))[0], 404)
        status, data = service.handle("GET", f"/v1/downloads/{item_id}/explain", dict(GOOD))
        self.assertEqual(status, 200)
        self.assertEqual([r["code"] for r in data["reasons"]], ["next_in_line"])
        self.assertEqual(service.handle("POST", f"/v1/downloads/{item_id}/explain", dict(GOOD), b"{}")[0], 405)


class RedactionTests(unittest.TestCase):
    def test_error_text_is_redacted(self):
        log = ActivityLog()
        log.note(
            "a", "failed", "HTTP 403 at https://x.test/v?token=abc Authorization: Bearer abcdefgh12345 /home/bob/v.mp4"
        )
        text = log.events("a")[0]["text"]
        for secret in ("token=abc", "abcdefgh12345", "bob", "x.test"):
            self.assertNotIn(secret, text)


class SchemaTests(unittest.TestCase):
    def test_unknown_kinds_become_note_and_category_is_kept(self):
        log = ActivityLog()
        log.note("a", "made-up", "x")
        log.note("a", "failed", "HTTP Error 503", category="network")
        events = log.events("a")
        self.assertEqual([e["kind"] for e in events], ["note", "failed"])
        self.assertEqual(events[1]["category"], "network")
        self.assertNotIn("category", events[0])

    def test_private_items_keep_no_text_and_no_category(self):
        log = ActivityLog()
        log.note("p", "failed", "secret", private=True, category="network")
        self.assertEqual(log.events("p")[0], {"time": log.events("p")[0]["time"], "kind": "failed", "text": ""})

    def test_removing_an_item_drops_its_timeline(self):
        from core.base import SynchronousScheduler
        from core.downloads.queue_manager import QueueManager

        manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(manager.shutdown, 200)
        manager.queue_paused = True
        item_id = manager.enqueue("https://example.com/v", {}, "T", "/tmp", auto_start=False)
        self.assertTrue(manager.activity_for(item_id))
        manager.remove_item(item_id)
        self.assertEqual(manager.activity_for(item_id), [])


if __name__ == "__main__":
    unittest.main()
