"""Package names: safe folder names for a named batch of links."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from core.downloads.packages import MAX_PACKAGE_NAME, clean_package_name, package_folder  # noqa: E402


class PackageNameTests(unittest.TestCase):
    def test_plain_names_are_kept(self):
        self.assertEqual(clean_package_name("Holiday 2026"), "Holiday 2026")

    def test_path_tricks_cannot_leave_the_folder(self):
        for text in ("..", "../x", "..\\..\\Windows", "/etc/passwd", "a/b", "C:\\x"):
            name = clean_package_name(text)
            self.assertNotIn("/", name)
            self.assertNotIn("\\", name)
            self.assertNotIn(":", name)
            self.assertNotIn(name, ("..", "."))
            folder = package_folder("/base", text)
            self.assertIn(folder, (Path("/base"), Path("/base") / name))      # never above or beside the base

    def test_nothing_usable_means_no_package(self):
        for text in ("", "   ", "...", "///", "<>", None, 5, b"x"):
            self.assertEqual(clean_package_name(text), "")
        self.assertEqual(package_folder("/base", ""), Path("/base"))

    def test_reserved_device_names_are_defused(self):
        for text in ("CON", "nul.txt", "COM1", "lpt9"):
            self.assertTrue(clean_package_name(text).startswith("_"), text)

    def test_trailing_dots_and_spaces_go_and_length_is_capped(self):
        self.assertEqual(clean_package_name("pack. . "), "pack")
        self.assertLessEqual(len(clean_package_name("x" * 500)), MAX_PACKAGE_NAME)

    def test_control_characters_and_odd_unicode_do_not_crash(self):
        self.assertEqual(clean_package_name("a\x00b\tc\nd"), "a b c d")
        self.assertTrue(clean_package_name("\u202e\u0661\U0001f600 ok"))


if __name__ == "__main__":
    unittest.main()
