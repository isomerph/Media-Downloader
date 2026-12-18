"""User-requested exports are written all-or-nothing."""

import os
import tempfile
import unittest
from pathlib import Path

import _testkit  # noqa: F401  (must be first)
from core.system.atomic_file import atomic_open


class AtomicOpen(unittest.TestCase):
    def test_writes_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "out.txt")
            with atomic_open(path) as f:
                f.write("hello")
            self.assertEqual(Path(path).read_text(encoding="utf-8"), "hello")
            self.assertEqual(os.listdir(d), ["out.txt"])

    def test_failure_keeps_old_file_and_removes_temp(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "out.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write("old")
            with self.assertRaises(RuntimeError):
                with atomic_open(path) as f:
                    f.write("partial")
                    raise RuntimeError("boom")
            self.assertEqual(Path(path).read_text(encoding="utf-8"), "old")
            self.assertEqual(os.listdir(d), ["out.txt"])

    def test_csv_newline_and_bom(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.csv")
            with atomic_open(path, encoding="utf-8-sig", newline="") as f:
                f.write("a,b\r\n")
            self.assertEqual(Path(path).read_bytes(), b"\xef\xbb\xbfa,b\r\n")


if __name__ == "__main__":
    unittest.main()
