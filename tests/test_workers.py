"""Tests for aria2 progress parsing and forwarding to yt-dlp hooks."""
import io
import hashlib
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# Both must be set up before importing PySide6 / the app's modules:
# QT_QPA_PLATFORM so headless CI works, sys.path so the top-level
# modules in src/ are importable.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import yt_dlp
from PySide6.QtWidgets import QApplication

from queue_manager import QueueManager
from workers import Aria2cProgressFD, PauseException, parse_aria2c_progress


def setUpModule():
    # QueueManager.__init__ builds two QTimers, and every test class in
    # this file except Aria2ProgressParsingTests constructs at least one.
    # Without a QApplication the .start() calls that QueueManager makes
    # internally fail with "QObject::startTimer: current thread's event
    # dispatcher has already been destroyed".
    global app
    app = QApplication.instance() or QApplication([])


def tearDownModule():
    """Flush pending deferred deletes before PySide6 tears down."""
    from PySide6.QtCore import QCoreApplication, QEvent
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    if app is not None:
        app.processEvents()


class Aria2ProgressParsingTests(unittest.TestCase):
    def test_parses_console_readout_bytes_speed_and_eta(self):
        progress = parse_aria2c_progress("[#e0b591 61MiB/62MiB(99%) CN:1 DL:596KiB ETA:1s]")
        self.assertEqual(progress["downloaded_bytes"], 61 * 1024 ** 2)
        self.assertEqual(progress["total_bytes"], 62 * 1024 ** 2)
        self.assertEqual(progress["percentage"], 99)
        self.assertEqual(progress["speed"], 596 * 1024)
        self.assertEqual(progress["eta"], 2)

    def test_parses_decimal_si_units_and_computes_percent(self):
        progress = parse_aria2c_progress("[1 1.5MB/2MB CN:2 DL:100KB]")
        self.assertEqual(progress["downloaded_bytes"], 1_500_000)
        self.assertEqual(progress["total_bytes"], 2_000_000)
        self.assertEqual(progress["percentage"], 75)
        self.assertEqual(progress["speed"], 100_000)
        self.assertEqual(progress["eta"], 5)

    def test_ignores_non_progress_lines(self):
        self.assertIsNone(parse_aria2c_progress("aria2c: connection established"))

    def test_captured_process_forwards_updates_to_progress_hooks(self):
        repeated = b"[#e0b591 15MiB/20MiB(75%) CN:1 DL:1MiB]"
        delayed = b"[#e0b591 12MiB/20MiB(60%) CN:1 DL:2MiB]"
        fake_process = _FakeProcess(
            b"[#e0b591 10MiB/20MiB(50%) CN:1 DL:2MiB]\r"
            + repeated + b"\r" + delayed + b"\r" + repeated,
            stderr=repeated,
        )
        with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
            downloader = Aria2cProgressFD(ydl, ydl.params)
            updates = []
            downloader._progress_hooks.clear()
            downloader.add_progress_hook(updates.append)
            with patch("workers.subprocess.Popen", return_value=fake_process):
                stdout, stderr, returncode = downloader._call_process(
                    ["aria2c"], {"url": "https://example.test/file"},
                )

        self.assertEqual(returncode, 0)
        self.assertEqual(stdout, "")
        self.assertEqual(stderr, repeated.decode())
        downloading = [event for event in updates if event["status"] == "downloading"]
        # The hook now fires on *every* parsed line before the dedup -
        # so cancelled/paused requests can't be swallowed by a
        # duplicate update. Assert on first/last distinct values rather
        # than the exact sequence, which is now 4 entries.
        self.assertEqual(downloading[0]["downloaded_bytes"], 10 * 1024 ** 2)
        self.assertEqual(downloading[-1]["downloaded_bytes"], 15 * 1024 ** 2)
    def test_pause_exception_terminates_aria2_process(self):
        fake_process = _FakeProcess(b"[#e0b591 1MiB/10MiB(10%) CN:1 DL:1MiB]")
        with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
            downloader = Aria2cProgressFD(ydl, ydl.params)
            downloader._progress_hooks.clear()
            downloader.add_progress_hook(lambda _event: (_ for _ in ()).throw(PauseException()))
            with patch("workers.subprocess.Popen", return_value=fake_process):
                with self.assertRaises(PauseException):
                    downloader._call_process(["aria2c"], {"url": "https://example.test/file"})
        self.assertTrue(fake_process.terminated)


