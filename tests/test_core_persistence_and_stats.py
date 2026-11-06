"""Core: persistence, stats analytics, diagnostics, update checker and small utility guards."""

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

import unittest
from core import playlist_selection as ps, format_choice as fc, timer
from core.scheduler import SynchronousScheduler
import json
import shutil
import subprocess
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from PySide6.QtWidgets import QApplication
import theme
import ui_kit
from unittest.mock import patch
from core import persistence
import logging
import re
import stat
import threading
import os, sys, tempfile, unittest, csv
from unittest import mock
import motion

app = None


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet('light'))
    ui_kit.set_theme('light')
    motion.reset_cache()


class TmpPaths(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        for name, fname in (("STATS_PATH", "stats.json"), ("DOWNLOAD_PROFILES_PATH", "dp.json"),
                            ("QUEUE_STATE_PATH", "q.json"), ("HISTORY_PATH", "h.json")):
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
        fmts = [{"format_id": "1", "height": "N/A", "ext": "mp4", "vcodec": "avc1", "acodec": "none"},
                {"format_id": "2", "height": 720, "ext": "mp4", "vcodec": "avc1", "acodec": "none"}]
        self.assertEqual(fc.available_heights(fmts), [720])
        fc.container_choices(fmts, 720)   # must not raise

    def test_timers_accept_delete_later(self):
        for cls in (timer.PeriodicTimer, timer.OneShotTimer):
            t = cls(60, lambda: None, SynchronousScheduler())
            t.start()
            thread = t._thread
            t.deleteLater()
            thread.join(2)          # OneShotTimer.stop() does not join
            self.assertFalse(t.is_active())

    def test_analytics_limit_zero_is_empty_and_none_is_all(self):
        from core import stats_analytics as sa
        entries = [{"website": "a", "success": True, "format": "mp4"}, {"website": "b", "success": True, "format": "mkv"}]
        for fn in (sa.by_website, sa.by_format):
            self.assertEqual(fn(entries, 0), [])
            self.assertEqual(len(fn(entries, None)), 2)
            self.assertEqual(len(fn(entries, 1)), 1)

    def test_gnome_animation_setting(self):
        from accessibility import _gnome_animations_disabled
        self.assertTrue(_gnome_animations_disabled("false\n"))
        self.assertFalse(_gnome_animations_disabled("true\n"))
        self.assertFalse(_gnome_animations_disabled(""))
        self.assertFalse(_gnome_animations_disabled("No such schema"))

    def test_stats_entry_cleaned(self):
        from core.persistence import _normalize_stats
        r = _normalize_stats({"history": [{"size": None, "duration": "x", "success": True}]})
        self.assertEqual(r["history"][0]["size"], 0)
        self.assertEqual(r["history"][0]["duration"], 0)
        from core.stats_analytics import kpis, website_stats
        kpis(r["history"]); website_stats(r["history"])


class DiagnosticsTests(unittest.TestCase):
    def test_redaction(self):
        from core.diagnostics_bundle import redact_log_text
        text = ("GET https://example.com/watch?v=abc&x=1 failed\n"
                r"saved C:\Users\haide\Videos\clip.mp4" "\n"
                "also /home/alice/Downloads/x.mp3 and /Users/bob/y")
        out = redact_log_text(text)
        self.assertNotIn("example.com", out)
        self.assertNotIn("haide", out)
        self.assertNotIn("alice", out)
        self.assertNotIn("bob", out)
        self.assertIn("<url>", out)
        self.assertIn(r"C:\Users\<user>\Videos\clip.mp4", out)

    def test_bundle_contains_only_redacted_logs(self):
        from core import diagnostics_bundle as db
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
        import inspect
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if hasattr(cls, "_maybe_auto_check_ytdlp_update"):
                return cls
        raise AssertionError("no class with the update-check methods")

    def test_timezone_aware_timestamp_does_not_raise(self):
        import update_checker
        stamp = datetime.now(timezone.utc).isoformat()           # recent, with +00:00
        for name, key in (("_maybe_auto_check_ytdlp_update", "last_ytdlp_update_check"),
                          ("_maybe_auto_check_app_update", "last_app_update_check")):
            fake = MagicMock()
            fake.settings = {key: stamp}
            fake._auto_update_action.isChecked.return_value = True
            fake._auto_app_update_action.isChecked.return_value = True
            with patch.object(update_checker, "app_update_repo_configured", return_value=True, create=True):
                getattr(update_checker.UpdateCheckerMixin if hasattr(update_checker, "UpdateCheckerMixin")
                        else self._mixin(update_checker), name)(fake)    # must not raise TypeError


class PersistenceTests(TmpPaths):
    def test_total_time_survives_reload(self):
        persistence.update_stats(True, 100, 12.5, "a.com", "mp4")
        persistence.update_stats(True, 100, 7.25, "a.com", "mp4")
        self.assertAlmostEqual(persistence.load_stats()["total_time"], 19.75)
        self.assertEqual(persistence._normalize_stats({"total_time": True})["total_time"], 0)
        self.assertEqual(persistence._normalize_stats({"total_time": float("nan")})["total_time"], 0)

    def test_unserialisable_option_does_not_block_queue_save(self):
        items = {"1": {"id": "1", "url": "https://x/y", "title": "t", "status": "Queued",
                       "options": {"match_filter": (lambda info: None), "format": "best"}}}
        self.assertTrue(persistence.save_queue_state(items, ["1"]))
        data = json.loads((self.dir / "q.json").read_text(encoding="utf-8"))
        saved = data["items"]["1"]
        self.assertNotIn("match_filter", json.dumps(saved))
        self.assertIn("best", json.dumps(saved))

    def test_export_scrub_and_ffmpeg_name(self):
        out = persistence.scrub_settings_for_export({
            "raw_ydl_options": "--password x", "watch_folder_path": r"C:\Users\bob\w", "theme": "dark"})
        self.assertEqual(out, {"theme": "dark"})
        from core import diagnostics_bundle as db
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
        v = persistence.validate_settings({"per_site_speed_limits": {"a.com": inf},
                                           "per_site_request_delay_ms": {"a.com": inf},
                                           "bandwidth_schedules": [{"start": "01:00", "end": "02:00", "limit_kbps": inf}]})
        self.assertEqual(v["per_site_speed_limits"], {})
        self.assertEqual(v["bandwidth_schedules"], [])
        from core.playlist_selection import duration_text
        self.assertTrue(duration_text(inf))
        keep = persistence.validate_settings({"accent_contrast": "bad"}, base={"accent_contrast": 0.4})
        self.assertAlmostEqual(keep["accent_contrast"], 0.4)

    def test_profiles_export_scrub_and_merge(self):
        from core import comprehensive_export as ce
        prof = {"id": "p1", "name": "One", "settings": {
            "proxy": "http://u:p@h:1", "post_download_command": "calc", "webhook_url": "https://hook/x",
            "raw_ydl_options": "--password x", "folder": r"C:\Users\bob", "media_type": "audio"}}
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
        inc = [{"id": "p1", "name": "Renamed", "settings": {"media_type": "video", "post_download_command": "evil"}},
               {"id": "p2", "name": "Two", "settings": {"media_type": "audio"}}, "junk", None]
        merged = ce.merge_download_profiles(local, inc)
        self.assertEqual([p["id"] for p in merged], ["p1", "p2"])
        self.assertEqual(merged[0]["name"], "Renamed")
        self.assertNotIn("post_download_command", merged[0]["settings"])

    def test_history_never_shows_empty_reason(self):
        from core.error_display import translated_error_title
        for cat in ("timeout", "rate_limit", "http", "fragment", "drm", "age_restricted",
                    "expired_url", "postprocessing", "network", "unknown"):
            self.assertTrue(translated_error_title(cat), cat)

    def test_misc_guards(self):
        from core.queue_report import _csv_safe_cell
        self.assertTrue(_csv_safe_cell("\t=1+1").startswith("'"))
        self.assertTrue(_csv_safe_cell("\r=1").startswith("'"))
        (self.dir / "h.json").write_text(json.dumps([{"a": 1}, "x", None]), encoding="utf-8")
        self.assertEqual(persistence.load_history(), [{"a": 1}])
        from core.events import Event
        ev = Event(); got = []
        ev.connect(lambda: 1 / 0); ev.connect(lambda: got.append(1))
        with self.assertLogs("core.events", "ERROR"):
            ev.emit()
        self.assertEqual(got, [1])
        from core.media_probe import _stream_bit_depth
        self.assertEqual(_stream_bit_depth({"pix_fmt": "yuvj420p"}), "8")
        from core.comprehensive_export import export_all
        bad = str(self.dir / "x.json")
        ok, _ = export_all({"theme": "dark"}, bad)
        self.assertTrue(ok and not os.path.exists(bad + ".tmp"))


class PersistenceFixTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_raw_option_secrets_not_persisted(self):
        from core import persistence, raw_options
        opts = raw_options.parse(
            "--ap-username bob --ap-password hunter2 --geo-verification-proxy http://u:p@h:1 "
            "--extractor-args youtube:po_token=SECRET --extractor-args youtube:player_client=web").options
        with patch.object(persistence, "QUEUE_STATE_PATH", self.dir / "q.json"):
            items = {"1": {"id": "1", "url": "https://x/y", "title": "t", "status": "Queued", "options": opts}}
            self.assertTrue(persistence.save_queue_state(items, ["1"]))
        text = (self.dir / "q.json").read_text(encoding="utf-8")
        for secret in ("hunter2", "u:p@h", "SECRET", "bob"):
            self.assertNotIn(secret, text)
        self.assertIn("player_client", text)          # harmless extractor args survive

    def test_aware_timestamp_does_not_crash_range_filter(self):
        from core import stats_analytics as sa
        e = [{"time": "2099-01-01T10:00:00+00:00", "success": True, "size": 1, "website": "a", "format": "mp4"}]
        self.assertEqual(len(sa.entries_in_range(e, 30)), 1)

    @unittest.skipIf(sys.platform == "win32", "POSIX permissions")
    def test_temp_file_is_owner_only_from_creation(self):
        from core import persistence
        with patch.object(os, "chmod"):                 # the later chmod must not be what saves us
            self.assertTrue(persistence._atomic_write_json(self.dir / "s.json", {"a": 1}))
        mode = stat.S_IMODE(os.stat(self.dir / "s.json").st_mode)
        self.assertEqual(mode & 0o077, 0)

    def test_flat_download_settings_are_scrubbed(self):
        from core import persistence
        out = persistence._scrub_download_settings({"proxy": "http://u:p@h", "cookie_file": "/c", "quality": "1080p"})
        self.assertEqual(out, {"quality": "1080p"})


if __name__ == "__main__":
    unittest.main()
