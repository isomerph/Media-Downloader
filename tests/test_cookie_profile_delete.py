"""S02: deleting a cookie profile removes the cookie file the app made for it, and only that."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QApplication, QMessageBox

import _testkit  # noqa: F401
from core.base import COOKIE_PROFILE_FILE_OPTION
from ui.dialogs import dialogs_cookies as dc


class DeleteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def delete(self, profiles, target, managed_dir):
        with (
            mock.patch.object(dc, "load_cookie_profiles", return_value=list(profiles)),
            mock.patch.object(dc, "save_cookie_profiles") as save,
            mock.patch.object(dc, "BROWSER_LOGIN_COOKIES_DIR", managed_dir),
            mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
        ):
            dialog = dc.CookieProfilesDialog()
            dialog._selected_profile = lambda: dialog.profiles[target]
            dialog._delete_selected()
            remaining = list(dialog.profiles)
            dialog.deleteLater()
        return remaining, save

    def profile(self, pid, path):
        return {"id": pid, "name": pid, "source": COOKIE_PROFILE_FILE_OPTION, "file_path": str(path)}

    def test_a_managed_cookie_file_is_removed_with_its_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            managed = Path(tmp) / "managed"
            managed.mkdir()
            mine = managed / "login.txt"
            mine.write_text("secret")
            remaining, save = self.delete([self.profile("a", mine)], 0, managed)
            self.assertFalse(mine.exists())
            self.assertEqual(remaining, [])
            save.assert_called()

    def test_a_file_the_user_pointed_at_is_never_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            managed = Path(tmp) / "managed"
            managed.mkdir()
            theirs = Path(tmp) / "my-cookies.txt"
            theirs.write_text("keep")
            remaining, _ = self.delete([self.profile("a", theirs)], 0, managed)
            self.assertTrue(theirs.exists())
            self.assertEqual(remaining, [])

    def test_a_file_another_profile_still_uses_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            managed = Path(tmp) / "managed"
            managed.mkdir()
            shared = managed / "login.txt"
            shared.write_text("secret")
            remaining, _ = self.delete([self.profile("a", shared), self.profile("b", shared)], 0, managed)
            self.assertTrue(shared.exists())
            self.assertEqual([p["id"] for p in remaining], ["b"])
            remaining2, _ = self.delete(remaining, 0, managed)
            self.assertFalse(shared.exists())
            self.assertEqual(remaining2, [])


if __name__ == "__main__":
    unittest.main()
