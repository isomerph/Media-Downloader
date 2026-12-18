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
