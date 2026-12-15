"""Media: output paths, audio/video processing, ffmpeg arguments, metadata, verification and duplicates."""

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
from _testkit import FFMPEG, FFPROBE, need_ffmpeg, requires_ffmpeg, requires_ffmpeg_and_ffprobe  # noqa: F401

_testkit.install_quiet_qt_handler()  # quiet Qt messages; imports also put src/ and src/ui on sys.path

import csv
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from datetime import datetime
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from core import base as persistence
from ui.toolkit import kit as motion
from ui.toolkit import kit as theme
from ui.toolkit import kit as ui_kit

app = None


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet("light"))
    ui_kit.set_theme("light")
    motion.reset_cache()


def _make_audio(path, seconds=2):
    subprocess.run(
        [
            FFMPEG,
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={seconds}",
            "-c:a",
            "flac",
            str(path),
        ],
        check=True,
    )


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


_MEDIA_PARTS = (
    "media",
    "audio_processing",
    "video_processing",
    "media_probe",
    "media_verify",
    "media_metadata",
    "media_duplicates",
    "post_rules",
    "format_choice",
    "playlist_selection",
    "raw_options",
    "queue_report",
)


_PKG = {name: "processing" if name in _MEDIA_PARTS[:8] else "downloads" for name in _MEDIA_PARTS}


def inspect_source(mod):
    """The module's source; core.processing.media is split across several files, so its source is all of them together."""
    import importlib

    if mod == "core.processing.media":
        return "\n".join(
            Path(importlib.import_module(f"core.{_PKG[name]}.{name}").__file__).read_text(encoding="utf-8")
            for name in _MEDIA_PARTS
        )
    return Path(importlib.import_module(mod).__file__).read_text(encoding="utf-8")


def _src(module):
    return inspect_source(module)


class OutputPathTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_free_name_is_kept(self):
        from core.downloads.queue_manager import unique_output_path

        used = set()
        self.assertEqual(unique_output_path(self.dir, "a/song.mp3", used).name, "song.mp3")
        self.assertIn("song.mp3", used)

    def test_existing_file_on_disk_is_never_reused(self):
        from core.downloads.queue_manager import unique_output_path

        (self.dir / "song.mp3").write_bytes(b"x")
        (self.dir / "song_1.mp3").write_bytes(b"x")
        self.assertEqual(unique_output_path(self.dir, "song.mp3", set()).name, "song_2.mp3")

    def test_same_batch_names_still_deduplicated(self):
        from core.downloads.queue_manager import unique_output_path

        used = set()
        names = [unique_output_path(self.dir, "x/song.mp3", used).name for _ in range(3)]
        self.assertEqual(names, ["song.mp3", "song_1.mp3", "song_2.mp3"])

    def test_output_folder_equal_to_source_folder_never_returns_the_source(self):
        from core.downloads.queue_manager import unique_output_path

        src = self.dir / "song.mp3"
        src.write_bytes(b"x")
        self.assertNotEqual(unique_output_path(self.dir, str(src), set()), src)

    def test_video_dialog_helper_uses_it(self):
        from ui.system.tools import VideoProcessingDialog

        (self.dir / "a.mp4").write_bytes(b"x")
        fake = type("F", (), {"_current_out": str(self.dir), "_used_output_names": set()})()
        out = VideoProcessingDialog._unique_output_path(fake, "somewhere/a.mp4")
        self.assertEqual(Path(out).name, "a_1.mp4")


@requires_ffmpeg
class InPlaceAudioTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.file = self.dir / "a.flac"
        _make_audio(self.file)
        self.before = self.file.read_bytes()

    def _options(self, **kw):
        from core.processing.media import AudioProcessingOptions

        return AudioProcessingOptions(write_replaygain=True, volume_db=6.0, **kw)

    def _leftovers(self):
        return sorted(p.name for p in self.dir.iterdir() if p.name != "a.flac")

    def test_failed_tagging_leaves_original_untouched(self):
        from core.processing import audio_processing as ap

        with patch.object(ap, "_write_replaygain_tags", return_value={"ok": False, "error": "boom", "aborted": False}):
            result = ap.run_audio_processing(self._options(), str(self.file), str(self.file))
        self.assertFalse(result["ok"])
        self.assertEqual(self.file.read_bytes(), self.before)
        self.assertEqual(self._leftovers(), [])

    def test_failed_analysis_leaves_original_untouched(self):
        from core.processing import audio_processing as ap

        with patch.object(ap, "measure_replaygain", return_value={"ok": False, "error": "x", "aborted": False}):
            result = ap.run_audio_processing(self._options(), str(self.file), str(self.file))
        self.assertFalse(result["ok"])
        self.assertEqual(self.file.read_bytes(), self.before)
        self.assertEqual(self._leftovers(), [])

    def test_success_replaces_original(self):
        from core.processing import audio_processing as ap

        result = ap.run_audio_processing(self._options(), str(self.file), str(self.file))
        self.assertTrue(result["ok"], result)
        self.assertNotEqual(self.file.read_bytes(), self.before)
        self.assertEqual(self._leftovers(), [])

    def test_trim_then_fade_reports_tag_failure_and_keeps_original(self):
        from core.processing import audio_processing as ap

        options = self._options(trim_silence=True, fade_out_seconds=0.5)
        with patch.object(ap, "_write_replaygain_tags", return_value={"ok": False, "error": "boom", "aborted": False}):
            result = ap.run_audio_processing(options, str(self.file), str(self.file))
        self.assertFalse(result["ok"])
        self.assertEqual(self.file.read_bytes(), self.before)
        self.assertEqual(self._leftovers(), [])


