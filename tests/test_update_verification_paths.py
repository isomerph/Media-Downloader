"""Direct tests for the update checks around the download (E12): checksum sources, signatures, hosts, API errors."""

import io
import json
import unittest
import urllib.error
from unittest.mock import patch

import _testkit  # noqa: F401
from core.system import app_update as U
from core.system import release_signature as RS

OLD, NEW = (0, 1, 2), (0, 1, 3)  # before and from the first signed release
DIGEST = "ab" * 32
GH = "https://github.com/o/r/releases/download/v1/"


def assets(*names):
    return [{"name": n, "browser_download_url": GH + n} for n in names]


class Body(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def opener_returning(body: bytes):
    class Opener:
        def open(self, req, timeout=0):
            return Body(body)

    return Opener()


def opener_raising(error):
    class Opener:
        def open(self, req, timeout=0):
            raise error

    return Opener()


class ReleaseChecksumTests(unittest.TestCase):
    def fetch(self, mapping):
        return lambda url, proxy="": mapping[url.rsplit("/", 1)[1]]

    def check(self, names, mapping, version, **patches):
        with (
            patch.object(U, "_fetch_small", self.fetch(mapping)),
            patch.object(RS, "verify_sums_signature", patches.get("verify", lambda *a: None)),
            patch.object(U, "_fetch_checksum", patches.get("sidecar", lambda *a, **k: "side")),
        ):
            return U._release_checksum(assets(*names), "app.zip", "v1", "o/r", version)

    def test_a_signed_release_is_verified_and_the_signature_is_checked_first(self):
        calls = []
        sums = f"{DIGEST}  app.zip\n".encode()
        result = self.check(
            [RS.SUMS_NAME, RS.BUNDLE_NAME],
            {RS.SUMS_NAME: sums, RS.BUNDLE_NAME: b"bundle"},
            NEW,
            verify=lambda *a: calls.append(a),
        )
        self.assertEqual(result, (DIGEST, "verified"))
        self.assertEqual(calls[0][0], sums)

    def test_a_wrong_signature_stops_the_update(self):
        def bad(*a):
            raise RS.SignatureError("wrong")

        with self.assertRaises(RS.SignatureError):
            self.check([RS.SUMS_NAME, RS.BUNDLE_NAME], {RS.SUMS_NAME: b"x", RS.BUNDLE_NAME: b"b"}, NEW, verify=bad)

    def test_a_signed_era_release_without_a_signature_or_without_sums_is_refused(self):
        with self.assertRaises(RS.SignatureError):
            self.check([RS.SUMS_NAME], {RS.SUMS_NAME: f"{DIGEST}  app.zip".encode()}, NEW)
        with self.assertRaises(RS.SignatureError):
            self.check([], {}, NEW)

    def test_older_releases_fall_back_to_unsigned_sums_or_a_sidecar_or_nothing(self):
        sums = f"{DIGEST}  app.zip\n".encode()
        self.assertEqual(self.check([RS.SUMS_NAME], {RS.SUMS_NAME: sums}, OLD), (DIGEST, "unsigned"))
        self.assertEqual(self.check(["app.zip.sha256"], {}, OLD), ("side", "unsigned"))
        self.assertEqual(self.check([], {}, OLD), (None, "unsigned"))

    def test_assets_on_other_hosts_are_not_followed(self):
        bad = [{"name": RS.SUMS_NAME, "browser_download_url": "https://evil.example/SHA256SUMS"}]
        self.assertIsNone(U._asset_url(bad, RS.SUMS_NAME))
        self.assertIsNone(U._asset_url([{"name": "x"}, "junk"], "x"))
        self.assertFalse(U._is_trusted_release_host("http://github.com/x"))
        self.assertFalse(U._is_trusted_release_host("https://github.com.evil.example/x"))


class FetchTests(unittest.TestCase):
    def test_small_files_over_the_limit_are_refused(self):
        with patch.object(U._utils, "build_proxy_opener", return_value=opener_returning(b"x" * (RS.MAX_BYTES + 5))):
            with self.assertRaises(ValueError):
                U._fetch_small(GH + "SHA256SUMS")
        with patch.object(U._utils, "build_proxy_opener", return_value=opener_returning(b"ok")):
            self.assertEqual(U._fetch_small(GH + "SHA256SUMS"), b"ok")

    def sidecar(self, body=None, error=None):
        opener = opener_raising(error) if error else opener_returning(body)
        with patch.object(U._utils, "build_proxy_opener", return_value=opener):
            return U._fetch_checksum(GH + "app.zip.sha256", "app.zip")

    def test_the_digest_is_read_from_both_common_forms(self):
        self.assertEqual(self.sidecar(DIGEST.upper().encode()), DIGEST)
        self.assertEqual(self.sidecar(f"{DIGEST}  app.zip\n".encode()), DIGEST)

    def test_junk_or_empty_bodies_give_no_checksum(self):
        self.assertIsNone(self.sidecar(b"not a digest"))
        self.assertIsNone(self.sidecar(b"   "))

    def test_a_404_means_none_published_but_other_failures_are_raised(self):
        gone = urllib.error.HTTPError(GH, 404, "nf", {}, io.BytesIO())
        self.assertIsNone(self.sidecar(error=gone))
        for error in (
            urllib.error.HTTPError(GH, 500, "boom", {}, io.BytesIO()),
            urllib.error.URLError("down"),
            TimeoutError(),
        ):
            with self.assertRaises(type(error)):
                self.sidecar(error=error)


class CheckForUpdateTests(unittest.TestCase):
    def check(self, opener):
        with patch.object(U._utils, "build_proxy_opener", return_value=opener):
            return U.check_app_update("0.1.0", "stable", repo="o/r")

    def test_each_kind_of_failure_is_reported_not_raised(self):
        cases = [
            (urllib.error.HTTPError("u", 403, "rate limited", {}, io.BytesIO()), "HTTP 403"),
            (urllib.error.URLError("no route"), "no route"),
            (ValueError("bad"), "parse"),
            (RuntimeError("odd"), "Unexpected"),
        ]
        for error, text in cases:
            result = self.check(opener_raising(error))
            self.assertEqual(result["status"], "error", error)
            self.assertIn(text, result["error"], error)

    def test_a_reply_that_is_not_json_is_an_error(self):
        self.assertEqual(self.check(opener_returning(b"<html>"))["status"], "error")

    def test_an_empty_release_list_is_up_to_date(self):
        self.assertEqual(self.check(opener_returning(json.dumps([]).encode()))["status"], "up_to_date")


if __name__ == "__main__":
    unittest.main()
