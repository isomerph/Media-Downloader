"""The bundled-binary inventory records and verifies tool, version, hash, source and licence."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

import _testkit  # noqa: F401  (must be first)

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("binary_inventory", ROOT / "tools" / "binary_inventory.py")
inventory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inventory)

SOURCES = {"ffmpeg": {"source": "https://ffmpeg.org", "licence": "GPL-3.0"}}


class Inventory(unittest.TestCase):
    def folder(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        (Path(tmp.name) / "ffmpeg.exe").write_bytes(b"binary one")
        return Path(tmp.name)

    def test_clean_record_passes(self):
        folder = self.folder()
        record = inventory.build(folder, SOURCES, probe=lambda p: "ffmpeg version 7")
        self.assertEqual(record["ffmpeg"]["version"], "ffmpeg version 7")
        self.assertEqual(inventory.problems(folder, record), [])

    def test_changed_file_is_caught(self):
        folder = self.folder()
        record = inventory.build(folder, SOURCES, probe=lambda p: "v")
        (folder / "ffmpeg.exe").write_bytes(b"tampered")
        self.assertIn("ffmpeg: file differs from the record (SHA-256)", inventory.problems(folder, record))

    def test_missing_licence_unrecorded_and_missing_files(self):
        folder = self.folder()
        record = inventory.build(folder, {}, probe=lambda p: "v")
        self.assertIn("ffmpeg: no licence recorded", inventory.problems(folder, record))
        (folder / "aria2c").write_bytes(b"x")
        self.assertIn("aria2c: bundled but not recorded", inventory.problems(folder, record))
        (folder / "ffmpeg.exe").unlink()
        self.assertIn("ffmpeg: recorded but not bundled", inventory.problems(folder, record))


if __name__ == "__main__":
    unittest.main()
