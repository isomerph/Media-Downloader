"""The security regression suite: one place that states every guarantee in docs/THREAT_MODEL.md as a test.

Each class is one boundary. A change that touches a boundary should make a test here fail or get a new one. These tests
need no network (names that would have to be looked up use addresses or the local resolver only).
"""

import io
import json
import os
import tarfile
import tempfile
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import _testkit  # noqa: F401  (puts src/ on sys.path)
from core.net import netpolicy
from core.net.pairing import PairingBook, device_allowed
from core.processing import archives
from core.system.integration import ApiService
from core.utils import sanitize_filename
from test_integration import TOKEN, FakeBackend

CAN_LINK = hasattr(os, "symlink")


class InternalAddressTests(unittest.TestCase):
    """SSRF: which hosts count as "inside"."""

    INTERNAL = [
        "127.0.0.1",
        "127.1.2.3",
        "::1",
        "10.0.0.5",
        "172.16.9.9",
        "192.168.1.1",
        "169.254.169.254",  # cloud metadata
        "fe80::1",
        "0.0.0.0",
        "::ffff:127.0.0.1",  # IPv4 inside IPv6
        "::ffff:10.1.2.3",
        "224.0.0.1",
        "fc00::1",
    ]
    PUBLIC = ["93.184.216.34", "8.8.8.8", "2606:4700:4700::1111"]

    def test_internal_addresses(self):
        for host in self.INTERNAL:
            self.assertTrue(netpolicy._host_is_internal(host), host)

    def test_public_addresses(self):
        for host in self.PUBLIC:
            self.assertFalse(netpolicy._host_is_internal(host), host)

    def test_other_spellings_of_loopback(self):
        for host in ("localhost", "2130706433", "0x7f000001", "017700000001", "127.1"):
            self.assertTrue(netpolicy._host_is_internal(host), host)


class RedirectTests(unittest.TestCase):
    """SSRF and credential leaks through redirects."""

    def follow(self, origin, target, headers=None):
        handler = netpolicy._SameHostCredentialsRedirect()
        request = urllib.request.Request(origin, headers=headers or {})
        return handler.redirect_request(request, io.BytesIO(), 302, "Found", {}, target)

    def test_public_server_cannot_send_us_inside(self):
        for target in (
            "http://127.0.0.1/admin",
            "http://169.254.169.254/latest/meta-data/",
            "http://192.168.0.1/",
            "http://[::1]:8765/v1/status",
        ):
            with self.assertRaises(urllib.error.URLError, msg=target):
                self.follow("http://93.184.216.34/a", target)

    def test_a_chain_of_public_hops_cannot_end_inside(self):
        first = self.follow("http://93.184.216.34/a", "http://8.8.8.8/b")
        with self.assertRaises(urllib.error.URLError):
            handler = netpolicy._SameHostCredentialsRedirect()
            handler.redirect_request(first, io.BytesIO(), 302, "Found", {}, "http://10.0.0.1/c")

    def test_only_web_schemes_are_followed(self):
        for target in ("file:///etc/passwd", "ftp://93.184.216.34/x", "gopher://93.184.216.34/", "data:text/plain,x"):
            with self.assertRaises((urllib.error.URLError, urllib.error.HTTPError), msg=target):
                self.follow("https://93.184.216.34/a", target)

    def test_credentials_stay_with_the_server_they_were_meant_for(self):
        headers = {"Cookie": "sid=1", "Authorization": "Bearer x", "User-Agent": "t"}
        elsewhere = self.follow("https://93.184.216.34/a", "https://8.8.8.8/b", headers)
        self.assertNotIn("Cookie", elsewhere.headers)
        self.assertNotIn("Authorization", elsewhere.headers)
        downgrade = self.follow("https://93.184.216.34/a", "http://93.184.216.34/b", headers)
        self.assertNotIn("Cookie", downgrade.headers)
        same = self.follow("https://93.184.216.34/a", "https://93.184.216.34/b", headers)
        self.assertEqual(same.headers.get("Cookie"), "sid=1")

    def test_a_connection_that_lands_inside_is_refused(self):
        class Sock:
            def __init__(self, peer):
                self.peer = peer

            def getpeername(self):
                return (self.peer, 80)

            def close(self):
                pass

        netpolicy._refuse_internal_peer(Sock("93.184.216.34"))
        for peer in ("127.0.0.1", "10.1.1.1", "::1"):
            with self.assertRaises(urllib.error.URLError, msg=peer):
                netpolicy._refuse_internal_peer(Sock(peer))


