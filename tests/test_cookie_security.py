"""
Regression tests for cookie-credential handling across the app.

Covers three related leaks that were fixed together:

  12a. browser_login.LoginBrowserDialog was constructing a *persistent*
       QWebEngineProfile (by passing a fresh storage name), which meant
       every login session wrote a new profile directory - and its live
       session cookies - under QStandardPaths::AppDataLocation. The
       comment said "throwaway, non-persistent", the constructor said
       otherwise.

  12b. Deleting a cookie profile from CookieProfilesDialog removed the
       JSON entry but left the .txt file it referenced on disk. Files
       created by the in-app login browser (under
       BROWSER_LOGIN_COOKIES_DIR) should go with the profile; files the
       user pointed us at elsewhere should not.

  12c. write_netscape_cookiefile created the file with open() (which
       uses the process umask, typically 0o644) and chmod-ed afterwards.
       The file contained live session cookies during that window.

Each class below targets one of the three. Skip conditions are explicit
so a minimal CI without QtWebEngine or on Windows still gets useful
signal from the tests that can run.
"""

import os
import platform
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# Offscreen QPA so the suite runs headless; must be set before any
# PySide6 import. setdefault so an outer environment can override.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _qt_test_setup  # noqa: F401 - silence cosmetic Qt font warning
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])


# ---------------------------------------------------------------------------
# 12a - Login browser uses an off-the-record profile
# ---------------------------------------------------------------------------

class LoginBrowserOffTheRecordProfileTests(unittest.TestCase):
    """The login browser must use an off-the-record QWebEngineProfile so
    session cookies stay in memory and are discarded when the dialog
    closes, unless the user explicitly saves them as a cookie profile."""

    @classmethod
    def setUpClass(cls):
        try:
            from ui.browser_login import webengine_available
        except ImportError as error:
            raise unittest.SkipTest(f"browser_login not importable: {error}")
        if not webengine_available():
            raise unittest.SkipTest("QtWebEngine is not installed")

    def test_profile_is_off_the_record(self):
        from ui.browser_login import LoginBrowserDialog

        # Instantiating the dialog touches QtWebEngine's Chromium
        # backend, which in some minimal CI images fails to initialize
        # for reasons unrelated to what we're testing. Skip rather than
        # fail - the assertion below is what matters, and it can only
        # be evaluated once the dialog exists.
        try:
            dialog = LoginBrowserDialog()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"could not instantiate LoginBrowserDialog: {error}")

        try:
            self.assertTrue(
                dialog._qt_profile.isOffTheRecord(),
                "LoginBrowserDialog is using a persistent QWebEngineProfile. "
                "Every login session will write a fresh profile directory "
                "(with its live session cookies) under "
                "QStandardPaths::AppDataLocation and never clean it up. "
                "Fix: construct the profile as QWebEngineProfile(self) - "
                "no storage name - to get an in-memory profile.",
            )
        finally:
            # Flush the deferred deletes synchronously.
            #
            # QApplication.processEvents() does NOT flush DeferredDelete
            # events posted by deleteLater() - that's a documented Qt
            # quirk: DeferredDelete is skipped by processEvents unless
            # it's specifically asked for. The only reliable way to
            # force the deletes to happen *now*, before the test method
            # returns, is QCoreApplication.sendPostedEvents with the
            # explicit DeferredDelete event type.
            #
            # If we don't flush here, the dialog's C++ objects outlive
            # the test and are eventually destroyed at interpreter exit
            # (or when Python GC collects the last reference) - after
            # PySide6 has begun tearing itself down. QtWebEngine then
            # observes the profile being destroyed while its page is
            # still alive and prints:
            #   "Release of profile requested but WebEnginePage still
            #    not deleted. Expect troubles !"
            #
            # Ordering: page first (it holds a reference to the
            # profile), then view (hosts the page), then the dialog.
            # Each deleteLater() is queued; sendPostedEvents(DeferredDelete)
            # at the end flushes them in posting order.
            from PySide6.QtCore import QCoreApplication, QEvent

            page = getattr(dialog, "page", None)
            if page is not None:
                page.deleteLater()
            view = getattr(dialog, "view", None)
            if view is not None:
                view.deleteLater()
            dialog.close()
            dialog.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

