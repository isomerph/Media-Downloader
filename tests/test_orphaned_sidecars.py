import os
import tempfile
import time
import unittest
from pathlib import Path

import _testkit  # noqa: F401
from core.downloads.partial_files import find_orphaned_sidecars


class SidecarTests(unittest.TestCase):
    def test_only_sidecars_without_a_video_are_listed(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for name in (
                "gone.info.json",
                "gone.description",
                "kept.info.json",
                "kept.mp4",
                "live.info.json",
                "live.f137.mp4.part",
                "notes.txt",
                "Case.ANNOTATIONS.XML",
            ):
                (root / name).write_text("x")
            names = sorted(p.name for p in find_orphaned_sidecars(root))
            self.assertEqual(names, ["Case.ANNOTATIONS.XML", "gone.description", "gone.info.json"])

    def test_a_sidecar_next_to_a_subtitle_counts_as_having_a_video_file(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "a.info.json").write_text("x")
            (root / "a.en.vtt").write_text("x")
            self.assertEqual(find_orphaned_sidecars(root), [])

    def test_age_rule_and_missing_folder(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            old = root / "old.info.json"
            new = root / "new.info.json"
            old.write_text("x")
            new.write_text("x")
            past = time.time() - 40 * 86400
            os.utime(old, (past, past))
            self.assertEqual([p.name for p in find_orphaned_sidecars(root, 30)], ["old.info.json"])
            self.assertEqual(find_orphaned_sidecars(root / "nope"), [])


if __name__ == "__main__":
    unittest.main()
