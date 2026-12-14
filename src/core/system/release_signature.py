"""Release signature check: SHA256SUMS is signed in CI (Sigstore, keyless); the app verifies that before trusting a hash.

The release workflow runs ``cosign sign-blob`` on SHA256SUMS and publishes ``SHA256SUMS.sigstore.json`` beside it. The
signing certificate names the workflow that ran, so the identity checked here is the exact workflow file of this
repository at the release tag. A stolen account cannot produce that certificate without running the workflow.

The ``sigstore`` package is imported only when a check runs (it is large and the app starts without it).
"""

from __future__ import annotations

import re
from collections.abc import Callable

# GitHub's OIDC issuer: the certificate must say the signature came from a GitHub Actions run.
ISSUER = "https://token.actions.githubusercontent.com"
WORKFLOW_PATH = ".github/workflows/release.yml"
# Releases from this version on carry a signature this app can read, so a missing one is an error, not an old
# release. 0.1.2 was signed with cosign 2's legacy bundle layout, which the verifier cannot load (it has no
# transparency-log inclusion proof), so 0.1.2 and earlier count as unsigned.
FIRST_SIGNED_RELEASE = (0, 1, 3)
SUMS_NAME = "SHA256SUMS"
BUNDLE_NAME = "SHA256SUMS.sigstore.json"
MAX_BYTES = 1024 * 1024

_LINE = re.compile(r"^([0-9a-fA-F]{64}) [ *]?(.+)$")


class SignatureError(Exception):
    """The signature is missing, malformed, or does not match the expected release workflow."""


def parse_sha256sums(text: str) -> dict[str, str]:
    """``{file name: lowercase hex digest}`` from sha256sum output. Lines that do not parse are ignored."""
    result: dict[str, str] = {}
    for line in text.splitlines():
        match = _LINE.match(line.strip())
        if match:
            result.setdefault(match.group(2).strip(), match.group(1).lower())
    return result


def expected_identity(repo: str, tag: str) -> str:
    """The certificate identity of the release workflow run for ``tag`` (exact, not a pattern)."""
    return f"https://github.com/{repo}/{WORKFLOW_PATH}@refs/tags/{tag}"


def requires_signature(version: tuple) -> bool:
    """True for releases that are expected to be signed. ``version`` is a ``parse_version`` tuple."""
    return tuple(version[: len(FIRST_SIGNED_RELEASE)]) >= FIRST_SIGNED_RELEASE


def verify_sums_signature(
    sums: bytes,
    bundle: bytes,
    repo: str,
    tag: str,
    verifier_factory: Callable[[bool], object] | None = None,
) -> str:
    """Raise SignatureError unless ``bundle`` is a valid Sigstore signature of ``sums`` by the release workflow.

    Returns the verified identity. The bundled trust root is tried first (no network); when that fails the
    trust root is refreshed from the Sigstore TUF repository and the check is repeated, so a key rotation since this
    build does not lock updates out. ``verifier_factory(offline)`` exists so tests can supply a fake verifier."""
    if not sums or len(sums) > MAX_BYTES or not bundle or len(bundle) > MAX_BYTES:
        raise SignatureError("the checksum file or its signature is empty or too large")
    identity = expected_identity(repo, tag)
    try:
        from sigstore.errors import Error as SigstoreError  # noqa: PLC0415
        from sigstore.models import Bundle  # noqa: PLC0415
        from sigstore.verify import Verifier, policy  # noqa: PLC0415
    except ImportError as error:
        raise SignatureError("the signature checker (sigstore) is not installed in this build") from error

    try:
        parsed = Bundle.from_json(bundle)
    except Exception as error:  # noqa: BLE001
        raise SignatureError("the signature file is not a valid Sigstore bundle") from error
    rule = policy.Identity(identity=identity, issuer=ISSUER)
    factory = verifier_factory or (lambda offline: Verifier.production(offline=offline))
    last: Exception | None = None
    for offline in (True, False):
        try:
            factory(offline).verify_artifact(sums, parsed, rule)  # type: ignore[attr-defined]
            return identity
        except SigstoreError as error:
            last = error
        except Exception as error:  # noqa: BLE001  (trust root could not be loaded or refreshed)
            last = error
    raise SignatureError(f"the signature does not match the release workflow ({type(last).__name__})") from last
