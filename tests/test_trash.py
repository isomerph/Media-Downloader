"""Moving files to the Recycle Bin / Trash (freedesktop and macOS forms) and the cleanup choices that use it."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _testkit  # noqa: F401
from core.downloads.partial_files import PartialFiles
from core.system import trash


class TrashTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self.work = Path(self.tmp.name) / "work"
        self.work.mkdir()
        env = patch.dict(os.environ, {"XDG_DATA_HOME": str(self.home / "share")})
        env.start()
        self.addCleanup(env.stop)

    def make(self, name="a b.part", text="x"):
        p = self.work / name
        p.write_text(text)
        return p

    def test_linux_trash_keeps_a_restore_record(self):
        p = self.make()
        trash.move_to_trash(p, platform="linux", home=self.home)
        self.assertFalse(p.exists())
        moved = self.home / "share" / "Trash" / "files" / "a b.part"
        self.assertEqual(moved.read_text(), "x")
        info = (self.home / "share" / "Trash" / "info" / "a b.part.trashinfo").read_text()
        self.assertIn("[Trash Info]", info)
        self.assertIn("Path=" + str(p.absolute()).replace(" ", "%20"), info)
        self.assertIn("DeletionDate=", info)

    def test_a_second_file_with_the_same_name_gets_a_new_name(self):
        trash.move_to_trash(self.make(text="one"), platform="linux", home=self.home)
        trash.move_to_trash(self.make(text="two"), platform="linux", home=self.home)
        files = sorted(p.name for p in (self.home / "share" / "Trash" / "files").iterdir())
        self.assertEqual(files, ["a b.part", "a b.part.1"])

    def test_mac_trash_numbers_taken_names(self):
        trash.move_to_trash(self.make("v.mp4.part", "1"), platform="darwin", home=self.home)
        trash.move_to_trash(self.make("v.mp4.part", "2"), platform="darwin", home=self.home)
        names = sorted(p.name for p in (self.home / ".Trash").iterdir())
        self.assertEqual(len(names), 2)
        self.assertIn("v.mp4.part", names)

    def test_only_regular_files_are_accepted(self):
        with self.assertRaises(OSError):
            trash.move_to_trash(self.work, platform="linux", home=self.home)
        with self.assertRaises(OSError):
            trash.move_to_trash(self.work / "missing", platform="linux", home=self.home)
        link = self.work / "link"
        try:
            link.symlink_to(self.make("t.part"))
        except OSError:
            return
        with self.assertRaises(OSError):
            trash.move_to_trash(link, platform="linux", home=self.home)

    def test_a_failed_rename_leaves_no_record_behind(self):
        p = self.make()
        with patch("core.system.trash.os.rename", side_effect=OSError("busy")), self.assertRaises(OSError):
            trash.move_to_trash(p, platform="linux", home=self.home)
        self.assertTrue(p.exists())
        self.assertEqual(list((self.home / "share" / "Trash" / "info").iterdir()), [])


class CleanupChoiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = Path(self.tmp.name) / "a.part"
        self.p.write_text("x")
        self.partials = PartialFiles(manager=None)

    def test_trash_choice_calls_the_trash(self):
        with patch("core.system.trash.move_to_trash") as mover:
            self.assertEqual(self.partials.delete_orphaned_partials([self.p], None, True), (1, []))
        mover.assert_called_once_with(self.p)

    def test_a_refusal_keeps_the_file_and_is_reported_not_deleted(self):
        with patch("core.system.trash.move_to_trash", side_effect=OSError("other disk")):
            deleted, errors = self.partials.delete_orphaned_partials([self.p], None, True)
        self.assertEqual(deleted, 0)
        self.assertIn("other disk", errors[0])
        self.assertTrue(self.p.exists())


if __name__ == "__main__":
    unittest.main()
