"""Stale partial files: an age rule and a quarantine folder instead of deleting."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import _testkit  # noqa: F401  (must be first)
from core.downloads.partial_files import PartialFiles


class Rules(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.old = self.root / "old.mp4.part"
        self.new = self.root / "new.mp4.part"
        for f in (self.old, self.new):
            f.write_text("x")
        past = time.time() - 10 * 86400
        os.utime(self.old, (past, past))
        self.pf = PartialFiles(SimpleNamespace(queue_items={}))

    def test_age_rule(self):
        self.assertEqual(
            {p.name for p in self.pf.find_orphaned_partials(str(self.root))}, {"old.mp4.part", "new.mp4.part"}
        )
        self.assertEqual(
            [p.name for p in self.pf.find_orphaned_partials(str(self.root), min_age_days=7)], ["old.mp4.part"]
        )

    def test_quarantine_moves_instead_of_deleting(self):
        quarantine = self.root / "_stale"
        count, errors = self.pf.delete_orphaned_partials([self.old], quarantine=quarantine)
        self.assertEqual((count, errors), (1, []))
        self.assertFalse(self.old.exists())
        self.assertTrue((quarantine / "old.mp4.part").exists())
        self.old.write_text("again")
        self.pf.delete_orphaned_partials([self.old], quarantine=quarantine)
        self.assertTrue((quarantine / "old.mp4.part.1").exists())


if __name__ == "__main__":
    unittest.main()


class SummaryTests(unittest.TestCase):
    """R14: the numbers shown before the user confirms a cleanup."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.items = {}
        self.pf = PartialFiles(SimpleNamespace(queue_items=self.items))

    def write(self, name, size, age_days=0.0):
        path = self.root / name
        path.write_bytes(b"x" * size)
        if age_days:
            past = time.time() - age_days * 86400
            os.utime(path, (past, past))
        return path

    def test_exact_totals_and_the_age_rule(self):
        self.write("a.mp4.part", 1000, age_days=10)
        self.write("b.mp4.part", 250, age_days=1)
        self.write("c.mp4.ytdl", 50, age_days=10)
        summary = self.pf.summarize(str(self.root), min_age_days=7)
        self.assertEqual((summary["partial_count"], summary["partial_size_bytes"]), (3, 1300))
        self.assertEqual((summary["partial_count_after_age"], summary["partial_size_after_age"]), (2, 1050))

    def test_the_summary_matches_what_the_cleanup_would_find(self):
        self.write("a.mp4.part", 100, age_days=10)
        self.write("b.mp4.part", 200, age_days=1)
        found = self.pf.find_orphaned_partials(str(self.root), 7)
        summary = self.pf.summarize(str(self.root), min_age_days=7)
        self.assertEqual(summary["partial_count_after_age"], len(found))
        self.assertEqual(summary["partial_size_after_age"], sum(p.stat().st_size for p in found))

    def test_sidecars_are_counted_once_and_only_when_asked_for(self):
        self.write("gone.info.json", 40, age_days=10)
        self.write("keep.mp4", 500)
        self.write("keep.info.json", 30, age_days=10)  # its video exists: not orphaned
        self.write("a.mp4.part", 100, age_days=10)
        off = self.pf.summarize(str(self.root))
        self.assertEqual((off["sidecar_count"], off["partial_count"]), (0, 1))
        on = self.pf.summarize(str(self.root), include_sidecars=True)
        self.assertEqual((on["sidecar_count"], on["sidecar_size_bytes"]), (1, 40))
        self.assertEqual((on["partial_count"], on["partial_size_bytes"]), (1, 100))  # no double counting
        aged = self.pf.summarize(str(self.root), min_age_days=30, include_sidecars=True)
        self.assertEqual(aged["sidecar_count"], 0)

    def test_completed_downloads_in_the_folder(self):
        done = self.write("v.mp4", 700, age_days=3)
        self.items["1"] = {"status": "Done", "file_path": str(done)}
        self.items["2"] = {"status": "Downloading", "file_path": str(self.root / "w.mp4")}
        self.items["3"] = {"status": "Done", "file_path": "/elsewhere/other.mp4"}
        summary = self.pf.summarize(str(self.root))
        self.assertEqual((summary["completed_count"], summary["completed_size_bytes"]), (1, 700))
        self.assertEqual(summary["oldest_completed_name"], "v.mp4")
        self.assertAlmostEqual(summary["oldest_completed_age_days"], 3, delta=0.01)

    def test_missing_folder_and_an_empty_folder_give_zeros(self):
        for folder in (str(self.root / "nope"), str(self.root)):
            summary = self.pf.summarize(folder, include_sidecars=True)
            self.assertEqual(summary["partial_count"] + summary["sidecar_count"] + summary["completed_count"], 0)
            self.assertEqual(summary["partial_size_bytes"], 0)
