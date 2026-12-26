"""The release helpers: tag/version check, release notes from Changelog.md, checksums."""

import hashlib
import importlib.util
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "release_tools.py"
spec = importlib.util.spec_from_file_location("release_tools", SCRIPT)
tools = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tools)


class VersionCommandTests(unittest.TestCase):
    def test_version_matches_the_source_and_is_used_for_file_names(self):
        import io
        from contextlib import redirect_stdout

        out = io.StringIO()
        with redirect_stdout(out):
            code = tools.main(["release_tools.py", "version"])
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue().strip(), tools.version_of_source(tools.ROOT / "src" / "core" / "constants.py"))
        self.assertRegex(out.getvalue().strip(), r"^\d+\.\d+\.\d+")


CHANGELOG = """# Changelog

## Unreleased

### New
- Something new.

---

## 0.2.0 — 2026-03-01

### Fixed
- A bug.

---

## 0.1.0 — YYYY-MM-DD

Initial release.
"""


class VersionCheck(unittest.TestCase):
    def _base(self, version):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "constants.py"
        path.write_text(f'x = 1\n__version__ = "{version}"\n', encoding="utf-8")
        return path

    def test_match_and_mismatch(self):
        base = self._base("0.2.0")
        self.assertEqual(tools.check_version("v0.2.0", base), "")
        self.assertNotEqual(tools.check_version("v0.3.0", base), "")
        self.assertNotEqual(tools.check_version("0.2.0", base), "")  # no leading v
        self.assertNotEqual(tools.check_version("v1", base), "")

    def test_real_source_has_a_version(self):
        real = Path(__file__).resolve().parents[1] / "src" / "core" / "constants.py"
        self.assertRegex(tools.version_of_source(real) or "", r"^\d+\.\d+\.\d+")


class Notes(unittest.TestCase):
    def test_uses_the_versions_section(self):
        text = tools.release_notes("v0.2.0", CHANGELOG, "https://example.test/r")
        self.assertIn("A bug.", text)
        self.assertNotIn("Something new.", text)
        self.assertIn("https://example.test/r/blob/main/Changelog.md", text)

    def test_falls_back_to_unreleased_for_the_placeholder_section(self):
        text = tools.release_notes("v0.1.0", CHANGELOG)
        self.assertIn("Something new.", text)
        self.assertNotIn("A bug.", text)

    def test_unknown_version_uses_unreleased_and_empty_changelog_is_safe(self):
        self.assertIn("Something new.", tools.release_notes("v9.9.9", CHANGELOG))
        self.assertIn("Changelog", tools.release_notes("v1.0.0", "nothing here"))

    def test_huge_notes_are_truncated(self):
        big = "## Unreleased\n\n" + "\n".join(f"- line {i} " + "x" * 80 for i in range(2000))
        text = tools.release_notes("v1.0.0", big)
        self.assertLess(len(text), tools.MAX_NOTES + 200)
        self.assertIn("truncated", text)

    def test_the_real_changelog_gives_notes(self):
        real = (Path(__file__).resolve().parents[1] / "Changelog.md").read_text(encoding="utf-8")
        self.assertTrue(tools.release_notes("v0.1.0", real).strip())


class Checksums(unittest.TestCase):
    def test_lists_zip_and_tarball_files_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "b.zip").write_bytes(b"two")
            (Path(tmp) / "a.zip").write_bytes(b"one")
            (Path(tmp) / "c.tar.gz").write_bytes(b"three")
            (Path(tmp) / "notes.txt").write_bytes(b"skip")
            rows = tools.checksums(Path(tmp)).splitlines()
            self.assertEqual(
                rows,
                [
                    f"{hashlib.sha256(b'one').hexdigest()}  a.zip",
                    f"{hashlib.sha256(b'two').hexdigest()}  b.zip",
                    f"{hashlib.sha256(b'three').hexdigest()}  c.tar.gz",
                ],
            )
            self.assertEqual(tools.checksums(Path(tmp) / "none"), "")


if __name__ == "__main__":
    unittest.main()
