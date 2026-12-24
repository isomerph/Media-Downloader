"""Saved logins in the system keychain (macOS and Linux): storage, migration, failures. A fake keychain is used."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _testkit  # noqa: F401
from core.net import logins as L


class FakeKeychain:
    def __init__(self):
        self.items: dict[tuple[str, str], str] = {}
        self.fail_set = False
        self.fail_get = False
        self.corrupt_reads = False

    def set_password(self, service, user, password):
        if self.fail_set:
            raise RuntimeError("keychain locked")
        self.items[(service, user)] = password

    def get_password(self, service, user):
        if self.fail_get:
            raise RuntimeError("keychain locked")
        value = self.items.get((service, user))
        return value + "x" if (self.corrupt_reads and value is not None) else value

    def delete_password(self, service, user):
        if (service, user) not in self.items:
            raise RuntimeError("not found")
        del self.items[(service, user)]


class KeychainTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.file = self.dir / "site_logins.json"
        p = patch.object(L, "LOGINS_PATH", self.file)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(L.reset_keyring_detection)
        self.kc = FakeKeychain()
        L.use_keyring_for_tests(self.kc)
        self.addCleanup(L._cache.clear)

    def on_disk(self):
        return json.loads(self.file.read_text(encoding="utf-8"))

    def test_the_password_goes_to_the_keychain_and_not_to_the_file(self):
        L.set_login("example.com", "bob", "s3cret")
        self.assertEqual(self.kc.items[(L.KEYRING_SERVICE, "example.com")], "s3cret")
        raw = self.file.read_text(encoding="utf-8")
        self.assertNotIn("s3cret", raw)
        self.assertEqual(self.on_disk()[0]["password"], L.KEYRING_MARK)
        self.assertEqual(L.load_logins(), [{"host": "example.com", "username": "bob", "password": "s3cret"}])
        self.assertEqual(L.login_for("https://example.com/f"), ("bob", "s3cret"))

    def test_remove_and_replace_leave_nothing_behind(self):
        L.set_login("a.example", "u", "one")
        L.set_login("a.example", "u", "two")
        self.assertEqual(self.kc.items, {(L.KEYRING_SERVICE, "a.example"): "two"})
        self.assertTrue(L.remove_login("a.example"))
        self.assertEqual(self.kc.items, {})
        self.assertFalse(L.remove_login("a.example"))

    def test_saving_the_whole_list_forgets_removed_hosts(self):
        L.set_login("a.example", "u", "pa")
        L.set_login("b.example", "u", "pb")
        L.save_logins([{"host": "b.example", "username": "u", "password": "pb"}])
        self.assertEqual(list(self.kc.items), [(L.KEYRING_SERVICE, "b.example")])

    def test_a_locked_keychain_falls_back_to_the_file_and_nothing_is_lost(self):
        self.kc.fail_set = True
        L.set_login("example.com", "bob", "s3cret")
        self.assertNotEqual(self.on_disk()[0]["password"], L.KEYRING_MARK)
        self.assertEqual(L.login_for("https://example.com/"), ("bob", "s3cret"))

    def test_an_unreadable_keychain_gives_an_empty_password_not_a_crash(self):
        L.set_login("example.com", "bob", "s3cret")
        self.kc.fail_get = True
        self.assertEqual(L.load_logins()[0]["password"], "")

    def test_a_missing_keychain_keeps_the_marker_and_returns_empty(self):
        L.set_login("example.com", "bob", "s3cret")
        L.use_keyring_for_tests(None)
        self.assertEqual(self.on_disk()[0]["password"], L.KEYRING_MARK)  # never rewritten to nothing
        self.assertEqual(L.load_logins()[0]["password"], "")

    def test_without_a_keychain_the_file_form_is_used(self):
        L.use_keyring_for_tests(None)
        L.set_login("example.com", "bob", "s3cret")
        self.assertTrue(self.on_disk()[0]["password"].startswith("b64:"))
        self.assertEqual(L.storage_status()[0], "file")

    def test_a_given_path_never_touches_the_keychain(self):
        other = self.dir / "other.json"
        L.set_login("example.com", "bob", "s3cret", other)
        self.assertEqual(self.kc.items, {})
        self.assertEqual(L.login_for("https://example.com/", other), ("bob", "s3cret"))


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.file = self.dir / "site_logins.json"
        p = patch.object(L, "LOGINS_PATH", self.file)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(L.reset_keyring_detection)
        self.addCleanup(L._cache.clear)
        L.use_keyring_for_tests(None)  # write the old file form first
        L.set_login("a.example", "ua", "pass-a")
        L.set_login("b.example", "ub", "pass-b")
        self.kc = FakeKeychain()
        L.use_keyring_for_tests(self.kc)

    def passwords(self):
        return {e["host"]: e["password"] for e in json.loads(self.file.read_text(encoding="utf-8"))}

    def test_the_first_read_moves_every_password_into_the_keychain(self):
        logins = {x["host"]: x["password"] for x in L.load_logins()}
        self.assertEqual(logins, {"a.example": "pass-a", "b.example": "pass-b"})
        self.assertEqual(set(self.passwords().values()), {L.KEYRING_MARK})
        self.assertNotIn("pass-a", self.file.read_text(encoding="utf-8"))
        self.assertEqual(len(self.kc.items), 2)

    def test_migration_runs_once_per_process(self):
        L.load_logins()
        self.kc.items.clear()
        L.load_logins()  # not repeated: the file already holds markers
        self.assertEqual(self.kc.items, {})

    def test_an_entry_that_cannot_be_moved_stays_exactly_as_it_was(self):
        before = self.passwords()
        self.kc.fail_set = True
        self.assertEqual(L.migrate_to_keychain(), (0, 2))
        self.assertEqual(self.passwords(), before)
        self.assertEqual({x["password"] for x in L.load_logins()}, {"pass-a", "pass-b"})

    def test_a_keychain_that_does_not_read_back_the_same_is_not_trusted(self):
        before = self.passwords()
        self.kc.corrupt_reads = True
        self.assertEqual(L.migrate_to_keychain(), (0, 2))
        self.assertEqual(self.passwords(), before)

    def test_without_a_keychain_nothing_happens(self):
        L.use_keyring_for_tests(None)
        before = self.passwords()
        self.assertEqual(L.migrate_to_keychain(), (0, 0))
        self.assertEqual(self.passwords(), before)

    def test_a_failed_file_write_keeps_the_old_file(self):
        before = self.passwords()
        with patch.object(L, "_write_stored", side_effect=OSError("disk full")):
            self.assertEqual(L.migrate_to_keychain(), (0, 2))
        self.assertEqual(self.passwords(), before)


class DiscoveryTests(unittest.TestCase):
    def tearDown(self):
        L.reset_keyring_detection()

    def test_no_keychain_library_means_no_keychain(self):
        with patch.dict("sys.modules", {"keyring": None}), patch.object(L.sys, "platform", "linux"):
            self.assertIsNone(L._discover_keyring())

    def test_windows_never_uses_it(self):
        with patch.object(L.sys, "platform", "win32"):
            self.assertIsNone(L._discover_keyring())

    def test_the_environment_switch_turns_it_off(self):
        with patch.dict("os.environ", {"MDU_NO_KEYRING": "1"}), patch.object(L.sys, "platform", "linux"):
            self.assertIsNone(L._discover_keyring())

    def test_status_says_where_passwords_are_kept(self):
        L.use_keyring_for_tests(FakeKeychain())
        with patch.object(L.sys, "platform", "linux"):
            kind, text = L.storage_status()
        self.assertEqual(kind, "keychain")
        self.assertIn("keychain", text)
        L.use_keyring_for_tests(None)
        with patch.object(L.sys, "platform", "linux"):
            self.assertEqual(L.storage_status()[0], "file")


if __name__ == "__main__":
    unittest.main()