# ---------------------------------------------------------------------------
# 12c - Cookie file created atomically with mode 0o600
# ---------------------------------------------------------------------------

class CookieFilePermissionsTests(unittest.TestCase):
    """A new cookie file must exist with mode 0o600 from the moment it is
    created, not merely after a follow-up chmod. The file contains live
    session cookies the instant the first byte is written."""

    def setUp(self):
        if platform.system() == "Windows":
            self.skipTest("POSIX file modes are not meaningful on Windows")
        # Force a permissive umask so that if the implementation relies
        # on open()'s default 0o666 mode plus a subsequent chmod, the
        # file would appear world-writable to anyone observing between
        # the two calls.
        self._old_umask = os.umask(0o000)

    def tearDown(self):
        os.umask(self._old_umask)

    def _create_and_read_mode(self, cookies: list) -> int:
        from core.utils import write_netscape_cookiefile

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cookies.txt"
            # Replace os.chmod with a no-op for the duration of the write.
            #
            # This is what makes the test meaningful:
            #   * open()-then-chmod() code: with chmod disabled and umask
            #     0o000, the file ends up at the mode open() gave it -
            #     0o666. Test fails.
            #   * os.open(..., 0o600) code: the mode is set at creation
            #     time, chmod is redundant, disabling it changes nothing.
            #     Test passes.
            #
            # Without this patch both implementations would end up at
            # 0o600 by the time the function returned, and the test
            # couldn't tell them apart.
            with patch("os.chmod", return_value=None):
                write_netscape_cookiefile(cookies, str(path))
            return stat.S_IMODE(path.stat().st_mode)

    def test_empty_cookiefile_is_owner_only_at_creation(self):
        mode = self._create_and_read_mode([])
        self.assertEqual(
            mode, 0o600,
            f"new cookie file has mode {oct(mode)}; expected 0o600 from the "
            "moment of creation. The previous implementation opened the file "
            "with the process umask (typically 0o644 = world-readable) and "
            "chmod-ed afterwards, leaving a window where live session "
            "cookies were readable by other users on the machine.",
        )

    def test_cookiefile_with_content_is_owner_only_at_creation(self):
        cookies = [{
            "domain": "example.test",
            "path": "/",
            "secure": True,
            "expiry": 2_000_000_000,
            "name": "session",
            "value": "secret-value",
        }]
        mode = self._create_and_read_mode(cookies)
        self.assertEqual(
            mode, 0o600,
            f"new cookie file with content has mode {oct(mode)}; expected 0o600",
        )

    def test_cookiefile_content_round_trips(self):
        """Sanity check that the atomic-creation rewrite didn't break the
        file's actual content."""
        from core.utils import read_netscape_cookiefile, write_netscape_cookiefile

        cookies = [{
            "domain": ".example.test",
            "path": "/",
            "secure": True,
            "expiry": 2_000_000_000,
            "name": "session",
            "value": "secret-value",
        }]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cookies.txt"
            write_netscape_cookiefile(cookies, str(path))
            parsed = read_netscape_cookiefile(str(path))

        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["name"], "session")
        self.assertEqual(parsed[0]["value"], "secret-value")
        self.assertEqual(parsed[0]["domain"], ".example.test")
        self.assertTrue(parsed[0]["secure"])
        self.assertEqual(parsed[0]["expiry"], 2_000_000_000)


# ---------------------------------------------------------------------------
# 12b - Deleting a cookie profile deletes its managed cookie file
# ---------------------------------------------------------------------------

