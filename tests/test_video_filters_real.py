"""Subtitle burn-in, HDR tone mapping and deinterlacing on real generated media."""

import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import _testkit  # noqa: F401
from _testkit import FFMPEG, FFPROBE, requires_ffmpeg_and_ffprobe
from core.downloads.workers import burn_subtitles_command
from core.processing import media as vp


def filter_exists(name):
    out = subprocess.run([FFMPEG, "-hide_banner", "-filters"], capture_output=True, text=True).stdout
    return any(line.split()[1:2] == [name] for line in out.splitlines())


def frame_hash(path, second):
    raw = subprocess.run(
        [
            FFMPEG,
            "-v",
            "error",
            "-ss",
            str(second),
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "-",
        ],
        capture_output=True,
        check=True,
    ).stdout
    return hashlib.sha256(raw).hexdigest()


def stream(path):
    out = subprocess.run(
        [FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return json.loads(out)["streams"][0]


@requires_ffmpeg_and_ffprobe
class RealFilterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp())
        subprocess.run(
            [FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=320x240:d=5:r=25", "-f", "lavfi", "-i", "sine=d=5",
             "-c:v", "libx264", "-c:a", "aac", "-shortest", str(cls.dir / "plain.mp4")],
            check=True,
        )  # fmt: skip

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, True)

    def burn(self, name, cue):
        srt = self.dir / f"{name}.srt"
        srt.write_text(f"1\n{cue}\nHELLO WORLD\n", encoding="utf-8")
        out = self.dir / f"{name}.mp4"
        subprocess.run(
            burn_subtitles_command(FFMPEG, str(self.dir / "plain.mp4"), str(srt), str(out)),
            capture_output=True,
            check=True,
        )
        return out

    def test_burned_text_shows_only_while_the_cue_is_active(self):
        early = self.burn("early", "00:00:00,000 --> 00:00:02,000")
        late = self.burn("late", "00:00:03,500 --> 00:00:04,500")
        self.assertNotEqual(frame_hash(early, 1), frame_hash(late, 1))  # text on screen vs not
        self.assertEqual(frame_hash(early, 3), frame_hash(late, 3))  # outside both cues the frames match
        self.assertTrue(stream(early))  # and the audio survived the re-encode
        audio = subprocess.run(
            [
                FFPROBE,
                "-v",
                "error",
                "-select_streams",
                "a",
                "-show_entries",
                "stream=codec_name",
                "-of",
                "csv=p=0",
                str(early),
            ],
            capture_output=True,
            text=True,
        ).stdout
        self.assertIn("aac", audio)

    def test_hdr_tonemap_produces_sdr_output(self):
        hdr = self.dir / "hdr.mp4"
        subprocess.run(
            [FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=d=2:s=320x240:r=25", "-vf", "format=yuv420p10le",
             "-c:v", "libx264", "-profile:v", "high10",
             "-x264-params", "colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc",
             "-color_primaries", "bt2020", "-color_trc", "smpte2084", "-colorspace", "bt2020nc", str(hdr)],
            capture_output=True,
        )  # fmt: skip
        self.assertTrue(hdr.exists())
        self.assertEqual(stream(hdr).get("color_transfer"), "smpte2084")
        out = self.dir / "sdr.mp4"
        result = vp.run_video_processing(
            vp.VideoProcessingOptions(video_codec="h264", tonemap_hdr=True), str(hdr), str(out)
        )
        self.assertTrue(result["ok"], result)
        info = stream(out)
        self.assertNotEqual(info.get("color_transfer"), "smpte2084")
        self.assertEqual(info["pix_fmt"], "yuv420p")

    def test_deinterlace_runs_and_keeps_the_picture_size(self):
        interlaced = self.dir / "interlaced.mp4"
        subprocess.run(
            [FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=d=2:s=320x240:r=25", "-vf", "interlace", "-flags", "+ilme+ildct",
             "-c:v", "libx264", str(interlaced)],
            check=True,
        )  # fmt: skip
        for method in ("yadif", "bwdif"):
            out = self.dir / f"deint_{method}.mp4"
            result = vp.run_video_processing(
                vp.VideoProcessingOptions(video_codec="h264", deinterlace=True, deinterlace_filter=method),
                str(interlaced),
                str(out),
            )
            self.assertTrue(result["ok"], (method, result))
            self.assertEqual((stream(out)["width"], stream(out)["height"]), (320, 240))


if __name__ == "__main__":
    unittest.main()