class ApiHeaderTests(unittest.TestCase):
    """Host and Origin checks (DNS rebinding, cross-site requests) and the token."""

    def service(self, **kw):
        return ApiService(FakeBackend(), TOKEN, **kw)

    def call(self, service, headers, route="/v1/status"):
        h = {"host": "127.0.0.1:8765", **headers}
        return service.handle("GET", route, h)[0]

    def test_rebinding_host_names_are_refused(self):
        service = self.service()
        for host in ("evil.example", "evil.example:8765", "127.0.0.1.evil.example", "localhost.evil.example", ""):
            self.assertEqual(self.call(service, {"host": host, "authorization": f"Bearer {TOKEN}"}), 403, host)

    def test_loopback_names_are_accepted(self):
        service = self.service()
        for host in ("127.0.0.1:8765", "localhost:8765", "[::1]:8765"):
            self.assertEqual(self.call(service, {"host": host, "authorization": f"Bearer {TOKEN}"}), 200, host)

    def test_other_sites_cannot_call_the_api_from_a_browser(self):
        service = self.service()
        for origin in ("https://evil.example", "http://evil.example", "null", "http://127.0.0.1:9999"):
            code = self.call(service, {"origin": origin, "authorization": f"Bearer {TOKEN}"})
            self.assertEqual(code, 403, origin)

    def test_token_is_required_and_checked(self):
        service = self.service()
        for auth in (
            None,
            "",
            "Bearer",
            "Bearer wrong",
            f"Basic {TOKEN}",
            f"bearer{TOKEN}",
            f"Bearer {TOKEN}x",
            f"Bearer {TOKEN[:-1]}",
        ):
            headers = {"authorization": auth} if auth is not None else {}
            self.assertEqual(self.call(service, headers), 401, repr(auth))
        self.assertEqual(self.call(service, {"authorization": f"Bearer {TOKEN}"}), 200)

    def test_the_token_is_not_accepted_in_the_query_string(self):
        service = self.service()
        code = service.handle("GET", f"/v1/status?token={TOKEN}&access_token={TOKEN}", {"host": "127.0.0.1"})[0]
        self.assertEqual(code, 401)

    def test_health_needs_no_token_but_keeps_the_host_rule(self):
        service = self.service()
        self.assertEqual(service.handle("GET", "/v1/health", {"host": "127.0.0.1"})[0], 200)
        self.assertEqual(service.handle("GET", "/v1/health", {"host": "evil.example"})[0], 403)

    def test_error_bodies_do_not_echo_the_token(self):
        service = self.service()
        status, body = service.handle("GET", "/v1/status", {"host": "127.0.0.1", "authorization": f"Bearer {TOKEN}x"})
        self.assertEqual(status, 401)
        self.assertNotIn(TOKEN, json.dumps(body))


