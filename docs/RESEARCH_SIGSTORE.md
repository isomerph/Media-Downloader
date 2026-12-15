# Research note: in-app signature check with `sigstore`

Decision (owner): use the `sigstore` Python package, not a bundled `cosign`.

## Why a library
- Pure Python, so it is one more pinned wheel on every platform. A bundled `cosign` would be a per-OS binary to download,
  hash, ship and update, and the app would run a subprocess on a file it just fetched.
- It is the Sigstore project's own client; the check is a function call with an exact identity and issuer.
- 20 new locked packages (pydantic, tuf, securesystemslib, rfc3161-client, rich, ...). `cryptography` and `urllib3` kept
  their pins. Installed size is about 30 MB more; it is imported only when an update is checked.

## What is checked
`SHA256SUMS` is signed by the release workflow (`cosign sign-blob`, keyless). The app fetches `SHA256SUMS` and
`SHA256SUMS.sigstore.json` (each at most 1 MB, GitHub hosts only), then requires the certificate identity to be exactly
`https://github.com/<repo>/.github/workflows/release.yml@refs/tags/<tag>` with the GitHub Actions issuer. Only then is the
hash for the downloaded file taken from `SHA256SUMS`, and the existing hash check on the download runs as before.
The bundled trust root is tried first (no network); on failure the trust root is refreshed once from Sigstore's TUF repository.

## Policy
- Releases from 0.1.3: signature required. Missing, unreadable or wrong means the update is refused.
- 0.1.2 and earlier: hash only, shown as unsigned. (0.1.2's bundle uses cosign 2's legacy layout, which `sigstore` cannot
  load: it has no transparency-log inclusion proof. Release workflow now pins cosign 3.)

## What could and could not be tested here
- Tested: parsing, the exact identity and issuer passed to the verifier, offline-then-online fallback, refusal paths,
  garbage and legacy-layout bundles against the real package, and the whole update check against a fake GitHub.
- Not tested: a real signature. The only real signature available (0.1.2) is the legacy layout, and rebuilding it into the
  new layout needs a transparency-log lookup. The first real proof is the 0.1.3 release: after it is published, check for an update
  from 0.1.2 and confirm the install prompt says the checksums carry a valid signature (see `docs/releasing.md`).
- Not tested: the frozen (PyInstaller) build with the sigstore data files.