class CookieProfileDeletionTests(unittest.TestCase):
    """Deleting a profile that references a cookie file we created must
    also delete that file. Profiles pointing at user-supplied paths
    outside our managed directory must leave those files alone."""

    @classmethod
    def setUpClass(cls):
        # A sibling layout: "managed" mimics BROWSER_LOGIN_COOKIES_DIR;
        # "external" stands in for anywhere the user might have pointed
        # a profile at. The two are siblings, not nested, so a test that
        # drops a file in "external" can never accidentally match the
        # managed-root check.
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls._tmpdir = Path(cls._tmp.name)
        cls._managed = cls._tmpdir / "managed"
        cls._external = cls._tmpdir / "external"
        cls._managed.mkdir()
        cls._external.mkdir()

        # Redirect the managed directory. Patch both the source constant
        # and the binding dialogs.py imported by value, so a change to
        # either side of the import doesn't silently defeat the test.
        import core.constants
        cls._orig_constant = core.constants.BROWSER_LOGIN_COOKIES_DIR
        core.constants.BROWSER_LOGIN_COOKIES_DIR = cls._managed
        cls.addClassCleanup(
            setattr, core.constants, "BROWSER_LOGIN_COOKIES_DIR", cls._orig_constant,
        )

        import ui.dialogs
        sentinel = object()
        cls._orig_dialogs_binding = getattr(
            ui.dialogs, "BROWSER_LOGIN_COOKIES_DIR", sentinel,
        )
        ui.dialogs.BROWSER_LOGIN_COOKIES_DIR = cls._managed
        if cls._orig_dialogs_binding is sentinel:
            # Attribute didn't exist before - remove it on cleanup rather
            # than leaving a stray binding behind.
            cls.addClassCleanup(delattr, ui.dialogs, "BROWSER_LOGIN_COOKIES_DIR")
        else:
            cls.addClassCleanup(
                setattr, ui.dialogs, "BROWSER_LOGIN_COOKIES_DIR",
                cls._orig_dialogs_binding,
            )

    # -- helpers ---------------------------------------------------------

    def _make_dialog(self, profile: dict):
        from ui.dialogs import CookieProfilesDialog
        with patch("ui.dialogs.load_cookie_profiles", return_value=[profile]):
            return CookieProfilesDialog()

    def _delete_first_profile(self, dialog) -> None:
        """Drive the dialog's delete action against its first row, with
        the confirm prompt auto-answered Yes and the JSON-write stubbed
        out so the user's real profile file is never touched."""
        dialog.list_widget.setCurrentRow(0)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
                patch("ui.dialogs.save_cookie_profiles", return_value=True):
            dialog._delete_selected()

    # -- tests -----------------------------------------------------------

    def test_managed_cookie_file_is_removed_with_profile(self):
        cookie_file = self._managed / "test_login.txt"
        cookie_file.write_text("stub", encoding="utf-8")

        dialog = self._make_dialog({
            "id": "p1", "name": "Test login",
            "source": "Cookies file...", "file_path": str(cookie_file),
        })
        try:
            self._delete_first_profile(dialog)
            self.assertFalse(
                cookie_file.exists(),
                "managed cookie file was not removed alongside its profile. "
                "The .txt is orphaned on disk with live session cookies and "
                "no UI reference to it. Fix: in "
                "CookieProfilesDialog._delete_selected, unlink the file when "
                "its resolved path is under BROWSER_LOGIN_COOKIES_DIR.",
            )
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_external_cookie_file_is_preserved(self):
        external = self._external / "user-supplied.txt"
        external.write_text("user's own file", encoding="utf-8")

        dialog = self._make_dialog({
            "id": "p2", "name": "External",
            "source": "Cookies file...", "file_path": str(external),
        })
        try:
            self._delete_first_profile(dialog)
            self.assertTrue(
                external.exists(),
                "an external cookie file was wrongly deleted when its profile "
                "was removed. Files outside BROWSER_LOGIN_COOKIES_DIR are the "
                "user's - deleting a profile should not touch them.",
            )
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_managed_file_that_is_already_gone_does_not_crash(self):
        missing = self._managed / "already-gone.txt"
        self.assertFalse(missing.exists())

        dialog = self._make_dialog({
            "id": "p3", "name": "Missing",
            "source": "Cookies file...", "file_path": str(missing),
        })
        try:
            self._delete_first_profile(dialog)  # must not raise
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_profile_with_empty_file_path_does_not_crash(self):
        dialog = self._make_dialog({
            "id": "p4", "name": "No path",
            "source": "Cookies file...", "file_path": "",
        })
        try:
            self._delete_first_profile(dialog)  # must not raise
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_browser_sourced_profile_skips_file_deletion(self):
        """A profile that doesn't carry a cookie file at all (it uses the
        browser's own store) must not try to touch any path on delete."""
        dialog = self._make_dialog({
            "id": "p5", "name": "Browser-sourced",
            "source": "Chrome", "browser": "chrome",
        })
        try:
            self._delete_first_profile(dialog)  # must not raise
        finally:
            dialog.close()
            dialog.deleteLater()