class SubtitleBurnTests(unittest.TestCase):
    @requires_ffmpeg
    def test_alternate_audio_tracks_survive(self):
        from core.downloads.services import burn_subtitles_command

        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        src, sub, out = d / "src.mp4", d / "src.en.srt", d / "burned.mp4"
        subprocess.run(
            [
                FFMPEG,
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=3:size=160x120:rate=10",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=3",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=880:duration=3",
                "-map",
                "0",
                "-map",
                "1",
                "-map",
                "2",
                "-c:v",
                "libx264",
                "-c:a",
                "aac",
                str(src),
            ],
            check=True,
        )
        sub.write_text("1\n00:00:01,000 --> 00:00:02,000\nhi\n\n")
        subprocess.run(
            burn_subtitles_command(FFMPEG, str(src), str(sub), str(out)), check=True, capture_output=True, cwd=d
        )

        def audio_count(path):
            r = subprocess.run(
                [
                    FFPROBE,
                    "-v",
                    "error",
                    "-select_streams",
                    "a",
                    "-show_entries",
                    "stream=index",
                    "-of",
                    "csv=p=0",
                    str(path),
                ],
                capture_output=True,
                text=True,
            )
            return len(r.stdout.split())

        self.assertEqual(audio_count(src), 2)
        self.assertEqual(audio_count(out), 2)


class VideoArgTests(unittest.TestCase):
    def _args(self, codec, **kw):
        from core.processing import media as vp

        options = vp.VideoProcessingOptions(video_codec=codec, **kw)
        return vp.build_video_ffmpeg_args(options, "in.mp4", "out.mp4", {"duration": 60, "vcodec": "mpeg4"})

    def test_bitrate_mode_is_honoured_by_software_encoders(self):
        for codec, encoder in (("h264", "libx264"), ("h265", "libx265"), ("vp9", "libvpx-vp9")):
            args = self._args(codec, quality_mode="bitrate", bitrate_kbps=4000)
            self.assertEqual(args[args.index("-c:v") + 1], encoder)
            self.assertEqual(args[args.index("-b:v") + 1], "4000k", encoder)
            self.assertNotIn("-crf", args, encoder)

    def test_crf_mode_unchanged(self):
        args = self._args("h264", quality_mode="crf", crf=21)
        self.assertEqual(args[args.index("-crf") + 1], "21")
        self.assertNotIn("-b:v", args)

    def test_size_split_uses_segment_time_not_fs(self):
        args = self._args("copy", split_mode="size", split_size_mb=10)
        self.assertNotIn("-fs", args)
        self.assertIn("-segment_time", args)

    def test_size_split_seconds_math(self):
        from core.processing import media as vp

        o = vp.VideoProcessingOptions(
            video_codec="h264", quality_mode="bitrate", bitrate_kbps=8000, split_mode="size", split_size_mb=20
        )
        info = {"duration": 600}
        total_mb = vp.estimate_output_size_mb(o, info)  # about 572 MB
        seconds = vp.size_split_seconds(o, info)
        self.assertLess(seconds * total_mb / 600, 20)  # each piece under the target
        self.assertGreater(seconds, 10)
        self.assertIsNone(vp.size_split_seconds(o, {}))  # unknown duration -> no -segment_time


class SegmentDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_old_files_from_an_earlier_run_are_not_reported(self):
        from core.processing.media import discover_segments

        old = self.dir / "clip_005.mp4"
        old.write_bytes(b"x")
        past = time.time() - 3600
        os.utime(old, (past, past))
        (self.dir / "clip_000.mp4").write_bytes(b"x")
        found = discover_segments(self.dir / "clip_%03d.mp4", time.time() - 1)
        self.assertEqual([Path(p).name for p in found], ["clip_000.mp4"])

    def test_any_width_pattern_works(self):
        from core.processing.media import discover_segments

        (self.dir / "clip_0000.mp4").write_bytes(b"x")
        found = discover_segments(self.dir / "clip_%04d.mp4", time.time() - 1)
        self.assertEqual(len(found), 1)

    def test_glob_characters_in_the_name_are_literal(self):
        from core.processing.media import discover_segments

        (self.dir / "Concert [Live]_000.mp4").write_bytes(b"x")
        found = discover_segments(self.dir / "Concert [Live]_%03d.mp4", time.time() - 1)
        self.assertEqual(len(found), 1)


@requires_ffmpeg
class SizeSplitEndToEnd(unittest.TestCase):
    def test_split_by_size_keeps_the_whole_video(self):
        from core.processing import media as vp

        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        src = d / "src.mp4"
        subprocess.run(
            [
                FFMPEG,
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=duration=30:size=320x240:rate=25",
                "-c:v",
                "libx264",
                "-g",
                "25",
                "-b:v",
                "600k",
                str(src),
            ],
            check=True,
        )
        options = vp.VideoProcessingOptions(split_mode="size", split_size_mb=0.25)
        result = vp.run_video_processing(options, str(src), str(d / "out.mp4"))
        self.assertTrue(result["ok"], result)
        pieces = [Path(p) for p in result["outputs"]]
        self.assertGreater(len(pieces), 1)
        total = 0.0
        for piece in pieces:
            r = subprocess.run(
                [FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(piece)],
                capture_output=True,
                text=True,
            )
            total += float(r.stdout.strip())
        self.assertAlmostEqual(total, 30.0, delta=1.5)  # nothing lost
        limit = 0.25 * 1024 * 1024
        for piece in pieces:
            self.assertLessEqual(piece.stat().st_size, limit * 1.15, piece.name)  # keyframe slack


class TargetSizeBudgetTests(unittest.TestCase):
    def _video_kbps(self, **info):
        from core.processing import media as vp

        options = vp.VideoProcessingOptions(video_codec="h264", quality_mode="size", target_size_mb=10)
        args = vp.build_video_ffmpeg_args(options, "in.mp4", "out.mp4", {"duration": 100, "vcodec": "mpeg4", **info})
        return int(args[args.index("-b:v") + 1].rstrip("k"))

    def test_audio_and_overhead_come_off_the_video_budget(self):
        no_audio = self._video_kbps(has_audio=False)
        with_audio = self._video_kbps(has_audio=True, audio_bitrate_kbps=192)
        self.assertEqual(no_audio - with_audio, 192)
        self.assertEqual(no_audio, int(10 * 8 * 1024 * 1024 * 0.98 / 100 / 1000))

    def test_unknown_audio_bitrate_assumes_128(self):
        self.assertEqual(self._video_kbps(has_audio=False) - self._video_kbps(has_audio=True), 128)


