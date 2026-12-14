# Security policy

## Reporting a vulnerability

Please **do not open a public issue** for a security problem.

Report it privately through GitHub: open the **Security** tab of this repository and choose
**Report a vulnerability** (private vulnerability reporting). Include:

- what you found and where (file, setting or feature),
- the steps to reproduce it, and the app version (the release you downloaded, or the commit if you run from source),
- what an attacker could do with it.

You can expect an acknowledgement within 7 days and a status update within 30 days. A fix is released as soon as
it is ready; you are credited in the release notes unless you prefer not to be.

## Supported versions

Only the latest release receives security fixes. The app is pre-1.0, so update to the newest version before reporting.

## What counts

In scope: anything that lets a web page, a downloaded file, a remote server, a playlist or another local user
run code, read or write files outside the download folder, read saved logins or cookies, or reach the local API
without the pairing token. Also in scope: unsafe handling of URLs, archive extraction, file names, or the
browser-extension messages.

Out of scope: problems in yt-dlp, FFmpeg or other tools the app uses (report those upstream, but tell us if the app
makes them worse), attacks that need an already-compromised machine, and missing hardening with no demonstrated impact.

## How the app protects you (for reviewers)

- The local API and browser-extension host listen on the loopback address only and require a pairing token. Network
  access for phones is off by default; when switched on it is plain HTTP unless "Encrypt the connection (HTTPS)" is
  on (a certificate made on this computer; compare its fingerprint on the phone).
- Saved passwords use Windows DPAPI on Windows. On macOS and Linux they are base64 in an owner-only file, so treat
  that file as sensitive.
- Downloads from the internet are not run. Archive extraction rejects paths that escape the target folder and links, and stops at the free-space limit.
  7-Zip passwords are typed to the program, not passed on its command line; `unrar` still takes `-p<password>`.
- Release builds are produced by GitHub Actions from the tagged source; check the `SHA256SUMS` file on each release. From 0.1.2 the file is also signed (Sigstore, keyless); `docs/INSTALL.md` shows how to verify the signature. From 0.1.3 the app verifies that signature itself and refuses an update whose signature is missing or wrong.