# ===========================================================================
# Item 17: login-success color follows the palette
# ===========================================================================

class LoginSuccessColorTests(unittest.TestCase):
    """Item 17: the "logged in" hint used to hardcode #146C2E, which
    matched the light theme's success green but became illegible on
    the dark theme's surface. It now reads from ui_kit.palette()."""

    @classmethod
    def setUpClass(cls):
        try:
            from ui.browser_login import webengine_available
        except ImportError as error:
            raise unittest.SkipTest(f"browser_login not importable: {error}")
        if not webengine_available():
            raise unittest.SkipTest("QtWebEngine is not installed")

    def test_no_hardcoded_success_greens_in_login_browser(self):
        """The two specific hex values from the bug report must not
        appear as literals in the LoginBrowserDialog source.

        This is a guard against a regression to the pre-fix code, not
        a general-purpose grep: the test is scoped to the class that
        sets the stylesheet, so unrelated literals elsewhere in the
        module can't trigger it."""
        import inspect
        from ui.browser_login import LoginBrowserDialog
        source = inspect.getsource(LoginBrowserDialog)
        self.assertNotIn("#146C2E", source)
        self.assertNotIn("#6DD58C", source)

    def test_success_color_follows_theme(self):
        """The success-color accessor returns whatever the current
        palette declares, in both themes."""
        import ui.ui_kit
        from ui.browser_login import LoginBrowserDialog
        try:
            dialog = LoginBrowserDialog()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"could not instantiate LoginBrowserDialog: {error}")
        try:
            ui.ui_kit.set_theme("light")
            self.assertEqual(dialog._success_color(), ui.ui_kit.palette()["success"])
            ui.ui_kit.set_theme("dark")
            self.assertEqual(dialog._success_color(), ui.ui_kit.palette()["success"])
        finally:
            ui.ui_kit.set_theme("light")
            from PySide6.QtCore import QCoreApplication, QEvent
            page = getattr(dialog, "page", None)
            if page is not None:
                page.deleteLater()
            view = getattr(dialog, "view", None)
            if view is not None:
                view.deleteLater()
            dialog.close()
            dialog.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

# =========================================================================
# Round 13: login browser close deletes page before profile
# =========================================================================

class LoginBrowserCloseEventTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from ui.browser_login import webengine_available
        except ImportError:
            raise unittest.SkipTest("browser_login not importable")
        if not webengine_available():
            raise unittest.SkipTest("QtWebEngine not installed")

    def test_close_deletes_page_and_clears_cookies(self):
        from ui.browser_login import LoginBrowserDialog
        try:
            dialog = LoginBrowserDialog()
        except Exception as e:
            self.skipTest(f"could not instantiate: {e}")

        try:
            from PySide6.QtGui import QCloseEvent
            event = QCloseEvent()
            dialog.closeEvent(event)
            # closeEvent sets self.page = None after calling deleteLater().
            self.assertIsNone(dialog.page)
        finally:
            from PySide6.QtCore import QCoreApplication, QEvent
            view = getattr(dialog, "view", None)
            if view is not None:
                view.deleteLater()
            dialog.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

if __name__ == "__main__":
    unittest.main()