"""Core: queue restore/shutdown, timers, group status, job files and small guards."""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["MD_REDUCED_MOTION"] = "1"

from pathlib import Path

_HERE = Path(__file__).resolve().parent
for _p in (_HERE.parent / "src", _HERE.parent / "src" / "ui", _HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import _qt_test_setup  # noqa: F401

import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
import theme
import ui_kit
import io
import threading
import time
from contextlib import redirect_stderr
import json
import logging
import re
from unittest.mock import MagicMock, patch
import stat
import motion

app = None


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet('light'))
    ui_kit.set_theme('light')
    motion.reset_cache()


class VerifyingRestoreTests(unittest.TestCase):
    def test_verifying_item_is_restored_as_queued(self):
        from core.queue_manager import QueueManager
        from core.scheduler import SynchronousScheduler
        manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(manager.shutdown, 200)
        state = {"version": 1, "timestamp": 0, "pending_ids": [], "skipped_private": 0, "items": {
            "1": {"status": "Verifying", "url": "https://example.com/v", "title": "T",
                  "folder": tempfile.gettempdir(), "options": {}, "website": "x", "priority": 0},
        }}
        restored, _ = manager.restore_state(state)
        self.assertEqual(restored, 1)              # before the fix this was 0
        # Re-queued like any interrupted download; the scheduler may already
        # have started it, so "Downloading" is fine too - but never "Verifying".
        self.assertIn(next(iter(manager.queue_items.values()))["status"], ("Queued", "Downloading"))


class SaveStateTests(unittest.TestCase):
    def _close(self, saved):
        from PySide6.QtGui import QCloseEvent
        from PySide6.QtWidgets import QMessageBox
        import main
        patchers = [
            patch("history_widget.save_history", return_value=True),
            patch("main.load_settings", return_value={}),
            patch("main.save_settings", return_value=True),
            patch("main.backup_config", return_value=None),
            patch("core.queue_manager.save_queue_state", return_value=saved),
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)
        win = main.DownloaderWindow()
        win._force_exit = True
        with patch.object(win, "_should_hide_to_tray", return_value=False), \
                patch("core.persistence.mark_session_clean") as mark:
            win.closeEvent(QCloseEvent())
        return mark

    def test_save_state_reports_failure(self):
        from core.queue_manager import QueueManager
        from core.scheduler import SynchronousScheduler
        m = QueueManager(scheduler=SynchronousScheduler())
        with patch("core.queue_manager.save_queue_state", return_value=False):
            self.assertFalse(m.save_state())
        with patch("core.queue_manager.save_queue_state", return_value=True):
            self.assertTrue(m.save_state())


class TimerAndJobTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_oneshot_fires_once(self):
        from core.timer import OneShotTimer
        from core.scheduler import SynchronousScheduler
        hits = []
        t = OneShotTimer(0.15, lambda: hits.append(1), SynchronousScheduler())
        t.start(); t.start()
        time.sleep(0.4)
        self.assertEqual(hits, [1])
        hits.clear()
        t.start(); t.stop(); t.start()
        time.sleep(0.4)
        self.assertEqual(hits, [1])
        hits.clear()
        t.start(); t.stop()
        time.sleep(0.4)
        self.assertEqual(hits, [])

    def test_timer_errors_are_logged(self):
        from core.timer import OneShotTimer
        from core.scheduler import SynchronousScheduler
        t = OneShotTimer(0.01, lambda: 1 / 0, SynchronousScheduler())
        with self.assertLogs("core.timer", "ERROR"):
            t.start(); time.sleep(0.2)

    def test_job_files(self):
        from core import job_files as jf
        path = str(self.dir / "j.json")
        ok, _ = jf.export_job_file(path, ["https://a/b"], {"panel": {"proxy": "x"}})
        self.assertTrue(ok and not os.path.exists(path + ".tmp"))
        ok, _, payload = jf.import_job_file(path)
        self.assertTrue(ok)
        with patch.object(jf, "MAX_JOB_FILE_BYTES", 10):
            ok, msg, _ = jf.import_job_file(path)
        self.assertFalse(ok); self.assertIn("too large", msg)

    def test_latent_guards(self):
        from core import format_choice as fc, group_tracker as gt
        self.assertFalse(fc._fits([], None, "not-a-container"))
        g = gt.GroupTracker({}, MagicMock(), MagicMock())
        g.add_child("g1", "a", "T"); g.add_child("g1", "a", "T")
        self.assertEqual(g._groups["g1"]["child_ids"], ["a"])

    def test_stop_from_own_callback(self):
        from core.timer import PeriodicTimer
        from core.scheduler import SynchronousScheduler
        holder = {}
        done = threading.Event()
        def cb():
            holder["t"].stop(); done.set()
        holder["t"] = PeriodicTimer(0.05, cb, SynchronousScheduler())
        with self.assertNoLogs(level="ERROR"):
            holder["t"].start()
            self.assertTrue(done.wait(2))
            time.sleep(0.2)

    def test_group_with_queued_children_is_not_failed(self):
        from core.group_tracker import GroupTracker
        items = {"a": {"status": "Failed"}, "b": {"status": "Queued"}}
        g = GroupTracker(items, MagicMock(), MagicMock())
        g.add_child("g", "a", "T"); g.add_child("g", "b", "T")
        self.assertEqual(g.summary("g")["tag"], "queued")
        items["b"]["status"] = "Done"
        self.assertEqual(g.summary("g")["tag"], "failed")


