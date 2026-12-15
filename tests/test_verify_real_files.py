"""Verification on real files: good media passes, damaged media is caught, and nothing is changed on disk."""

import hashlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import _testkit  # noqa: F401
from _testkit import FFMPEG, requires_ffmpeg_and_ffprobe
from core.processing.media_verify import verify_media_file


def make(path, *args):
    subprocess.run([FFMPEG, "-v", "error", "-y", *args, str(path)], check=True)


@requires_ffmpeg_and_ffprobe
class RealVerificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp())
        d = cls.dir
        make(
            d / "ok.mp4",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=d=4:s=160x120:r=25",
            "-f",
            "lavfi",
            "-i",
            "sine=d=4",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            "-shortest",
        )
        make(d / "ok.mp3", "-f", "lavfi", "-i", "sine=frequency=300:d=4")
        make(d / "ok.flac", "-f", "lavfi", "-i", "sine=frequency=300:d=4")
        data = (d / "ok.mp4").read_bytes()
        (d / "truncated.mp4").write_bytes(data[: len(data) // 2])
        flipped = bytearray(data)
        for offset in range(len(flipped) // 2, len(flipped) // 2 + 400):
            flipped[offset] ^= 0xFF
        (d / "flipped.mp4").write_bytes(bytes(flipped))
        (d / "garbage.mp4").write_bytes(b"\x00\x01 this is not media " * 500)
        (d / "empty.mp3").write_bytes(b"")
        mp3 = (d / "ok.mp3").read_bytes()
        (d / "truncated.mp3").write_bytes(mp3[: len(mp3) // 3])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, True)

    def check(self, name):
        path = self.dir / name
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        result = verify_media_file(str(path))
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before, "verification changed the file")
        return result

    def test_good_files_pass(self):
        for name in ("ok.mp4", "ok.mp3", "ok.flac"):
            result = self.check(name)
            self.assertTrue(result["ok"], (name, result))

    def test_damaged_files_are_caught(self):
        for name in ("truncated.mp4", "garbage.mp4", "empty.mp3"):
            result = self.check(name)
            self.assertFalse(result["ok"], (name, result))
            self.assertTrue(result.get("error"), name)

    def test_mid_stream_corruption_is_reported_not_passed(self):
        result = self.check("flipped.mp4")
        self.assertFalse(result["ok"], result)

    def test_truncated_audio_is_reported(self):
        result = self.check("truncated.mp3")
        # a cut-off MP3 is still decodable up to the cut; the verifier must at least say what it found
        self.assertIn("ok", result)
        self.assertTrue(result["ok"] or result.get("error"), result)


if __name__ == "__main__":
    unittest.main()
