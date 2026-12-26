"""Queue and storage tests (merged from: test_core_queue_and_timers, test_core_persistence_and_stats, test_sqlite_storage, test_named_queues).

- Core: queue restore/shutdown, timers, group status, job files and small guards.
- Core: persistence, stats analytics, diagnostics, update checker and small utility guards.
- History and queue state live in SQLite; old JSON files are imported once.
- Named queues: each has its own parallel limit, pause switch and weekly time window.
"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


os.environ["MD_REDUCED_MOTION"] = "1"


from pathlib import Path

_HERE = Path(__file__).resolve().parent


for _p in (_HERE.parent / "src", _HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


import _testkit
from _testkit import FFMPEG, need_ffmpeg

_testkit.install_quiet_qt_handler()  # quiet Qt messages; imports also put src/ and src/ui on sys.path


import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QApplication

from main_patch import main_patch
from ui.toolkit import kit as motion
from ui.toolkit import kit as theme
from ui.toolkit import kit as ui_kit

app = None


def _setup_core_queue_and_timers():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet("light"))
    ui_kit.set_theme("light")
    motion.reset_cache()


class VerifyingRestoreTests(unittest.TestCase):
    def test_verifying_item_is_restored_as_queued(self):
        from core.base import SynchronousScheduler
        from core.downloads.queue_manager import QueueManager

        manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(manager.shutdown, 200)
        state = {
            "version": 1,
            "timestamp": 0,
            "pending_ids": [],
            "skipped_private": 0,
            "items": {
                "1": {
                    "status": "Verifying",
                    "url": "https://example.com/v",
                    "title": "T",
                    "folder": tempfile.gettempdir(),
                    "options": {},
                    "website": "x",
                    "priority": 0,
                },
            },
        }
        restored, _ = manager.restore_state(state)
        self.assertEqual(restored, 1)  # before the fix this was 0
        # Re-queued like any interrupted download; the scheduler may already
        # have started it, so "Downloading" is fine too - but never "Verifying".
        self.assertIn(next(iter(manager.queue_items.values()))["status"], ("Queued", "Downloading"))


class SaveStateTests(unittest.TestCase):
    def _close(self, saved):
        from PySide6.QtGui import QCloseEvent
        from PySide6.QtWidgets import QMessageBox

        from ui import main

        patchers = [
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            main_patch("load_settings", return_value={}),
            main_patch("save_settings", return_value=True),
            main_patch("backup_config", return_value=None),
            patch("core.downloads.state_store.save_queue_state", return_value=saved),
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)
        win = main.DownloaderWindow()
        win._force_exit = True
        with (
            patch.object(win, "_should_hide_to_tray", return_value=False),
            patch("core.base.mark_session_clean") as mark,
        ):
            win.closeEvent(QCloseEvent())
        return mark

    def test_save_state_reports_failure(self):
        from core.base import SynchronousScheduler
        from core.downloads.queue_manager import QueueManager

        m = QueueManager(scheduler=SynchronousScheduler())
        with patch("core.downloads.state_store.save_queue_state", return_value=False):
            self.assertFalse(m.save_state())
        with patch("core.downloads.state_store.save_queue_state", return_value=True):
            self.assertTrue(m.save_state())


class TimerAndJobTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_oneshot_fires_once(self):
        from core.base import OneShotTimer, SynchronousScheduler

        hits = []
        t = OneShotTimer(0.15, lambda: hits.append(1), SynchronousScheduler())
        t.start()
        t.start()
        time.sleep(0.4)
        self.assertEqual(hits, [1])
        hits.clear()
        t.start()
        t.stop()
        t.start()
        time.sleep(0.4)
        self.assertEqual(hits, [1])
        hits.clear()
        t.start()
        t.stop()
        time.sleep(0.4)
        self.assertEqual(hits, [])

    def test_timer_errors_are_logged(self):
        from core.base import OneShotTimer, SynchronousScheduler

        t = OneShotTimer(0.01, lambda: 1 / 0, SynchronousScheduler())
        with self.assertLogs("core.events", "ERROR"):
            t.start()
            time.sleep(0.2)

    def test_job_files(self):
        from core.downloads import job_files as jf

        path = str(self.dir / "j.json")
        ok, _ = jf.export_job_file(path, ["https://a/b"], {"panel": {"proxy": "x"}})
        self.assertTrue(ok and not os.path.exists(path + ".tmp"))
        ok, _, payload = jf.import_job_file(path)
        self.assertTrue(ok)
        with patch.object(jf, "MAX_JOB_FILE_BYTES", 10):
            ok, msg, _ = jf.import_job_file(path)
        self.assertFalse(ok)
        self.assertIn("too large", msg)

    def test_latent_guards(self):
        from core.downloads import queue_manager as gt
        from core.processing import media as fc

        self.assertFalse(fc._fits([], None, "not-a-container"))
        g = gt.GroupTracker({}, MagicMock(), MagicMock())
        g.add_child("g1", "a", "T")
        g.add_child("g1", "a", "T")
        self.assertEqual(g._groups["g1"]["child_ids"], ["a"])

    def test_stop_from_own_callback(self):
        from core.base import PeriodicTimer, SynchronousScheduler

        holder = {}
        done = threading.Event()

        def cb():
            holder["t"].stop()
            done.set()

        holder["t"] = PeriodicTimer(0.05, cb, SynchronousScheduler())
        with self.assertNoLogs(level="ERROR"):
            holder["t"].start()
            self.assertTrue(done.wait(2))
            time.sleep(0.2)

    def test_group_with_queued_children_is_not_failed(self):
        from core.downloads.queue_manager import GroupTracker

        items = {"a": {"status": "Failed"}, "b": {"status": "Queued"}}
        g = GroupTracker(items, MagicMock(), MagicMock())
        g.add_child("g", "a", "T")
        g.add_child("g", "b", "T")
        self.assertEqual(g.summary("g")["tag"], "queued")
        items["b"]["status"] = "Done"
        self.assertEqual(g.summary("g")["tag"], "failed")


class RetryWithTests(unittest.TestCase):
    def test_fix_actions_by_category(self):
        from core.utils import fix_actions_for

        self.assertEqual(fix_actions_for("login")[0][0], "login")
        self.assertEqual(fix_actions_for("age_restricted")[0][0], "login")
        self.assertEqual(fix_actions_for("extraction")[0][0], "update_ytdlp")
        self.assertEqual(fix_actions_for("disk")[0][0], "open_folder")
        self.assertEqual(fix_actions_for("drm"), [])
        self.assertEqual(fix_actions_for(None), [])

    def test_overrides(self):
        from core.utils import apply_overrides, retry_overrides

        opts = {"format": "best[height<=480]", "format_sort": ["res"], "proxy": "http://p:1", "cookiefile": "/old.txt"}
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
        from core.base import SynchronousScheduler
        from core.downloads.queue_manager import QueueManager

        m = QueueManager(scheduler=SynchronousScheduler())
        m.set_queue_paused(True) if hasattr(m, "set_queue_paused") else None
        item_id = m.enqueue(
            "https://example.com/v", {"format": "worst", "proxy": "x"}, "T", "/tmp", priority="High", auto_start=False
        )
        m.queue_items[item_id]["status"] = "Failed"
        new_id = m.retry_item(item_id, option_overrides={"format": "bestaudio/best", "proxy": None})
        item = m.queue_items[new_id]
        self.assertEqual(item["options"]["format"], "bestaudio/best")
        self.assertFalse(item["options"].get("proxy"))
        self.assertEqual(item["priority"], "High")
        self.assertNotIn(item_id, m.queue_items)


class PostRulesQueueTests(unittest.TestCase):
    def test_rules_run_after_completion_and_relocate_the_file(self):
        import shutil
        import tempfile
        import threading

        from core.base import SynchronousScheduler
        from core.downloads.queue_manager import QueueManager

        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        src = os.path.join(tmp, "song.webm")
        try:
            failed = subprocess.run(
                [
                    FFMPEG,
                    "-y",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:duration=1",
                    "-c:a",
                    "libopus",
                    src,
                ]
            ).returncode
        except FileNotFoundError:
            need_ffmpeg(self)
            raise
        if failed:
            self.fail("ffmpeg can't build the test file")
        m = QueueManager(scheduler=SynchronousScheduler())
        done = threading.Event()
        moves = []
        m.file_relocated.connect(lambda old, new: (moves.append((old, new)), done.set()))
        logs = []
        m.log.connect(logs.append)
        m.set_post_download_rules_provider(
            lambda: [
                {"name": "mp3", "kind": "audio", "action": "convert_audio", "audio_format": "mp3", "bitrate_kbps": 128}
            ]
        )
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
        from core.base import SynchronousScheduler
        from core.downloads.queue_manager import QueueManager

        m = QueueManager(scheduler=SynchronousScheduler())
        calls = []
        m._completion._maybe_run_post_download_command = lambda item: calls.append(item["title"])
        m._run_post_download_actions("x", {"title": "T", "file_path": "/nope.mp3"})
        self.assertEqual(calls, ["T"])
        m.set_post_download_rules_provider(lambda: "garbage")  # a bad provider value is ignored
        m._run_post_download_actions("x", {"title": "U", "file_path": "/nope.mp3"})
        self.assertEqual(calls, ["T", "U"])


import json
import os
import sys
import zipfile
from datetime import UTC, datetime

from core import base as persistence
from core import base as timer
from core.base import SynchronousScheduler
from core.processing import media as fc
from core.processing import media as ps


def _stored_queue_text(directory):
    """The queue state exactly as written to the database."""
    import contextlib
    import sqlite3

    with contextlib.closing(sqlite3.connect(str(Path(directory) / "mdu.sqlite3"))) as conn:
        return conn.execute("SELECT value FROM kv WHERE key='queue_state'").fetchone()[0]


class BatteryHoldTests(unittest.TestCase):
    def test_on_battery_reads_the_power_status(self):
        from core.utils import on_battery

        self.assertTrue(on_battery(lambda: 0))
        self.assertFalse(on_battery(lambda: 1))
        self.assertFalse(on_battery(lambda: 255))  # unknown is treated as plugged in
        self.assertFalse(on_battery(lambda: 1 / 0))  # a failing check never holds the queue

    def test_the_battery_hold_stops_the_queue_and_resume_all_overrides_it(self):
        m = QueueManager(scheduler=SynchronousScheduler())
        logs = []
        m.log.connect(logs.append)
        m.set_battery_hold(True)
        self.assertTrue(m.battery_hold)
        m.set_battery_hold(True)
        self.assertEqual(len(logs), 1)  # no repeat message
        m.resume_all()
        self.assertFalse(m.battery_hold)
        m.set_battery_hold(True)
        m.set_battery_hold(False)
        self.assertFalse(m.battery_hold)


class TmpPaths(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        for name, fname in (
            ("STATS_PATH", "stats.json"),
            ("DOWNLOAD_PROFILES_PATH", "dp.json"),
            ("QUEUE_STATE_PATH", "q.json"),
            ("HISTORY_PATH", "h.json"),
        ):
            p = patch.object(persistence, name, self.dir / fname)
            p.start()
            self.addCleanup(p.stop)


class UtilityGuardTests(unittest.TestCase):
    def test_nan_and_inf_durations_rejected(self):
        for bad in ("nan", "inf", "-inf"):
            for field in ("duration_min", "duration_max"):
                with self.assertRaises(ValueError):
                    ps.validate_filters(ps.PlaylistFilters(**{field: bad}), 5)

    def test_normal_durations_still_accepted(self):
        ps.validate_filters(ps.PlaylistFilters(duration_min="0", duration_max="3600.5"), 5)

    def test_non_numeric_height_does_not_crash(self):
        fmts = [
            {"format_id": "1", "height": "N/A", "ext": "mp4", "vcodec": "avc1", "acodec": "none"},
            {"format_id": "2", "height": 720, "ext": "mp4", "vcodec": "avc1", "acodec": "none"},
        ]
        self.assertEqual(fc.available_heights(fmts), [720])
        fc.container_choices(fmts, 720)  # must not raise

    def test_timers_accept_delete_later(self):
        for cls in (timer.PeriodicTimer, timer.OneShotTimer):
            t = cls(60, lambda: None, SynchronousScheduler())
            t.start()
            thread = t._thread
            t.deleteLater()
            thread.join(2)  # OneShotTimer.stop() does not join
            self.assertFalse(t.is_active())

    def test_analytics_limit_zero_is_empty_and_none_is_all(self):
        from core.downloads import services as sa

        entries = [
            {"website": "a", "success": True, "format": "mp4"},
            {"website": "b", "success": True, "format": "mkv"},
        ]
        for fn in (sa.by_website, sa.by_format):
            self.assertEqual(fn(entries, 0), [])
            self.assertEqual(len(fn(entries, None)), 2)
            self.assertEqual(len(fn(entries, 1)), 1)

    def test_gnome_animation_setting(self):
        from ui.toolkit.kit import _gnome_animations_disabled

        self.assertTrue(_gnome_animations_disabled("false\n"))
        self.assertFalse(_gnome_animations_disabled("true\n"))
        self.assertFalse(_gnome_animations_disabled(""))
        self.assertFalse(_gnome_animations_disabled("No such schema"))

    def test_stats_entry_cleaned(self):
        from core.base import _normalize_stats

        r = _normalize_stats({"history": [{"size": None, "duration": "x", "success": True}]})
        self.assertEqual(r["history"][0]["size"], 0)
        self.assertEqual(r["history"][0]["duration"], 0)
        from core.downloads.services import kpis, website_stats

        kpis(r["history"])
        website_stats(r["history"])


class DiagnosticsTests(unittest.TestCase):
    def test_redaction(self):
        from core.downloads.services import redact_log_text

        text = (
            "GET https://example.com/watch?v=abc&x=1 failed\n"
            r"saved C:\Users\haide\Videos\clip.mp4"
            "\n"
            "also /home/alice/Downloads/x.mp3 and /Users/bob/y"
        )
        out = redact_log_text(text)
        self.assertNotIn("example.com", out)
        self.assertNotIn("haide", out)
        self.assertNotIn("alice", out)
        self.assertNotIn("bob", out)
        self.assertIn("<url>", out)
        self.assertIn(r"C:\Users\<user>\Videos\clip.mp4", out)

    def test_bundle_contains_only_redacted_logs(self):
        from core.system import diagnostics_bundle as db

        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        log = d / "app.log"
        log.write_text("downloading https://secret.example/v/1 to /home/carol/Videos\n", encoding="utf-8")
        with patch.object(db, "_log_files", return_value=[log]):
            ok, _ = db.create_bundle(str(d / "bundle.zip"), {}, {})
        self.assertTrue(ok)
        with zipfile.ZipFile(d / "bundle.zip") as zf:
            text = zf.read("logs/app.log").decode()
        self.assertNotIn("secret.example", text)
        self.assertNotIn("carol", text)


class UpdateCheckerTests(unittest.TestCase):
    @staticmethod
    def _mixin(module):
        return module.UpdateCheckMixin

    def test_timezone_aware_timestamp_does_not_raise(self):
        from ui.window.controllers import update as update_checker

        stamp = datetime.now(UTC).isoformat()  # recent, with +00:00
        for name, key in (
            ("_maybe_auto_check_ytdlp_update", "last_ytdlp_update_check"),
            ("_maybe_auto_check_app_update", "last_app_update_check"),
        ):
            fake = MagicMock()
            fake.settings = {key: stamp}
            fake._auto_update_action.isChecked.return_value = True
            fake._auto_app_update_action.isChecked.return_value = True
            with patch.object(update_checker, "app_update_repo_configured", return_value=True, create=True):
                getattr(update_checker.UpdateController(fake), name)()  # must not raise TypeError


class PersistenceTests(TmpPaths):
    def test_total_time_survives_reload(self):
        persistence.update_stats(True, 100, 12.5, "a.com", "mp4")
        persistence.update_stats(True, 100, 7.25, "a.com", "mp4")
        self.assertAlmostEqual(persistence.load_stats()["total_time"], 19.75)
        self.assertEqual(persistence._normalize_stats({"total_time": True})["total_time"], 0)
        self.assertEqual(persistence._normalize_stats({"total_time": float("nan")})["total_time"], 0)

    def test_unserialisable_option_does_not_block_queue_save(self):
        items = {
            "1": {
                "id": "1",
                "url": "https://x/y",
                "title": "t",
                "status": "Queued",
                "options": {"match_filter": (lambda info: None), "format": "best"},
            }
        }
        self.assertTrue(persistence.save_queue_state(items, ["1"]))
        data = json.loads(_stored_queue_text(self.dir))
        saved = data["items"]["1"]
        self.assertNotIn("match_filter", json.dumps(saved))
        self.assertIn("best", json.dumps(saved))

    def test_export_scrub_and_ffmpeg_name(self):
        out = persistence.scrub_settings_for_export(
            {"raw_ydl_options": "--password x", "watch_folder_path": r"C:\Users\bob\w", "theme": "dark"}
        )
        self.assertEqual(out, {"theme": "dark"})
        from core.system import diagnostics_bundle as db

        src = Path(db.__file__).read_text(encoding="utf-8")
        self.assertIn("os.path.basename(_ff)", src)
        with patch("core.utils.find_ffmpeg", return_value=r"/home/bob/tools/ffmpeg"):
            text = db._versions_text() if hasattr(db, "_versions_text") else None
        if text is not None:
            self.assertNotIn("bob", text)

    def test_validate_settings_edges(self):
        base = persistence.validate_settings({"close_behavior": "tray_if_active"})
        self.assertEqual(base["close_behavior"], "tray_if_active")
        upd = persistence.validate_settings({"theme": "dark"}, base=base)
        self.assertEqual(upd["close_behavior"], "tray_if_active")
        explicit = persistence.validate_settings({"minimize_to_tray": False}, base=base)
        self.assertEqual(explicit["close_behavior"], "quit")
        inf = float("inf")
        v = persistence.validate_settings(
            {
                "per_site_speed_limits": {"a.com": inf},
                "per_site_request_delay_ms": {"a.com": inf},
                "bandwidth_schedules": [{"start": "01:00", "end": "02:00", "limit_kbps": inf}],
            }
        )
        self.assertEqual(v["per_site_speed_limits"], {})
        self.assertEqual(v["bandwidth_schedules"], [])
        from core.processing.media import duration_text

        self.assertTrue(duration_text(inf))
        keep = persistence.validate_settings({"accent_contrast": "bad"}, base={"accent_contrast": 0.4})
        self.assertAlmostEqual(keep["accent_contrast"], 0.4)

    def test_profiles_export_scrub_and_merge(self):
        from core.downloads import services as ce

        prof = {
            "id": "p1",
            "name": "One",
            "settings": {
                "proxy": "http://u:p@h:1",
                "post_download_command": "calc",
                "webhook_url": "https://hook/x",
                "raw_ydl_options": "--password x",
                "folder": r"C:\Users\bob",
                "media_type": "audio",
            },
        }
        persistence.save_download_profiles([prof])
        payload = ce.build_export_payload({"theme": "dark"})
        s = json.dumps(payload["download_profiles"])
        for secret in ("u:p@", "calc", "hook/x", "--password", "bob"):
            self.assertNotIn(secret, s)
        self.assertIn("audio", s)
        local = persistence.load_download_profiles()
        # empty / missing import keeps everything
        self.assertEqual(len(ce.merge_download_profiles(local, [])), 1)
        self.assertEqual(len(ce.merge_download_profiles(local, None)), 1)
        # same id replaces, new id is added, bad entries skipped, command stripped
        inc = [
            {"id": "p1", "name": "Renamed", "settings": {"media_type": "video", "post_download_command": "evil"}},
            {"id": "p2", "name": "Two", "settings": {"media_type": "audio"}},
            "junk",
            None,
        ]
        merged = ce.merge_download_profiles(local, inc)
        self.assertEqual([p["id"] for p in merged], ["p1", "p2"])
        self.assertEqual(merged[0]["name"], "Renamed")
        self.assertNotIn("post_download_command", merged[0]["settings"])

    def test_history_never_shows_empty_reason(self):
        from core.utils import translated_error_title

        for cat in (
            "timeout",
            "rate_limit",
            "http",
            "fragment",
            "drm",
            "age_restricted",
            "expired_url",
            "postprocessing",
            "network",
            "unknown",
        ):
            self.assertTrue(translated_error_title(cat), cat)

    def test_misc_guards(self):
        from core.processing.media import _csv_safe_cell

        self.assertTrue(_csv_safe_cell("\t=1+1").startswith("'"))
        self.assertTrue(_csv_safe_cell("\r=1").startswith("'"))
        (self.dir / "h.json").write_text(json.dumps([{"a": 1}, "x", None]), encoding="utf-8")
        self.assertEqual(persistence.load_history(), [{"a": 1}])
        from core.base import Event

        ev = Event()
        got = []
        ev.connect(lambda: 1 / 0)
        ev.connect(lambda: got.append(1))
        with self.assertLogs("core.events", "ERROR"):
            ev.emit()
        self.assertEqual(got, [1])
        from core.processing.media import _stream_bit_depth

        self.assertEqual(_stream_bit_depth({"pix_fmt": "yuvj420p"}), "8")
        from core.downloads.services import export_all

        bad = str(self.dir / "x.json")
        ok, _ = export_all({"theme": "dark"}, bad)
        self.assertTrue(ok and not os.path.exists(bad + ".tmp"))


class PersistenceFixTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_raw_option_secrets_not_persisted(self):
        from core import base as persistence
        from core.processing import media as raw_options

        opts = raw_options.parse(
            "--ap-username bob --ap-password hunter2 --geo-verification-proxy http://u:p@h:1 "
            "--extractor-args youtube:po_token=SECRET --extractor-args youtube:player_client=web"
        ).options
        with (
            patch.object(persistence, "QUEUE_STATE_PATH", self.dir / "q.json"),
            patch.object(persistence, "HISTORY_PATH", self.dir / "h.json"),
        ):
            items = {"1": {"id": "1", "url": "https://x/y", "title": "t", "status": "Queued", "options": opts}}
            self.assertTrue(persistence.save_queue_state(items, ["1"]))
        text = _stored_queue_text(self.dir)
        for secret in ("hunter2", "u:p@h", "SECRET", "bob"):
            self.assertNotIn(secret, text)
        self.assertIn("player_client", text)  # harmless extractor args survive

    def test_aware_timestamp_does_not_crash_range_filter(self):
        from core.downloads import services as sa

        e = [{"time": "2099-01-01T10:00:00+00:00", "success": True, "size": 1, "website": "a", "format": "mp4"}]
        self.assertEqual(len(sa.entries_in_range(e, 30)), 1)

    def test_flat_download_settings_are_scrubbed(self):
        from core import base as persistence

        out = persistence._scrub_download_settings({"proxy": "http://u:p@h", "cookie_file": "/c", "quality": "1080p"})
        self.assertEqual(out, {"quality": "1080p"})


class SubscriptionTests(unittest.TestCase):
    def _feed(self, *ids, **extra):
        return {
            "title": "Chan",
            "entries": [
                {"id": i, "url": f"https://v/{i}", "title": extra.get(i, f"Video {i}"), "duration": 600} for i in ids
            ],
        }

    def test_first_check_records_existing_without_announcing(self):
        from core.base import check_subscription, new_subscription

        sub = new_subscription("https://example.com/c/chan")
        sub, added = check_subscription(sub, fetch=lambda u, c: self._feed("c", "b", "a"), now=100)
        self.assertEqual(added, [])
        self.assertTrue(sub["initialized"])
        self.assertEqual(sorted(sub["seen"]), ["a", "b", "c"])
        self.assertEqual(sub["name"], "Chan")  # named from the feed on first success
        sub, added = check_subscription(sub, fetch=lambda u, c: self._feed("d", "c", "b", "a"), now=200)
        self.assertEqual([a["id"] for a in added], ["d"])
        self.assertEqual([p["id"] for p in sub["pending"]], ["d"])
        sub, added = check_subscription(sub, fetch=lambda u, c: self._feed("d", "c"), now=300)
        self.assertEqual(added, [])  # already seen / pending: not announced twice
        self.assertEqual(sub["found_total"], 1)

    def test_backfill_takes_most_recent_on_first_check(self):
        from core.base import check_subscription, new_subscription

        sub = new_subscription("https://example.com/c")
        sub["backfill"] = 2
        sub, added = check_subscription(sub, fetch=lambda u, c: self._feed("e", "d", "c", "b"), now=1)
        self.assertEqual([a["id"] for a in added], ["e", "d"])
        self.assertEqual(len(sub["seen"]), 4)

    def test_filters_and_filtered_ids_stay_seen(self):
        from core.base import check_subscription, new_subscription, passes_filters

        sub = new_subscription("https://example.com/c")
        sub["initialized"] = True
        sub["include"] = "tutorial, guide"
        sub["exclude"] = "trailer"
        sub["max_minutes"] = 20
        feed = {
            "entries": [
                {"id": "1", "url": "u1", "title": "Python Tutorial", "duration": 600},
                {"id": "2", "url": "u2", "title": "Vlog", "duration": 600},
                {"id": "3", "url": "u3", "title": "Tutorial trailer", "duration": 60},
                {"id": "4", "url": "u4", "title": "Long guide", "duration": 3600},
                {"id": "5", "url": "u5", "title": "Guide, no length known"},
            ]
        }
        sub, added = check_subscription(sub, fetch=lambda u, c: feed, now=5)
        self.assertEqual([a["id"] for a in added], ["1", "5"])
        self.assertEqual(sorted(sub["seen"]), ["1", "2", "3", "4", "5"])
        self.assertFalse(passes_filters({"min_minutes": 5}, {"title": "x", "duration": 60}))

    def test_errors_are_recorded_and_retried_sooner(self):
        from core.base import check_subscription, is_due, new_subscription

        sub = new_subscription("https://example.com/c")
        sub["interval_hours"] = 24

        def boom(u, c):
            raise RuntimeError("ERROR: Unable to download webpage\nmore detail")

        sub, added = check_subscription(sub, fetch=boom, now=1000)
        self.assertEqual((added, sub["last_error"]), ([], "Unable to download webpage"))
        self.assertFalse(is_due(sub, 1000 + 600))
        self.assertTrue(is_due(sub, 1000 + 3600))  # a failed check retries within the hour
        ok, _ = check_subscription(sub, fetch=lambda u, c: self._feed("a"), now=5000)
        self.assertEqual(ok["last_error"], "")
        self.assertFalse(is_due(ok, 5000 + 3600))
        self.assertTrue(is_due(ok, 5000 + 24 * 3600))

    def test_due_rules_and_disabled(self):
        from core.base import is_due, new_subscription

        sub = new_subscription("https://example.com/c")
        self.assertTrue(is_due(sub, 10))  # never checked
        sub["enabled"] = False
        self.assertFalse(is_due(sub, 10**9))

    def test_normalize_and_storage(self):
        import os
        import tempfile
        from unittest.mock import patch

        import core.base as subs

        self.assertIsNone(subs.normalize_subscription({"url": "ftp://x"}))
        self.assertIsNone(subs.normalize_subscription("x"))
        s = subs.normalize_subscription(
            {
                "url": "https://a/b",
                "interval_hours": 9999,
                "mode": "x",
                "seen": ["1", None, "2"],
                "pending": [{"id": 1}, {"id": 2, "url": "u"}],
            }
        )
        self.assertEqual((s["interval_hours"], s["mode"], s["seen"]), (168, "notify", ["1", "2"]))
        self.assertEqual([p["id"] for p in s["pending"]], ["2"])
        dup = [{"url": "https://a", "id": "x"}, {"url": "https://b", "id": "x"}]
        self.assertEqual(len(subs.normalize_subscriptions(dup)), 1)
        path = os.path.join(tempfile.mkdtemp(), "subs.json")
        with patch.object(subs, "SUBSCRIPTIONS_PATH", path):
            self.assertEqual(subs.load_subscriptions(), [])
            self.assertTrue(subs.save_subscriptions([subs.new_subscription("https://a/b", "A")]))
            self.assertEqual(subs.load_subscriptions()[0]["name"], "A")
            Path(path).write_text("{not json")
            self.assertEqual(subs.load_subscriptions(), [])

    def test_feed_flattening_skips_channel_tabs(self):
        from core.base import _flatten

        feed = [
            {"ie_key": "YoutubeTab", "id": "tab"},
            {"entries": [{"id": "v1"}, {"id": "v2", "ie_key": "Youtube"}]},
            "junk",
            {"id": "v3"},
        ]
        self.assertEqual([e["id"] for e in _flatten(feed)], ["v1", "v2", "v3"])


import gc
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


from core import base


class Storage(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        for name, file in (("HISTORY_PATH", "h.json"), ("QUEUE_STATE_PATH", "q.json")):
            p = patch.object(base, name, self.dir / file)
            p.start()
            self.addCleanup(p.stop)

    def test_round_trip_keeps_order_and_content(self):
        rows = [{"id": str(i), "title": f"t{i}", "url": f"https://x/{i}", "status": "Completed"} for i in range(5)]
        self.assertTrue(base.save_history(rows))
        self.assertEqual(base.load_history(), rows)

    def test_more_than_the_old_thousand_entry_cap_survives(self):
        rows = [{"id": str(i), "title": "t"} for i in range(2500)]
        base.save_history(rows)
        self.assertEqual(len(base.load_history()), 2500)

    def test_limit_keeps_newest(self):
        with patch.object(base, "HISTORY_LIMIT_ROWS", 3):
            base.save_history([{"id": str(i)} for i in range(10)])
            self.assertEqual([e["id"] for e in base.load_history()], ["7", "8", "9"])
            base.append_history({"id": "10"})
            self.assertEqual([e["id"] for e in base.load_history()], ["8", "9", "10"])

    def test_legacy_json_is_imported_once_and_kept_as_backup(self):
        legacy = [{"id": "a", "title": "old"}, "junk", {"id": "b"}]
        (self.dir / "h.json").write_text(json.dumps(legacy), encoding="utf-8")
        self.assertEqual([e["id"] for e in base.load_history()], ["a", "b"])
        self.assertTrue((self.dir / "h.json.migrated").exists())
        self.assertFalse((self.dir / "h.json").exists())
        base.save_history([{"id": "z"}])
        (self.dir / "h.json").write_text(json.dumps(legacy), encoding="utf-8")  # a stale copy must not come back
        self.assertEqual([e["id"] for e in base.load_history()], ["z"])

    def test_deleting_everything_stays_empty(self):
        base.save_history([{"id": "a"}])
        base.save_history([])
        self.assertEqual(base.load_history(), [])

    def test_concurrent_appends_lose_nothing(self):
        results = []

        def work(n):
            for i in range(20):
                results.append(base.append_history({"id": f"{n}-{i}"}))

        threads = [threading.Thread(target=work, args=(n,)) for n in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertTrue(all(results))
        self.assertEqual(len(base.load_history()), 80)

    def test_concurrent_saves_and_appends_never_fail(self):
        results = []

        def appender():
            for i in range(25):
                results.append(base.append_history({"id": f"a{i}"}))

        def saver():
            for i in range(10):
                results.append(base.save_history([{"id": f"s{i}"}]))

        threads = [threading.Thread(target=appender) for _ in range(3)] + [threading.Thread(target=saver)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertTrue(all(results))

    def test_setup_reporting_locked_is_retried_not_lost(self):
        import sqlite3

        real, calls = base._init_connection, []

        def flaky(conn, write):
            calls.append(1)
            if len(calls) <= 3:
                raise sqlite3.OperationalError("database is locked")
            return real(conn, write)

        with patch.object(base, "_init_connection", flaky):
            self.assertTrue(base.append_history({"id": "x"}))
        self.assertGreater(len(calls), 3)
        self.assertEqual([e["id"] for e in base.load_history()], ["x"])

    def test_no_connection_is_left_open(self):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            base.save_history([{"id": "a"}])
            base.load_history()
            base.append_history({"id": "b"})
            base._store_queue_state({"schema_version": base.QUEUE_STATE_SCHEMA_VERSION, "items": {}, "pending": []})
            base.load_queue_state()
            (self.dir / "mdu.sqlite3").write_bytes(b"not a database" * 50)  # the open-then-fail path
            base.load_history()
            gc.collect()
        self.assertEqual([str(w.message) for w in caught if issubclass(w.category, ResourceWarning)], [])

    def test_queue_state_round_trip_and_clear(self):
        self.assertIsNone(base.load_queue_state())
        state = {
            "schema_version": base.QUEUE_STATE_SCHEMA_VERSION,
            "items": {"item1": {"url": "u", "options": {}}},
            "pending": [],
        }
        base._store_queue_state(state)
        loaded = base.load_queue_state()
        self.assertEqual(loaded["items"]["item1"]["url"], "u")
        base.clear_queue_state()
        self.assertIsNone(base.load_queue_state())

    def test_queue_state_legacy_json_import(self):
        state = {
            "schema_version": base.QUEUE_STATE_SCHEMA_VERSION,
            "items": {"item1": {"url": "u", "options": {}}},
            "pending": [],
        }
        (self.dir / "q.json").write_text(json.dumps(state), encoding="utf-8")
        self.assertEqual(base.load_queue_state()["items"]["item1"]["url"], "u")
        self.assertTrue((self.dir / "q.json.migrated").exists())

    def test_corrupt_database_does_not_crash(self):
        (self.dir / "mdu.sqlite3").write_bytes(b"not a database" * 50)
        self.assertEqual(base.load_history(), [])
        self.assertIsNone(base.load_queue_state())


class DatabaseRepairTests(unittest.TestCase):
    def setUp(self):
        import tempfile

        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)
        patcher = patch.object(base, "HISTORY_PATH", self.tmp / "history.json")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_healthy_database_passes_and_missing_one_is_fine(self):
        self.assertTrue(base.check_database()["ok"])
        base.append_history({"id": "a", "date": "2026-01-01", "status": "done", "url": "u", "title": "t"})
        report = base.check_database()
        self.assertTrue(report["ok"])
        self.assertEqual(report["history_rows"], 1)

    def test_damaged_database_is_reported_and_rebuilt_keeping_readable_rows(self):
        for i in range(300):
            base.append_history(
                {"id": str(i), "date": "2026-01-01", "status": "done", "url": f"u{i}", "title": "t" * 200}
            )
        path = base._db_path()
        data = bytearray(path.read_bytes())
        data[len(data) // 2 : len(data) // 2 + 4096] = b"\x00" * 4096  # wreck the middle of the file
        path.write_bytes(bytes(data))
        for side in ("-wal", "-shm"):
            Path(str(path) + side).unlink(missing_ok=True)
        self.assertFalse(base.check_database()["ok"])
        result = base.rebuild_database()
        self.assertTrue(result["ok"])
        self.assertTrue(Path(result["backup"]).exists())
        self.assertTrue(base.check_database()["ok"])
        self.assertEqual(len(base.load_history()), result["kept_history"])
        self.assertGreater(result["kept_history"], 0)


class DatabaseCliTests(unittest.TestCase):
    def test_db_check_and_rebuild_switches(self):
        import io
        from contextlib import redirect_stdout

        from core.system.integration import cli_main

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        with patch.object(base, "HISTORY_PATH", tmp / "history.json"):
            base.append_history({"id": "a", "date": "d", "status": "done", "url": "u", "title": "t"})
            for flag in ("--db-check", "--db-rebuild"):
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(cli_main([flag]), 0)
                self.assertTrue(out.getvalue().strip())
            self.assertEqual(len(base.load_history()), 1)


from PySide6.QtWidgets import QDialog, QMenu

from core.downloads.queue_manager import QueueManager, queue_window_open


def at(day_name_index, hhmm):
    """A datetime on a known week: 2026-11-16 is a Monday."""
    hour, minute = map(int, hhmm.split(":"))
    return datetime(2026, 11, 16 + day_name_index, hour, minute)


class QueueWindowTimeTests(unittest.TestCase):
    def test_no_window_is_always_open(self):
        self.assertTrue(queue_window_open({}, at(2, "03:00")))
        self.assertTrue(queue_window_open({"days": "mon"}, at(3, "03:00")))

    def test_same_day_window(self):
        spec = {"start": "09:00", "end": "17:00", "days": "weekdays"}
        self.assertTrue(queue_window_open(spec, at(0, "09:00")))
        self.assertFalse(queue_window_open(spec, at(0, "17:00")))
        self.assertFalse(queue_window_open(spec, at(5, "12:00")))  # Saturday

    def test_window_across_midnight_belongs_to_the_day_it_starts(self):
        spec = {"start": "22:00", "end": "06:00", "days": "fri"}
        self.assertTrue(queue_window_open(spec, at(4, "23:30")))  # Friday night
        self.assertTrue(queue_window_open(spec, at(5, "05:59")))  # Saturday early morning
        self.assertFalse(queue_window_open(spec, at(5, "06:00")))
        self.assertFalse(queue_window_open(spec, at(4, "05:00")))  # Friday early morning: Thursday's window
        self.assertFalse(queue_window_open(spec, at(2, "23:30")))

    def test_only_a_start_runs_to_the_end_of_the_day(self):
        spec = {"start": "20:00"}
        self.assertTrue(queue_window_open(spec, at(1, "23:59")))
        self.assertFalse(queue_window_open(spec, at(1, "19:59")))


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        patcher = patch.object(base, "HISTORY_PATH", self.tmp / "history.json")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_bad_input_is_cleaned(self):
        clean = base.normalize_queue_settings(
            {
                "  Night   downloads ": {
                    "max_concurrent": "3",
                    "paused": 1,
                    "days": "Mon, Wed",
                    "start": "22:00",
                    "end": "25:99",
                },
                "x": "not a dict",
                "Big": {"max_concurrent": 999, "days": "someday"},
            }
        )
        self.assertEqual(
            clean["Night downloads"],
            {"max_concurrent": 3, "paused": True, "days": "mon,wed", "start": "22:00", "end": ""},
        )
        self.assertNotIn("x", clean)
        self.assertEqual(clean["Big"]["days"], "daily")
        self.assertLessEqual(clean["Big"]["max_concurrent"], base.MAX_CONCURRENT_DOWNLOADS_CAP)

    def test_settings_round_trip_through_the_database(self):
        self.assertEqual(base.load_queue_settings(), {})
        self.assertTrue(base.save_queue_settings({"Slow": {"max_concurrent": 1}}))
        self.assertEqual(base.load_queue_settings()["Slow"]["max_concurrent"], 1)


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        patcher = patch.object(base, "HISTORY_PATH", self.tmp / "history.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.m = QueueManager(scheduler=SynchronousScheduler())
        self.m.max_concurrent = 5
        self.m.max_concurrent_per_domain = 5
        self.started = []
        starter = patch.object(self.m, "_start_worker", lambda item_id: self.started.append(item_id))
        starter.start()
        self.addCleanup(starter.stop)

    def _add(self, n, queue=None):
        return self.m.enqueue(f"https://example.com/{n}", {}, f"t{n}", str(self.tmp), queue=queue)

    def test_paused_queue_holds_its_items_while_others_run(self):
        self.m.set_queue_settings({"Later": {"paused": True}})
        later, now = self._add(1, "Later"), self._add(2)
        self.assertEqual(self.started, [now])
        self.m.set_queue_settings({"Later": {"paused": False}})
        self.assertEqual(self.started, [now, later])

    def test_per_queue_limit(self):
        self.m.set_queue_settings({"Slow": {"max_concurrent": 1}})
        ids = [self._add(i, "Slow") for i in range(3)]
        other = self._add(9)
        self.assertEqual(self.started, [ids[0], other])
        self.assertEqual(self.m.queue_items[ids[1]]["status"], "Queued")

    def test_closed_window_holds_and_open_window_runs(self):
        with patch("core.downloads.queue_manager.queue_window_open", return_value=False):
            self.m.set_queue_settings({"Night": {"start": "22:00", "end": "06:00"}})
            item = self._add(1, "Night")
            self.assertEqual(self.started, [])
        with patch("core.downloads.queue_manager.queue_window_open", return_value=True):  # not the real clock
            self.m._try_start_next()
        self.assertEqual(self.started, [item])

    def test_move_an_item_to_another_queue_and_summary(self):
        self.m.set_queue_settings({"Later": {"paused": True}})
        item = self._add(1)
        self.assertEqual(self.started, [item])
        waiting = self._add(2, "Later")
        summary = {row["name"]: row for row in self.m.queue_summary()}
        self.assertEqual(summary["Later"]["queued"], 1)
        self.assertEqual(summary["Default"]["downloading"], 1)
        self.assertFalse(summary["Later"]["open"])
        self.assertTrue(self.m.set_item_queue(waiting, "Default"))
        self.assertEqual(self.started, [item, waiting])
        self.assertFalse(self.m.set_item_queue(item, "Later"))  # already downloading: stays put

    def test_queue_survives_save_and_restore(self):
        self.m.set_queue_settings({"Later": {"paused": True}})
        self._add(1, "Later")
        self.assertTrue(self.m.save_state())
        fresh = QueueManager(scheduler=SynchronousScheduler())
        with patch.object(fresh, "_start_worker", lambda item_id: None):
            fresh.restore_state(fresh.load_saved_state())
        self.assertEqual([i["queue"] for i in fresh.queue_items.values()], ["Later"])


class ApiTests(unittest.TestCase):
    def test_queues_can_be_read_and_replaced_and_downloads_carry_their_queue(self):
        from core.system import integration as integ

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        with patch.object(base, "HISTORY_PATH", tmp / "history.json"):
            manager = QueueManager(scheduler=SynchronousScheduler())
            added = []

            class Backend(integ.ApiBackend):
                version = "t"

                def manager(self):
                    return manager

                def add_urls(self, urls, folder, sha256="", queue=""):
                    added.append(queue)
                    return [manager.enqueue(u, {}, u, str(tmp), queue=queue) for u in urls]

            service = integ.ApiService(Backend(), "t" * 32)
            headers = {"host": "127.0.0.1:8765", "authorization": "Bearer " + "t" * 32}

            def call(method, path, body=None):
                status, payload = service.handle(
                    method, path, headers, json.dumps(body).encode() if body is not None else b""
                )
                return status, payload

            with patch.object(manager, "_start_worker", lambda item_id: None):
                code, data = call("PUT", "/v1/queues", {"queues": {"Night": {"max_concurrent": 2, "days": "weekend"}}})
                self.assertEqual(code, 200)
                self.assertEqual({q["name"] for q in data["queues"]}, {"Default", "Night"})
                self.assertEqual(call("PUT", "/v1/queues", {"queues": "no"})[0], 400)
                code, data = call("POST", "/v1/downloads", {"url": "https://example.com/a", "queue": "Night"})
                self.assertEqual(code, 200)
                self.assertEqual(data["items"][0]["queue"], "Night")
                self.assertEqual(added, ["Night"])
                self.assertEqual(call("GET", "/v1/queues")[1]["queues"][1]["settings"]["max_concurrent"], 2)


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_dialog_edits_and_returns_clean_settings(self):
        from ui.dialogs.dialogs import QueuesDialog

        dialog = QueuesDialog(
            {"Night": {"max_concurrent": 2, "paused": True, "days": "weekend", "start": "22:00", "end": "06:00"}}
        )
        self.assertEqual(dialog.table.rowCount(), 2)  # Default + Night
        self.assertEqual(dialog.table.item(0, 0).text(), "Default")
        dialog._add_row("Slow", {})
        dialog.table.item(2, 3).setText("garbage")  # bad days fall back to daily
        dialog.table.cellWidget(2, 1).setValue(1)
        got = dialog.settings()
        self.assertEqual(
            got["Night"], {"max_concurrent": 2, "paused": True, "days": "weekend", "start": "22:00", "end": "06:00"}
        )
        self.assertEqual(got["Slow"]["days"], "daily")
        self.assertEqual(got["Slow"]["max_concurrent"], 1)
        dialog.table.selectRow(1)
        dialog._remove_selected()
        self.assertNotIn("Night", dialog.settings())
        dialog.table.selectRow(0)
        dialog._remove_selected()
        self.assertEqual(dialog.table.item(0, 0).text(), "Default")  # the default queue cannot be removed

    def test_queues_button_saves_the_dialog_result(self):
        from ui.queue_view.lists import QueueWidget

        manager = QueueManager(scheduler=SynchronousScheduler())
        widget = QueueWidget(manager, lambda: False)
        with (
            patch("ui.dialogs.dialogs.QueuesDialog.exec", return_value=QDialog.Accepted),
            patch("ui.dialogs.dialogs.QueuesDialog.settings", return_value={"Later": {"paused": True}}),
            patch("core.downloads.queue_manager.save_queue_settings", return_value=True),
        ):
            widget.queues_btn.click()
        self.assertTrue(manager.queue_settings["Later"]["paused"])

    def test_retry_failed_by_reason_retries_only_that_group(self):
        from ui.queue_view.lists import QueueWidget

        manager = QueueManager(scheduler=SynchronousScheduler())
        ids = []
        for category in ("network", "network", "http", ""):
            item_id = manager.enqueue("https://example.com/" + str(len(ids)), {}, "T", "/tmp", auto_start=False)
            manager.queue_items[item_id].update(status="Failed", error_category=category)
            ids.append(item_id)
        self.assertEqual({k: len(v) for k, v in manager.failed_by_reason().items()}, {"network": 2, "http": 1, "": 1})
        widget = QueueWidget(manager, lambda: False)
        widget._fill_retry_reason_menu()
        self.assertEqual(
            [a.text() for a in widget.retry_reason_menu.actions()], ["Network (2)", "Http (1)", "Unknown reason (1)"]
        )
        with patch.object(manager, "retry_item") as retry:
            self.assertEqual(manager.retry_all_failed("network"), 2)
            self.assertEqual(sorted(call.args[0] for call in retry.call_args_list), sorted(ids[:2]))
            retry.reset_mock()
            self.assertEqual(manager.retry_all_failed(""), 1)
            self.assertEqual(manager.retry_all_failed(), 4)

    def test_move_to_queue_menu_lists_queues_and_moves_the_item(self):
        from ui.queue_view.lists import QueueWidget

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        with patch.object(base, "HISTORY_PATH", tmp / "history.json"):
            manager = QueueManager(scheduler=SynchronousScheduler())
            manager.queue_settings = {"Later": {"paused": True}}
            with patch.object(manager, "_start_worker", lambda item_id: None):
                item_id = manager.enqueue("https://example.com/a", {}, "a", str(tmp), queue="Later")
                widget = QueueWidget(manager, lambda: False)
                menu = QMenu()
                widget._add_queue_menu(menu, item_id, manager.queue_items[item_id])
                submenu = menu.actions()[0].menu()
                labels = [a.text() for a in submenu.actions()]
                self.assertEqual(labels, ["Default", "\u2713 Later"])
                submenu.actions()[0].trigger()
                self.assertEqual(manager.queue_items[item_id]["queue"], "Default")


def setUpModule():
    _setup_core_queue_and_timers()


class GuardsAndSiteRulesTests(unittest.TestCase):
    """Duplicate detection, disk-space reserve and per-site rules for queue downloads (item 8, 9, 11, 13)."""

    def setUp(self):
        from core.downloads import guards, siterules

        self.guards, self.siterules = guards, siterules
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.m = QueueManager(scheduler=SynchronousScheduler())
        self.m.max_concurrent = 5
        self.m.max_concurrent_per_domain = 5
        self.started = []
        starter = patch.object(self.m, "_start_worker", lambda item_id: self.started.append(item_id))
        starter.start()
        self.addCleanup(starter.stop)
        self.m.min_free_bytes = 0

    def test_adding_many_links_reads_history_once_and_normalizes_once_per_address(self):
        reads = []
        self.m.duplicate_policy = "skip"
        self.m.history_provider = lambda: reads.append(1) or []
        self.guards.normalize_url.cache_clear()
        for i in range(60):
            self.m.enqueue(f"https://bulk.test/f{i}.bin", {}, f"f{i}", str(self.tmp))
        self.assertEqual(len(reads), 1)
        info = self.guards.normalize_url.cache_info()
        self.assertLess(info.misses, 130)  # about one per address, not one per address per add

    def test_history_cache_expires_and_a_new_provider_is_read_at_once(self):
        calls = []
        self.m.duplicate_policy = "skip"
        self.m.history_cache_seconds = 0
        self.m.history_provider = lambda: calls.append(1) or []
        self.m.enqueue("https://one.test/a.bin", {}, "a", str(self.tmp))
        self.m.enqueue("https://one.test/b.bin", {}, "b", str(self.tmp))
        self.assertEqual(len(calls), 2)

    def test_normalize_ignores_tracking_scheme_and_www(self):
        n = self.guards.normalize_url
        self.assertEqual(
            n("https://www.Example.com/a/b/?utm_source=x&id=3&fbclid=9#frag"), n("http://example.com/a/b?id=3")
        )
        self.assertNotEqual(n("https://example.com/a?id=3"), n("https://example.com/a?id=4"))
        self.assertEqual(n("magnet:?xt=urn:btih:ABCDEF&dn=x"), n("magnet:?dn=y&xt=urn:btih:abcdef"))

    def test_find_duplicate_queue_history_and_file(self):
        g = self.guards
        done = self.tmp / "a.zip"
        done.write_bytes(b"x")
        history = [
            {"status": "Completed", "url": "https://h.test/a.zip", "file_path": str(done)},
            {"status": "Completed", "url": "https://h.test/gone.zip", "file_path": str(self.tmp / "gone.zip")},
        ]
        self.assertEqual(g.find_duplicate("https://h.test/a.zip?utm_x=1", history=history), "Already downloaded")
        self.assertEqual(g.find_duplicate("https://h.test/gone.zip", history=history), "")  # deleted: fetch again
        queue = {
            "i1": {"url": "https://h.test/q", "status": "Downloading"},
            "i2": {"url": "https://h.test/f", "status": "Failed"},
        }
        self.assertIn("queue", g.find_duplicate("https://h.test/q", queue_items=queue))
        self.assertEqual(g.find_duplicate("https://h.test/f", queue_items=queue), "")
        self.assertIn("name", g.find_duplicate("https://h.test/z", str(self.tmp), "a.zip"))
        out = g.duplicates_in(
            ["https://h.test/n", "https://h.test/n", "https://h.test/a.zip"], str(self.tmp), {}, history
        )
        self.assertEqual(list(out.values()), ["Listed twice", "Already downloaded"])

    def test_skip_policy_refuses_repeats_and_allow_flag_overrides(self):
        self.m.duplicate_policy = "skip"
        seen = []
        self.m.duplicate_skipped.connect(lambda url, reason: seen.append((url, reason)))
        first = self.m.enqueue("https://h.test/a", {}, "a", str(self.tmp))
        self.assertTrue(first)
        self.assertEqual(self.m.enqueue("https://h.test/a?utm_medium=z", {}, "a", str(self.tmp)), "")
        self.assertEqual(len(seen), 1)
        self.assertTrue(self.m.enqueue("https://h.test/a", {"_allow_duplicate": True}, "a", str(self.tmp)))
        self.assertEqual(len(self.m.queue_items), 2)

    def test_allow_policy_keeps_the_old_behaviour(self):
        self.m.enqueue("https://h.test/a", {}, "a", str(self.tmp))
        self.assertTrue(self.m.enqueue("https://h.test/a", {}, "a", str(self.tmp)))

    def test_history_provider_marks_a_finished_download(self):
        self.m.duplicate_policy = "skip"
        f = self.tmp / "d.bin"
        f.write_bytes(b"1")
        self.m.history_provider = lambda: [{"status": "Completed", "url": "https://h.test/d.bin", "file_path": str(f)}]
        self.assertEqual(self.m.enqueue("https://h.test/d.bin", {}, "d", str(self.tmp)), "")

    def test_disk_reserve_and_expected_size_hold_an_item(self):
        free = self.guards.free_bytes(self.tmp)
        self.m.min_free_bytes = free + 1  # more than is free
        item = self.m.enqueue("https://h.test/big", {}, "big", str(self.tmp))
        self.assertEqual(self.started, [])
        self.assertEqual(self.m.queue_items[item]["waiting_for"], "disk space")
        self.m.min_free_bytes = 1
        self.m._try_start_next()
        self.assertEqual(self.started, [item])
        self.assertNotIn("waiting_for", self.m.queue_items[item])
        self.m.min_free_bytes = 1  # an item that needs more than can be used
        big = self.m.enqueue("https://h.test/huge", {}, "huge", str(self.tmp), estimated_size_bytes=free * 2)
        self.assertNotIn(big, self.started)
        self.m.min_free_bytes = 0  # check off
        self.m._try_start_next()
        self.assertIn(big, self.started)

    def test_space_problem_messages(self):
        g = self.guards
        free = g.free_bytes(self.tmp)
        self.assertEqual(g.space_problem(self.tmp, 1, 0), "")
        self.assertIn("free", g.space_problem(self.tmp, None, free + 10))
        self.assertIn("needs about", g.space_problem(self.tmp, free * 3, 1))
        self.assertEqual(g.reserve_bytes("abc"), g.DEFAULT_RESERVE_MB * g.MB)

    def test_site_rules_match_the_most_specific_host(self):
        rules = [
            {"host": "*.cdn.test", "queue": "Wide"},
            {"host": "files.cdn.test", "queue": "Exact"},
            {"host": "other.test"},
        ]
        r = self.siterules.rule_for
        self.assertEqual(r("https://files.cdn.test/x", rules)["queue"], "Exact")
        self.assertEqual(r("https://a.cdn.test/x", rules)["queue"], "Wide")
        self.assertIsNone(r("https://cdn.test/x", rules))
        self.assertIsNone(r("not a url", rules))

    def test_site_rules_save_load_and_clean(self):
        path = self.tmp / "rules.json"
        self.assertTrue(
            self.siterules.save_rules(
                [
                    {
                        "host": " Example.COM ",
                        "folder": "/x",
                        "priority": "High",
                        "limit_kbps": "300",
                        "scan": "always",
                        "queue": "Q",
                    },
                    {"host": "example.com", "queue": "dupe"},
                    {"host": ""},
                    {"priority": "High"},
                    "junk",
                    {"host": "b.test", "priority": "Nope", "limit_kbps": -5, "scan": "sometimes"},
                ],
                path,
            )
        )
        loaded = self.siterules.load_rules(path)
        self.assertEqual(
            loaded[0],
            {
                "host": "example.com",
                "folder": "/x",
                "queue": "Q",
                "priority": "High",
                "limit_kbps": 300,
                "scan": "always",
            },
        )
        self.assertEqual(loaded[1], {"host": "b.test"})
        self.assertEqual(len(loaded), 2)
        path.write_text("not json")
        self.assertEqual(self.siterules.load_rules(path), [])

    def test_enqueue_applies_queue_priority_limit_and_scan_from_a_rule(self):
        self.m.site_rules_provider = lambda: [
            {"host": "h.test", "queue": "Slow", "priority": "High", "limit_kbps": 100, "scan": "never"}
        ]
        item = self.m.queue_items[self.m.enqueue("https://h.test/a", {}, "a", str(self.tmp))]
        self.assertEqual((item["queue"], item["priority"]), ("Slow", "High"))
        self.assertEqual(item["options"]["ratelimit"], 100 * 1024)
        self.assertEqual(item["options"]["_scan"], "never")
        explicit = self.m.queue_items[
            self.m.enqueue("https://h.test/b", {"ratelimit": 5}, "b", str(self.tmp), queue="Mine")
        ]
        self.assertEqual(
            (explicit["queue"], explicit["options"]["ratelimit"]), ("Mine", 5)
        )  # what the caller chose wins
        plain = self.m.queue_items[self.m.enqueue("https://other.test/a", {}, "c", str(self.tmp))]
        self.assertEqual(plain["queue"], "Default")

    def test_rule_folder_applies_to_built_jobs_unless_a_folder_was_chosen(self):
        from core.downloads.queue_manager import site_folder

        with patch.object(
            self.siterules, "load_rules", return_value=[{"host": "h.test", "folder": str(self.tmp / "site")}]
        ):
            self.assertEqual(site_folder("https://h.test/a.zip", self.tmp), self.tmp / "site")
            self.assertEqual(site_folder("https://h.test/a.zip", self.tmp, use_rules=False), self.tmp)
            self.assertEqual(site_folder("https://z.test/a.zip", self.tmp), self.tmp)

    def test_scan_override_never_skips_the_scan_and_always_forces_it(self):
        from core.processing import scanner

        item = {"file_path": str(self.tmp / "a.mp3"), "options": {"_scan": "never"}}
        self.m.scan_rules = {"mode": "All files", "delete": False}
        self.assertFalse(self.m._start_virus_scan("x", dict(item), "", False, 0.0))
        item["options"] = {"_scan": "always"}
        self.m.scan_rules = {"mode": "Off", "delete": False}
        with patch.object(scanner, "find_scanner", return_value=None):
            started = dict(item)
            self.assertTrue(self.m._start_virus_scan("x", started, "", False, 0.0) in (True, False))
            self.assertEqual(started.get("scan_status"), "unavailable")


def tearDownModule():
    """Delete every window and collect garbage while Qt is still alive, so nothing is torn down in an
    unpredictable order when the interpreter exits (that used to crash about one run in three)."""
    import gc

    app = QApplication.instance()
    if app is not None:
        for widget in list(app.topLevelWidgets()):
            widget.close()
            widget.deleteLater()
        app.processEvents()
        app.sendPostedEvents(None, 0)
    gc.collect()


if __name__ == "__main__":
    unittest.main()