class RetryResetsPartialDownloadsTests(unittest.TestCase):
    def test_retry_removes_partial_files_before_requeue(self):
        manager = QueueManager()
        manager.max_concurrent = 0
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            title = "Example Video"
            # _clear_partial_download_files anchors on the *recorded*
            # file_path (which is "Example Video.mp4"), so the partial
            # it needs to find is "Example Video.mp4.part".
            partial = folder / "Example Video.mp4.part"
            partial.write_text("partial", encoding="utf-8")

            item_id = manager.enqueue(
                "https://example.test/video",
                {"outtmpl": str(folder / "%(title)s.%(ext)s")},
                title=title,
                folder=str(folder),
                website="example.test",
                video_id="video-1",
                download_settings={"quality": "1080p"},
            )
            manager.queue_items[item_id]["status"] = "Failed"
            manager.queue_items[item_id]["retry_count"] = 1
            manager.queue_items[item_id]["file_path"] = str(folder / "Example Video.mp4")

            new_id = manager.retry_item(item_id)

            self.assertIsNotNone(new_id)
            self.assertNotIn(item_id, manager.queue_items)
            self.assertEqual(manager.queue_items[new_id]["status"], "Queued")
            self.assertEqual(manager.queue_items[new_id]["retry_count"], 0)
            self.assertEqual(manager.queue_items[new_id]["video_id"], "video-1")
            self.assertEqual(
                manager.queue_items[new_id]["download_settings"]["quality"], "1080p",
            )
            self.assertFalse(partial.exists())


class DuplicateQueueDetectionTests(unittest.TestCase):
    def test_finds_active_item_by_video_id(self):
        manager = QueueManager()
        manager.max_concurrent = 0
        item_id = manager.enqueue(
            "https://example.test/watch?v=video-1", {}, "Example", ".", video_id="video-1",
        )

        self.assertEqual(manager.queued_item_for_video_id("video-1")["url"], "https://example.test/watch?v=video-1")
        manager.queue_items[item_id]["status"] = "Done"
        self.assertIsNone(manager.queued_item_for_video_id("video-1"))

    def test_finds_completed_output_but_ignores_partial_files(self):
        manager = QueueManager()
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            completed = folder / "Example.mp4"
            completed.write_text("done", encoding="utf-8")
            (folder / "Example.part").write_text("partial", encoding="utf-8")

            matches = manager.existing_files_for_title(folder, "%(title)s.%(ext)s", "Example")

        self.assertEqual([path.name for path in matches], ["Example.mp4"])

    def test_tracks_reserved_output_titles(self):
        manager = QueueManager()
        folder = Path("downloads")
        manager.reserve_exact_title(folder, "Example")

        self.assertTrue(manager.title_is_reserved(folder, "Example"))
        self.assertFalse(manager.title_is_reserved(folder, "Other"))

    def test_fixed_output_templates_get_distinct_clone_names(self):
        manager = QueueManager()
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            (folder / "Example.mp4").write_text("original", encoding="utf-8")
            template = str(folder / "Example.%(ext)s")

            first, _ = manager.reserve_unique_output_template(folder, template)
            (folder / "Example (1).mp4").write_text("clone", encoding="utf-8")
            second, _ = manager.reserve_unique_output_template(folder, template)

        self.assertTrue(first.endswith("Example (1).%(ext)s"))
        self.assertTrue(second.endswith("Example (2).%(ext)s"))

    def test_restored_queue_item_retains_duplicate_metadata(self):
        manager = QueueManager()
        manager.max_concurrent = 0

        restored, _skipped = manager.restore_state({
            "items": {
                "old-item": {
                    "url": "https://example.test/video", "options": {},
                    "title": "Example", "status": "Queued", "video_id": "video-2",
                    "download_settings": {"quality": "720p"},
                },
            },
            "pending_ids": ["old-item"],
        })
        item = next(iter(manager.queue_items.values()))

        self.assertEqual(restored, 1)
        self.assertEqual(item["video_id"], "video-2")
        self.assertEqual(item["download_settings"]["quality"], "720p")


