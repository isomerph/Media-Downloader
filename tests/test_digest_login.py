"""HTTP Digest logins: the RFC 2617 example, the parser, and a download from a server that asks for Digest."""

import hashlib
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch

from _testkit import QuietThreadingHTTPServer
from core.downloads import direct_download as dd
from core.net import logins

BODY = b"secret-bytes" * 5000


class DigestUnitTests(unittest.TestCase):
    def test_the_rfc_2617_example(self):
        challenge = logins.parse_digest_challenge(
            'Digest realm="testrealm@host.com", qop="auth,auth-int", nonce="dcd98b7102dd2f0e8b11d0f600bfb0c093", '
            'opaque="5ccc069c403ebaf9f0171e9517f40e41"'
        )
        header = logins.digest_authorization(
            challenge, "GET", "http://www.nowhere.org/dir/index.html", "Mufasa", "Circle Of Life", 1, "0a4f113b"
        )
        self.assertIn('response="6629fae49393a05397450978507c4ef1"', header)
        self.assertIn("nc=00000001", header)

    def test_other_schemes_and_unsupported_asks_are_not_answered(self):
        self.assertIsNone(logins.parse_digest_challenge('Basic realm="x"'))
        self.assertIsNone(logins.parse_digest_challenge("Digest realm"))
        only_int = {"realm": "r", "nonce": "n", "qop": "auth-int"}
        self.assertIsNone(logins.digest_authorization(only_int, "GET", "http://h/a", "u", "p"))
        self.assertIsNone(
            logins.digest_authorization({"realm": "r", "nonce": "n", "algorithm": "SHA-512"}, "GET", "/", "u", "p")
        )

    def test_sha256_and_a_quote_in_the_user_name(self):
        challenge = {"realm": "r", "nonce": "n", "qop": "auth", "algorithm": "SHA-256"}
        header = logins.digest_authorization(challenge, "GET", "http://h/a?b=1", 'u"x', "p", 3, "c")
        self.assertIn('username="u\\"x"', header)
        self.assertIn('uri="/a?b=1"', header)
        self.assertIn("nc=00000003", header)


class DigestServer:
    REALM, NONCE = "files", "abc123nonce"

    def __init__(self, user="bob", password="pw"):
        self.user, self.password = user, password
        self.requests = 0
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _ok(self, body_too):
                self.send_response(200)
                self.send_header("Content-Length", str(len(BODY)))
                self.send_header("Accept-Ranges", "none")
                self.end_headers()
                if body_too:
                    self.wfile.write(BODY)

            def _answer(self, body_too):
                outer.requests += 1
                auth = self.headers.get("Authorization", "")
                challenge = {"realm": outer.REALM, "nonce": outer.NONCE, "qop": "auth"}
                if auth.startswith("Digest "):
                    fields = logins.parse_digest_challenge(auth)
                    expected = logins.digest_authorization(
                        challenge,
                        self.command if self.command != "HEAD" else "HEAD",
                        "http://x" + self.path,
                        outer.user,
                        outer.password,
                        nc=int(fields["nc"], 16),
                        cnonce=fields["cnonce"],
                    )
                    if expected and fields["response"] in expected and fields["username"] == outer.user:
                        return self._ok(body_too)
                self.send_response(401)
                self.send_header(
                    "WWW-Authenticate",
                    f'Digest realm="{outer.REALM}", nonce="{outer.NONCE}", qop="auth", algorithm=MD5',
                )
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):
                self._answer(True)

            def do_HEAD(self):
                self._answer(False)

        self.httpd = QuietThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/file.bin"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class DigestDownloadTests(unittest.TestCase):
    def fetch(self, server, login):
        with tempfile.TemporaryDirectory() as tmp, patch.object(logins, "login_for", return_value=login):
            job = dd.DirectDownloader(server.url, tmp, connections=1, retries=1, backoff=0.01)
            try:
                result = job.run()
            except dd.DownloadError as exc:
                return None, str(exc)
            return Path(result.path).read_bytes(), ""

    def test_a_saved_login_answers_a_digest_challenge(self):
        server = DigestServer()
        self.addCleanup(server.close)
        data, _ = self.fetch(server, ("bob", "pw"))
        self.assertEqual(hashlib.sha256(data or b"").digest(), hashlib.sha256(BODY).digest())

    def test_a_wrong_password_fails_and_does_not_loop(self):
        server = DigestServer()
        self.addCleanup(server.close)
        data, error = self.fetch(server, ("bob", "nope"))
        self.assertIsNone(data)
        self.assertTrue(error)
        self.assertLess(server.requests, 20)

    def test_a_published_hash_is_still_checked_after_a_digest_login(self):
        server = DigestServer()
        self.addCleanup(server.close)
        good = "sha1:" + hashlib.sha1(BODY).hexdigest()
        with tempfile.TemporaryDirectory() as tmp, patch.object(logins, "login_for", return_value=("bob", "pw")):
            job = dd.DirectDownloader(server.url, tmp, connections=1, retries=1, backoff=0.01, expected_hash=good)
            self.assertEqual(Path(job.run().path).read_bytes(), BODY)
            bad = dd.DirectDownloader(
                server.url, tmp + "/b", connections=1, retries=1, backoff=0.01, expected_hash="sha1:" + "0" * 40
            )
            with self.assertRaises(dd.DownloadError):
                bad.run()

    def test_no_saved_login_means_the_401_is_reported(self):
        server = DigestServer()
        self.addCleanup(server.close)
        data, error = self.fetch(server, None)
        self.assertIsNone(data)
        self.assertIn("401", error)


if __name__ == "__main__":
    unittest.main()
