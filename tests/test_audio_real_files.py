"""Audio processing on real files (generated with ffmpeg): loudness, ReplayGain tags, fades, channels, safety."""

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

import _testkit  # noqa: F401
from _testkit import FFMPEG, FFPROBE, requires_ffmpeg_and_ffprobe
from core.processing import audio_processing as ap


def probe(path):
    out = subprocess.run(
        [FFPROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return json.loads(out)


def integrated_lufs(path):
    result = subprocess.run(
        [FFMPEG, "-nostats", "-i", str(path), "-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True,
        text=True,
    )
    return float(re.findall(r"I:\s+(-?\d+\.\d+) LUFS", result.stderr)[-1])


@requires_ffmpeg_and_ffprobe
class RealAudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp())
        cls.src = cls.dir / "tone.flac"
        subprocess.run(
            [
                FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=6:sample_rate=44100",
                "-af", "volume=-24dB", "-ac", "2", "-metadata", "title=Keep Me", "-metadata", "artist=Someone", str(cls.src),
            ],
            check=True,
        )  # fmt: skip
        cls.src_hash = hashlib.sha256(cls.src.read_bytes()).hexdigest()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, True)

    def tearDown(self):
        self.assertEqual(
            hashlib.sha256(self.src.read_bytes()).hexdigest(), self.src_hash, "the source file was modified"
        )

    def run_ap(self, name, abort=None, **options):
        out = self.dir / name
        return ap.run_audio_processing(
            ap.AudioProcessingOptions(**options), str(self.src), str(out), abort_event=abort
        ), out

    def test_loudness_normalisation_reaches_the_target(self):
        before = integrated_lufs(self.src)
        result, out = self.run_ap("norm.flac", loudnorm_target_lufs=-16.0)
        self.assertTrue(result["ok"], result)
        after = integrated_lufs(out)
        self.assertLess(before, -30)
        self.assertAlmostEqual(after, -16.0, delta=1.5)

    def test_replaygain_tags_are_written_and_plausible(self):
        result, out = self.run_ap("rg.flac", write_replaygain=True)
        self.assertTrue(result["ok"], result)
        tags = {k.lower(): v for k, v in probe(out)["format"].get("tags", {}).items()}
        gain = float(tags["replaygain_track_gain"].split()[0])
        self.assertGreater(gain, 0)  # a quiet source needs a boost to reach -18 LUFS
        self.assertAlmostEqual(gain, -18.0 - integrated_lufs(self.src), delta=1.5)
        self.assertEqual(tags["title"], "Keep Me")  # tagging must not drop existing tags

    def test_fades_and_volume_keep_duration_and_tags(self):
        result, out = self.run_ap("fade.flac", fade_in_seconds=1.0, fade_out_seconds=1.0, volume_db=3.0)
        self.assertTrue(result["ok"], result)
        info = probe(out)
        self.assertAlmostEqual(float(info["format"]["duration"]), 6.0, delta=0.2)
        self.assertEqual(info["format"]["tags"].get("title"), "Keep Me")

    def test_channels_and_sample_rate(self):
        result, out = self.run_ap("mono.flac", channels=1, sample_rate=22050)
        self.assertTrue(result["ok"], result)
        stream = probe(out)["streams"][0]
        self.assertEqual((stream["channels"], int(stream["sample_rate"])), (1, 22050))

    def test_cancel_leaves_nothing_behind(self):
        abort = threading.Event()
        abort.set()
        result, out = self.run_ap("cancel.flac", abort=abort, volume_db=3.0)
        self.assertTrue(result["aborted"])
        self.assertEqual(list(self.dir.glob("cancel*")), [])

    def test_in_place_failure_keeps_the_original(self):
        work = self.dir / "inplace.flac"
        work.write_bytes(b"not audio" * 40)
        before = work.read_bytes()
        result = ap.run_audio_processing(ap.AudioProcessingOptions(volume_db=3.0), str(work), str(work))
        self.assertFalse(result["ok"])
        self.assertEqual(work.read_bytes(), before)

    def test_in_place_success_replaces_the_file_atomically(self):
        work = self.dir / "inplace_ok.flac"
        shutil.copy(self.src, work)
        result = ap.run_audio_processing(ap.AudioProcessingOptions(volume_db=-3.0), str(work), str(work))
        self.assertTrue(result["ok"], result)
        self.assertEqual(sorted(p.name for p in self.dir.glob("inplace_ok*")), ["inplace_ok.flac"])
        self.assertEqual(probe(work)["format"]["tags"].get("title"), "Keep Me")


if __name__ == "__main__":
    unittest.main()