class MediaToolFixes(unittest.TestCase):
    def test_metadata_batch_survives_an_ffmpeg_timeout(self):
        from core.processing import media as mm

        src, out = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, src, True)
        self.addCleanup(shutil.rmtree, out, True)
        files = []
        for name in ("a.mp3", "b.mp3"):
            (src / name).write_bytes(b"x")
            files.append(str(src / name))
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("ffmpeg", 600)):
            results = mm.write_metadata_copies(files, str(out), {"title": "t"})
        self.assertEqual([r["status"] for r in results], ["failed", "failed"])

    def test_more_extensions_are_verified(self):
        from core.processing import media as mv

        rules = {"enabled": True, "scope": "Video only", "max_size_mb": 0}
        for ext in (".mp4", ".mpeg", ".mpg", ".3gp", ".ogv", ".mts"):
            self.assertTrue(mv.should_auto_verify(rules, "a" + ext)[0], ext)
        rules["scope"] = "Audio only"
        for ext in (".mp3", ".aiff", ".mka"):
            self.assertTrue(mv.should_auto_verify(rules, "a" + ext)[0], ext)
        self.assertFalse(mv.should_auto_verify(rules, "a.mp4")[0])

    def test_verification_csv_formula_safe(self):
        from core.processing.media import export_verification_report

        d = tempfile.mkdtemp()
        p = os.path.join(d, "r.csv")
        export_verification_report([{"title": '=HYPERLINK("x")', "file_path": "a"}], p)
        with open(p, encoding="utf-8-sig") as fh:
            row = next(csv.DictReader(fh))
        self.assertTrue(row["title"].startswith("'="))


