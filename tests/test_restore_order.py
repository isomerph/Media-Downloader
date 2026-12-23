"""Q27: a restored queue starts once, after every item has its session options. P08: boolean-looking text."""

import unittest
from unittest import mock

import _testkit  # noqa: F401
from core.base import SynchronousScheduler, _coerce_bool
from core.downloads.queue_manager import QueueManager


def saved(url, status="Queued"):
    return {"url": url, "status": status, "title": url, "options": {}, "folder": "/tmp", "priority": 0}


class RestoreTests(unittest.TestCase):
    def test_nothing_starts_until_every_item_has_been_given_its_session_options(self):
        manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(manager.shutdown, 200)
        order = []
        with mock.patch.object(manager, "_try_start_next", side_effect=lambda *a, **k: order.append("start")):
            state = {
                "items": {"a": saved("https://a.test/1"), "b": saved("https://a.test/2")},
                "pending_ids": ["a", "b"],
            }
            manager.restore_state(state, on_item_restored=lambda new_id: order.append("options"))
        self.assertEqual(order.count("options"), 2)
        self.assertEqual(order.count("start"), 1, order)
        self.assertEqual(order[-1], "start")

    def test_private_and_blank_entries_are_counted_not_restored(self):
        manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(manager.shutdown, 200)
        bad = [dict(saved("https://a.test/p"), private=True), saved(""), "junk"]
        state = {
            "items": {"a": bad[0], "b": bad[1], "c": bad[2], "d": saved("https://a.test/ok", "Done")},
            "pending_ids": ["a", "b", "c", "d"],
        }
        with mock.patch.object(manager, "_try_start_next"):
            restored, skipped = manager.restore_state(state)
        self.assertEqual((restored, skipped), (0, 3))


class RestoreReportTests(unittest.TestCase):
    def _restore(self, items):
        manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(manager.shutdown, 200)
        state = {"items": items, "pending_ids": list(items), "skipped_private": 2}
        with mock.patch.object(manager, "_try_start_next"):
            manager.restore_state(state)
        return manager.last_restore_report

    def test_every_dropped_entry_has_a_reason(self):
        report = self._restore(
            {
                "a": dict(saved("https://a.test/p"), private=True),
                "b": saved(""),
                "c": "junk",
                "d": saved("https://a.test/done", "Completed"),
                "e": saved("https://a.test/ok"),
            }
        )
        self.assertEqual(report.restored, ["https://a.test/ok"])
        self.assertEqual(sorted(reason for _t, reason in report.dropped), ["malformed", "no_url", "private", "status"])
        self.assertEqual(report.private_dropped_earlier, 2)
        text = "\n".join(report.lines())
        self.assertIn("damaged", text)
        self.assertIn("already finished", text)
        self.assertIn("2 private download(s)", text)

    def test_a_missing_folder_is_a_warning_not_a_drop(self):
        item = dict(saved("https://a.test/x"), folder="/no/such/drive/at/all/folder")
        report = self._restore({"a": item})
        self.assertEqual(len(report.restored), 1)
        self.assertEqual(report.dropped, [])
        self.assertTrue(any("folder is missing" in line for line in report.lines()))

    def test_a_clean_restore_has_nothing_to_report(self):
        manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(manager.shutdown, 200)
        with mock.patch.object(manager, "_try_start_next"):
            manager.restore_state({"items": {"a": saved("https://a.test/1")}, "pending_ids": ["a"]})
        self.assertEqual(manager.last_restore_report.lines(), [])


class CoerceBoolTests(unittest.TestCase):
    def test_p08_text_and_numbers_mean_what_they_say(self):
        for value in ("false", "False", "0", "no", "off", " OFF ", 0, False):
            self.assertIs(_coerce_bool(value, True), False, value)
        for value in ("true", "1", "yes", "on", 1, True):
            self.assertIs(_coerce_bool(value, False), True, value)
        for value in ("maybe", "", 2, None, [], 1.5):
            self.assertIs(_coerce_bool(value, True), True, value)
            self.assertIs(_coerce_bool(value, False), False, value)


if __name__ == "__main__":
    unittest.main()
