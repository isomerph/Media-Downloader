"""Updating the app: a damaged, truncated or tampered package changes nothing, a failure half way puts every file
back, and a rollback restores the earlier version."""

import hashlib
import io
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import _testkit  # noqa: F401  (puts src/ on sys.path)
from core import utils
from core.system import app_update

URL = "https://github.com/o/r/releases/download/v2/app.zip"


def make_zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, text in files.items():
            zf.writestr(name, text)
    return buf.getvalue()


class Resp(io.BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class UpdateBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.app = Path(self._tmp.name)
        (self.app / "a.txt").write_text("old a")
        (self.app / "b.txt").write_text("old b")

    def run_update(self, data: bytes, sha=True, expected=None):
        class Opener:
            def open(self, url, timeout=0):
                return Resp(data)

        want = expected if expected is not None else (hashlib.sha256(data).hexdigest() if sha else None)
        with patch.object(utils, "build_proxy_opener", return_value=Opener()):
            return utils.download_and_apply_app_update(URL, str(self.app), expected_sha256=want)

    def text(self, name):
        return (self.app / name).read_text()


class AssetPickTests(unittest.TestCase):
    NAMES = [
        "MediaDownloaderUltra-v0.1.7-sbom.cdx.json",
        "MediaDownloaderUltra-v0.1.7-windows-portable.zip",
        "MediaDownloaderUltra-v0.1.7-windows.zip",
        "MediaDownloaderUltra-v0.1.7-macos-arm64.zip",
    ]

    def pick(self, tag):
        found = app_update._pick_release_asset([{"name": n} for n in self.NAMES], tag)
        return found["name"] if found else None

    def test_windows_takes_the_installed_package_not_the_portable_copy(self):
        self.assertEqual(self.pick("windows"), "MediaDownloaderUltra-v0.1.7-windows.zip")

    def test_the_portable_copy_is_used_when_it_is_all_there_is(self):
        only = [{"name": "MediaDownloaderUltra-v0.1.7-windows-portable.zip"}]
        self.assertEqual(app_update._pick_release_asset(only, "windows")["name"], only[0]["name"])

    def test_macos_takes_its_own_zip(self):
        self.assertEqual(self.pick("darwin"), "MediaDownloaderUltra-v0.1.7-macos-arm64.zip")


class VerifyTests(UpdateBase):
    def test_a_good_package_is_applied_and_the_old_files_are_kept(self):
        ok, _ = self.run_update(make_zip({"a.txt": "new a", "b.txt": "new b"}))
        self.assertTrue(ok)
        self.assertEqual((self.text("a.txt"), self.text("b.txt")), ("new a", "new b"))
        self.assertEqual(len(app_update.list_app_backups(str(self.app))), 1)

    def test_a_tampered_package_changes_nothing(self):
        good = make_zip({"a.txt": "new a"})
        evil = make_zip({"a.txt": "evil"})
        ok, message = self.run_update(evil, expected=hashlib.sha256(good).hexdigest())
        self.assertFalse(ok)
        self.assertIn("checksum", message)
        self.assertEqual(self.text("a.txt"), "old a")
        self.assertEqual(app_update.list_app_backups(str(self.app)), [])

    def test_a_cut_off_download_is_refused_by_the_checksum(self):
        data = make_zip({"a.txt": "new a" * 1000})
        ok, _ = self.run_update(data[: len(data) // 2], expected=hashlib.sha256(data).hexdigest())
        self.assertFalse(ok)
        self.assertEqual(self.text("a.txt"), "old a")

    def test_a_corrupted_zip_with_a_matching_checksum_changes_nothing(self):
        ok, _ = self.run_update(b"this is not a zip file at all")
        self.assertFalse(ok)
        self.assertEqual((self.text("a.txt"), self.text("b.txt")), ("old a", "old b"))

    def test_a_missing_checksum_is_not_checked(self):
        """Documents today's behaviour: without a published checksum the update goes ahead (the window warns first)."""
        ok, _ = self.run_update(make_zip({"a.txt": "new a"}), sha=False)
        self.assertTrue(ok)

    def test_an_asset_from_another_host_is_refused_before_any_request(self):
        class Boom:
            def open(self, *a, **k):
                raise AssertionError("must not connect")

        with patch.object(utils, "build_proxy_opener", return_value=Boom()):
            ok, _ = utils.download_and_apply_app_update("https://evil.invalid/app.zip", str(self.app))
        self.assertFalse(ok)

    def test_entries_that_climb_out_of_the_folder_are_skipped(self):
        outside = self.app.parent / "escaped.txt"
        self.addCleanup(lambda: outside.unlink(missing_ok=True))
        self.run_update(make_zip({"a.txt": "new a", "../escaped.txt": "x"}))
        self.assertFalse(outside.exists())


class RollbackTests(UpdateBase):
    def test_a_failure_half_way_puts_every_file_back(self):
        calls = {"n": 0}
        real = shutil.copyfileobj

        def flaky(src, dst, *a, **k):
            calls["n"] += 1
            if calls["n"] == 2:
                raise ValueError("disk went away")
            return real(src, dst, *a, **k)

        with patch("core.system.app_update.shutil.copyfileobj", flaky):
            ok, message = self.run_update(make_zip({"a.txt": "new a", "b.txt": "new b"}))
        self.assertFalse(ok)
        self.assertIn("rollback", message.lower())
        self.assertEqual((self.text("a.txt"), self.text("b.txt")), ("old a", "old b"))

    def test_restoring_a_backup_returns_the_earlier_version_and_can_be_undone(self):
        self.assertTrue(self.run_update(make_zip({"a.txt": "new a"}))[0])
        name = app_update.list_app_backups(str(self.app))[0]["name"]
        ok, _ = app_update.restore_app_backup(str(self.app), name)
        self.assertTrue(ok)
        self.assertEqual(self.text("a.txt"), "old a")
        self.assertGreaterEqual(len(app_update.list_app_backups(str(self.app))), 1)

    def test_a_backup_name_cannot_point_elsewhere(self):
        for bad in ("../x", "20260101_000000/../..", "", "a" * 40):
            self.assertFalse(app_update.restore_app_backup(str(self.app), bad)[0])


class PendingUpdateTests(UpdateBase):
    def test_a_tampered_marker_cannot_move_files_outside_the_app_folder(self):
        import json

        outside = self.app.parent / "victim.txt"
        staged = self.app / "x.update_staged"
        staged.write_text("payload")
        outside.write_text("keep")
        self.addCleanup(lambda: outside.unlink(missing_ok=True))
        (self.app / app_update._PENDING_UPDATE_FILENAME).write_text(json.dumps([[str(outside), str(staged)]]))
        app_update.apply_pending_app_update(str(self.app))
        self.assertEqual(outside.read_text(), "keep")

    def test_a_garbled_marker_is_dropped(self):
        marker = self.app / app_update._PENDING_UPDATE_FILENAME
        marker.write_text("{not json")
        app_update.apply_pending_app_update(str(self.app))
        self.assertFalse(marker.exists())


class AtomicMarkerTests(unittest.TestCase):
    def test_marker_write_leaves_no_temp_file_and_replaces_old(self):
        import tempfile
        from pathlib import Path

        from core.system.app_update import _write_text_atomic

        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / "pending.json"
            target.write_text("old")
            _write_text_atomic(target, "new")
            self.assertEqual(target.read_text(), "new")
            self.assertEqual([p.name for p in Path(d).iterdir()], ["pending.json"])


if __name__ == "__main__":
    unittest.main()
