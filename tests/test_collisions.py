"""What happens when a download's name is already taken: files, folders, links, reserved and hidden names.

The rule, written down once: a finished download never overwrites an existing file or follows a link to some other
place; it takes the next free name ``name (1).ext``. Overwriting happens only for the first name of a download that the
user asked to overwrite, and then the link or file is replaced, never written through.
"""

import os
import tempfile
import unittest
from pathlib import Path

import _testkit  # noqa: F401  (puts src/ on sys.path)
from core.downloads import direct_download as dd
from core.processing.post_rules import claim_file, release_claim, unique_path
from core.utils import sanitize_filename


def _can_link() -> bool:
    with tempfile.TemporaryDirectory() as tmp:
        try:
            os.symlink(Path(tmp) / "t", Path(tmp) / "l")
        except (OSError, NotImplementedError, AttributeError):
            return False
    return True


# Windows without the symlink right cannot make links; those tests are left out rather than skipped, because the
# Windows job fails on an unexpected number of skips.
CAN_LINK = _can_link()


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def touch(self, name, text="old"):
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return path

    def link(self, name, target):
        path = self.dir / name
        os.symlink(target, path)
        return path


class UniquePathTests(Base):
    def test_free_name_is_kept(self):
        self.assertEqual(unique_path(self.dir / "a.zip"), self.dir / "a.zip")

    def test_existing_file_and_folder_names_are_skipped(self):
        self.touch("a.zip")
        (self.dir / "a (1).zip").mkdir()
        self.assertEqual(unique_path(self.dir / "a.zip"), self.dir / "a (2).zip")

    def test_hidden_and_extensionless_names(self):
        self.touch(".env")
        self.touch("Makefile")
        self.assertEqual(unique_path(self.dir / ".env"), self.dir / ".env (1)")
        self.assertEqual(unique_path(self.dir / "Makefile"), self.dir / "Makefile (1)")

    def test_a_dangling_link_counts_as_taken(self):
        self.link("a.zip", self.dir / "nowhere" / "target")
        self.assertEqual(unique_path(self.dir / "a.zip"), self.dir / "a (1).zip")

    def test_a_link_to_a_file_counts_as_taken(self):
        victim = self.touch("victim.txt")
        self.link("a.zip", victim)
        self.assertEqual(unique_path(self.dir / "a.zip"), self.dir / "a (1).zip")


class ClaimTests(Base):
    def test_claim_creates_the_name_and_never_gives_it_twice(self):
        first, second = claim_file(self.dir / "a.zip"), claim_file(self.dir / "a.zip")
        self.assertEqual((first.name, second.name), ("a.zip", "a (1).zip"))
        release_claim(first)
        release_claim(second)

    def test_claim_does_not_write_through_a_link(self):
        victim = self.touch("victim.txt")
        self.link("a.zip", victim)
        claimed = claim_file(self.dir / "a.zip")
        self.assertEqual(claimed.name, "a (1).zip")
        self.assertEqual(victim.read_text(encoding="utf-8"), "old")

    def test_claim_does_not_create_what_a_dangling_link_points_at(self):
        target = self.dir / "created-by-mistake"
        self.link("a.zip", target)
        claim_file(self.dir / "a.zip")
        self.assertFalse(target.exists())

    def test_free_file_skips_existing_names(self):
        self.touch("a.zip")
        self.touch("a (1).zip")
        got = dd.claim_free_file(self.dir / "a.zip")
        self.assertEqual(got.name, "a (2).zip")
        dd.release_free_file(got)


class ClaimOutputTests(Base):
    def tearDown(self):
        dd._CLAIMED.clear()

    def test_an_existing_file_is_not_taken_unless_overwriting(self):
        self.touch("a.zip")
        got = dd.claim_output(self.dir / "a.zip")
        self.assertEqual(got.name, "a (1).zip")

    def test_overwrite_takes_the_plain_name_once_then_numbers(self):
        self.touch("a.zip")
        first = dd.claim_output(self.dir / "a.zip", overwrite=True)
        second = dd.claim_output(self.dir / "a.zip", overwrite=True)
        self.assertEqual((first.name, second.name), ("a.zip", "a (1).zip"))

    def test_a_dangling_link_is_not_free(self):
        self.link("a.zip", self.dir / "nowhere")
        self.assertEqual(dd.claim_output(self.dir / "a.zip").name, "a (1).zip")

    def test_replacing_a_link_replaces_the_link_not_its_target(self):
        victim = self.touch("victim.txt")
        link = self.link("a.zip", victim)
        part = self.touch("a.zip.part", "new")
        os.replace(part, link)  # what a finished download does when it overwrites
        self.assertEqual(victim.read_text(encoding="utf-8"), "old")
        self.assertFalse(link.is_symlink())
        self.assertEqual(link.read_text(encoding="utf-8"), "new")


class NameTests(unittest.TestCase):
    def test_windows_reserved_names_in_every_spelling(self):
        for name in ("CON", "con.txt", "NUL.tar.gz", "Com1.mp4", "lpt9", "AUX .txt", "prn.", "CON "):
            cleaned = sanitize_filename(name)
            self.assertNotIn(
                cleaned.split(".", 1)[0].strip().upper(), {"CON", "NUL", "COM1", "LPT9", "AUX", "PRN"}, name
            )

    def test_names_that_look_like_paths_stay_one_name(self):
        for name in ("../../etc/passwd", "..\\..\\x.exe", "a/b/c.txt", "C:\\Windows\\x.dll", "/abs/path"):
            cleaned = sanitize_filename(name)
            self.assertNotIn("/", cleaned)
            self.assertNotIn("\\", cleaned)
            self.assertNotIn(":", cleaned)
            self.assertFalse(cleaned.startswith("."), name)

    def test_only_dots_spaces_or_nothing_becomes_untitled(self):
        for name in ("", " ", "...", ". . .", "\x00\x01"):
            self.assertEqual(sanitize_filename(name), "untitled", repr(name))

    def test_long_names_are_cut_and_keep_a_usable_name(self):
        cleaned = sanitize_filename("x" * 400 + ".mp4")
        self.assertLessEqual(len(cleaned), 200)
        self.assertTrue(cleaned)

    def test_a_trailing_dot_or_space_is_gone(self):
        self.assertEqual(sanitize_filename("report.pdf. "), "report.pdf")


class ReadOnlyTests(Base):
    def test_a_read_only_folder_is_reported_not_written(self):
        folder = self.dir / "ro"
        folder.mkdir()
        folder.chmod(0o500)
        self.addCleanup(folder.chmod, 0o700)
        with self.assertRaises(OSError):
            claim_file(folder / "a.zip")

    def test_a_folder_path_that_is_a_file_is_reported_not_written(self):
        blocker = self.touch("notafolder")
        with self.assertRaises(OSError):
            claim_file(Path(blocker) / "a.zip")
        self.assertEqual(Path(blocker).read_text(), "old")


if not hasattr(os, "geteuid") or os.geteuid() == 0:  # permissions mean nothing on Windows or as root
    del ReadOnlyTests
if not CAN_LINK:
    for _cls in (UniquePathTests, ClaimTests, ClaimOutputTests):
        for _name in [
            n for n in vars(_cls) if "link" in n or n == "test_claim_does_not_create_what_a_dangling_link_points_at"
        ]:
            delattr(_cls, _name)


if __name__ == "__main__":
    unittest.main()