class PairingScopeTests(unittest.TestCase):
    """What a paired phone may do, and how long."""

    def setUp(self):
        self.now = [1000.0]
        self.book = PairingBook(days=1, clock=lambda: self.now[0])
        self.service = ApiService(FakeBackend(), TOKEN, pairing=self.book)

    def call(self, token, method, route, body=b""):
        headers = {"host": "127.0.0.1", "authorization": f"Bearer {token}", "content-type": "application/json"}
        return self.service.handle(method, route, headers, body)[0]

    def test_a_device_cannot_reach_settings_folders_or_pairing(self):
        device = self.book.create()
        for method, route in (
            ("GET", "/v1/settings"),
            ("POST", "/v1/settings"),
            ("GET", "/v1/folders"),
            ("POST", "/v1/folders"),
            ("POST", "/v1/pair"),
            ("DELETE", "/v1/pair"),
            ("POST", "/v1/shutdown"),
            ("DELETE", "/v1/downloads/1"),
        ):
            self.assertIn(self.call(device, method, route, b"{}"), (403, 404, 405), (method, route))
            self.assertFalse(device_allowed(method, route[3:]), (method, route))

    def test_a_read_only_device_can_look_but_not_change_anything(self):
        viewer = self.book.create(read_only=True)
        self.assertEqual(self.call(viewer, "GET", "/v1/status"), 200)
        self.assertEqual(self.call(viewer, "GET", "/v1/downloads"), 200)
        body = json.dumps({"urls": ["http://93.184.216.34/a.zip"]}).encode()
        self.assertEqual(self.call(viewer, "POST", "/v1/downloads", body), 403)
        self.assertEqual(self.call(viewer, "POST", "/v1/queue/pause"), 403)
        self.assertEqual(self.call(viewer, "POST", "/v1/downloads/x/pause"), 403)

    def test_a_normal_device_is_not_read_only_and_revoking_clears_both(self):
        normal = self.book.create()
        viewer = self.book.create(read_only=True)
        self.assertFalse(self.book.is_read_only(normal))
        self.assertTrue(self.book.is_read_only(viewer))
        self.book.revoke_all()
        self.assertFalse(self.book.is_read_only(viewer))
        self.assertEqual(self.call(viewer, "GET", "/v1/status"), 401)

    def test_only_the_main_token_can_ask_for_a_read_only_pairing(self):
        body = json.dumps({"read_only": True}).encode()
        headers = {"host": "127.0.0.1", "authorization": f"Bearer {TOKEN}", "content-type": "application/json"}
        status, data = self.service.handle("POST", "/v1/pair", headers, body)
        self.assertEqual(status, 200)
        self.assertTrue(self.book.is_read_only(data["token"]))

    def test_devices_are_listed_without_tokens_and_one_can_be_revoked(self):
        keep = self.book.create()
        drop = self.book.create(read_only=True)
        headers = {"host": "127.0.0.1", "authorization": f"Bearer {TOKEN}"}
        status, data = self.service.handle("GET", "/v1/pair", headers)
        self.assertEqual(status, 200)
        self.assertEqual(len(data["devices"]), 2)
        self.assertNotIn(keep, json.dumps(data))
        self.assertNotIn(drop, json.dumps(data))
        drop_id = PairingBook.device_id(drop)
        self.assertEqual(self.service.handle("DELETE", f"/v1/pair/{drop_id}", headers)[0], 200)
        self.assertEqual(self.call(drop, "GET", "/v1/status"), 401)
        self.assertEqual(self.call(keep, "GET", "/v1/status"), 200)
        self.assertEqual(self.service.handle("DELETE", f"/v1/pair/{drop_id}", headers)[0], 404)

    def test_a_device_cannot_list_or_revoke_devices(self):
        device = self.book.create()
        other = PairingBook.device_id(self.book.create())
        self.assertEqual(self.call(device, "GET", "/v1/pair"), 403)
        self.assertEqual(self.call(device, "DELETE", f"/v1/pair/{other}"), 403)

    def test_a_device_sends_links_only_not_options(self):
        device = self.book.create()
        body = json.dumps({"urls": ["http://93.184.216.34/a.zip"], "folder": "/etc", "headers": {"X": "y"}}).encode()
        self.assertEqual(self.call(device, "POST", "/v1/downloads", body), 200)
        added = self.service.backend.added[-1]
        self.assertNotIn("/etc", json.dumps(added, default=str))

    def test_revoking_ends_every_device(self):
        a, b = self.book.create(), self.book.create()
        self.assertEqual(self.call(a, "GET", "/v1/status"), 200)
        self.assertEqual(self.book.revoke_all(), 2)
        for token in (a, b):
            self.assertEqual(self.call(token, "GET", "/v1/status"), 401)

    def test_a_pairing_expires(self):
        device = self.book.create()
        self.now[0] += 86400 - 1
        self.assertEqual(self.call(device, "GET", "/v1/status"), 200)
        self.now[0] += 2
        self.assertEqual(self.call(device, "GET", "/v1/status"), 401)

    def test_a_device_token_is_not_the_main_token_and_cannot_be_guessed_by_shape(self):
        device = self.book.create()
        self.assertNotEqual(device, TOKEN)
        self.assertGreaterEqual(len(device), 20)
        for bad in ("", " ", device + "!", device.upper(), "x" * 5000):
            self.assertEqual(self.call(bad, "GET", "/v1/status"), 401, bad[:10])


