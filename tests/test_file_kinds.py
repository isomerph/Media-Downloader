"""P3 #45: plain file downloads can be sorted into kind folders."""

import unittest

import _testkit  # noqa: F401
from core.downloads.file_kinds import extension_of, kind_folder, kind_of
from core.downloads.queue_manager import SettingsPanel, build_direct_job


class FileKindTests(unittest.TestCase):
    def test_kinds_from_names_and_urls(self):
        self.assertEqual(kind_of("setup.EXE"), "Installers")
        self.assertEqual(kind_of("https://x.test/a/b/Report.PDF?token=1#top"), "Documents")
        self.assertEqual(kind_of("https://x.test/files/data.tar.gz"), "Archives")
        self.assertEqual(kind_of("https://x.test/file.unknownext"), "")
        self.assertEqual(kind_of("https://x.test/noext"), "")
        self.assertEqual(extension_of("C:\\dir\\a.ZIP"), "zip")

    def test_custom_names_are_single_safe_segments(self):
        self.assertEqual(kind_folder("a.zip", {"Archives": "Packed"}), "Packed")
        self.assertEqual(kind_folder("a.zip", {"Archives": "../../etc"}), "_.._etc".strip(" ."))
        self.assertNotIn("/", kind_folder("a.zip", {"Archives": "a/b"}))
        self.assertEqual(kind_folder("a.zip", {"Archives": "..."}), "Archives")
        self.assertEqual(kind_folder("a.xyz"), "")

    def test_the_setting_decides_whether_the_job_folder_changes(self):
        off = build_direct_job(SettingsPanel({}), "/dl", {}, "https://x.test/a/pack.zip")
        self.assertEqual(off.folder, "/dl")
        on = build_direct_job(SettingsPanel({"direct_kind_folders": True}), "/dl", {}, "https://x.test/a/pack.zip")
        self.assertTrue(on.folder.replace("\\", "/").endswith("/dl/Archives"))
        unknown = build_direct_job(SettingsPanel({"direct_kind_folders": True}), "/dl", {}, "https://x.test/a/blob")
        self.assertEqual(unknown.folder, "/dl")


if __name__ == "__main__":
    unittest.main()
