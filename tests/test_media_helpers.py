import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _testkit  # noqa: F401
from core.processing import media_duplicates
from core.processing.media_metadata import render_metadata_template
from core.processing.media_probe import _safe_int


class MetadataTemplateTests(unittest.TestCase):
    def test_unknown_braces_and_odd_values_survive(self):
        out = render_metadata_template(
            {"title": "{stem} - {index}", "comment": "{unknown} {stem.x} {{stem}}", "n": 5, "none": None},
            "/m/Song.mp3",
            3,
        )
        self.assertEqual(out["title"], "Song - 3")
        self.assertEqual(out["comment"], "{unknown} {stem.x} {Song}")
        self.assertEqual((out["n"], out["none"]), ("5", "None"))

    def test_empty_and_weird_source_names_do_not_raise(self):
        for source in ("", ".", "/", "C:\\\\x\\\\y.mp4", "\u0627\u0631\u062f\u0648.mp3"):
            render_metadata_template({"t": "{filename}{stem}"}, source)


class ProbeSizeTests(unittest.TestCase):
    def test_non_numeric_sizes_become_the_default(self):
        for value in (None, "N/A", "", "12.5x", [], {}):
            self.assertEqual(_safe_int(value, 7), 7, repr(value))
        self.assertEqual(_safe_int("123"), 123)


class DuplicateCostTests(unittest.TestCase):
    def test_only_files_with_equal_sizes_are_hashed(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "a.bin").write_bytes(b"x" * 200_000)
            (root / "b.bin").write_bytes(b"x" * 200_000)
            (root / "c.bin").write_bytes(b"y" * 100_001)  # unique size: must never be read
            hashed = []
            real_head = media_duplicates.sha256_head
            real_full = media_duplicates.sha256_file

            def head(path, size):
                hashed.append(Path(path).name)
                return real_head(path, size)

            def full(path, *a, **k):
                hashed.append(Path(path).name)
                return real_full(path, *a, **k)

            with (
                patch.object(media_duplicates, "sha256_head", head),
                patch.object(media_duplicates, "sha256_file", full),
            ):
                result = media_duplicates.find_duplicate_files(d)
            self.assertNotIn("c.bin", hashed)
            self.assertTrue(result)


if __name__ == "__main__":
    unittest.main()
