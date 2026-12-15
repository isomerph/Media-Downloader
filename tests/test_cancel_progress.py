"""Q16/Q19/Q23/Q25: a late cancel keeps the finished file and reports Canceled; progress stays within 0-100."""

import threading
import unittest

import _testkit  # noqa: F401
from core.base import SynchronousScheduler
from core.downloads.queue_manager import QueueManager
from core.downloads.workers import CancelledError, DownloadWorker


class WorkerHookTests(unittest.TestCase):
    def worker(self, cancelled):
        event = threading.Event()
        if cancelled:
            event.set()
        w = DownloadWorker("i", "http://x/y", {}, event, lambda: False)
        w.events = {"ready": [], "progress": []}
        w.signals.file_ready.connect(lambda *a: w.events["ready"].append(a))
        w.signals.progress.connect(lambda *a: w.events["progress"].append(a))
        return w

    def test_a_cancel_on_the_finished_event_keeps_the_file_path(self):
        w = self.worker(cancelled=True)
        w._progress_hook({"status": "finished", "filename": "/tmp/done.mp4", "info_dict": {}})
        self.assertEqual(w.events["ready"], [("i", "/tmp/done.mp4")])

    def test_a_cancel_while_downloading_stops_it(self):
        w = self.worker(cancelled=True)
        with self.assertRaises(CancelledError):
            w._progress_hook({"status": "downloading", "downloaded_bytes": 1, "total_bytes": 10})

    def test_a_cancel_between_steps_of_post_processing_stops_it(self):
        w = self.worker(cancelled=True)
        with self.assertRaises(CancelledError):
            w._postprocessor_hook({"status": "started", "postprocessor": "Merger"})


class ProgressClampTests(unittest.TestCase):
    def test_percentage_is_always_between_0_and_100(self):
        manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(manager.shutdown, 200)
        manager.queue_items["a"] = {"status": "Downloading", "url": "u", "title": "T", "options": {}, "priority": 0}
        for value, want in (
            (103.2, 100.0),
            (-5, 0.0),
            (float("nan"), 0.0),
            (float("inf"), 0.0),
            (None, 0.0),
            ("x", 0.0),
            (42.5, 42.5),
        ):
            manager._on_progress("a", value, None, None, 1000, 5)
            self.assertEqual(manager.queue_items["a"]["percentage"], want, value)

    def test_q25_a_bad_speed_or_eta_cannot_break_the_update(self):
        manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(manager.shutdown, 200)
        manager.queue_items["a"] = {"status": "Downloading", "url": "u", "title": "T", "options": {}, "priority": 0}
        for speed, eta in ((None, None), ("fast", "soon"), (float("nan"), -1), (-5, 10**12), (object(), object())):
            manager._on_progress("a", 10, None, None, speed, eta)
        self.assertEqual(manager.queue_items["a"]["percentage"], 10.0)


if __name__ == "__main__":
    unittest.main()
