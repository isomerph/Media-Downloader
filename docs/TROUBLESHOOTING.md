# Troubleshooting

Each entry gives the symptom, the likely cause, what to do, and what to include in a bug report. Menu names are those
shown in the app. Before reporting a problem, use **File > Export diagnostic bundle** (a redacted zip: versions,
settings without credentials, a queue summary without links or titles, and the log files with web addresses and user-folder
names removed; video titles can still appear in log lines, so skim it before sharing). The **Diagnostics Center**
(Settings navigation, "Open Diagnostics Center...") checks internet, DNS, proxy, cookies and extractors and gives repair hints.

## A download stays at 0% or "waiting"
- **Likely cause:** other downloads hold the slots (the queue starts a limited number at a time), a per-site delay is set, or the site is slow to answer.
- **Do:** open the queue and look for items that are running; check the limits in Settings; run the Diagnostics Center for internet, DNS and proxy.
- **Report:** the diagnostic bundle, the site (not the full link if it is private), and whether other sites work.

## "Site Not Found" for a link that looks right
- **Likely cause:** the address has a typing mistake, or the computer cannot look up names (DNS, VPN, proxy). The app shows "No site was found at this address. Check the link for a typing mistake. If other sites do not open either, check your internet connection."
- **Do:** compare the link with the one in your browser; open another site; run the Diagnostics Center.
- **Report:** whether the same link opens in a browser.

## HTTP 403 or 429 from a site
- **Likely cause:** 403: the site wants a login, a region, or refuses automated requests. 429: too many requests; the error banner suggests waiting a few minutes, and the direct downloader lowers its own connection count when a host complains.
- **Do:** wait and retry; use cookies from your browser for sites that need a login; lower the number of parallel downloads.
- **Report:** the error category shown in History, the site, and whether it works in the browser.

## A direct download restarts from zero instead of resuming
- **Likely cause:** the file on the server changed (the app checks the file's validator and refuses to splice two versions together), the server does not support ranges, or the `.part` / `.mdu` files were removed (for example by a cleanup).
- **Do:** let it restart; do not delete `.part` and `.mdu` files of a download you want to resume.
- **Report:** the diagnostic bundle and the site.

## FFmpeg (or FFprobe) not found
- **Likely cause:** FFmpeg is not bundled; the app needs FFmpeg and FFprobe installed (see [INSTALL.md](INSTALL.md)).
- **Do:** install them for your system (the commands for Linux and macOS are in INSTALL.md) and restart the app; the Diagnostics Center shows what it found.
- **Report:** the output of `ffmpeg -version` and the Diagnostics Center result.

## The update check fails, or the update prompt mentions a signature
- **Likely cause:** no connection to GitHub, or the release signature could not be checked. Releases from 0.1.3 on are signed; older ones are shown as unsigned ([releasing.md](releasing.md), [RESEARCH_SIGSTORE.md](RESEARCH_SIGSTORE.md)).
- **Do:** retry later; if the app says the signature is invalid, do not install; download the release by hand and check it as described in [INSTALL.md](INSTALL.md).
- **Report:** the exact text of the prompt and the version you run.

## The browser extension cannot reach the app
- **Likely cause:** the app is closed, or the native host is not set up for this browser.
- **Do:** follow [BROWSER_EXTENSION.md](BROWSER_EXTENSION.md); to queue links while the app is closed, turn on "Start Media Downloader in the background when the browser extension sends a link" in Settings. A background copy stays running until you close it (process `MediaDownloaderUltra.exe`), so close it before opening the app window.
- **Report:** the browser and version, and what the extension popup says.

## A phone cannot pair or the server refuses requests
- **Likely cause:** wrong token, a host name that is not allowed, or a certificate warning on a self-signed address. See [API.md](API.md) for pairing, read-only devices and revoking.
- **Do:** check the address and token; revoke and pair again.
- **Report:** the status code the client shows (never the token).

## The Docker server will not start
- **Likely cause:** `MDU_API_TOKEN` is a sample placeholder (for example one that contains "change-me") or shorter than 16 characters; the server refuses to start and prints why.
- **Do:** set a long random value (for example `openssl rand -hex 24`) or leave it empty to let the server create one in `/config`. Short or guessable tokens print a warning.
- **Report:** the first lines the container prints (without the token).

## Windows SmartScreen warns on first start
- **Likely cause:** the program file is not signed with a publisher certificate yet (code signing is on the [roadmap](../ROADMAP.md), item Q18). The release checksums are signed instead.
- **Do:** check the checksum as described in [INSTALL.md](INSTALL.md), then choose "More info" and "Run anyway".

## Antivirus removes or blocks a file
- **Likely cause:** packaged Python programs are sometimes flagged by heuristics.
- **Do:** check the release checksum; add an exception for the app folder only if the checksum matches. Report false positives to the antivirus vendor.
- **Report:** the antivirus name and the exact detection name.
