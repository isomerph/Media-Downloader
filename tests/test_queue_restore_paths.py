"""Direct tests for the less common ways a saved queue comes back (E12): clips, paused, verifying, lists, bad entries."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _testkit  # noqa: F401
from core.base import SynchronousScheduler
from core.downloads.queue_manager import QueueManager


def saved(url="https://a.test/1", status="Queued", **extra):
    entry = {"url": url, "status": status, "title": "T " + url, "options": {}, "folder": "/tmp", "priority": 0}
    entry.update(extra)
    return entry


class RestorePathTests(unittest.TestCase):
    def setUp(self):
        self.manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(self.manager.shutdown, 200)

    def restore(self, items):
        state = {"items": items, "pending_ids": list(items)}
        with mock.patch.object(self.manager, "_try_start_next"):
            counts = self.manager.restore_state(state)
        return counts, self.manager.last_restore_report

    def only_item(self):
        return next(iter(self.manager.queue_items.values()))

    def test_a_clip_comes_back_as_a_download_range_for_just_the_clip(self):
        self.restore({"a": saved(options={"clip_range": {"start_time": 5.0, "end_time": 9.5}})})
        options = self.only_item()["options"]
        self.assertNotIn("clip_range", options)
        self.assertEqual(options["download_ranges"](None, None), [{"start_time": 5.0, "end_time": 9.5}])

    def test_a_clip_without_an_end_runs_to_the_end(self):
        self.restore({"a": saved(options={"clip_range": {"start_time": 3.0, "end_time": None}})})
        (span,) = self.only_item()["options"]["download_ranges"](None, None)
        self.assertEqual((span["start_time"], span["end_time"]), (3.0, float("inf")))

    def test_list_valued_options_become_sets_again(self):
        options = {
            "sponsorblock_remove": ["sponsor", "intro"],
            "postprocessors": [{"key": "SponsorBlock", "categories": ["sponsor"]}, "junk"],
        }
        self.restore({"a": saved(options=options)})
        restored = self.only_item()["options"]
        self.assertEqual(restored["sponsorblock_remove"], {"sponsor", "intro"})
        self.assertEqual(restored["postprocessors"][0]["categories"], {"sponsor"})

    def test_a_paused_item_stays_paused_and_does_not_wait_to_start(self):
        self.restore({"a": saved(status="Paused")})
        item = self.only_item()
        self.assertEqual(item["status"], "Paused")
        self.assertEqual(list(self.manager.pending_ids), [])

    def test_a_verifying_item_goes_back_to_queued(self):
        self.restore({"a": saved(status="Verifying")})
        self.assertEqual(self.only_item()["status"], "Queued")

    def test_a_missing_folder_is_reported_as_a_warning_but_the_item_is_kept(self):
        with tempfile.TemporaryDirectory() as d:
            gone = str(Path(d) / "no" / "such" / "folder")
            (restored, _), report = self.restore({"a": saved(folder=gone)})
        self.assertEqual(restored, 1)
        self.assertTrue(any("folder is missing" in w for w in report.warnings), report.warnings)

    def test_a_finished_status_is_dropped_with_a_reason(self):
        (restored, _), report = self.restore({"a": saved(status="Completed")})
        self.assertEqual(restored, 0)
        self.assertEqual(report.dropped[0][1], "status")

    def test_an_entry_missing_its_status_does_not_stop_the_others(self):
        broken = saved()
        del broken["status"]
        (restored, _), report = self.restore({"a": broken, "b": saved("https://a.test/2")})
        self.assertEqual(restored, 1)
        self.assertIn("error", [reason for _t, reason in report.dropped])

    def test_the_report_lists_only_what_was_not_restored(self):
        _counts, report = self.restore({"a": saved(status="Completed"), "b": saved("https://a.test/2")})
        self.assertTrue(report)
        self.assertEqual(len(report.lines()), 1)  # only what was NOT restored is listed
        self.assertIn("Not restored", report.lines()[0])


if __name__ == "__main__":
    unittest.main()