class ArchiveSafetyTests(unittest.TestCase):
    """Archives are hostile input: traversal, links, bombs."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.out = self.root / "out"
        self.out.mkdir()

    def make_zip(self, entries):
        path = self.root / "a.zip"
        with zipfile.ZipFile(path, "w") as z:
            for name, data in entries:
                z.writestr(name, data)
        return path

    def test_member_names_that_climb_out_or_are_absolute(self):
        for name in (
            "../evil.txt",
            "a/../../evil.txt",
            "/etc/cron.d/x",
            "\\windows\\x",
            "C:/x",
            "C:\\x",
            "a/../../../x",
        ):
            self.assertTrue(archives._unsafe_member(name, self.out.resolve()), name)
        for name in ("a.txt", "dir/b.txt", "dir/../c.txt", "..hidden", "a..b/c"):
            self.assertFalse(archives._unsafe_member(name, self.out.resolve()), name)

    def test_a_zip_with_a_traversal_entry_writes_nothing_outside(self):
        path = self.make_zip([("ok.txt", "fine"), ("../escaped.txt", "bad")])
        try:
            archives.extract_set(path, self.out)
        except archives.ArchiveError:
            pass
        self.assertFalse((self.root / "escaped.txt").exists())
        self.assertFalse((self.out.parent / "escaped.txt").exists())

    @unittest.skipUnless(CAN_LINK, "needs symbolic links")
    def test_a_tar_link_to_the_outside_is_removed_not_followed(self):
        secret = self.root / "secret.txt"
        secret.write_text("secret", encoding="utf-8")
        path = self.root / "a.tar"
        with tarfile.open(path, "w") as t:
            info = tarfile.TarInfo("link")
            info.type = tarfile.SYMTYPE
            info.linkname = str(secret)
            t.addfile(info)
            data = b"hi"
            member = tarfile.TarInfo("ok.txt")
            member.size = len(data)
            t.addfile(member, io.BytesIO(data))
        try:
            archives.extract_set(path, self.out)
        except archives.ArchiveError:
            pass
        self.assertFalse((self.out / "link").is_symlink())
        self.assertEqual(secret.read_text(encoding="utf-8"), "secret")

    def test_too_many_members_are_refused_before_writing(self):
        with self.assertRaises(archives.ArchiveError):
            archives._check_budget(self.out, archives.MAX_MEMBERS + 1, 10)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_a_size_beyond_the_free_space_is_refused(self):
        with self.assertRaises(archives.ArchiveError):
            archives._check_budget(self.out, 1, 1 << 60)


class FilenameSpoofingTests(unittest.TestCase):
    """What a site can make a file name look like."""

    def test_direction_overrides_and_invisible_characters_are_removed(self):
        spoof = "invoice\u202egpj.exe"  # displays as "invoiceexe.jpg"
        cleaned = sanitize_filename(spoof)
        for ch in ("\u202e", "\u202d", "\u2066", "\u200b", "\ufeff"):
            self.assertNotIn(ch, cleaned)
            self.assertNotIn(ch, sanitize_filename("a" + ch + "b.txt"))

    def test_control_characters_and_separators_are_gone(self):
        cleaned = sanitize_filename('a\x00b\x1fc/d\\e:f*g?h"i<j>k|l.txt')
        for ch in '\x00\x1f/\\:*?"<>|':
            self.assertNotIn(ch, cleaned)

    def test_double_extensions_keep_the_real_last_one(self):
        self.assertTrue(sanitize_filename("holiday.jpg.exe").endswith(".exe"))

    def test_names_never_leave_the_folder(self):
        for name in ("..", ".", "../..", "a/../../b", "~/x", "$HOME/x", "%APPDATA%\\x"):
            cleaned = sanitize_filename(name)
            self.assertNotIn("/", cleaned)
            self.assertNotIn("\\", cleaned)
            self.assertNotIn(cleaned, ("", ".", ".."))


class SecretHandlingTests(unittest.TestCase):
    """Cookies, tokens and proxy passwords stay out of logs, exports and the queue file."""

    def test_proxy_passwords_are_masked(self):
        from core.net.proxy_pool import mask_proxy

        masked = mask_proxy("http://user:s3cret@proxy.example:8080")
        self.assertNotIn("s3cret", masked)

    def test_exported_settings_carry_no_secrets(self):
        from core.base import scrub_settings_for_export

        dirty = {
            "api_token": "tok-123456789012345678",
            "proxy": "http://u:pw@p:1",
            "cookie_file": "/home/me/cookies.txt",
            "folder": "/downloads",
            "site_logins": {"example.com": {"user": "me", "password": "pw"}},
        }
        text = json.dumps(scrub_settings_for_export(dirty))
        for secret in ("tok-123456789012345678", "u:pw@p", 'pw"'):
            self.assertNotIn(secret, text)

    def test_diagnostic_text_is_redacted(self):
        from core.system.diagnostics_bundle import redact_log_text

        raw = "Authorization: Bearer abcdef0123456789abcd\nCookie: sid=abc123\nproxy http://u:hunter2@p:8"
        text = redact_log_text(raw)
        for secret in ("abcdef0123456789abcd", "sid=abc123", "hunter2"):
            self.assertNotIn(secret, text)


class SymlinkFolderTests(unittest.TestCase):
    """A link in the target name never lets a download write somewhere else (see also test_collisions)."""

    @unittest.skipUnless(CAN_LINK, "needs symbolic links")
    def test_claiming_a_name_behind_a_link_gives_a_new_name(self):
        from core.processing.post_rules import claim_file, release_claim

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            victim = folder / "victim.txt"
            victim.write_text("keep", encoding="utf-8")
            os.symlink(victim, folder / "a.zip")
            claimed = claim_file(folder / "a.zip")
            try:
                self.assertNotEqual(claimed.name, "a.zip")
            finally:
                release_claim(claimed)
            self.assertEqual(victim.read_text(encoding="utf-8"), "keep")


if __name__ == "__main__":
    unittest.main()
