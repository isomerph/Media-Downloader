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
