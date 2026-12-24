# Threat model

Who and what the app trusts, and where it checks. Use this before changing anything that touches the network, files,
other programs or the local API: a change that moves a boundary needs a test in the security suite (ROADMAP task S6 covers the LAN side).
For reporting problems see `SECURITY.md`; for the API see `API.md`.

## What we protect

1. **Files outside the download folder.** A download, an archive, a playlist or a web page must not be able to create,
   overwrite or read files elsewhere.
2. **Saved secrets:** logins, cookies, the API token, pairing tokens.
3. **The computer and the local network.** The app must not be a way for a web page or a remote server to run code or
   to reach services inside the network.
4. **The queue and history.** They must not be lost or silently changed.

## Trust levels

| Who or what | Trust | Why and how it shows |
|---|---|---|
| The person at the desktop app | Trusted | They can pick any folder, set any setting, run post-download commands. The app only guards against mistakes (for example, it asks before leaving a folder that is not writable). |
| A local program with the main API token | Powerful, not unlimited | It can queue downloads and change settings, so it is limited per client (`api_limits`), cannot choose sensitive folders, and cannot read the token file of another user (owner-only permissions). |
| A paired phone or device | Restricted | Its own token, only the device scope (queue, status, history; no settings, no folders), lower limits, revocable, and no links that point inside the network. |
| A browser extension | Restricted | Talks to the app through the native-messaging host only, which accepts links and options but not settings. |
| A web page in the user's browser | Untrusted | Cannot reach the API: requests need a token, and the `Host` and `Origin` headers are checked, so DNS rebinding and cross-site requests fail. |
| A remote server and its replies | Untrusted | Redirects are re-checked (scheme, address class, the address the socket really reached), sizes are capped, and `Content-Disposition` names are cleaned. |
| Website metadata (titles, file names, playlist entries, subtitles) | Untrusted | Cleaned before becoming a file name or folder; length, reserved names, separators, control characters and trailing dots are handled. |
| Downloaded files and archives | Untrusted | Never run by the app. Archives are checked before extraction (paths, links, size, ratio, entry count) and extracted into a folder the app created. A scan hook can mark files. |
| yt-dlp, FFmpeg, 7-Zip, libtorrent | Separate trust boundaries | They parse hostile input. The app keeps them away from secrets where it can (passwords go by standard input, not the command line, for 7-Zip), runs them without a shell, and keeps their output out of the log unless asked. Their own bugs are reported upstream. |
| The update source (GitHub release) | Trusted after checks | The checksum comes from the same release as the file, so today a stolen release account could ship a bad build. Signed checksums (ROADMAP task R1) close this. |

## Boundaries and the checks that guard them

| Boundary | Check | Where |
|---|---|---|
| Network to app (API) | token, `Host` allow-list, `Origin` check, request size and rate limits, connection cap | `core/system/integration.py`, `core/net/api_limits.py` |
| Pairing | short-lived pairing code, device tokens stored hashed, revocation | `core/net/pairing.py` |
| App to internet | scheme and address policy, redirect re-check, peer address check after connecting | `core/net/netpolicy.py` |
| App to disk | name cleaning, claimed output names (no races), folder policy, owner-only secret files | `core/utils.py`, `core/downloads/direct_download.py`, `core/system/` |
| Archives to disk | path and link checks, size, ratio and count caps | `core/processing/archives.py` |
| App to other programs | no shell, argument lists, passwords by stdin where the tool allows | `core/processing/`, `core/utils.py` |

## Known gaps

These are open on purpose or not done yet; see `ROADMAP.md` for the owner and status.

- yt-dlp's own connections are not checked against internal addresses at connect time. Links from phones and the
  extension that point inside the network are refused when they are added (see `API.md`).
- RAR passwords are typed to `unrar` on its input (`-p` with no value, so it asks and reads the pipe), never put on the command line; this follows the RAR source and could not be run against a real `unrar` here, so check it once with a password-protected RAR on Windows. 7-Zip is used first when it is installed.
- Saved logins: Windows data protection (DPAPI) on Windows; the system keychain on macOS and Linux when one is available (`keyring` library; not run against a real keychain in CI); otherwise an owner-only file. Settings and Diagnostics say which. The torrent proxy password still uses the old file form on macOS and Linux. Backups and exports never contain logins.
- LAN pairing can use HTTPS with a self-signed certificate, but there is no way yet to trust it other than comparing
  the fingerprint by eye.
- The app checks the Sigstore signature on `SHA256SUMS` (exact release workflow and tag, GitHub Actions issuer) before it
  believes a hash, for releases from 0.1.3 on. Releases up to 0.1.2 have no readable signature and are checked by hash only.
  The bundled Sigstore trust root is tried first, then a refresh from Sigstore's TUF repository.
- A full-scope API client can choose any folder that is not a sensitive system location (on purpose: people sort
  downloads into their own folders). A paired device cannot choose folders.
