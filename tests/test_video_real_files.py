"""Video processing on real files (generated with ffmpeg): what it promises is checked on the output, not on the argv."""

import hashlib
import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

import _testkit  # noqa: F401
from _testkit import FFMPEG, FFPROBE, requires_ffmpeg_and_ffprobe
from core.processing import media as vp


def probe(path):
    out = subprocess.run(
        [FFPROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return json.loads(out)


def video(info):
    return next(s for s in info["streams"] if s["codec_type"] == "video")


def audio(info):
    return next((s for s in info["streams"] if s["codec_type"] == "audio"), None)


@requires_ffmpeg_and_ffprobe
class RealVideoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp())
        cls.src = cls.dir / "src.mp4"
        subprocess.run(
            [
                FFMPEG, "-v", "error", "-y",
                "-f", "lavfi", "-i", "testsrc2=duration=6:size=320x240:rate=25",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
                "-c:v", "libx264", "-g", "25", "-c:a", "aac", "-b:a", "96k",
                "-metadata", "title=Keep Me", "-shortest", str(cls.src),
            ],
            check=True,
        )  # fmt: skip
        cls.src_hash = hashlib.sha256(cls.src.read_bytes()).hexdigest()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, True)

    def run_vp(self, name, abort=None, **options):
        out = self.dir / name
        result = vp.run_video_processing(
            vp.VideoProcessingOptions(**options), str(self.src), str(out), abort_event=abort
        )
        return result, out

    def tearDown(self):
        self.assertEqual(
            hashlib.sha256(self.src.read_bytes()).hexdigest(), self.src_hash, "the source file was modified"
        )

    def test_stream_copy_keeps_codecs_audio_and_title(self):
        result, out = self.run_vp("copy.mp4", video_codec="copy")
        self.assertTrue(result["ok"], result)
        info = probe(out)
        self.assertEqual((video(info)["codec_name"], audio(info)["codec_name"]), ("h264", "aac"))
        self.assertEqual(info["format"]["tags"].get("title"), "Keep Me")

    def test_scale_changes_the_size_and_keeps_audio(self):
        result, out = self.run_vp(
            "scaled.mp4", video_codec="h264", target_width=160, target_height=120, scale_mode="exact"
        )
        self.assertTrue(result["ok"], result)
        info = probe(out)
        self.assertEqual((video(info)["width"], video(info)["height"]), (160, 120))
        self.assertIsNotNone(audio(info))

    def test_crop_and_rotate_give_the_right_geometry(self):
        result, out = self.run_vp("cr.mp4", video_codec="h264", crop_width=200, crop_height=100, rotate=90)
        self.assertTrue(result["ok"], result)
        v = video(probe(out))
        self.assertEqual((v["width"], v["height"]), (100, 200))  # 200x100 cropped, then turned a quarter

    def test_fps_change(self):
        result, out = self.run_vp("fps.mp4", video_codec="h264", target_fps=10)
        self.assertTrue(result["ok"], result)
        num, den = video(probe(out))["r_frame_rate"].split("/")
        self.assertAlmostEqual(int(num) / int(den), 10, delta=0.5)

    def test_split_by_time_covers_the_whole_video(self):
        result, _ = self.run_vp("split.mp4", video_codec="h264", split_mode="time", split_seconds=2)
        self.assertTrue(result["ok"], result)
        self.assertGreaterEqual(len(result["outputs"]), 3)
        total = sum(float(probe(p)["format"]["duration"]) for p in result["outputs"])
        self.assertAlmostEqual(total, 6.0, delta=0.6)

    def test_faststart_puts_the_index_first(self):
        result, out = self.run_vp("fast.mp4", video_codec="copy", force_faststart=True)
        self.assertTrue(result["ok"], result)
        data = out.read_bytes()
        self.assertLess(data.find(b"moov"), data.find(b"mdat"))

    def test_hardware_request_falls_back_and_still_produces_a_file(self):
        result, out = self.run_vp("hw.mp4", video_codec="h264", use_hardware_encoder=True)
        self.assertTrue(result["ok"], result)  # no GPU here: must fall back to software, with a note
        self.assertTrue(out.exists())
        self.assertIsInstance(result.get("notes"), list)

    def test_cancel_leaves_no_partial_output(self):
        abort = threading.Event()
        abort.set()
        result, out = self.run_vp("cancelled.mp4", abort=abort, video_codec="h264")
        self.assertTrue(result["aborted"])
        self.assertFalse(out.exists())
        self.assertEqual([p.name for p in self.dir.glob("cancelled*")], [])

    def test_a_corrupt_input_fails_cleanly_without_leaving_output(self):
        bad = self.dir / "bad.mp4"
        bad.write_bytes(b"not a video at all" * 100)
        out = self.dir / "bad_out.mp4"
        result = vp.run_video_processing(vp.VideoProcessingOptions(video_codec="h264"), str(bad), str(out))
        self.assertFalse(result["ok"])
        self.assertTrue(result["error"])
        self.assertFalse(out.exists())

    def test_in_place_processing_keeps_the_original_when_it_fails(self):
        work = self.dir / "inplace.mp4"
        work.write_bytes(b"broken" * 50)
        before = work.read_bytes()
        result = vp.run_video_processing(vp.VideoProcessingOptions(video_codec="h264"), str(work), str(work))
        self.assertFalse(result["ok"])
        self.assertEqual(work.read_bytes(), before)

    def test_size_estimate_is_the_right_order_of_magnitude(self):
        info = vp.probe_video_info(str(self.src))
        options = vp.VideoProcessingOptions(video_codec="h264", quality_mode="bitrate", bitrate_kbps=400)
        estimate = vp.estimate_output_size_mb(options, info)
        result, out = self.run_vp("est.mp4", video_codec="h264", quality_mode="bitrate", bitrate_kbps=400)
        self.assertTrue(result["ok"], result)
        actual = out.stat().st_size / 1024 / 1024
        self.assertIsNotNone(estimate)
        self.assertLess(abs(estimate - actual) / actual, 0.5, (estimate, actual))


if __name__ == "__main__":
    unittest.main()