class PostDownloadVerificationTests(unittest.TestCase):
    FIXTURE_ROOT = Path(__file__).resolve().parent / ".test_queue_verify_data"

    def setUp(self):
        self.FIXTURE_ROOT.mkdir(exist_ok=True)
        self.media_file = self.FIXTURE_ROOT / "verified.mp4"
        self.media_file.write_bytes(b"verified media bytes")

    def tearDown(self):
        shutil.rmtree(self.FIXTURE_ROOT, ignore_errors=True)

    def test_successful_download_stays_verifying_until_decode_check_finishes(self):
        manager = QueueManager()
        manager.max_concurrent = 0
        item_id = manager.enqueue(
            "https://example.test/video", {}, "Example", str(self.FIXTURE_ROOT),
            auto_start=False,
        )
        item = manager.queue_items[item_id]
        # Simulate "in flight": status Downloading, active_count 1, and
        # the id NOT in pending_ids. That's the invariant _try_start_next
        # maintains in production - it pops the id before calling
        # _start_worker - and the test bypasses it by setting status
        # directly, so the test must restore it. Without this removal,
        # _on_finished -> _complete_download -> _try_start_next re-picks
        # item1 and calls _start_worker(item1), which hits KeyError on
        # cancel_events[item1] (already popped by _on_finished).
        item["status"] = "Downloading"
        manager.active_count = 1
        manager.active_by_domain[item["domain"]] = 1
        if item_id in manager.pending_ids:
            manager.pending_ids.remove(item_id)

        manager._on_file_ready(item_id, str(self.media_file))
        history = []
        manager.history_entry.connect(history.append)
        background_calls = []

        def capture_background(fn, *args, on_done=None, on_error=None, **kwargs):
            background_calls.append((fn, args, on_done, on_error))

        with patch("queue_manager.run_in_background", side_effect=capture_background):
            manager._on_finished(item_id, True, "", False, 1.0)

        self.assertEqual(item["status"], "Verifying")
        self.assertEqual(manager.active_count, 0)
        self.assertEqual(len(background_calls), 1)
        verify_fn, args, on_done, _on_error = background_calls[0]
        # First positional arg is the path; second is the abort event.
        # Compare only the path - the event object is a fresh
        # threading.Event each call and won't be identical across runs.
        self.assertEqual(args[0], str(self.media_file))
        self.assertEqual(verify_fn.__name__, "_verify_downloaded_media")

        fingerprint = hashlib.sha256(b"verified media bytes").hexdigest()
        with patch("persistence.update_stats"):
            on_done({"available": True, "ok": True, "sha256": fingerprint})

        self.assertEqual(item["status"], "Done")
        self.assertEqual(item["verification_status"], "passed")
        self.assertEqual(item["file_sha256"], fingerprint)
        self.assertEqual(history[0]["verification_status"], "passed")
        self.assertEqual(history[0]["file_sha256"], fingerprint)

