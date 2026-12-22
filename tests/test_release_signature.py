"""Signed releases: the SHA256SUMS signature is checked before a hash from it is believed."""

import hashlib
import io
import json
import unittest
from unittest import mock

import _testkit  # noqa: F401
from core.system import app_update
from core.system import release_signature as rs

REPO = "isomerph/Media-Downloader"
import platform as _pf

ASSET = (
    f"MediaDownloaderUltra-v0.1.6-{ {'Windows': 'windows', 'Darwin': 'darwin'}.get(_pf.system(), 'linux') }-x86_64.zip"
)
DIGEST = hashlib.sha256(b"package").hexdigest()
SUMS = f"{DIGEST}  {ASSET}\n{'0' * 64}  other.zip\n".encode()


class FakeVerifier:
    """Stands in for sigstore's Verifier: records the policy and accepts or raises as told."""

    def __init__(self, fail_offline=False, fail_online=False):
        self.fail_offline, self.fail_online, self.calls, self.rule = fail_offline, fail_online, [], None

    def factory(self, offline):
        outer = self

        class V:
            def verify_artifact(self, data, bundle, rule):
                outer.calls.append(offline)
                outer.rule = rule
                if (offline and outer.fail_offline) or (not offline and outer.fail_online):
                    raise RuntimeError("no match")

        return V()


class ParseTests(unittest.TestCase):
    def test_sha256sums_lines(self):
        parsed = rs.parse_sha256sums(f"{DIGEST.upper()} *{ASSET}\nnot a line\n{'1' * 64}  b.zip\n{'2' * 64}  b.zip")
        self.assertEqual(parsed[ASSET], DIGEST)
        self.assertEqual(parsed["b.zip"], "1" * 64)  # the first entry for a name wins
        self.assertEqual(len(parsed), 2)

    def test_identity_is_the_exact_workflow_at_the_tag(self):
        self.assertEqual(
            rs.expected_identity(REPO, "v0.1.3"),
            "https://github.com/isomerph/Media-Downloader/.github/workflows/release.yml@refs/tags/v0.1.3",
        )

    def test_which_releases_must_be_signed(self):
        self.assertFalse(rs.requires_signature(app_update.parse_version("v0.1.2")))
        self.assertTrue(rs.requires_signature(app_update.parse_version("v0.1.3")))
        self.assertTrue(rs.requires_signature(app_update.parse_version("v1.0.0")))


@mock.patch("sigstore.models.Bundle.from_json", return_value=object())
class VerifyTests(unittest.TestCase):
    def test_accepts_when_the_verifier_does_and_checks_identity_and_issuer(self, _):
        fake = FakeVerifier()
        with mock.patch("sigstore.verify.policy.Identity") as identity_rule:
            identity = rs.verify_sums_signature(SUMS, b"{}", REPO, "v0.1.3", fake.factory)
        self.assertEqual(identity, rs.expected_identity(REPO, "v0.1.3"))
        identity_rule.assert_called_once_with(
            identity="https://github.com/isomerph/Media-Downloader/.github/workflows/release.yml@refs/tags/v0.1.3",
            issuer="https://token.actions.githubusercontent.com",
        )
        self.assertIs(fake.rule, identity_rule.return_value)
        self.assertEqual(fake.calls, [True])  # the bundled trust root was enough: no network

    def test_refreshes_the_trust_root_when_the_bundled_one_fails(self, _):
        fake = FakeVerifier(fail_offline=True)
        rs.verify_sums_signature(SUMS, b"{}", REPO, "v0.1.3", fake.factory)
        self.assertEqual(fake.calls, [True, False])

    def test_refuses_when_both_fail(self, _):
        fake = FakeVerifier(fail_offline=True, fail_online=True)
        with self.assertRaises(rs.SignatureError):
            rs.verify_sums_signature(SUMS, b"{}", REPO, "v0.1.3", fake.factory)

    def test_refuses_empty_and_oversized_inputs(self, _):
        for sums, bundle in ((b"", b"{}"), (SUMS, b""), (SUMS, b"x" * (rs.MAX_BYTES + 1))):
            with self.assertRaises(rs.SignatureError):
                rs.verify_sums_signature(sums, bundle, REPO, "v0.1.3", FakeVerifier().factory)


