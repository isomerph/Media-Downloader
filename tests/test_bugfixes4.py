"""Tests for the fourth batch of audit fixes (BUG-41 to BUG-56)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["MD_REDUCED_MOTION"] = "1"
import _qt_test_setup  # noqa: F401

from core import persistence


class TmpPaths(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        for name, fname in (("STATS_PATH", "stats.json"), ("DOWNLOAD_PROFILES_PATH", "dp.json"),
                            ("QUEUE_STATE_PATH", "q.json"), ("HISTORY_PATH", "h.json")):
            p = patch.object(persistence, name, self.dir / fname)
            p.start()
            self.addCleanup(p.stop)


class Core(TmpPaths):
    def test_41_total_time_survives_reload(self):
        persistence.update_stats(True, 100, 12.5, "a.com", "mp4")
        persistence.update_stats(True, 100, 7.25, "a.com", "mp4")
        self.assertAlmostEqual(persistence.load_stats()["total_time"], 19.75)
        self.assertEqual(persistence._normalize_stats({"total_time": True})["total_time"], 0)
        self.assertEqual(persistence._normalize_stats({"total_time": float("nan")})["total_time"], 0)

    def test_42_unserialisable_option_does_not_block_queue_save(self):
        items = {"1": {"id": "1", "url": "https://x/y", "title": "t", "status": "Queued",
                       "options": {"match_filter": (lambda info: None), "format": "best"}}}
        self.assertTrue(persistence.save_queue_state(items, ["1"]))
        data = json.loads((self.dir / "q.json").read_text(encoding="utf-8"))
        saved = data["items"]["1"]
        self.assertNotIn("match_filter", json.dumps(saved))
        self.assertIn("best", json.dumps(saved))

    def test_43_export_scrub_and_ffmpeg_name(self):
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

    def test_44_burn_apostrophe(self):
        from core.workers import burn_subtitles_command
        cmd = burn_subtitles_command("ffmpeg", "v.mp4", "/t/Don't Stop.en.srt", "o.mp4")
        vf = cmd[cmd.index("-vf") + 1]
        self.assertEqual(vf, "subtitles='/t/Don" + "'\\\\\\''" + "t Stop.en.srt'")

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_44_burn_apostrophe_real_ffmpeg(self):
        from core.workers import burn_subtitles_command
        d = self.dir
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=d=1:s=160x120",
                        str(d / "v.mp4")], check=True)
        (d / "Don't Stop.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n", encoding="utf-8")
        cmd = burn_subtitles_command("ffmpeg", str(d / "v.mp4"), str(d / "Don't Stop.srt"), str(d / "o.mp4"))
        cmd.insert(1, "-loglevel"); cmd.insert(2, "error")
        r = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_45_metadata_keeps_stream_tags(self):
        from core import media_metadata as mm
        d = self.dir
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=d=1",
                        "-f", "lavfi", "-i", "sine=f=300:d=1", "-map", "0", "-map", "1",
                        "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=fra",
                        str(d / "a.mkv")], check=True)
        with patch.object(mm, "find_ffmpeg", return_value=shutil.which("ffmpeg")):
            mm.write_metadata_copy(str(d / "a.mkv"), str(d / "b.mkv"), {"title": "X"})
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream_tags=language",
                              "-of", "csv=p=0", str(d / "b.mkv")], capture_output=True, text=True).stdout.split()
        self.assertEqual(out, ["eng", "fra"])

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_46_audio_tool_keeps_cover_art(self):
        from core import audio_processing as ap
        d = self.dir
        ff = shutil.which("ffmpeg")
        subprocess.run([ff, "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=d=1", "-f", "lavfi",
                        "-i", "color=red:s=64x64:d=1", "-frames:v", "1", "-map", "0", "-map", "1",
                        "-c:v", "mjpeg", "-disposition:v", "attached_pic", str(d / "in.mp3")], check=True)
        with patch.object(ap, "find_ffmpeg", return_value=ff):
            args = ap.build_ffmpeg_args(ap.AudioProcessingOptions(), str(d / "in.mp3"), str(d / "out.mp3"))
            self.assertNotIn("-vn", args)
            subprocess.run([a for a in args if a not in ("-progress", "pipe:1")][:1] + ["-loglevel", "error"]
                           + [a for a in args[1:] if a not in ("-progress", "pipe:1")], check=True)
            # video input must still drop the video
            subprocess.run([ff, "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=d=1:s=64x64",
                            "-f", "lavfi", "-i", "sine=d=1", "-shortest", str(d / "v.mp4")], check=True)
            vargs = ap.build_ffmpeg_args(ap.AudioProcessingOptions(), str(d / "v.mp4"), str(d / "v.mp3"))
            self.assertIn("-vn", vargs)
        kinds = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of",
                                "csv=p=0", str(d / "out.mp3")], capture_output=True, text=True).stdout.split()
        self.assertEqual(sorted(kinds), ["audio", "video"])

    def test_47_webm_to_mkv_does_not_overwrite(self):
        src = inspect_source("core.video_processing")
        self.assertIn("while new_output.exists()", src)

    def test_48_validate_settings_edges(self):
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

    def test_49_50_profiles_export_scrub_and_merge(self):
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

    def test_51_history_never_shows_empty_reason(self):
        from core.error_display import translated_error_title
        for cat in ("timeout", "rate_limit", "http", "fragment", "drm", "age_restricted",
                    "expired_url", "postprocessing", "network", "unknown"):
            self.assertTrue(translated_error_title(cat), cat)

    def test_52_duplicate_keeper(self):
        from core import media_duplicates as md
        d = self.dir
        old, new = d / "a_Copyright.mp4", d / "b_Copyright.mp4"
        old.write_bytes(b"x"); new.write_bytes(b"x")
        os.utime(old, (1000, 1000)); os.utime(new, (2000, 2000))
        grp = {"kind": "content", "files": [str(new), str(old)]}
        self.assertEqual(md._suggest_keeper(grp), str(old))
        # the older one wins even when its path sorts later
        z_old, a_new = d / "z.mp4", d / "a.mp4"
        z_old.write_bytes(b"y"); a_new.write_bytes(b"y")
        os.utime(z_old, (1000, 1000)); os.utime(a_new, (2000, 2000))
        self.assertEqual(md._suggest_keeper({"kind": "content", "files": [str(a_new), str(z_old)]}), str(z_old))
        # real copy markers lose, look-alikes do not
        orig, cp = d / "Season_1.mkv", d / "Season_1 (1).mkv"
        orig.write_bytes(b"z"); cp.write_bytes(b"z")
        os.utime(orig, (2000, 2000)); os.utime(cp, (1000, 1000))
        self.assertEqual(md._suggest_keeper({"kind": "content", "files": [str(cp), str(orig)]}), str(orig))

    def test_53_small(self):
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


def inspect_source(mod):
    import importlib
    return Path(importlib.import_module(mod).__file__).read_text(encoding="utf-8")


class UiImports(unittest.TestCase):
    def test_54_55_no_prefixed_duplicates(self):
        ui_dir = Path(__file__).resolve().parent.parent / "src" / "ui"
        import re
        bad = re.compile(r"^\s*(?:from ui\.(?!qt_bridge)\w+ import|import ui\.(?!qt_bridge)\w+)", re.M)
        for name in ("kit_base.py", "ui_kit.py", "dialogs.py"):
            self.assertIsNone(bad.search((ui_dir / name).read_text(encoding="utf-8")), name)
        self.assertNotIn("ui.ui_kit", (ui_dir / "dialogs.py").read_text(encoding="utf-8"))

    def test_56_gallery_and_history(self):
        ui_dir = Path(__file__).resolve().parent.parent / "src" / "ui"
        self.assertIn("install_menu_style(app)", (ui_dir / "ui_gallery.py").read_text(encoding="utf-8"))
        self.assertIn('tr("Export history", "HistoryWidget"), "download_history.csv"',
                      (ui_dir / "history_widget.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