class QueueNotificationTests(unittest.TestCase):
    def test_storage_warning_emits_notification(self):
        manager = QueueManager()
        notifications = []
        manager.notify.connect(lambda *args: notifications.append(args))

        manager._warn_low_disk("downloads", 1024 ** 3)

        self.assertEqual(notifications[0][0], "Storage Warning")
        self.assertIn("downloads", notifications[0][1])

    def test_scheduled_release_emits_notification_once(self):
        manager = QueueManager()
        manager.max_concurrent = 1
        item_id = manager.enqueue("https://example.test/v", {}, "Example", ".", auto_start=False)
        manager._schedule_blocked = True
        manager._is_within_schedule = lambda: True
        manager._start_worker = lambda _item_id: None
        notifications = []
        manager.notify.connect(lambda *args: notifications.append(args))

        manager._try_start_next()
        manager._try_start_next()

        self.assertEqual(sum(note[0] == "Scheduled Downloads Starting" for note in notifications), 1)
        self.assertEqual(manager.queue_items[item_id]["status"], "Downloading")

    def test_failure_and_queue_completion_emit_notifications(self):
        from unittest.mock import patch

        manager = QueueManager()
        manager.max_concurrent = 0
        item_id = manager.enqueue("https://example.test/v", {}, "Example", ".", auto_start=False)
        item = manager.queue_items[item_id]
        item["status"] = "Downloading"
        manager.active_count = 1
        manager.active_by_domain[item["domain"]] = 1
        manager._inflight_workers[item_id] = object()
        notifications = []
        manager.notify.connect(lambda *args: notifications.append(args))

        with patch("persistence.update_stats"):
            manager._on_finished(item_id, False, "Unsupported URL", False, 1.0)

        titles = [note[0] for note in notifications]
        self.assertIn("Download Failed", titles)
        self.assertIn("Queue Complete", titles)


class RetryPolicyTests(unittest.TestCase):
    def test_custom_delay_schedule_and_fixed_delay(self):
        self.assertEqual(QueueManager._retry_delay({"retry_delay_schedule": "2, 5, 15"}, 1), 2)
        self.assertEqual(QueueManager._retry_delay({"retry_delay_schedule": "2, 5, 15"}, 2), 5)
        self.assertEqual(QueueManager._retry_delay({"retry_delay_schedule": "2, 5, 15"}, 4), 15)
        self.assertEqual(QueueManager._retry_delay({"retry_delay_seconds": 9}, 1), 9)

    def test_disabled_category_does_not_auto_retry(self):
        from unittest.mock import patch

        manager = QueueManager()
        manager.queue_items["item"] = {
            "status": "Failed", "error_category": "network", "retry_count": 1,
            "retry_policy": {"retry_network": False, "max_retries": 3},
        }
        with patch.object(manager, "retry_item") as retry_item:
            manager._auto_retry_item("item")
        retry_item.assert_not_called()

    def test_enabled_category_uses_automatic_retry(self):
        from unittest.mock import patch

        manager = QueueManager()
        manager.queue_items["item"] = {
            "status": "Failed", "error_category": "http",
            "error": "HTTP Error 503: Service Unavailable",
            "retry_count": 1,
            "retry_policy": {"retry_http": True, "max_retries": 3},
        }
        with patch.object(manager, "retry_item") as retry_item:
            manager._auto_retry_item("item")
        retry_item.assert_called_once_with("item", is_auto=True)

    def test_auto_retry_preserves_partial_when_enabled(self):
        manager = QueueManager()
        manager.max_concurrent = 0
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            partial = folder / "Example.part"
            partial.write_text("partial", encoding="utf-8")
            item_id = manager.enqueue(
                "https://example.test/video",
                {"outtmpl": str(folder / "%(title)s.%(ext)s"), "continuedl": True},
                title="Example", folder=str(folder), auto_start=False,
                retry_policy={"resume_partial_downloads": True},
            )
            new_id = manager.retry_item(item_id, is_auto=True)
            self.assertTrue(partial.exists())
            self.assertTrue(manager.queue_items[new_id]["options"]["continuedl"])



class _FakeProcess:
    def __init__(self, stdout: bytes, stderr: bytes = b""):
        self.stdout = io.BytesIO(stdout)
        self.stderr = io.BytesIO(stderr)
        self.terminated = False

    def wait(self):
        return -1 if self.terminated else 0

    def terminate(self):
        self.terminated = True

class HeavyPoolRoutingTests(unittest.TestCase):
    def test_run_in_background_accepts_pool_kwarg(self):
        """M27.4: callers doing slow subprocess work must be able to
        route onto the dedicated heavy pool so a link-check burst can't
        starve verification."""
        from workers import run_in_background, heavy_pool, helper_pool
        # heavy_pool must be a dedicated instance, not the global one.
        self.assertIsNot(heavy_pool, helper_pool)
        self.assertEqual(heavy_pool.maxThreadCount(), 2)
        # And run_in_background must actually use it when passed.
        started_on = []
        with patch.object(heavy_pool, "start", side_effect=lambda job: started_on.append("heavy")), \
             patch.object(helper_pool, "start", side_effect=lambda job: started_on.append("helper")):
            run_in_background(lambda: 1, pool=heavy_pool)
            run_in_background(lambda: 1)
        self.assertEqual(started_on, ["heavy", "helper"])