class RealPackageTests(unittest.TestCase):
    """The real sigstore package, no fakes: things that must be refused whatever the network does."""

    def test_garbage_and_legacy_layout_are_not_bundles(self):
        legacy = json.dumps({"base64Signature": "AA==", "cert": "AA==", "rekorBundle": {}}).encode()
        for bundle in (b"not json", b"{}", legacy):
            with self.assertRaises(rs.SignatureError):
                rs.verify_sums_signature(SUMS, bundle, REPO, "v0.1.3")


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class UpdateCheckTests(unittest.TestCase):
    """check_app_update against a fake GitHub: what it does with signed, unsigned and tampered releases."""

    def release(self, tag, files):
        base = "https://github.com/isomerph/Media-Downloader/releases/download/" + tag + "/"
        names = [ASSET, *files]
        return {
            "tag_name": tag,
            "prerelease": False,
            "body": "",
            "html_url": "u",
            "assets": [{"name": n, "browser_download_url": base + n} for n in names],
        }

    def check(self, release, served, verifier=None):
        class Opener:
            def open(self, req, timeout=0):
                url = req.full_url
                if url.endswith("/releases"):
                    return FakeResponse(json.dumps([release]).encode())
                name = url.rsplit("/", 1)[1]
                return FakeResponse(served[name])

        patches = [mock.patch.object(app_update._utils, "build_proxy_opener", lambda proxy: Opener())]
        if verifier is not None:
            patches += [
                mock.patch("sigstore.models.Bundle.from_json", return_value=object()),
                mock.patch(
                    "sigstore.verify.Verifier.production", side_effect=lambda offline: verifier.factory(offline)
                ),
            ]
        with _stack(patches):
            return app_update.check_app_update("0.1.2", "Stable", repo=REPO)

    def test_signed_release_gives_the_hash_from_the_signed_file(self):
        result = self.check(
            self.release("v0.1.3", ["SHA256SUMS", "SHA256SUMS.sigstore.json"]),
            {"SHA256SUMS": SUMS, "SHA256SUMS.sigstore.json": b"{}"},
            FakeVerifier(),
        )
        self.assertEqual(result["status"], "update_available", result)
        self.assertEqual(result["release"]["expected_sha256"], DIGEST)
        self.assertEqual(result["release"]["signature"], "verified")

    def test_a_bad_signature_means_nothing_is_offered(self):
        result = self.check(
            self.release("v0.1.3", ["SHA256SUMS", "SHA256SUMS.sigstore.json"]),
            {"SHA256SUMS": SUMS, "SHA256SUMS.sigstore.json": b"{}"},
            FakeVerifier(fail_offline=True, fail_online=True),
        )
        self.assertEqual(result["status"], "error")
        self.assertIn("not installed", result["error"])
        self.assertNotIn("release", result)

    def test_a_release_that_should_be_signed_but_has_no_signature_is_refused(self):
        result = self.check(self.release("v0.1.3", ["SHA256SUMS"]), {"SHA256SUMS": SUMS})
        self.assertEqual(result["status"], "error")
        self.assertIn("no signature", result["error"])

    def test_a_release_with_only_a_sidecar_is_refused_once_signing_is_required(self):
        result = self.check(self.release("v0.1.3", [f"{ASSET}.sha256"]), {f"{ASSET}.sha256": DIGEST.encode()})
        self.assertEqual(result["status"], "error")

    def test_the_release_that_pre_dates_readable_signatures_still_works_unsigned(self):
        legacy_bundle = self.release("v0.1.2", ["SHA256SUMS", "SHA256SUMS.sigstore.json"])
        with mock.patch.object(app_update, "parse_version", wraps=app_update.parse_version):
            result = self.check_old(legacy_bundle, {"SHA256SUMS": SUMS, "SHA256SUMS.sigstore.json": b"legacy"})
        self.assertEqual(result["status"], "update_available", result)
        self.assertEqual(result["release"]["signature"], "unsigned")
        self.assertEqual(result["release"]["expected_sha256"], DIGEST)

    def check_old(self, release, served):
        class Opener:
            def open(self, req, timeout=0):
                url = req.full_url
                if url.endswith("/releases"):
                    return FakeResponse(json.dumps([release]).encode())
                return FakeResponse(served[url.rsplit("/", 1)[1]])

        with mock.patch.object(app_update._utils, "build_proxy_opener", lambda proxy: Opener()):
            return app_update.check_app_update("0.1.1", "Stable", repo=REPO)

    def test_a_missing_entry_for_the_asset_is_an_error(self):
        sums = f"{'0' * 64}  other.zip\n".encode()
        result = self.check_old(self.release("v0.1.2", ["SHA256SUMS"]), {"SHA256SUMS": sums})
        self.assertEqual(result["status"], "error")


class _stack:
    def __init__(self, patches):
        self.patches = patches

    def __enter__(self):
        for p in self.patches:
            p.start()

    def __exit__(self, *args):
        for p in reversed(self.patches):
            p.stop()


if __name__ == "__main__":
    unittest.main()