if __name__ == "__main__":
    unittest.main()


class RetryWithTests(unittest.TestCase):
    def test_fix_actions_by_category(self):
        from core.error_actions import fix_actions_for
        self.assertEqual(fix_actions_for("login")[0][0], "login")
        self.assertEqual(fix_actions_for("age_restricted")[0][0], "login")
        self.assertEqual(fix_actions_for("extraction")[0][0], "update_ytdlp")
        self.assertEqual(fix_actions_for("disk")[0][0], "open_folder")
        self.assertEqual(fix_actions_for("drm"), [])
        self.assertEqual(fix_actions_for(None), [])

    def test_overrides(self):
        from core.error_actions import retry_overrides, apply_overrides
        opts = {"format": "best[height<=480]", "format_sort": ["res"], "proxy": "http://p:1",
                "cookiefile": "/old.txt"}
        out = apply_overrides(opts, retry_overrides("best_quality", opts))
        self.assertEqual(out["format"], "bestvideo*+bestaudio/best")
        self.assertNotIn("format_sort", out)
        self.assertEqual(apply_overrides(opts, retry_overrides("audio_only", opts))["format"], "bestaudio/best")
        self.assertEqual(apply_overrides(opts, retry_overrides("no_proxy", opts))["proxy"], "")
        self.assertIsNone(retry_overrides("no_proxy", {}))
        prof = {"source": "Browser", "browser": "firefox", "browser_profile": None}
        out = apply_overrides(opts, retry_overrides("cookies", opts, prof))
        self.assertNotIn("cookiefile", out)
        self.assertEqual(out["cookiesfrombrowser"], ("firefox", None))
        self.assertIsNone(retry_overrides("cookies", opts, {}))
        self.assertIsNone(retry_overrides("nonsense", opts))
        self.assertEqual(opts["format"], "best[height<=480]")  # input untouched

    def test_manager_retry_applies_overrides_and_keeps_the_rest(self):
        from core.queue_manager import QueueManager
        from core.scheduler import SynchronousScheduler
        m = QueueManager(scheduler=SynchronousScheduler())
        m.set_queue_paused(True) if hasattr(m, "set_queue_paused") else None
        item_id = m.enqueue("https://example.com/v", {"format": "worst", "proxy": "x"},
                            "T", "/tmp", priority="High", auto_start=False)
        m.queue_items[item_id]["status"] = "Failed"
        new_id = m.retry_item(item_id, option_overrides={"format": "bestaudio/best", "proxy": None})
        item = m.queue_items[new_id]
        self.assertEqual(item["options"]["format"], "bestaudio/best")
        self.assertNotIn("proxy", item["options"])
        self.assertEqual(item["priority"], "High")
        self.assertNotIn(item_id, m.queue_items)


class PostRulesQueueTests(unittest.TestCase):
    def test_rules_run_after_completion_and_relocate_the_file(self):
        import shutil, subprocess, tempfile, threading
        from core.queue_manager import QueueManager
        from core.scheduler import SynchronousScheduler
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        src = os.path.join(tmp, "song.webm")
        try:
            failed = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                                     "sine=frequency=440:duration=1", "-c:a", "libopus", src]).returncode
        except FileNotFoundError:
            self.skipTest("needs ffmpeg")
        if failed:
            self.skipTest("ffmpeg can't build the test file")
        m = QueueManager(scheduler=SynchronousScheduler())
        done = threading.Event()
        moves = []
        m.file_relocated.connect(lambda old, new: (moves.append((old, new)), done.set()))
        logs = []
        m.log.connect(logs.append)
        m.set_post_download_rules_provider(lambda: [{"name": "mp3", "kind": "audio", "action": "convert_audio",
                                                     "audio_format": "mp3", "bitrate_kbps": 128}])
        item = {"title": "Song", "website": "youtube.com", "file_path": src, "file_size_bytes": 1}
        m.queue_items["x"] = item
        m._run_post_download_actions("x", item)
        self.assertTrue(done.wait(30), logs)
        self.assertEqual(moves[0][0], src)
        self.assertTrue(moves[0][1].endswith(".mp3"))
        self.assertEqual(item["file_path"], moves[0][1])
        self.assertGreater(item["file_size_bytes"], 1)
        self.assertFalse(os.path.exists(src))

    def test_no_rules_runs_only_the_command(self):
        from core.queue_manager import QueueManager
        from core.scheduler import SynchronousScheduler
        m = QueueManager(scheduler=SynchronousScheduler())
        calls = []
        m._maybe_run_post_download_command = lambda item: calls.append(item["title"])
        m._run_post_download_actions("x", {"title": "T", "file_path": "/nope.mp3"})
        self.assertEqual(calls, ["T"])
        m.set_post_download_rules_provider(lambda: "garbage")      # a bad provider value is ignored
        m._run_post_download_actions("x", {"title": "U", "file_path": "/nope.mp3"})
        self.assertEqual(calls, ["T", "U"])