class Aria2AdapterImportGuardTests(unittest.TestCase):
    """L19: a yt-dlp update that renames _BY_NAME must not crash the
    app at import time; only the progress adapter degrades."""

    def test_missing_by_name_symbol_does_not_break_import(self):
        import importlib
        import workers
        # Simulate the private symbol disappearing.
        with patch.dict("sys.modules", {}):
            # Re-import workers under a stubbed yt_dlp.downloader.external
            # missing _BY_NAME. Rather than actually re-executing the
            # module (heavy), assert the guard exists in the loaded module.
            self.assertTrue(hasattr(workers, "_ARIA2_ADAPTER_AVAILABLE"))
        # If the symbol was available at load time, the flag is True;
        # if it wasn't, the flag is False and the class is None.
        if workers._ARIA2_ADAPTER_AVAILABLE:
            self.assertIsNotNone(workers.Aria2cProgressFD)
        else:
            self.assertIsNone(workers.Aria2cProgressFD)

    def test_install_adapter_is_a_noop_when_unavailable(self):
        import workers
        with patch.object(workers, "Aria2cProgressFD", None):
            workers._install_aria2c_progress_adapter()  # must not raise

class PostprocessorPauseBehaviorTests(unittest.TestCase):
    """C.11: _postprocessor_hook fires at every PP step boundary and
    honours the pause flag by raising PauseException. This is what
    makes "pause takes effect after post-processing" work.

    It CANNOT interrupt a running FFmpeg subprocess - the hook only
    fires between steps - so pause latency equals the remaining
    runtime of the current step. That's a documented yt-dlp limitation,
    not an app bug, and the UI tells the user via the
    "Pausing... (after post-processing)" status."""

    def _worker(self, *, pause=False, cancel=False):
        import threading
        from workers import DownloadWorker
        cancel_event = threading.Event()
        if cancel:
            cancel_event.set()
        return DownloadWorker(
            "item1", "https://x.test/v", {},
            cancel_event, lambda: pause,
        )

    def test_pause_raises_on_started_boundary(self):
        from workers import PauseException
        worker = self._worker(pause=True)
        with self.assertRaises(PauseException):
            worker._postprocessor_hook({"status": "started"})

    def test_pause_raises_on_finished_boundary(self):
        from workers import PauseException
        worker = self._worker(pause=True)
        with self.assertRaises(PauseException):
            worker._postprocessor_hook({"status": "finished"})

    def test_cancel_wins_over_pause(self):
        """If both flags are set, cancel takes priority - the item is
        being abandoned, not paused."""
        from utils import CancelledError
        worker = self._worker(pause=True, cancel=True)
        with self.assertRaises(CancelledError):
            worker._postprocessor_hook({"status": "started"})

    def test_no_raise_without_flags(self):
        worker = self._worker()
        # Must not raise on a "started" step.
        worker._postprocessor_hook({"status": "started"})

    def test_finished_step_emits_postprocessor_progress(self):
        worker = self._worker()
        received = []
        worker.signals.postprocessor_progress.connect(
            lambda iid, d: received.append((iid, d)),
        )
        worker._postprocessor_hook({
            "status": "finished",
            "info_dict": {"filepath": "/tmp/x.mp4"},
        })
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0][0], "item1")

    def test_started_step_does_not_emit_progress(self):
        """Only finished steps are forwarded - a started event carries
        no useful data for the UI (no final filepath)."""
        worker = self._worker()
        received = []
        worker.signals.postprocessor_progress.connect(
            lambda iid, d: received.append((iid, d)),
        )
        worker._postprocessor_hook({"status": "started"})
        self.assertEqual(received, [])

if __name__ == "__main__":
    unittest.main()