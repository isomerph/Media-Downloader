"""Archive sets, passwords, 7z, safety and the extract rule (item 36)."""
import os
import stat
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from core import archives, media  # noqa: E402


def touch(folder, *names):
    for n in names:
        (Path(folder) / n).write_bytes(b"x")


class SetDetectionTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def test_single_archive_is_not_multipart(self):
        touch(self.dir, "a.zip")
        s = archives.archive_set(self.dir / "a.zip")
        self.assertFalse(s.multipart)
        self.assertTrue(s.complete)

    def test_part_rar_complete_and_first_found_from_any_part(self):
        touch(self.dir, "m.part1.rar", "m.part2.rar", "m.part3.rar")
        s = archives.archive_set(self.dir / "m.part3.rar")
        self.assertTrue(s.multipart and s.complete)
        self.assertEqual(s.first.name, "m.part1.rar")
        self.assertEqual(len(s.volumes), 3)

    def test_part_rar_with_gap_is_incomplete(self):
        touch(self.dir, "m.part1.rar", "m.part3.rar")
        s = archives.archive_set(self.dir / "m.part1.rar")
        self.assertFalse(s.complete)
        self.assertIn("part 2", s.missing)

    def test_part_rar_without_first_part_waits(self):
        touch(self.dir, "m.part2.rar")
        self.assertFalse(archives.archive_set(self.dir / "m.part2.rar").complete)

    def test_old_style_rar_set(self):
        touch(self.dir, "o.rar", "o.r00", "o.r01")
        s = archives.archive_set(self.dir / "o.r01")
        self.assertTrue(s.complete)
        self.assertEqual(s.first.name, "o.rar")
        self.assertEqual(len(s.volumes), 3)

    def test_old_style_rar_missing_head_or_gap(self):
        touch(self.dir, "o.r00", "o.r01")
        self.assertFalse(archives.archive_set(self.dir / "o.r00").complete)
        touch(self.dir, "o.rar", "o.r03")
        self.assertFalse(archives.archive_set(self.dir / "o.rar").complete)

    def test_numbered_7z_and_split_zip(self):
        touch(self.dir, "x.7z.001", "x.7z.002")
        s = archives.archive_set(self.dir / "x.7z.002")
        self.assertTrue(s.complete)
        self.assertEqual(s.first.name, "x.7z.001")
        touch(self.dir, "z.zip", "z.z01")
        self.assertTrue(archives.archive_set(self.dir / "z.z01").complete)
        self.assertEqual(archives.archive_set(self.dir / "z.z01").first.name, "z.zip")

    def test_stems(self):
        self.assertEqual(archives.archive_stem(Path("m.part1.rar")), "m")
        self.assertEqual(archives.archive_stem(Path("x.7z.001")), "x")
        self.assertEqual(archives.archive_stem(Path("a.tar.gz")), "a")
        self.assertEqual(archives.archive_stem(Path("a.zip")), "a")

    def test_kinds(self):
        for name in ("a.7z", "a.rar", "a.r05", "a.z01", "a.7z.001"):
            self.assertEqual(media.file_kind(name), "archive", name)

    def test_passwords_cleaned(self):
        self.assertEqual(archives.clean_passwords(" a \n\nb\na\n"), ["a", "b"])
        self.assertEqual(len(archives.clean_passwords([str(i) for i in range(50)])), archives.MAX_PASSWORDS)


class ExtractTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.out = self.dir / "out"
        self.out.mkdir()

    def test_zip_plain(self):
        z = self.dir / "a.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("d/x.txt", "hi")
        self.assertEqual(archives.extract_set(z, self.out), 1)
        self.assertEqual((self.out / "d" / "x.txt").read_text(), "hi")

    def test_zip_traversal_refused(self):
        z = self.dir / "bad.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("../evil.txt", "x")
        with self.assertRaises(archives.ArchiveError):
            archives.extract_set(z, self.out)
        self.assertFalse((self.dir / "evil.txt").exists())

    def test_7z_with_py7zr_and_passwords(self):
        try:
            import py7zr
        except ImportError:
            self.skipTest("py7zr not installed")
        src = self.dir / "f.txt"
        src.write_text("secret")
        arc = self.dir / "s.7z"
        with py7zr.SevenZipFile(arc, "w", password="pw2") as a:
            a.write(src, "f.txt")
        with mock.patch.object(archives, "find_seven_zip", return_value=None):
            with self.assertRaises(archives.NeedPassword):
                archives.extract_set(arc, self.out, [])
            with self.assertRaises(archives.NeedPassword):
                archives.extract_set(arc, self.out, ["nope"])
            self.assertEqual(archives.extract_set(arc, self.out, ["nope", "pw2"]), 1)
        self.assertEqual((self.out / "f.txt").read_text(), "secret")

    def test_rar_without_any_tool_says_what_to_install(self):
        rar = self.dir / "r.rar"
        rar.write_bytes(b"Rar!")
        with mock.patch.object(archives, "find_seven_zip", return_value=None), \
                mock.patch.object(archives, "find_unrar", return_value=None):
            with self.assertRaises(archives.ArchiveError) as ctx:
                archives.extract_set(rar, self.out)
        self.assertIn("7-Zip", str(ctx.exception))

    @unittest.skipIf(os.name == "nt", "uses a shell script as a stand-in for 7-Zip")
    def test_external_tool_password_loop_and_traversal_cleanup(self):
        tool = self.dir / "fake7z"
        tool.write_text(
            "#!/bin/sh\n"
            "for a in \"$@\"; do case \"$a\" in -o*) out=\"${a#-o}\";; -p*) pw=\"${a#-p}\";; esac; done\n"
            "if [ \"$pw\" != \"good\" ]; then echo 'ERROR: Wrong password'; exit 2; fi\n"
            "echo data > \"$out/a.txt\"; ln -s /etc/passwd \"$out/link\"; exit 0\n")
        tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
        rar = self.dir / "r.rar"
        rar.write_bytes(b"Rar!")
        with mock.patch.object(archives, "find_seven_zip", return_value=str(tool)):
            with self.assertRaises(archives.NeedPassword):
                archives.extract_set(rar, self.out, ["bad"])
            self.assertEqual(archives.extract_set(rar, self.out, ["bad", "good"]), 1)
        self.assertTrue((self.out / "a.txt").exists())
        self.assertFalse((self.out / "link").exists() or (self.out / "link").is_symlink())

    @unittest.skipIf(os.name == "nt", "uses a shell script as a stand-in for 7-Zip")
    def test_missing_volume_message_is_classified(self):
        tool = self.dir / "fake7z"
        tool.write_text("#!/bin/sh\necho 'Unexpected end of archive'; exit 2\n")
        tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
        rar = self.dir / "r.rar"
        rar.write_bytes(b"Rar!")
        with mock.patch.object(archives, "find_seven_zip", return_value=str(tool)):
            with self.assertRaises(archives.MissingParts):
                archives.extract_set(rar, self.out)


class RuleTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def rule(self, **kw):
        r = media.default_rule()
        r.update(action="extract", kind="archive", **kw)
        return media.normalize_rule(r)

    def test_zip_extracted_and_removed(self):
        z = self.dir / "pack.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("a.txt", "1")
        res = media._extract_archive(self.rule(), str(z))
        self.assertTrue(res["ok"])
        self.assertFalse(z.exists())
        self.assertTrue((Path(res["output_path"]) / "a.txt").exists())

    def test_keep_original(self):
        z = self.dir / "pack.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("a.txt", "1")
        res = media._extract_archive(self.rule(keep_original=True), str(z))
        self.assertTrue(res["ok"] and z.exists())

    def test_incomplete_set_is_skipped_not_failed(self):
        touch(self.dir, "m.part1.rar", "m.part3.rar")
        res = media._extract_archive(self.rule(), str(self.dir / "m.part1.rar"))
        self.assertTrue(res["ok"] and res.get("skipped"))
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["m.part1.rar", "m.part3.rar"])

    def test_wrong_password_is_a_failure_and_leaves_files(self):
        try:
            import py7zr
        except ImportError:
            self.skipTest("py7zr not installed")
        f = self.dir / "f.txt"
        f.write_text("x")
        arc = self.dir / "s.7z"
        with py7zr.SevenZipFile(arc, "w", password="right") as a:
            a.write(f, "f.txt")
        with mock.patch.object(archives, "find_seven_zip", return_value=None):
            res = media._extract_archive(self.rule(passwords="wrong"), str(arc))
            self.assertFalse(res["ok"])
            self.assertTrue(arc.exists())
            self.assertEqual([p.name for p in self.dir.iterdir() if p.is_dir()], [])
            res = media._extract_archive(self.rule(passwords="wrong\nright"), str(arc))
        self.assertTrue(res["ok"])
        self.assertFalse(arc.exists())

    def test_multipart_delete_removes_every_part(self):
        touch(self.dir, "m.part1.rar", "m.part2.rar")
        fake = mock.Mock(return_value=2)
        with mock.patch.object(archives, "extract_set", fake):
            res = media._extract_archive(self.rule(), str(self.dir / "m.part2.rar"))
        self.assertTrue(res["ok"])
        self.assertEqual(fake.call_args[0][0].name, "m.part1.rar")
        self.assertEqual([p.name for p in self.dir.iterdir()], ["m"])

    def test_passwords_normalised(self):
        self.assertEqual(self.rule(passwords=" a \n a \nb")["passwords"], "a\nb")


if __name__ == "__main__":
    unittest.main()