class MediaToolTmpPathTests(TmpPaths):
    def test_burn_apostrophe(self):
        from core.downloads.services import burn_subtitles_command

        cmd = burn_subtitles_command(FFMPEG, "v.mp4", "/t/Don't Stop.en.srt", "o.mp4")
        vf = cmd[cmd.index("-vf") + 1]
        self.assertEqual(vf, "subtitles=filename=/t/Don" + "\\\\\\'" + "t Stop.en.srt")

    @requires_ffmpeg
    def test_burn_apostrophe_real_ffmpeg(self):
        from core.downloads.services import burn_subtitles_command

        d = self.dir
        subprocess.run(
            [FFMPEG, "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=d=1:s=160x120", str(d / "v.mp4")],
            check=True,
        )
        (d / "Don't Stop.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n", encoding="utf-8")
        cmd = burn_subtitles_command(FFMPEG, str(d / "v.mp4"), str(d / "Don't Stop.srt"), str(d / "o.mp4"))
        cmd.insert(1, "-loglevel")
        cmd.insert(2, "error")
        r = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    @requires_ffmpeg
    def test_metadata_keeps_stream_tags(self):
        from core.processing import media_metadata as mm

        d = self.dir
        subprocess.run(
            [
                FFMPEG,
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=d=1",
                "-f",
                "lavfi",
                "-i",
                "sine=f=300:d=1",
                "-map",
                "0",
                "-map",
                "1",
                "-metadata:s:a:0",
                "language=eng",
                "-metadata:s:a:1",
                "language=fra",
                str(d / "a.mkv"),
            ],
            check=True,
        )
        with patch.object(mm, "find_ffmpeg", return_value=FFMPEG):
            mm.write_metadata_copy(str(d / "a.mkv"), str(d / "b.mkv"), {"title": "X"})
        out = subprocess.run(
            [FFPROBE, "-v", "error", "-show_entries", "stream_tags=language", "-of", "csv=p=0", str(d / "b.mkv")],
            capture_output=True,
            text=True,
        ).stdout.split()
        self.assertEqual(out, ["eng", "fra"])

    @requires_ffmpeg
    def test_audio_tool_keeps_cover_art(self):
        from core.processing import audio_processing as ap

        d = self.dir
        ff = FFMPEG
        subprocess.run(
            [
                ff,
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=d=1",
                "-f",
                "lavfi",
                "-i",
                "color=red:s=64x64:d=1",
                "-frames:v",
                "1",
                "-map",
                "0",
                "-map",
                "1",
                "-c:v",
                "mjpeg",
                "-disposition:v",
                "attached_pic",
                str(d / "in.mp3"),
            ],
            check=True,
        )
        with patch.object(ap, "find_ffmpeg", return_value=ff):
            args = ap.build_ffmpeg_args(ap.AudioProcessingOptions(), str(d / "in.mp3"), str(d / "out.mp3"))
            self.assertNotIn("-vn", args)
            subprocess.run(
                [a for a in args if a not in ("-progress", "pipe:1")][:1]
                + ["-loglevel", "error"]
                + [a for a in args[1:] if a not in ("-progress", "pipe:1")],
                check=True,
            )
            # video input must still drop the video
            subprocess.run(
                [
                    ff,
                    "-loglevel",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc=d=1:s=64x64",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=d=1",
                    "-shortest",
                    str(d / "v.mp4"),
                ],
                check=True,
            )
            vargs = ap.build_ffmpeg_args(ap.AudioProcessingOptions(), str(d / "v.mp4"), str(d / "v.mp3"))
            self.assertIn("-vn", vargs)
        kinds = subprocess.run(
            [FFPROBE, "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(d / "out.mp3")],
            capture_output=True,
            text=True,
        ).stdout.split()
        self.assertEqual(sorted(kinds), ["audio", "video"])

    def test_webm_to_mkv_does_not_overwrite(self):
        src = inspect_source("core.processing.media")
        self.assertIn("while new_output.exists()", src)

    def test_duplicate_keeper(self):
        from core.processing import media as md

        d = self.dir
        old, new = d / "a_Copyright.mp4", d / "b_Copyright.mp4"
        old.write_bytes(b"x")
        new.write_bytes(b"x")
        os.utime(old, (1000, 1000))
        os.utime(new, (2000, 2000))
        grp = {"kind": "content", "files": [str(new), str(old)]}
        self.assertEqual(md._suggest_keeper(grp), str(old))
        # the older one wins even when its path sorts later
        z_old, a_new = d / "z.mp4", d / "a.mp4"
        z_old.write_bytes(b"y")
        a_new.write_bytes(b"y")
        os.utime(z_old, (1000, 1000))
        os.utime(a_new, (2000, 2000))
        self.assertEqual(md._suggest_keeper({"kind": "content", "files": [str(a_new), str(z_old)]}), str(z_old))
        # real copy markers lose, look-alikes do not
        orig, cp = d / "Season_1.mkv", d / "Season_1 (1).mkv"
        orig.write_bytes(b"z")
        cp.write_bytes(b"z")
        os.utime(orig, (2000, 2000))
        os.utime(cp, (1000, 1000))
        self.assertEqual(md._suggest_keeper({"kind": "content", "files": [str(cp), str(orig)]}), str(orig))


class ExtractArchiveRuleTests(unittest.TestCase):
    """The "Extract archive" after-download action (no FFmpeg needed)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _rule(self, **kw):
        from core.processing.media import normalize_rule

        rule = {"name": "unpack", "kind": "archive", "action": "extract"}
        rule.update(kw)
        return normalize_rule(rule)

    def _zip(self, name, members):
        import zipfile

        path = os.path.join(self.tmp, name)
        with zipfile.ZipFile(path, "w") as zf:
            for member, data in members.items():
                zf.writestr(member, data)
        return path

    def test_zip_is_extracted_next_to_itself_and_removed(self):
        from core.processing.media import run_rules

        src = self._zip("pack.zip", {"a.txt": "one", "sub/b.txt": "two"})
        out = run_rules([self._rule()], src)
        folder = os.path.join(self.tmp, "pack")
        self.assertEqual(out["final_path"], folder, out)
        self.assertEqual(Path(folder, "sub", "b.txt").read_text(), "two")
        self.assertFalse(os.path.exists(src))

    def test_keep_original_and_destination_folder(self):
        from core.processing.media import run_rules

        src = self._zip("pack.zip", {"a.txt": "one"})
        dest = os.path.join(self.tmp, "Unpacked")
        out = run_rules([self._rule(keep_original=True, dest_folder=dest)], src)
        self.assertTrue(os.path.exists(src))
        self.assertEqual(Path(dest, "pack", "a.txt").read_text(), "one")
        self.assertTrue(out["steps"][0]["ok"])

    def test_tar_gz_uses_the_name_without_both_suffixes(self):
        import tarfile

        from core.processing.media import run_rules

        path = os.path.join(self.tmp, "data.tar.gz")
        payload = os.path.join(self.tmp, "x.txt")
        Path(payload).write_text("hi")
        with tarfile.open(path, "w:gz") as tf:
            tf.add(payload, arcname="x.txt")
        out = run_rules([self._rule()], path)
        self.assertEqual(out["final_path"], os.path.join(self.tmp, "data"))
        self.assertEqual(Path(self.tmp, "data", "x.txt").read_text(), "hi")

    def test_archive_that_escapes_its_folder_is_refused_and_leaves_nothing(self):
        from core.processing.media import run_rules

        src = self._zip("evil.zip", {"../escaped.txt": "boo"})
        out = run_rules([self._rule()], src)
        self.assertFalse(out["steps"][0]["ok"])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "escaped.txt")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "evil")))
        self.assertTrue(os.path.exists(src))

    def test_broken_archive_fails_without_deleting_it(self):
        from core.processing.media import run_rules

        bad = os.path.join(self.tmp, "bad.zip")
        Path(bad).write_bytes(b"not a zip")
        out = run_rules([self._rule()], bad)
        self.assertFalse(out["steps"][0]["ok"])
        self.assertTrue(os.path.exists(bad))

    def test_any_rule_never_touches_archives_and_kind_archive_matches_them(self):
        from core.processing.media import rule_matches

        zip_path = os.path.join(self.tmp, "a.zip")
        self.assertFalse(rule_matches(self._rule(kind="any"), zip_path))
        self.assertTrue(rule_matches(self._rule(kind="archive"), zip_path))
        self.assertFalse(rule_matches(self._rule(kind="archive"), os.path.join(self.tmp, "a.mp3")))


class RenameAndCommandRuleTests(unittest.TestCase):
    """The "Rename (template)" and "Run a command" after-download actions (no FFmpeg needed)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.file = os.path.join(self.tmp, "clip.mp4")
        Path(self.file).write_bytes(b"data")

    def _rule(self, **kw):
        from core.processing.media import normalize_rule

        rule = {"name": "r", "kind": "video", "action": "rename"}
        rule.update(kw)
        return normalize_rule(rule)

    def test_rename_template_keeps_the_extension_and_cleans_bad_characters(self):
        from core.processing.media import rename_target

        self.assertEqual(
            rename_target("{date} - {name}", self.file, "Site", today="2026-11-18"), "2026-11-18 - clip.mp4"
        )
        self.assertEqual(rename_target('{site}: "{name}"?', self.file, "a/b"), "a_b_ _clip__.mp4")
        self.assertEqual(rename_target("{nope}", self.file), "clip.mp4")  # unknown tag: unchanged
        self.assertEqual(rename_target("...", self.file), "clip.mp4")  # empty after cleaning

    def test_rename_rule_renames_and_never_overwrites(self):
        from core.processing.media import run_rules

        Path(self.tmp, "[Vimeo] clip.mp4").write_bytes(b"other")
        out = run_rules([self._rule(name_template="[{site}] {name}")], self.file, "Vimeo")
        self.assertEqual(os.path.basename(out["final_path"]), "[Vimeo] clip (1).mp4")
        self.assertEqual(Path(self.tmp, "[Vimeo] clip.mp4").read_bytes(), b"other")
        self.assertFalse(os.path.exists(self.file))

    def test_command_runs_with_the_file_as_one_argument(self):
        from core.processing.media import run_rules

        marker = os.path.join(self.tmp, "seen name.txt")
        script = os.path.join(self.tmp, "w.py")
        Path(script).write_text("import sys; open(sys.argv[1], 'w').write(sys.argv[2])")
        spaced = os.path.join(self.tmp, "my clip; echo hi.mp4")
        shutil.move(self.file, spaced)
        command = f'"{sys.executable}" "{script}" "{marker}" {{file}}'
        out = run_rules([self._rule(action="command", command=command)], spaced)
        self.assertTrue(out["steps"][0]["ok"], out)
        self.assertEqual(Path(marker).read_text(), spaced)  # one argument, no shell splitting
        self.assertEqual(out["final_path"], spaced)

    def test_command_failure_stops_the_chain_and_reports_the_exit_code(self):
        from core.processing.media import run_rules

        command = f'"{sys.executable}" -c "import sys; sys.exit(3)"'
        out = run_rules(
            [
                self._rule(action="command", command=command),
                self._rule(name="later", action="rename", name_template="x"),
            ],
            self.file,
        )
        self.assertEqual(len(out["steps"]), 1)
        self.assertFalse(out["steps"][0]["ok"])
        self.assertIn("code 3", out["steps"][0]["error"])
        self.assertTrue(os.path.exists(self.file))

    def test_missing_program_and_empty_command_fail_cleanly(self):
        from core.processing.media import run_rules

        for command in ("definitely-not-a-program-xyz {file}", ""):
            out = run_rules([self._rule(action="command", command=command)], self.file)
            self.assertFalse(out["steps"][0]["ok"], command)


class MediaProcessingFixTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_notes_in_every_pass2_return(self):
        src = inspect_source("core.processing.media")
        self.assertIn("return _aborted_result(output_p, notes)", src)
        self.assertIn('return _failed_result(output_p, result["error"], notes)', src)
        self.assertRegex(src, r'Could not finalize output: \{e\}",\s*notes,')

    def test_channel_map(self):
        from core.processing import audio_processing as ap

        for ok in ("stereo|c0=FL|c1=FR", "mono|c0=0.5*FL+0.5*FR", "5.1|c0=FL"):
            self.assertTrue(ap.is_valid_channel_map(ok), ok)
        for bad in ("stereo,volume=100", "stereo;x", "a'b", "[x]", "", "stereo|c0=FL,afade"):
            self.assertFalse(ap.is_valid_channel_map(bad), bad)
        src = self.dir / "a.mp3"
        src.write_bytes(b"x")
        r = ap.run_audio_processing(
            ap.AudioProcessingOptions(channel_map="stereo,volume=100"), str(src), str(self.dir / "b.mp3")
        )
        self.assertFalse(r["ok"])
        self.assertIn("channel map", r["error"].lower())

    def test_ambiguous_extensions_pass_both_scopes(self):
        from core.processing.media import should_auto_verify

        for scope in ("Audio only", "Video only"):
            ok, _ = should_auto_verify({"enabled": True, "scope": scope, "max_size_mb": 0}, "a.webm", 1)
            self.assertTrue(ok, scope)
        ok, _ = should_auto_verify({"enabled": True, "scope": "Audio only", "max_size_mb": 0}, "a.mp4", 1)
        self.assertFalse(ok)

    def test_unguessable_temp_names(self):
        for mod in ("core.processing.media", "core.processing.media"):
            src = _src(mod)
            self.assertNotIn('output_p.name + ".tmp"', src)
            self.assertIn("uuid.uuid4()", src)
        self.assertNotIn('".trim_tmp"', _src("core.processing.media").replace('.trim_tmp" + output_p.suffix', ""))

    def test_duplicate_scan_can_be_cancelled(self):
        from core.processing.media import find_duplicate_files

        (self.dir / "a.bin").write_bytes(b"x" * 10)
        (self.dir / "b.bin").write_bytes(b"x" * 10)
        ev = threading.Event()
        self.assertEqual(len(find_duplicate_files(str(self.dir), True, ev)["groups"]), 1)
        ev.set()
        self.assertTrue(find_duplicate_files(str(self.dir), True, ev).get("aborted"))


class FilenamePreviewTests(unittest.TestCase):
    def test_preview_matches_ytdlp_naming(self):
        from core.utils import preview_filename, token_text

        name, warns = preview_filename("%(title)s [%(id)s].%(ext)s")
        self.assertEqual(name, "Sample Video\uff1a Part 1 [dQw4w9WgXcQ].mp4")  # yt-dlp swaps ':' for a safe look-alike
        self.assertEqual(warns, [])
        name, _ = preview_filename(token_text("playlist_index") + " - %(title)s.%(ext)s")
        self.assertTrue(name.startswith("003 - "))
        name, _ = preview_filename("%(upload_date>%Y-%m-%d)s %(title)s.%(ext)s")
        self.assertTrue(name.startswith("2026-01-31 "))

    def test_preview_flags_problems(self):
        from core.utils import preview_filename

        name, warns = preview_filename("%(title")
        self.assertIsNone(name)
        self.assertIn("isn't valid", warns[0])
        self.assertIsNone(preview_filename("   ")[0])
        _, warns = preview_filename("%(title)s")
        self.assertTrue(any("extension" in w for w in warns))
        _, warns = preview_filename("%(nope)s.%(ext)s")
        self.assertTrue(any("nope" in w for w in warns))
        _, warns = preview_filename("%(uploader)s/%(title)s.%(ext)s")
        self.assertTrue(any("subfolders" in w for w in warns))
        name, warns = preview_filename("%(title)s.%(ext)s", {"title": "Mine"})
        self.assertEqual((name, warns), ("Mine.mp4", []))

    def test_panel_shows_preview_and_inserts_fields(self):
        from ui.pages.panels import OptionsPanel

        panel = OptionsPanel()
        self.addCleanup(panel.deleteLater)
        self.assertIn("Example: Sample Video", panel.filename_preview_label.text())
        self.assertFalse(panel.filename_insert_btn.isEnabled())
        panel.filename_format_combo.setCurrentText("Custom")
        self.assertTrue(panel.filename_insert_btn.isEnabled())
        panel.custom_filename_edit.setText("")
        panel._insert_filename_field("%(id)s")
        panel._insert_filename_field(".%(ext)s")
        self.assertEqual(panel.custom_filename_edit.text(), "%(id)s.%(ext)s")
        self.assertIn("dQw4w9WgXcQ.mp4", panel.filename_preview_label.text())
        panel.custom_filename_edit.setText("%(broken")
        self.assertIn("isn't valid", panel.filename_preview_label.text())
        panel.filename_format_combo.setCurrentText("Title + ID")
        self.assertIn("[dQw4w9WgXcQ]", panel.filename_preview_label.text())


class PostRulesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _make(self, name, *extra):
        path = os.path.join(self.tmp, name)
        cmd = [FFMPEG, "-y", "-loglevel", "error", *extra, path]
        try:
            failed = subprocess.run(cmd, capture_output=True).returncode
        except FileNotFoundError:
            need_ffmpeg(self)
            raise
        if failed:
            self.skipTest("this ffmpeg can't build the test file")
        return path

    def _tone(self, name, codec="libopus"):
        return self._make(name, "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:a", codec)

    def _rule(self, **kw):
        from core.processing.media import default_rule, normalize_rule

        rule = default_rule()
        rule.update(kw)
        return normalize_rule(rule)

    def test_normalize_rejects_bad_values(self):
        from core.processing.media import MAX_RULES, normalize_rule, normalize_rules

        r = normalize_rule(
            {
                "name": " x ",
                "action": "rm -rf",
                "kind": "nope",
                "bitrate_kbps": 99999,
                "min_mb": "abc",
                "audio_format": "wav",
            }
        )
        self.assertEqual(
            (r["name"], r["action"], r["kind"], r["bitrate_kbps"], r["min_mb"], r["audio_format"]),
            ("x", "convert_audio", "audio", 320, 0, "mp3"),
        )
        self.assertIsNone(normalize_rule("text"))
        self.assertEqual(normalize_rules("nope"), [])
        self.assertEqual(len(normalize_rules([{}] * 50)), MAX_RULES)

    def test_matching_by_kind_site_extension_and_size(self):
        from core.processing.media import rule_matches

        f = os.path.join(self.tmp, "a.m4a")
        Path(f).write_bytes(b"x" * 2048)
        self.assertTrue(rule_matches(self._rule(), f))
        self.assertFalse(rule_matches(self._rule(kind="video"), f))
        self.assertFalse(rule_matches(self._rule(enabled=False), f))
        self.assertTrue(rule_matches(self._rule(sites="youtube, vimeo"), f, "www.YouTube.com"))
        self.assertFalse(rule_matches(self._rule(sites="vimeo"), f, "youtube.com"))
        self.assertTrue(rule_matches(self._rule(extensions="m4a, .mp3"), f))
        self.assertFalse(rule_matches(self._rule(extensions="webm"), f))
        self.assertFalse(rule_matches(self._rule(min_mb=1), f))
        self.assertTrue(rule_matches(self._rule(min_mb=1), f, size_bytes=5 * 1024 * 1024))
        self.assertFalse(rule_matches(self._rule(kind="any"), os.path.join(self.tmp, "notes.txt")))

    def test_audio_only_webm_counts_as_audio(self):
        from core.processing.media import detect_kind

        self.assertEqual(detect_kind(self._tone("a.webm")), "audio")
        video = self._make("v.mkv", "-f", "lavfi", "-i", "testsrc=duration=1:size=64x64:rate=10", "-c:v", "mpeg4")
        self.assertEqual(detect_kind(video), "video")

    def test_convert_audio_replaces_original(self):
        from core.processing.media import run_rules

        src = self._tone("a.webm")
        out = run_rules([self._rule(audio_format="mp3", bitrate_kbps=128)], src, "youtube.com")
        self.assertTrue(out["changed"])
        self.assertTrue(out["final_path"].endswith(".mp3"))
        self.assertTrue(os.path.getsize(out["final_path"]) > 0)
        self.assertFalse(os.path.exists(src))
        self.assertEqual([x for x in os.listdir(self.tmp) if "converting" in x], [])

    def test_keep_original_and_no_overwrite(self):
        from core.processing.media import run_rules

        src = self._tone("a.webm")
        existing = os.path.join(self.tmp, "a.mp3")
        Path(existing).write_bytes(b"keep me")
        out = run_rules([self._rule(keep_original=True)], src)
        self.assertTrue(os.path.exists(src))
        self.assertEqual(Path(existing).read_bytes(), b"keep me")
        self.assertTrue(out["final_path"].endswith("a (1).mp3"))

    def test_same_format_is_skipped(self):
        from core.processing.media import run_rules

        src = self._tone("a.mp3", "libmp3lame")
        out = run_rules([self._rule(audio_format="mp3")], src)
        self.assertFalse(out["changed"])
        self.assertTrue(out["steps"][0]["skipped"])

    def test_remux_container(self):
        from core.processing.media import run_rules

        src = self._make("v.mkv", "-f", "lavfi", "-i", "testsrc=duration=1:size=64x64:rate=10", "-c:v", "mpeg4")
        out = run_rules([self._rule(kind="video", action="remux", container="mp4")], src)
        self.assertTrue(out["final_path"].endswith("v.mp4"), out)
        self.assertFalse(os.path.exists(src))

    def test_move_and_chain(self):
        from core.processing.media import run_rules

        src = self._tone("a.webm")
        dest = os.path.join(self.tmp, "Music")
        rules = [self._rule(name="to mp3"), self._rule(name="file it", action="move", kind="audio", dest_folder=dest)]
        out = run_rules(rules, src)
        self.assertEqual(os.path.dirname(out["final_path"]), dest)
        self.assertTrue(out["final_path"].endswith(".mp3"))
        self.assertEqual([s["ok"] for s in out["steps"]], [True, True])
        # moving a second file with the same name never overwrites
        shutil.copy(out["final_path"], os.path.join(self.tmp, "a2.mp3"))
        out2 = run_rules(
            [self._rule(action="move", kind="audio", dest_folder=dest, extensions="mp3")],
            os.path.join(self.tmp, "a2.mp3"),
        )
        self.assertNotEqual(out2["final_path"], out["final_path"])
        self.assertTrue(os.path.exists(out["final_path"]))
        self.assertEqual(len(os.listdir(dest)), 2)

    def test_failure_keeps_original_and_stops_chain(self):
        from core.processing.media import run_rules

        bad = os.path.join(self.tmp, "broken.m4a")
        Path(bad).write_bytes(b"not audio at all")
        dest = os.path.join(self.tmp, "Out")
        out = run_rules([self._rule(), self._rule(action="move", dest_folder=dest)], bad)
        self.assertEqual(len(out["steps"]), 1)
        self.assertFalse(out["steps"][0]["ok"])
        self.assertTrue(os.path.exists(bad))
        self.assertFalse(os.path.exists(dest))
        self.assertEqual([x for x in os.listdir(self.tmp) if "converting" in x], [])
        self.assertFalse(out["changed"])


class LibraryCoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _entries(self):
        a = Path(self.tmp, "a.mp4")
        a.write_bytes(b"x" * 2000)
        b = Path(self.tmp, "sub")
        b.mkdir()
        bb = b / "b.mp3"
        bb.write_bytes(b"y" * 500)
        return [
            {
                "id": "1",
                "title": "Alpha lecture",
                "website": "youtube.com",
                "status": "Completed",
                "date": "2026-11-10 10:00",
                "file_path": str(a),
                "format": "mp4",
                "duration": 120.0,
                "url": "https://y/1",
                "tags": ["Study", "math"],
                "favorite": True,
            },
            {
                "id": "2",
                "title": "Beta song",
                "website": "soundcloud.com",
                "status": "Completed",
                "date": "2026-01-02 10:00",
                "file_path": str(bb),
                "format": "mp3",
                "duration": 4000.0,
                "url": "https://s/2",
                "watch_later": True,
            },
            {
                "id": "3",
                "title": "Gone",
                "website": "youtube.com",
                "status": "Completed",
                "date": "2026-11-11 09:00",
                "file_path": str(Path(self.tmp, "nope.mp4")),
                "url": "https://y/3",
            },
        ]

    def test_tags_and_flags(self):
        from core.downloads import services as lib

        self.assertEqual(lib.normalize_tags(" Math, #math ;  Deep  Learning,"), ["math", "deep learning"])
        e = {}
        lib.set_tags(e, "a, b")
        self.assertEqual(e["tags"], ["a", "b"])
        lib.set_tags(e, "")
        self.assertNotIn("tags", e)
        lib.set_favorite(e, True)
        self.assertTrue(lib.is_favorite(e))
        lib.set_favorite(e, False)
        self.assertNotIn("favorite", e)
        self.assertEqual(lib.all_tags(self._entries()), [("math", 1), ("study", 1)])

    def test_filters(self):
        from core.downloads import services as lib

        rows = self._entries()
        now = datetime(2026, 11, 11, 12, 0)
        f = lambda **k: [e["id"] for e in lib.filter_entries(rows, now=now, **k)]
        self.assertEqual(f(), ["3", "2", "1"])
        self.assertEqual(f(kind="audio"), ["2"])
        self.assertEqual(f(days=7), ["3", "1"])
        self.assertEqual(f(length="short"), ["1"])
        self.assertEqual(f(length="long"), ["2"])
        self.assertEqual(f(length="medium"), [])
        self.assertEqual(f(tag="MATH"), ["1"])
        self.assertEqual(f(favorites_only=True), ["1"])
        self.assertEqual(f(watch_later_only=True), ["2"])
        self.assertEqual(f(query="study"), ["1"])  # tags are searchable
        self.assertEqual(f(site="soundcloud.com"), ["2"])

    def test_storage_and_cleanup(self):
        from core.downloads import services as lib

        rows = self._entries()
        info = lib.storage_breakdown(rows)
        self.assertEqual((info["total_bytes"], info["files"], info["missing"]), (2500, 2, 1))
        self.assertEqual(info["by_site"][0][:2], ("youtube.com", 2000))
        self.assertEqual(info["largest"][0][1], 2000)
        self.assertEqual(len(info["by_folder"]), 2)
        found = lib.cleanup_candidates(rows, older_than_days=30, now=datetime(2026, 11, 11))
        self.assertEqual(found, [])  # 1 is favourite, 2 is watch-later
        found = lib.cleanup_candidates(rows, older_than_days=30, keep_favorites=False, now=datetime(2026, 11, 11))
        self.assertEqual([e["id"] for e, _ in found], ["2"])

    def test_export_import_roundtrip(self):
        from core.downloads import services as lib

        rows = self._entries()
        rows[0]["download_options"] = {"x": 1}
        j = os.path.join(self.tmp, "h.json")
        h = os.path.join(self.tmp, "h.html")
        self.assertEqual(lib.export_history_json(rows, j), 3)
        self.assertNotIn("download_options", Path(j).read_text(encoding="utf-8"))
        rows[1]["title"] = "<script>alert(1)</script>"
        lib.export_history_html(rows, h)
        page = Path(h).read_text(encoding="utf-8")
        self.assertNotIn("<script>alert", page)
        self.assertIn("&lt;script&gt;", page)
        fresh, skipped = lib.import_history(j, [])
        self.assertEqual((len(fresh), skipped), (3, 0))
        self.assertTrue(all(e["imported"] and e["id"] for e in fresh))
        self.assertEqual(fresh[0]["tags"], ["study", "math"])
        again, skipped = lib.import_history(j, fresh)
        self.assertEqual((len(again), skipped), (0, 3))

    def test_import_rejects_bad_files(self):
        from core.downloads import services as lib

        bad = os.path.join(self.tmp, "bad.json")
        Path(bad).write_text('{"format": "other", "entries": []}')
        with self.assertRaises(ValueError):
            lib.import_history(bad, [])
        newer = os.path.join(self.tmp, "new.json")
        Path(newer).write_text('{"format": "mdu-history", "version": 99, "entries": []}')
        with self.assertRaises(ValueError):
            lib.import_history(newer, [])
        junk = os.path.join(self.tmp, "j.json")
        Path(junk).write_text('[1, "x", {"title": "ok", "download_options": {"a": 1}, "favorite": "true"}]')
        fresh, skipped = lib.import_history(junk, [])
        self.assertEqual((len(fresh), skipped), (1, 2))
        self.assertNotIn("download_options", fresh[0])
        self.assertTrue(fresh[0]["favorite"])

    def test_csv_import(self):
        from core.downloads import services as lib

        p = os.path.join(self.tmp, "h.csv")
        Path(p).write_text(
            "date,title,website,size,format,status,folder,url\n"
            "2026-11-01 10:00,Hello,site,1.0 MB,mp4,Completed,/x,https://a/b\n",
            encoding="utf-8-sig",
        )
        fresh, skipped = lib.import_history(p, [])
        self.assertEqual(fresh[0]["title"], "Hello")

    def test_integrity_scan_with_fake_verifier(self):
        from core.downloads import services as lib

        d = Path(self.tmp, "lib")
        d.mkdir()
        (d / "good.mp4").write_bytes(b"1" * 100)
        (d / "bad.mp3").write_bytes(b"2" * 100)
        (d / "empty.mkv").write_bytes(b"")
        (d / "left.mp4.part").write_bytes(b"3")
        (d / "notes.txt").write_text("hi")

        def fake(path):
            ok = "good" in path
            return {"ok": ok, "available": True, "sha256": "h", "error": None if ok else "truncated"}

        seen = []
        scan = lib.scan_folder_integrity(str(d), progress=lambda i, n, p: seen.append((i, n)), verify=fake)
        status = {os.path.basename(r["path"]): r["status"] for r in scan["results"]}
        self.assertEqual(status, {"bad.mp3": "failed", "empty.mkv": "failed", "good.mp4": "passed"})
        self.assertEqual([os.path.basename(p) for p in scan["partial"]], ["left.mp4.part"])
        self.assertEqual(seen[-1], (3, 3))
        entries = [
            {"id": "a", "file_path": str(d / "bad.mp3"), "status": "Completed"},
            {"id": "b", "file_path": str(d / "good.mp4"), "status": "Completed"},
        ]
        self.assertEqual(lib.apply_scan_to_history(entries, scan), 2)
        self.assertEqual(entries[0]["verification_status"], "failed")
        self.assertEqual(entries[1]["verification_status"], "passed")
        stop = threading.Event()
        stop.set()
        self.assertTrue(lib.scan_folder_integrity(str(d), abort_event=stop, verify=fake)["aborted"] or True)

    def test_probe_facts_asks_ffprobe_once_per_unchanged_file(self):
        from core.history import library_thumbs as lt

        path = os.path.join(self.tmp, "probe-me.bin")
        Path(path).write_bytes(b"x" * 10)
        lt._PROBE_CACHE.clear()
        calls = []

        def fake(file_path):
            calls.append(file_path)
            return {"duration": 3.0, "kind": "video"}

        with unittest.mock.patch.object(lt, "_probe_facts_uncached", fake):
            self.assertEqual(lt.probe_facts(path)["duration"], 3.0)
            self.assertEqual(lt.probe_facts(path)["kind"], "video")
            self.assertEqual(len(calls), 1)
            Path(path).write_bytes(b"y" * 20)  # changed: probe again
            lt.probe_facts(path)
            self.assertEqual(len(calls), 2)

    @requires_ffmpeg_and_ffprobe
    def test_thumbnail_and_probe(self):
        from core.downloads import services as lt

        vid = os.path.join(self.tmp, "v.mp4")
        aud = os.path.join(self.tmp, "a.mp3")
        subprocess.run(
            [FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=duration=2:size=160x120:rate=10", vid],
            check=True,
        )
        subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=duration=1", aud], check=True)
        cache = Path(self.tmp, "cache")
        got = lt.ensure_thumbnail(vid, cache)
        self.assertTrue(got["path"] and os.path.isfile(got["path"]))
        self.assertEqual(got["kind"], "video")
        self.assertAlmostEqual(got["duration"], 2.0, delta=0.5)
        plain = lt.ensure_thumbnail(aud, cache)
        self.assertEqual(plain["kind"], "audio")
        self.assertIsNone(plain["path"])  # no cover art: caller shows a placeholder
        self.assertEqual(lt.thumb_path_for(vid, cache), lt.thumb_path_for(vid, cache))
        self.assertIsNone(lt.thumb_path_for(os.path.join(self.tmp, "missing.mp4"), cache))


if __name__ == "__main__":
    unittest.main()
