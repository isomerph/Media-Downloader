<div align="center">

# 📜 Changelog

### Media Downloader Ultra

*Every notable change, in one place.*

![Status](https://img.shields.io/badge/status-unreleased-orange)
![Format](https://img.shields.io/badge/format-Keep%20a%20Changelog-blue)
![Versioning](https://img.shields.io/badge/versioning-calendar--style-informational)

[**Unreleased**](#unreleased) · [**Highlights**](#-highlights) · [**Added**](#-added) · [**Fixed**](#-fixed) · [**Changed**](#-changed) · [**Security**](#-security) · [**0.1.0**](#010--yyyy-mm-dd)

</div>

---

All notable changes to Media Downloader Ultra are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html)
loosely: practical releases use date-based versions in the pattern
`YYYY.MM.DD` for yt-dlp and calendar-style for the app.

> **How to release:** the `[Unreleased]` section collects changes since the
> last tagged release. When you tag a release, cut the section into a new
> dated entry and start a fresh `[Unreleased]` above it.

**Legend** &nbsp; ✨ new &nbsp;·&nbsp; 🛠️ fixed &nbsp;·&nbsp; 🔄 changed &nbsp;·&nbsp; 🔒 security &nbsp;·&nbsp; 🧹 removed

---

## Unreleased

- **Docs:** `ROADMAP.md` is now the only planning document (open items, research notes, working agreement, per-platform last-verified table, and the verified audit follow-ups in section R); `docs/ROADMAP_BACKLOG.md`, `docs/RESEARCH_REMAINING.md` and `docs/DEVELOPMENT_HANDOFF.md` were folded into it and removed. `Changelog.md` stays the history file.
- **Server token safety:** `serve` refuses a placeholder token (such as the one the sample compose file used to carry), warns about short or guessable tokens, and the sample compose file now leaves the token empty so a random one is made.
- **Queue restore report:** after resuming a saved queue the app lists every entry it could not bring back (private, no link, damaged, already finished) and warns about restored items whose folder is missing; the same lines go to the log in headless mode.
- **Silent failures counted:** every broad "ignore this error" handler now records the failure (`core/system/suppressed.py`); the diagnostic bundle has `suppressed_errors.txt`. A test fails on a new silent broad handler.
- **Engine metrics:** the support bundle has `engine_metrics.txt` (per host: downloads, bytes, retries, rate-limit answers, connection-cap changes, restarts, tail splits, failures, peak connections; host names only).
- **Scripting:** `main.py --ctl <command>` controls a running app or server over the Local API with a stable JSON envelope, exit statuses and a `wait` command (see `docs/USAGE.md`).
- **Site grabber projects:** the grabber can save a scan as a project (address, scan settings, links found) in the app database, restore it without any network, and update it on rescan, telling how many links are new or gone. Crawls can read up to 4 pages at once (request starts still spaced by the delay), and a redirect that leaves the start site (or folder, when "stay under this folder" is on) is refused. Sign-in details are never stored in a project. The dialog has a pages-at-once control, a Rerun button and a sign-in prompt for pages that answer 401; projects are also available through the Local API, MCP tools and `--ctl`.
- **Download engine:** against a server that limits simultaneous connections, a long download no longer drops to a single connection after a few seconds (refusals that came right after the app's own connections closed were mistaken for a lower limit); in the benchmark 7.4 to about 11 MiB/s.
- **Saved logins in the system keychain (macOS and Linux):** passwords go to the macOS Keychain or the Linux Secret Service (new dependency `keyring`, not used on Windows, which keeps DPAPI). Existing saved passwords are moved once, entry by entry, each read back and compared before the file is changed; if the keychain is missing, locked or fails, the owner-only file is kept and nothing is lost. Settings (Logins) and Diagnostics show where passwords are kept. Backups never contain logins. Not yet run against a real keychain (see R10).
- **Stale partial files:** the storage dialog now offers a _stale folder, the Recycle Bin / Trash, or delete for good (own code: Windows Recycle Bin API, macOS `~/.Trash`, Linux freedesktop Trash with restore records; a file the system refuses is kept and reported). The automatic cleanup in Settings has the same folder-or-bin choice (never deletes for good) and an optional once-a-day check while the app is open (off by default). Leftover `.info.json`/`.description` files were already covered. The Windows Recycle Bin call is not run in tests (owner check on Windows listed in the roadmap).
- **Error codes:** `docs/ERROR_CODES.md` lists every error category with its retry rule and the Settings switch behind it (made from `error_code_table()` by `tools/make_error_codes.py`, kept current by a test). Writing it found a bug: a name that does not resolve ("Site Not Found") was marked retryable but no switch allowed the retry, so it was never retried even with "Retry network errors" on; it now follows that switch.
- **Test hygiene:** a warning budget of zero: any Qt message nobody silenced on purpose, and any exception that escapes a Qt slot or a thread (the sign of a widget used after it was deleted), fails the test file that printed it (`tests/test_warning_budget.py`); Python warnings were already errors on Linux and Windows. A full coverage run measured 70% (floor raised from 62 to 68); new direct tests for queue restore paths and update checksum, signature and API-error paths. Dead code from a one-off vulture run was removed (six unused constants, one unused parameter and helpers).
- **Engineering:** ruff rules B904 (exception chaining), B905 (`zip` strictness), B007 and B008 are on and the code is fixed for them; mypy reports unused `type: ignore` comments (and the ten unused ones are gone); the eight re-export modules have an explicit `__all__` instead of a file-wide F401 switch-off (`tests/test_facade_surface.py`); `tests/quarantine.json` + `tests/quarantine.py` give flaky tests an owner, reason and expiry, still run, and are reported on every run (`tests/test_quarantine_policy.py`). Settings round-trip tests cover every quality preset, a stale preset name and every key the options panel saves. The Linux and Windows jobs were already blocking.
- **Narrow windows:** Settings no longer gets cut off at the right below 760 px wide; its category list moves above the page.
- **Cloud upload:** a finished download shows "Done · Uploading to cloud… / Uploaded / Upload failed" in the queue and each step in its timeline; a folder per site can be set in Settings → Automation (`example.com = Videos` adds `/Videos` to the destination for that site and its sub-domains; never exported).
- **Local API usability:** Settings has **New API token…** (confirmation, the old token stops working at once, paired phones unaffected) and `integration.py rotate-token` for a headless setup; `docs/openapi.json` (OpenAPI 3.0, made from the route table by `tools/make_openapi.py`, kept current by a test); `docs/API.md` has request examples (curl, PowerShell, Python, Node.js) and notes for HTTPS and a reverse proxy (the nginx sketch has not been run against the app).
- **Download engine, 429 scenario:** 12 more benchmark runs show no spread any more (9.0 MiB/s on every 64 MiB run, 11.3 on every 128 MiB run; ideal about 16, the rest is the server's `Retry-After` waits).
- **Subtitles only / thumbnail only:** Advanced options → Metadata has **What to download** (the media file, subtitles only, thumbnail only). The last two never fetch the media (yt-dlp `skip_download`), drop every step that needs it (format, merge, embed, SponsorBlock, clip) and save only the subtitles in the chosen languages and format (automatic captions as set) or the cover image, for one link or a whole playlist. The queue and history list the files saved (history format "Subtitles" or "Thumbnail"); a job that saved nothing fails with a plain reason instead of showing Done. Tests: `tests/test_download_scope.py` (runs yt-dlp itself on in-memory pages).
- **Audio language, several audio tracks, 8K, HDR names:** the Audio tab has **Audio language** (`en` picks that language; `en, de` keeps one track per language in the same file, each tagged with its language, which turns on the metadata step it needs). A video that does not list the language downloads with its normal audio, so nothing fails. Works with the quality list and audio-only downloads, not with the quality presets or a custom selector. The preferred-quality list now includes 4320p (8K), named "8K" next to the resolution, and the format lists name the dynamic range the site reports (HDR10, HDR10+, HLG, Dolby Vision). Tests: `tests/test_audio_languages.py` (fixture format lists and a real ffmpeg merge).
- **Proxy policy per site:** Advanced options → Network has **Proxy policy** (Automatic, Direct only, Proxy required, Direct then proxy, Proxy then direct) and **Proxy rules per site** (`example.com = required`, `video.example.org = prefer_proxy via http://p1:8080, socks5://p2:1080`, `lan.local = direct`; the most specific site wins, subdomains are covered). "Proxy required" never connects directly: not when the proxy is down, not on a retry, not on resume, and a download with no proxy to use refuses to start. The chosen route and the reason appear in the item's timeline and log (proxy passwords masked). A route change over a partly downloaded yt-dlp file starts that file again instead of mixing sources; the direct engine keeps checking the server's validators. Rules are never exported (they can hold proxy passwords). Torrents are not covered. Tests: `tests/test_proxy_policy.py`.
- **Roadmap tasks finished (retired IDs, never reused):** F34 subtitle-only and thumbnail-only downloads, C8, E3, E6, E10, E13, E15, E17; P2 engine tuning experiments; A3 API usability; C6 partial-file cleanup extras; S4 keychain for saved logins; S1 Docker token safety; C1 durable resume, C2 state hardening, C3 fault-injection tests, C4 queue restore report, C5 silent-exception audit; P1 benchmark suite, P3 engine metrics, P6 SQL history measured and closed; U2 design foundations; F1 site grabber crawl and rendered pages, F17 dependency wizard, F18 to F32 (CLI `--json`, retry with a new link, torrent scan state, activity timeline, speed graph, pairing management, RSS feeds, post-processing pool, login preflight, folders by file type, duplicate dialog, bandwidth presets, queue export and import, queue filters, one-link quick download); A1 API hardening, A4 MCP parity, A6 `--ctl`; R8 SBOM; E1 mypy at zero, E2 `ruff format --check`, E4 pinned tools and strict runner; D1 single roadmap, D2 troubleshooting and dependency policy, D3 docs checked by tests. Evidence is in the test files named in the entries above.
- **Docs:** `ROADMAP.md` is reorganised: every task has a permanent ID (S security, C correctness, P performance, U UI, F features, A API, R release, E engineering, D docs, B bugs) that is never reused, open tasks share one layout, finished ones are in a Done register, and `tests/test_roadmap_ids.py` keeps the IDs unique.
- **RAR passwords** are typed to `unrar` instead of being put on its command line, so other users on the computer cannot read them in the process list.
- **Node.js** (version 20 or newer) is used as yt-dlp's JavaScript runtime when Deno is missing; the Diagnostics list and the setup wizard know about it.
- **Diagnostics Center** shows the download engine counters per host and the hidden-error counts.
- **MCP:** new tools `wait_for_download`, `explain_download`, `download_activity`, `get_stats`, `show_window` and the grabber project tools; a contract test covers every tool, and a missing app or token gives a clear tool error.
- **Engineering hardening:** Ruff and mypy are pinned in the `dev` group and CI runs the locked versions; `pyftpdlib` (tests only) moved to `dev` and the unused `pyflakes` was removed from the runtime dependencies; `tests/run_suite.py` counts a first failure as a failure even if the retry passes; `AGENTS.md` added; the long-term items are in `ROADMAP.md` section S.
- **Tests:** every test file must run under `unittest` (what CI uses); `tests/test_suite_contract.py` fails on a file that needs pytest or would collect zero tests. `test_engine_metrics.py` was pytest-only and broke the CI test jobs; it is now a `unittest` file.
- **Docs checks:** tests now fail on a broken link or anchor in the docs and when the route table in `docs/API.md` and the service disagree.
- **Cloud upload:** the Test button now contacts the remote (`rclone lsd`, 20 s limit) and the page stays usable while it runs; choosing "Move" asks for confirmation first.
- **Cleanup:** the partial-files dialog shows how much space can be recovered.
- **Docs:** troubleshooting guide and dependency policy.
- **CI:** the code-quality job now also checks formatting (`ruff format --check`) and fails on any mypy error (no baseline file); the Linux test job is blocking like Windows (macOS stays informational).
- **Rounder look:** the icon set is now Material Symbols Rounded, the collapsed navigation rail highlights with a circle (not an oval), its toggle is a side-panel icon (open or close) lined up with the icons below it, toast frames, the segment map and the torrent piece bar have rounded ends. A link whose site does not exist (a typing mistake such as `nvngx.nvng`) is reported as "Site Not Found" with a hint to check the link, not as a network problem.
- **Releases:** the release is titled "Media Downloader Ultra v0.x.y" (also when it was published on the website, where GitHub otherwise uses the last commit message), and the files carry the version: `MediaDownloaderUltra-v0.1.7-windows.zip`, `-windows-portable.zip`, `-linux-x86_64.tar.gz`, `-macos-arm64.zip` and `-sbom.cdx.json`. The in-app updater picks the regular Windows package over the portable one.
- **CI:** every check now runs only when a change is pushed to `unstable` (no duplicate runs for pull requests, none on `main`, none on a schedule), and a release no longer repeats the tests before building. The dependency audit ignores CVE-2026-137940 (Pillow `ImageMath`, no fixed release yet, not used by the app).
- **Slow last part:** when one connection is slow near the end of a download, idle connections now share what is left of it instead of waiting for it (24.6 -> 35.6 MiB/s in the slow-first-part benchmark with 16 connections).
- **Servers that limit connections:** when a server answers 429 or 503 to a burst of connections, the download now settles at the number the server accepted instead of dropping to one connection, ignores a lone refusal, and tries one more connection after a quiet spell. The per-server cap halves once per burst, not once per refusal. A new benchmark (`benchmarks/benchmark_matrix.py`, see `docs/BENCHMARKS.md`) compares this app with curl and aria2c under six server behaviours with checksum checks.
- **Safer resume:** a resumable download flushes the partial file to the disk before it saves its progress, and saves that progress atomically, so a crash or power cut cannot leave a record of bytes that were never written. Ranged requests now carry `If-Range` (strong ETag, else Last-Modified) and each reply's Content-Range (start, end and total size) is checked; if the file changed on the server the old bytes are discarded and the download starts again instead of mixing two versions. A file with no validator at all gets its last 64 KiB compared before resuming. The progress file is versioned, size-limited, strictly checked, and no longer keeps the link's query string or login.
- **Downloads:** when a connection drops after it has already delivered data, the next one opens at once and does not use up a retry. On a server that drops connections at random, a test download went from 7.8 to 33.5 MiB/s.
- **Speed:** update and dependency checks no longer wait behind a big batch of link checks.
- **Cleanup:** the partial-file cleanup can also list leftover `.info.json`, `.description` and `.annotations.xml` files whose video is gone (off unless ticked).
- **Navigation:** the collapse button is now a three-dot icon instead of a small arrow.
- **Cloud upload:** Settings > Automation can send each finished file to a cloud service through rclone (copy or move), using the accounts you set up with `rclone config`. Off by default. The setup wizard can install rclone.

## 0.1.6 — 2026-12-20

- **Colour presets:** Warm Stone + Orange now uses a real orange on warmer, richer surfaces, and Obsidian, Graphite and Midnight have more saturated accents and surfaces with more colour. Material 3 Expressive is unchanged; contrast tests still pass for every preset.
- **Settings:** a note at the top says they are defaults for new downloads, and where to change one download only.
- **Helper tools wizard:** on first run (and from Help > Set up helper tools...) the app lists missing ffmpeg, aria2c and Deno, tells you to add them to PATH, and can install all or only the ones you tick (winget on Windows) and add them to your user PATH.
- **Stale partial files:** new Settings option to clean them up automatically (default stays manual), with an age choice. Files are moved to `_stale`, not deleted.
- **Add page:** each result has a tick box and "Download selected (N)" downloads only the ticked ones.
- **Details pane:** now has Overview, Activity and Files tabs.
- **Navigation:** the selected-item highlight no longer shows a rectangular shadow in compact density.
- **Settings:** "Reset this group" now also works on Appearance, Automation, Notifications and General, and eight more advanced controls have a "?" help button. The History, Torrents and queue toolbars use the same "More" button.
- **Site grabber:** can now follow links one or two pages deep (page limit, stays on the site, optional "stay below this folder", follows robots.txt by default) and says how many pages it read. "Run the page's scripts" reads pages that build their links with JavaScript, using the Edge or Chrome you already have (nothing to download).
- **History:** measured at 20,000 rows (save about 95 ms, load about 50 ms); it was already SQLite, so no change.

## 0.1.5 — 2026-12-18

- **Add and quick download:** each checked link card has a *Download this* button that queues only that link and leaves the rest of the batch on the page. An unusable folder or an invalid clip range shows a banner on the page instead of a pop-up.
- **Details pane:** Downloads has a *Details* button that shows the selected download's details beside the list on wide windows (under it on narrow ones); hidden by default.
- **Safer exports:** exports and reports (link list, playlist set-up, history CSV, media reports) are written to a temporary file first, so a failed export never leaves a half-written file.
- **Partial files:** the storage cleanup can limit itself to files not touched for 1, 7 or 30 days, and moves them into a `_stale` folder instead of deleting (on by default).
- **Look:** the hover tint on buttons follows the rounded shape instead of showing a rectangle behind it, and the File and Help menu highlights sit inside the menu bar.
- **Release tooling:** `tools/binary_inventory.py` records and checks the version, SHA-256, source and licence of the bundled FFmpeg, FFprobe, aria2c and Deno.

### Changed
- Add page: an unusable folder or an invalid clip range now shows a banner on the page instead of a pop-up.
- Downloads page: a "Details" button shows the selected download's details in a side pane on wide windows (hidden by default).

### Fixed
- Torrents page: at larger text sizes the status line forced the page wider than a narrow window; it now wraps.
- Colour, Windows and Wallpaper accent sources did nothing in the built app (the colour-scheme modules were not bundled). They are now included, and a load failure is shown in the dialog instead of being ignored.

- **Search from the command palette (Ctrl+K).** Typing two or more characters also finds matching downloads in the queue and in History and takes you to them.
- **Add page.** A strip shows how many downloads are running and waiting, with a link to Downloads; the page title now lives in the top bar only.

- **New Feeds page.** RSS feeds have their own place in the sidebar (Ctrl+7) instead of a dialog inside Torrents; the Torrents toolbar button still opens the same list.
- **Page names.** The sidebar now says Add (was Download) and Downloads (was Queue). Shortcuts and routes are unchanged.
- **Docs.** `docs/UI_AUDIT.md` and `docs/DESIGN_SYSTEM.md` describe the current interface and the redesign plan; two more inline styles moved into the theme.

## 0.1.4 — 2026-12-17

- **Command line:** `--json` now works for downloads (one JSON document with every result, exit code and failure count on stdout) and for `--dry-run`.
- **Plain file downloads:** new option *Sort plain file downloads into Archives, Documents, Installers, Images...* (Advanced options → Files).
- **Queue:** *Retry with... → A new link...* for a failed download whose signed link expired; a *Preset* box in Queue settings (Full speed, Balanced, Quiet, Metered connection) sets parallel downloads and speed limit together.

- **Docs:** new [Run from source](docs/RUN_FROM_SOURCE.md) guide (git, uv, FFmpeg, Linux system libraries, troubleshooting); README, install, usage, development and systemd pages refreshed.
- **Server dependencies:** `requirements-server.txt` is gone. The headless server's packages are now the `server` group in `pyproject.toml`, locked in `uv.lock`; the Dockerfile, CI paths, Dependabot and the systemd guide use `uv sync --only-group server`.

- **Queue:** the combined speed graph is hidden until you press the new **Speed graph** button, and it is no longer cut off at the bottom.
- **Advanced options:** every tab (Audio, Subtitles, Metadata, Files, Authentication, Network, Extras, Processing) now holds its own controls; they had all been drawn on the Format tab. The Audio tab says when it only applies to Audio only downloads.
- **Filename format:** when a preset is chosen, the greyed-out box shows that preset instead of old custom text (your custom text is kept for when you pick Custom again). Template names such as `CON`, `NUL` or `COM1` get a leading underscore.
- **Queue:** waiting items can be dragged into a new order. The right-click menu says **Open file** and **Show in folder** (as the finished-download notification does), for every file type; History uses the same names.
- **Verifying:** only one file is checked at a time, at lower priority and with two decoder threads, so a batch no longer pins every core. The tray tooltip says "Checking N finished file(s)" instead of 0% while files are being checked.
- **Dialogs:** a dialog taller or wider than the usable screen is shrunk and moved inside it, so its buttons are no longer hidden behind the taskbar.
- **Queue:** clicking a selected card again, or the empty space around the cards, clears the selection.

## 0.1.3 — 2026-12-15
- New: the app checks the Sigstore signature on a release's `SHA256SUMS` before installing an update, and refuses an update whose signature is missing or wrong (releases from 0.1.3 on).
- Fix: updates were refused as "no checksum" because the app looked for per-file `.sha256` files that releases do not publish. It now reads `SHA256SUMS`.
- Fix: media verification now also fails a file when ffmpeg reports an error but still exits normally (damaged data in the middle of a file could pass before).
- Fix: choosing "Recommended" after a saved profile now restores the options and folder you had before the profile.
- Fix: custom file name templates are checked in one place: they can no longer end in a typed extension such as `.exe`, are limited to 200 characters, and lose control characters.
- Fix: lossless audio (FLAC, WAV) shows "Lossless" instead of "Unknown bitrate"; dropping links on the link box now emits its `urls_dropped` signal.
- New: releases include a software bill of materials (CycloneDX) next to the checksums.
- Fix: FFmpeg builds tagged like `n7.1` are now recognised by the minimum-version check.
- New: `docs/THIRD_PARTY.md` lists the bundled Python packages with their licences.
- Fix: form fields in the options panel and the History filters now have names a screen reader can announce.
- New: automatic retries can double the delay after each failed attempt (Settings, retry options; off by default).
- New: `POST /v1/downloads` accepts an `Idempotency-Key` header, so retrying after a timeout cannot add the same links twice.
- Fix: an API request can no longer hang forever when the app is busy or closing. It is answered with `503` (not started, nothing changed, safe to retry), `504` (started, outcome unknown) or `503` "closing". See "When the app is busy or closing" in `docs/API.md`.
- Fix: a rare crash when two parts of the app stopped the same timer at the same moment.
- New: right-click a download → "Activity and status..." shows why it is waiting, slow or stuck, and its timeline (with error category). The same is available from the API (`/explain`, `/activity`).
- The activity timeline now has a fixed set of event kinds, records verification steps, is dropped when the download is removed, and is documented as in-memory only.
- Fix: pausing or cancelling an aria2c download works even while aria2c prints nothing.
- Fix: Undo after removing a download keeps its queue and size estimate.
- Fix: checking a link that yt-dlp returns nothing for, or a playlist with unavailable videos, no longer errors.
- Fix: dropping the same link spelled two ways adds it once.
- Fix: choosing a cookie profile that was deleted now sends no cookies (and logs why) instead of quietly using another source.
- Docs: which failures are retried automatically.
- Fix: link checks now send your custom User-Agent (the proxy was already used).
- Fix: the verification report CSV opens correctly in Excel for non-English titles.
- Fix: "Smallest file" now really picks a small download (480p at most, low-bitrate audio).
- Fix: saving a thumbnail and embedding it no longer deletes the saved thumbnail file.
- Fix: Windows superscript device names (`COM¹`, `LPT²`) are now made safe in file names.
- Fix: a `%` in the download folder name no longer corrupts the output template.
- Fix: a custom filename template starting with a drive letter (`C:name`) can no longer escape the download folder on Windows.
- Fix: the pending app-update marker is written atomically.
- Security: yt-dlp requests made for a public page can no longer be steered to loopback, private or link-local addresses (a page you point at on your own network is unaffected).
- Security: the per-download activity timeline now strips web addresses, auth headers and user-folder names from error text.
- Each download keeps a short timeline (queued, started, paused, resumed, retried, finished or failed); `GET /v1/downloads/{id}/activity` returns it.
- **Faster start of a download:** pressing Download right after a link check no longer looks the link up a second time; it starts from what the check found (kept for five minutes, used once).
- **Faster start of a file download:** the size check and the download no longer both probe the server; the download reuses the check's answer for a minute.
- **Faster first link:** yt-dlp's site extractors and the torrent engine's library are now loaded in the background while the window opens.
- **Torrents find peers sooner:** the BitTorrent engine now saves its DHT routing table when it stops and reloads it at the next start, instead of rebuilding it from scratch each time.
- **Fix:** direct downloads with a published hash (SHA-1, MD5 and so on) broke on the unreleased Digest change; fixed before release.
- Export Everything / Import Everything also carries the named queues (limits, pause switch, weekly window).
- Direct file downloads can sign in to servers that use HTTP Digest, with the login saved for that host.
- Paired devices can be listed and revoked one at a time (`GET /v1/pair`, `DELETE /v1/pair/<id>`).
- Read-only pairing: `POST /v1/pair` with `{"read_only": true}` gives a token that can only view the status and the queue.
- New `--doctor` (with `--json`) for the command line: checks the tools, database, settings and download folder.


## 0.1.2 — 2026-12-12

- Export Everything / Import Everything now also carries subscriptions and site rules.
- **Fix:** addresses written the old way (`2130706433`, `0x7f000001`, `127.1`) are recognised as local on every system, including Windows.
- **Fix:** redirects to ftp, file, data and gopher addresses are refused.
- **Fix:** file names no longer keep invisible Unicode (right-to-left overrides, zero-width characters) that can disguise an extension.
- **Fix:** logs in diagnostics bundles hide Authorization, Cookie and API-key header values; settings exports leave out the API token and proxy login.
- **Fix:** a saved queue no longer keeps ids that name items that are gone.

- Added `docs/THREAT_MODEL.md`: who and what the app trusts, and the checks at each boundary.
- Paired phones and the browser extension can no longer send links that point at this computer or the local network;
  turn on "Allow local-network links from phones and the extension" in the "Send from phone" window to allow them.
- **Fix:** a link at the target name (even one that leads nowhere) counts as a taken name, so a download is never
  written through it. New collision tests cover taken, hidden, reserved and link names.
- New `docs/SYSTEMD.md` and `packaging/systemd/mdu-serve.service`: run the headless server at boot on Linux.
- Queued or paused items can be un-cancelled from the undo bar. A link yt-dlp does not know offers "Try as a file
  download". History entries have "Convert or edit video/audio...", and the processing dialogs no longer block the
  window. "Reset this group to the defaults" on the Downloads, Network, Authentication and Privacy settings pages.
  More "?" help buttons. Dates in the torrents and cookie lists follow your locale. "No links" and "still checking"
  are notices instead of dialogs.
- Python 3.12 is now supported besides 3.13 (source installs; the packaged builds still ship 3.13). Linux CI runs both.
- Releases now sign `SHA256SUMS` with Sigstore (keyless); `docs/INSTALL.md` shows how to check the signature.

- **Fix:** `python src/core/system/integration.py serve` (what the Docker image runs) failed at start-up in 0.1.1 with
  `No module named 'core'`. A test now starts the file as a script.
- The API status call reported version `0`; it now reports the real version.
- **Fix:** the Docker image lacked the `cryptography` package, so `MDU_TLS_SELF_SIGNED=1` could not start. It is now
  installed.
- New CI job `Docker image`: builds the image, starts it over HTTP and HTTPS, and checks health, authentication, the
  version, the unprivileged user, writable volumes, ffmpeg and 7-Zip, the Docker health check and a clean stop.

## 0.1.1 — 2026-12-10

A large interface, accessibility and safety release. The main changes:

- **New look and flow:** the Queue, Torrents, History, Settings, Download and Tools pages were reorganised (one
  toolbar, queue settings in a popover, filter chips, a category list in Settings, tool cards), with toasts when a
  download finishes, an editable keyboard shortcuts dialog, "?" help on advanced settings and a phone-friendly web
  console.
- **Accessibility:** contrast checked on every colour preset, names for every control, a pseudo-locale for finding
  text that does not translate.
- **Local API:** per-client limits (requests, links, expensive operations, queue size) with `429` and `Retry-After`.
- **Reliability:** History stays fast with tens of thousands of entries; fewer false "failed" reports; a start-up
  self test for packaged builds (`--self-test`).
- **Under the hood:** the large modules were split into smaller ones, queue entries are typed, and the code base is
  formatted with `ruff format`.

### Small fixes

- Keyboard shortcuts: giving an action a key another action already uses now swaps the two; fixed keys are still refused.
- "?" and the user guide link open the guide for the running version (the tag for a packaged build, `main` from source).

### Packaged-build self test

- `MediaDownloaderUltra --self-test` (or `mdu-cli --self-test`) checks required packages, the bundled icon and browser
  extension, settings defaults and tools, builds the main window offscreen and shows every page. It keeps everything
  in memory and never uses the network. The Windows build runs it as an informational step.

### API limits

- Each API client (the main token, and each paired phone separately) now has limits per minute on requests, links
  sent, and expensive operations (torrent additions, torrent settings, history searches), plus a cap on unfinished
  downloads the API may leave in the queue. Paired devices get much lower defaults. A refused call answers 429 with
  `Retry-After` and adds nothing. Set `api_limits` in the settings file to change them; 0 turns a limit off.
- `@lan` also accepts the shared address space 100.64.0.0/10 (Tailscale, carrier-grade NAT).
- The Windows skip gate allows the two new fake-extractor skips (6 instead of 4).

### Maintainability (P5)

- `core/base.py` lost its subscriptions and site-profile code to `core/subscriptions.py` and `core/site_profiles.py`;
  `core.base` still exports every name, and paths are still looked up through it, so patches in tests keep working.
- `ui/pages/torrents.py` is now the page plus `torrent_dialogs.py` and `torrent_widgets.py`; `options_panel.py` is the
  panel plus `options_values.py` (read accessors) and `options_settings_io.py` (load and save).
- Queue entries have a type, `QueueItem`, in `core/downloads/queue_item.py`. Adding it showed that `_status_text_override`
  is a pair and `_last_progress_at` can be `None`; the type now says so.
- Drop zone, completion and fallbacks moved from window mixins to controllers.
- One `unique_path` (the post-rules one); the two `normalize_url` functions are documented as different on purpose.
- The whole code base was formatted with `ruff format` (own commit).

### Interface: comfort, trust and guardrails (U8-U17)

- Finished-download toast with Open file and Show in folder; quick finishes group into one message.
- Keyboard shortcuts can be changed (Settings > General); conflicts are refused; the palette shows the current keys.
- More failures get a one-click fix (network and proxy test, open page); more geo-block wordings recognised.
- History stays fast with large lists: cards load 100 at a time, the table is built when shown.
- A "?" beside rarely understood settings opens the user guide; Help menu gets User guide and Replay the first-run tour.
- Porcelain muted text colour darkened to meet WCAG AA; contrast and hard-coded-colour checks added.
- Web console: bigger touch targets on phones. Pseudo-language mode (`MDU_PSEUDO_LOCALE=1`) for finding clipped text.
- Screenshot script `tests/screenshots.py` with baselines and an informational CI step.

### Interface: Queue, Torrents, History, Settings, Download and Tools pages (U1-U7)

- Queue: list first, one labelled toolbar, rarely changed settings in a "Queue settings" popover.
- Torrents: one primary action, a More menu, a first-run empty state; selection buttons are disabled until something is selected.
- History: search plus a Filters popover, removable filter chips, "Download again (n)".
- Settings: categories as a list on the left; a dot marks categories changed from the defaults.
- Download: one hint, a reason on the disabled Download button, Package name appears in Simple mode with two or more links.
- Tools: uniform clickable cards with keyboard support. Link cards show a Video / Playlist / File chip.

## Unreleased

### Reliability and security (second review)
- Two direct or FTP downloads of the same file name no longer share a `.part` and resume file.
- Resume files must cover the whole file exactly, or the download starts again.
- Torrent virus scans stop at shutdown and show "scan interrupted" instead of staying "running".
- Archives: TAR, single `.gz/.bz2/.xz` and RAR now have the same size, count, listing and cancel checks as ZIP and 7z.
- The API's relative-folder check follows symlinks; post-rule commands get the Windows batch-file guard; the token file's
  Windows permissions are checked and applied to an existing token.
- The headless server (`serve`) resumes the queue of its last run and saves it every 30 seconds; `--no-restore` starts empty.

- Network access for phones can be encrypted: a switch in the phone dialog (and `serve --tls-self-signed`, `--tls-cert`,
  `--tls-key`) serves HTTPS with a certificate made on this computer; the fingerprint is shown to compare.
- Downloads that a public server redirects are checked against the address the connection really reaches.
- 7-Zip archive passwords are no longer passed on the command line.

### Code layout and lint
- `src/core/` and `src/ui/` are sorted into subpackages (`core.net`, `core.downloads`, `core.processing`, `core.system`,
  `core.history`, `core.theme`; `ui.window`, `ui.dialogs`, `ui.pages`, `ui.queue_view`, `ui.toolkit`, `ui.system`).
  Every module is imported by its full name; `src/ui/` is no longer on `sys.path`.
- Ruff now also checks import order (`I`), modern syntax (`UP`, target Python 3.13) and security (`S`, with the rules that
  do not fit a download manager switched off and explained in `pyproject.toml`).
- `ui/toolkit/kit.py` (4,946 lines) is split into `theme`, `fonts`, `icons`, `motion`, `accessibility`, `ui_kit`, `kit_base`,
  `kit_widgets`, `surfaces`, `status_widgets`, `card_nav` and `sidebar_nav`; `kit.py` re-exports everything.
- `QueueManager` is split by composition: `PartialFiles`, `StateStore`, `ScheduleControl`, `RetryControl` and `CompletionPipeline` (about 1,700 lines moved out). The manager's public methods are unchanged.
- Fixes from the third review: packaged builds start again (`ui/main.py` no longer edits `sys.path` when frozen); turning
  HTTPS on or off restarts the running API server; the self-signed certificate is made again when the computer has a
  new address; an archive extraction can no longer delete another extraction's folder (destinations are claimed with
  `mkdir`/`O_EXCL`); the API drains running requests before the queue stops and a full server answers 503 with
  `Retry-After`; the headless queue is shut down on its own thread and the saved queue is kept until a new save works;
  direct and FTP downloads reserve their fallback file name and back off when the shared per-server cap is full;
  `MDU_NO_RESTORE=0` means off; `MDU_TLS_SELF_SIGNED` and `MDU_PORT` for Docker, with a transport-aware health check;
  the API token and staged update files are written privately from the first byte; an https origin is not same-origin
  for an http listener; the home folder and hidden config folders are refused as API save folders.
- Four window mixins (update, exports, checks, services) are now controller classes in `ui/window/controllers/`; the window forwards to them, so menus and signals work as before.
- The Python 3.15 lazy-import repair runs once from `ui/__init__.py`; the five copies of the queue-view facade proxy are one.

### uv
- 🔄 Dependencies are managed with uv (`pyproject.toml`, `uv.lock`, `.python-version`). CI installs with `uv sync --frozen`, Dependabot updates through the `uv` ecosystem, and the security audit reads `uv.lock`. `requirements.txt` and `requirements-dev.txt` are gone; `requirements-server.txt` stays for the Docker image.

### Fixed

- **The window could not be snapped to half a screen, and Advanced mode needed a horizontal scrollbar.** The minimum window size is now 640 x 480, and the rows on the Download, Queue and History pages wrap to a new line when space runs out.

- **Torrent details panel snapped fully open or shut when dragged.** The divider now drags smoothly and stops at a usable size.
- **A finished torrent announced itself again on every launch** (notification and History). libtorrent reports a completed torrent as finished each time it is loaded; the app now only announces a finish that happens in the current session.
- **Windows app showed no icon in the title bar, taskbar or Task Manager's expanded view.** The packaged app looked for its icon (and bundled fonts) next to the .exe instead of inside its `_internal` folder.

### Added

- **Collapsible navigation.** A button above the app name folds the left rail down to icons (hover for the name). A narrow window collapses it by itself until you choose; your choice is remembered.

### Tests

- **Fixed: new torrents listed their files in directory order,** which differs between machines. Files are now in name order. The test suite runs one file per process and retries a failed file once, and the Windows torrent tests handle backslash paths.

### Documentation
- 🔄 The README is now a short overview with install steps. The long parts moved to `docs/FEATURES.md`, `docs/USAGE.md` (how to use, command line, headless mode) and `docs/DEVELOPMENT.md` (tests, checks, project structure).

### Linux and macOS builds
- ✨ GitHub Actions builds a Linux tarball and a macOS `.app` (zipped) next to the Windows build, and attaches them to releases with the checksums. They are unsigned and experimental, and a failure there never blocks a Windows release. Install notes are in `docs/INSTALL.md`.
- 🛠️ `mdu-cli --help` (and `-h`) now prints the usage and exits instead of opening the window.
- 🔄 The build recipe skips the Windows-only icon on other systems and, on macOS, also writes `MediaDownloaderUltra.app` with the `mdu://` scheme declared.

### Releases
- 🛠️ The release workflow checks that the tag matches `__version__`, publishes `SHA256SUMS`, writes the release notes from this Changelog, records build provenance, and marks versions below 1.0 as pre-releases. Steps are in `docs/releasing.md`.

### Type checking
- 🛠️ All 120 mypy errors are fixed (annotations, `None` guards, a few narrow `type: ignore` for libtorrent and Windows-only calls). The CI baseline is now 0, so any new type error fails the build.

### macOS and Linux (#20)
- ✨ Browser integration on macOS and Linux: the native-messaging manifest is written into each browser's own folder (Chrome, Edge, Brave, Firefox), checked for a stale launcher, and removed on uninstall.
- ✨ Start at sign-in on Linux (an XDG autostart entry) and macOS (a LaunchAgent), next to the Windows registry entry.
- ✨ The battery-power rule works on Linux and macOS, not only Windows.
- 🛠️ "Open extension folder" and "Open data folder" use the system file manager instead of a Windows-only call.
- 🔄 `~/.local/bin` is searched for helper tools (pipx and uv installs). The macOS test job runs next to the Linux one (both informational).
- Still Windows only: default-app registration for links and files, the global hotkey, window title-bar colour, and Windows Defender scanning. Passwords are encrypted with Windows DPAPI on Windows; elsewhere they sit base64-encoded in an owner-only file.

### Full code review: bug fixes and hardening
- 🔒 Helper binaries (yt-dlp, ffmpeg, aria2) are no longer looked up in `~/Downloads` or `~/Downloads/bin`, where anything you download could be planted and run. `MD_BIN_DIR` still works.
- 🔒 Import Everything also strips `command` keys, so imported post-download rules cannot carry commands.
- 🔒 Redirects on link checks stay on the same host, so credentials are not forwarded elsewhere.
- 🛠️ Link checks now use the configured proxy, and direct file links are checked by a lightweight probe, which fixes a freeze when adding some file links.
- 🛠️ Declining the completion action now actually turns it off; the "checking" counter no longer drifts when tabs are removed or finish late.
- 🛠️ Site Grabber: `core/net/grabber.py` and `ui/dialogs/grabber.py` had been swapped; restored so the grabber tests and imports work.
- 🛠️ Version parsing of numeric prereleases, filenames with reserved names plus extensions, URL range patterns with no parts, a malformed pending-update marker, and non-numeric `vbr`/height format values no longer crash.
- 🛠️ Skip-list removal also matches links embedded in a line; toast messages render as plain text; the folder integrity dialog stops its scan on Esc.

### Bug audit, second pass (file by file)
- 🔒 Confirmation boxes (diagnostic bundle, orphaned partials, low disk space, large playlists, settings import, update available, duplicates) show text literally, so a title, path, imported command or webhook URL cannot disguise itself with markup.
- 🔒 Links from fix actions open only if they are http or https; an imported or fetched `file:`, `javascript:` or custom-scheme link is ignored.
- 🔒 IPv4-mapped IPv6 addresses (`::ffff:127.0.0.1`) are blocked like plain local addresses; app-update markers can only touch files inside the app folder.
- 🛠️ NaN or infinite progress, ETA, duration, speed, expiry, clip-time and size values no longer crash or draw a full bar; huge URL ranges and zero-padding widths no longer overflow.
- 🛠️ A partly downloaded app update is deleted when it exceeds the size cap; the history re-verify summary no longer fails on "skipped" files.
- 🛠️ Queue: junk time windows, concurrency limits, rule speed limits and clip ranges are ignored instead of raising; job files with invalid UTF-8 or very deep JSON are rejected with a message.
- 🛠️ Saved format preferences with non-ASCII digits, and bad bitrate or font-scale values, fall back to safe defaults.
- Known, unchanged: 3 failures in `test_torrents` and 2 flaky CLI tests in `test_integration` were already there before this pass.

### Browser extension: magnet links (#42)
- 🧲 New toggle in the extension popup, **Send magnet links to the app** (off by default). A plain click on a torrent magnet link on any page goes to Media Downloader's torrents. If the app is closed or its local API is off, the click is repeated for the browser, so the magnet opens as before. Ctrl, Shift, Alt, Meta and middle clicks are left to the browser, and only real torrent magnets (with an info hash) are taken. RSS auto-download for torrents was already in the app.

### Connection map and speed graph (#39)
- 📈 Select a download in the queue and the detail panel now shows a speed graph of the last two minutes (peak marked; the graph stays after the download finishes).
- 🧩 For direct downloads split over several connections it also shows a map of the file: one bar for the whole file and one bar for each part, with the running parts highlighted. Both draw safely from bad data, and give screen readers a short description ("Speed over the last 40 seconds: now 2.1 MB/s, peak 3.0 MB/s").
- Downloads that go through yt-dlp get the speed graph but no part map (they download fragments, not byte ranges).

### Drop zone (#38)
- 🎯 A small always-on-top drop zone: turn it on under Settings > Automation, with Ctrl+Shift+D, or from the tray menu. Drag web links, magnet links, `.torrent` files or link lists (`.txt`, `.urls`, `.list`, saved job `.json`) onto it from a browser or folder. Links land in the link box and magnets open the Add torrents dialog, with no switch to the main window. Anything that is not a web link, a magnet with a torrent hash, or one of those file types is ignored. Right-click for "Download added links", "Open Media Downloader" and "Reset counter". Drag it to move it; its place is remembered, and if that screen is gone it returns to the corner of the main screen.

### Proxy rotation (#41)
- 🔀 The proxy box accepts several proxies (separated by spaces, commas or new lines). Each download takes the next one in turn. A proxy that refuses or cannot be reached is set aside for five minutes and the retry uses another. If every proxy has failed, the one that failed longest ago is tried; a download never silently goes out without a proxy. Entries must look like `http://host:port` or `socks5://user:password@host:port`; anything else is ignored. Credentials are hidden in the log.
- 🛡️ Proxy failures are now their own error category ("Proxy Problem") instead of a generic network error, and follow the same retry setting. **Test proxy** checks every proxy in the list and shows which work. A single proxy behaves exactly as before.

### Packages (#40)
- 📦 A "Package name" box beside **Download**: the whole batch saves into its own folder (`<download folder>/<name>`) and shows in the queue as one group with its own cancel, remove and progress. The name is cleaned so it can never point outside the download folder (no `..`, slashes, reserved names, trailing dots). It applies to one batch and then clears. A site's own destination folder does not override a package.

### Bandwidth schedule, finished (#37)
- ⏱️ Schedule rules can be limited to days of the week (`Mon-Fri`, `Sat, Sun`, `Fri-Mon`; empty means every day). An overnight window counts for the day it started on.
- ⏱️ A download that is already running follows the schedule: when a window starts or ends, its speed limit changes within about 10-20 seconds, with no pause and resume. This covers yt-dlp and direct downloads. Before, the limit was read only when a download started.
- Days in a rule that cannot be understood are rejected in the dialog; in a settings file they drop that rule rather than running it every day.

### Code structure (no behaviour change)
- 🧩 The large UI files are split into smaller modules, each behind a facade that keeps the old import names: `ui/main.py` (eight `main_win_*` mixins), `ui/window/main_parts.py` (ten `main_*` mixins), `ui/dialogs/dialogs.py`, `ui/dialogs/dialogs_basic.py` (seven `dialogs_*` modules), `ui/queue_view/lists.py`, `ui/queue_view/lists_queue.py`, plus `core/utils.py` and `core/processing/media.py`. `ui/toolkit/kit_input.py` holds the widgets that do not depend on the theme.
- 🧱 Logic with no GUI in it moved from the UI into core: system dark-mode detection, thumbnail download, `mdu://` link parsing, safe cloning of history options, dependency and setup status text, and playlist entry checks.
- 🧪 `tests/main_patch.py` patches a name in every main-window module; `tests/test_core_extracted.py` covers the moved logic without Qt.

### Default download manager, phase 5: finishing what was left
- 🪄 First run is three screens: download folder (with the terms), make default, done. Download quality and tray behaviour are no longer asked; they keep their defaults and stay in Settings. If "make default" is ticked, the app does it right after the window closes and then shows what is left (the browser extension, which only you can install).
- ⏪ **Help → Go back to the previous version…** restores the files the last update replaced. The current files are saved first as a new backup, so you can switch forward again the same way. A file that is in use is swapped at the next start.
- ⌨️ **File → Hotkey to add the copied link…** (Windows): copy a link anywhere, press the key combination (for example Ctrl+Alt+D), and the link is queued with a small notification. The window does not open and does not take focus. Off by default; if another program owns the combination you are told instead of it silently failing.
- Already there and unchanged: stable and beta update channels, daily update check, checksum verification and automatic rollback when an update fails halfway.
- Not done: automatic rollback when a new version starts but misbehaves (the app cannot tell), and update signing. Unsigned installers still show SmartScreen's warning.

### Default download manager, phase 4: trust and reach
- 🔒 **File → Privacy and statistics** shows the privacy text, every browser-extension permission in plain words, and your download statistics counted on this computer. Nothing is sent anywhere. A test fails if an extension permission has no plain-words text or a broad permission becomes required.
- 📱 **File → Send from phone**: with network access switched on, a QR code opens a page on your PC from your phone's camera. A paired phone can add links, watch the queue and pause or resume, and nothing else (no history, folders, settings or deleting). Codes last 30 days, live in memory only, and **Forget all devices** ends them at once. The code is in the link's `#` part, so it is never sent to a server.
- 🌐 New setting `lan_enabled` (off by default): the app listens on the network only for this computer's own addresses, and every request still needs a token. Windows may ask to allow the firewall: choose private networks only. Needs the optional `segno` package for the QR code; without it the address is shown as text.
- 🖥️ Headless server: `POST /v1/pair` (main token) makes a phone code and `DELETE /v1/pair` forgets all of them.
- 🧪 Tests that talk to the extension no longer leave a sighting file in your real app data folder.
- Not done: opt-in anonymous counts (there is no server to send them to, so nothing was built), and the phone page is plain HTTP, so it works on a home network and should not be exposed to the internet.

### Default download manager, phase 3: effortless
- ✅ **File → Make this my default download manager** shows a checklist (magnet links, mdu:// links, .torrent files, starts with Windows, browser connection, local connection, browser extension) and one **Make this my default** button that fixes every item the app is allowed to fix. The extension itself can only be installed by you; the dialog says so and opens its folder. It also opens automatically after the first run.
- 🚀 **Start with Windows** (per user, no admin) starts the app minimised to the tray with `--background`: no window, no focus change. Starting at sign-in while a copy is already running does nothing.
- 🔧 A quiet check 2.5 seconds after start repairs what is ours and stale (app moved or reinstalled: link handlers, start-with-Windows, browser connection) and reminds you at most once a day if something stopped working. It never takes back a type you gave to another program.
- 🧩 The app now knows when the browser extension last connected, so the checklist can tell "installed" from "not seen yet".
- 🔔 A quiet notification per download taken from the browser.
- 📦 Installer: new "Start with Windows" task, and uninstall removes everything the app registered. `packaging/make_winget_manifest.py` writes the winget manifest files for a release (per-user, silent install).
- Not done: a global paste-link hotkey (cannot be verified without Windows), auto-update channels with rollback, and a three-screen first run. Unsigned installers still show SmartScreen's warning.

### Default download manager, phase 2: faster and more reliable
- 📶 A direct download now waits out a lost connection (sleep, Wi-Fi switch, router restart) instead of giving up after about 30 seconds. It keeps retrying with a growing pause for up to 15 minutes (`direct_patience`, in seconds), then fails with "No connection for N seconds" and can be resumed. Server errors still use the normal retry count, and Cancel and Pause stop it at once.
- 🔗 When a signed download link expires in the middle of a big file (HTTP 401/403/404/410), the app reads the page the link came from again, takes the link with the same file name and carries on. It only continues if the new link is the same size, and tries at most 3 times. Needs the page address, which the browser extension sends.
- 🐛 A dropped connection that raised an HTTP library error (not a socket error) used to kill a download thread silently; it is now retried like any lost connection.
- 📊 `benchmarks/benchmark_downloads.py` times 1 connection (what a browser uses) against several, on a local server or on your own `--url`, and writes `benchmarks/last_run.md`.
- Already in place and unchanged: multi-connection downloads with work stealing, resume with ETag and Last-Modified checks, mirrors and checksums, time-of-day speed limits, pause on metered connections, and actions when the queue ends.

### Default download manager, phase 1: take over downloads
- 🌐 Browser extension 0.2.0: browser downloads are taken over by default (the browser still keeps them when the app is closed or declines). New rules in the popup: skip a site, leave small files (default under 1 MB) to the browser, optional "pass my logins". Rules live in `extension/rules.js` with `rules.test.js`.
- 🔑 The extension can pass the browser's referrer, user agent and cookie with a link (`headers` in the local API). The cookie is optional (the browser asks first), stays in memory and is never written to the queue file.
- 🧲 New **Register** button (Settings → Automation) makes the app a choice for magnet links, .torrent files and mdu:// links in Windows' Default apps and claims the types nobody owns, with a status line per type and an **Open Default apps** shortcut. No administrator rights.
- 🪟 Opening a magnet link or .torrent file while the app is running now hands it to the open window instead of showing "already running"; it opens the Add torrents dialog.
- 🐛 The local API crashed on the optional fields `sha256`, `queue`, `mirrors` and `allow_duplicates` when used from the running window; fixed.

### Test suite clean-up
- 🧪 `tests/_testkit.py` replaces the three helper files (`_media_tools.py`, `_qt_test_setup.py`, `_quiet_server.py`). It also sets `QT_QPA_PLATFORM=offscreen` for tests, so `test_torrents` and the other UI tests no longer flash windows on Windows.
- 🧪 No skipped tests: the fake scanner and 7-Zip stand-ins are now Python scripts with a `.cmd` launcher on Windows, so they run there; `py7zr`, `pyftpdlib` and `libtorrent` are required instead of silently skipping; a missing FFmpeg fails with an explanation. Removed the Playwright browser-extension test (it needs a real Chromium the suite cannot install) and the POSIX-only file-permission test. New `requirements-dev.txt`.
- 🐛 Warnings: `torrent_info.files()` (deprecated in libtorrent) replaced by `layout()`; the detached service started for the browser extension is now reaped (no "subprocess still running"); a test helper left a SQLite connection open.
- 🧪 The FTP test server and the command-line messages the tests provoke are captured instead of printed.

### UI bug fixes and speed
- 🐛 Switching pages no longer shows the old page written over the new one. The old page's snapshot was taken on a pale default background, so each switch flashed a light ghost page; it is now transparent, the old page fades out first and the new one fades in after, and a safety timer clears the fade if it ever stalls.
- 🐛 Torrent toolbar buttons were squeezed and their labels cut off ("p seedi", "orce sta"); the toolbar and search box now wrap onto more rows when the window is narrow.
- 🐛 Tools page: a long row of cards forced a horizontal scrollbar and ran off the edge; cards now wrap, wrapped descriptions get their full height, and the empty gap under each section title is gone.
- 🐛 The queue's "Start at" box was too narrow to show "HH:MM".
- ⚡ Adding many links at once was slow: the duplicate check read the whole history database and re-normalised every queued address on every add. History is now read at most every 5 seconds and addresses are cached, and the cards list only moves cards that are out of place. 1,000 adds went from about 18 s to about 10 s in my test; the rest is the card list itself.
- 🧪 New tests for the flow layout, the page transition, and the history cache.

### Redesign part 7: settings
- ✨ Settings > Downloads has a "Duplicates, disk space and sites" group: the free-disk reserve, what to do with a link already known, and buttons for Site rules and Site profiles. The controls mirror the ones in the options panel, so changing either updates both.
- ✨ Settings groups are rounded tonal cards (search and tabs unchanged).

### Redesign part 6: dialogs, sheets, menus, toasts
- ✨ Dialogs and bottom sheets are glass with a high opacity floor (readable first), menus are lightly translucent, and toasts are glass with a coloured edge per level (icon and text still carry the level). All fall back to solid with Reduce transparency.
- 🧪 Two existing tests that expected flat palette colours now allow for the glass gradient.

### Redesign part 5: torrents page
- ✨ The torrent state filter is a row of chips (All, Downloading, Seeding, ...) instead of a dropdown, and the details panel (General, Trackers, Peers, Content, Options) sits in a rounded glass panel (solid with Reduce transparency). The old dropdown still exists, hidden, and stays in step with the chips.
- Not changed: the Tools page and the table styling beyond the earlier card colours.

### Redesign part 4: add box and cards
- ✨ The "Add links" box is a rounded glass panel (solid with Reduce transparency). Queue and history cards use the tonal surface colours with larger corners and a lighter hover fill; the coloured status edge stays so state is never colour-only.

### Redesign part 3: glass navigation rail
- ✨ The selected navigation item is now a glass pill (tinted gradient, light band on top, accent hairline) that still slides between rows; selected icons are filled. With "Reduce transparency" it is the solid container colour as before.
- Not changed: the window keeps the native title bar. A custom frameless bar would lose Windows snap layouts and the Mica title bar already coloured to match.

### Redesign part 1 and 2: colour presets and glass
- ✨ Six colour presets (Obsidian + Indigo, Graphite + Teal, Midnight + Cyan, Warm Stone, Material 3 Expressive, Porcelain light) in `core/theme/presets.py`; choose one under Appearance > Colour > Preset. A preset replaces the dark or light theme it was made for.
- ✨ Glass surfaces (`ui/toolkit/glass.py`): translucent rail and top bar with a hairline highlight border; strength Subtle / Balanced / Bold (Bold by default) and a "Reduce transparency" switch, which also turns on in Windows high contrast. The real blur still comes from the Mica/Acrylic window material, so it only shows on Windows 11.
- 🧪 Tests for presets, the new settings and glass painting. Not yet seen on Windows.

### Duplicates, site rules, disk guard and scan badge (all download types)
- ✨ Duplicate detection (`core/downloads/guards.py`): a link already in the queue, in history, or whose file exists is skipped. Window setting "When a link is already known" (skip and tell me / skip silently / download again). API: a repeat is rejected unless `allow_duplicates: true`; CLI: `--allow-duplicates`. Torrents are matched by info hash and reported as already added.
- ⚠️ Behaviour change: the CLI and headless service now skip repeats by default.
- ✨ Site rules (File > Site rules, `core/downloads/siterules.py`): per site a folder, queue, priority, speed limit and scan override, applied to yt-dlp, plain files, FTP, Metalink and torrent links. A folder given on the command line wins.
- ✨ Free-disk guard: setting "Keep this much disk free" (500 MB by default, 0 turns it off). Queue items wait when they will not fit; torrents refuse a .torrent that cannot fit and pause or resume as space changes.
- ✨ Finished torrents are virus-scanned like other downloads; the queue shows "Scanned, clean" and the torrent General tab shows the scan state.
- 🧪 New tests for guards, site rules, duplicate API handling and the torrent behaviours.

### Stop seeding, fewer test files
- ✨ Torrents: "Stop seeding" button and menu entry (API action `stop-seeding`) pauses a finished torrent; one still downloading is refused with a message to use Pause.
- 🧪 43 test files became 18: 30 small ones were merged into `test_direct_files.py`, `test_site_tools.py`, `test_torrents.py`, `test_integration.py` and `test_queue_and_storage.py`. The same 373 tests run; helpers shared between old files (servers, fake managers, tokens) were renamed where they differed.

### Torrents: stop when finished
- ✨ New setting "Stop as soon as a download finishes" (BitTorrent page): finished downloads are paused (or removed, per "When a seeding limit is reached") instead of seeding. Torrents that were only ever seeded, such as ones you created, are not affected.
- ✨ Per-torrent override on the Options tab: "Stop as soon as it finishes (do not seed)". A ratio of -1 keeps one torrent seeding when the global setting is on.

### Web console and Docker
- ✨ The API now serves a browser console at `/`: sign in with the API token (kept in the tab only), add links of any kind, watch progress, pause, resume, cancel, retry or remove, and control the whole queue. It uses the same `/v1` API; the page holds no data and a strict Content-Security-Policy allows only its own script and style.
- ✨ `serve` options for running beyond one computer: `--host` / `MDU_HOST`, `--allowed-host` / `MDU_ALLOWED_HOSTS` (the names you open it by, `*` for any), `--download-dir` / `MDU_DOWNLOAD_DIR`, `MDU_API_TOKEN` (16+ characters). Default stays 127.0.0.1 only; the Host check and token still apply, and same-origin browser requests are accepted while other origins are not.
- ✨ `Dockerfile`, `docker-compose.yml`, `.dockerignore` and `requirements-server.txt` (Python 3.13, ffmpeg, 7-Zip, no Qt; config in `/config`, files in `/downloads`).
- 🛠️ Removed accidentally committed `.whl` files (they stay in git history).

### FTP/FTPS and Metalink
- ✨ `ftp://` and `ftps://` (explicit TLS) file links download through the direct engine (`core/net/ftp.py`): anonymous or login from the address or Site logins, resume, speed limit, checksum, cancel. FTP folder addresses and SFTP are not supported. FTP cannot use a proxy, so a download with a proxy set fails with a clear message instead of bypassing it.
- ✨ Metalink (`.meta4` and `.metalink` 3.0): a link expands into one download per file, with the best mirror first, the others as automatic fallbacks, the SHA-256 verified and the listed file name used. Works from the window, the API and the CLI. Other hash types (SHA-1, MD5) are not verified.
- 📚 README: Python 3.11 to 3.13 (3.11 for yt-dlp, 3.13 for libtorrent).

### Archives: multi-part, 7z/RAR, passwords
- ✨ The "extract" after-download rule now handles multi-part sets (`.part1.rar`, `.rar`+`.r00`, `.7z.001`, `.zip`+`.z01`). It starts from the first volume, waits (skips, no failure) until every part is there, and deletes all parts afterwards unless "Keep the original" is set.
- ✨ 7z and RAR: 7-Zip (`7z`, `7zz`, `7za`, or `C:\Program Files\7-Zip`) or `unrar`/WinRAR when found; 7z also works with the optional `py7zr` package. Without any of them the error says to install 7-Zip.
- ✨ Passwords: a list on the rule (one per line, up to 20), tried in order after no password. Stored in the rule settings as plain text.
- ✨ Extracted links and anything resolving outside the target folder are removed.
- 🛠️ `.r00`, `.z01`, `.001`, `.7z` and `.rar` now count as archives for rule matching.

### Virus scan after download
- ✨ Downloads are scanned before they count as finished: Windows Defender (`MpCmdRun.exe`) first, ClamAV as a fallback. Extras tab setting: Off, Risky files (default: archives, installers, documents, disc images) or All files. Optional "delete infected files".
- ✨ An infected file is marked Failed (category "virus") and skips the after-download rules.
- 🛠️ The verification rules provider never reached the core queue (adapter assignment bug), so the verification settings are now actually applied. This is a behaviour change.
- 🛠️ Torrent Content tab: a priority change showed the old value for a moment (libtorrent applies it asynchronously); the engine now reports the pending value. Fixes an occasional UI test failure.

### Release hygiene and API

- **Build workflow:** also makes a portable zip (the same folder plus `portable.flag`, checked by running the CLI and confirming `data/` appears next to the program) and signs the executables when the repository has `CODE_SIGN_PFX_BASE64` and `CODE_SIGN_PASSWORD` secrets. The release workflow attaches both zips.
- **API:** every download item reports `kind` (`file` or `media`).

### GitHub automation and documentation

- **Workflows:** `tests.yml` (Windows blocking, Linux informational, FFmpeg check, fails on unexpected skipped tests, exit code checked explicitly, least-privilege permissions, cancels superseded runs), `code-quality.yml` (Ruff), `security.yml` (CodeQL, pip-audit, weekly), `coverage.yml` (coverage and JUnit artifacts), `build.yml` (PyInstaller build checked by starting `mdu-cli.exe`), `release.yml` (tag `v*`), `pr.yml` (labels and title check). Also `dependabot.yml`, `labeler.yml` and a pull request template.
- **`pyproject.toml`** holds the Ruff (pyflakes rules) and coverage settings.
- **Docs:** README (features, CLI options, testing, automated checks, project structure, roadmap, contributing), `docs/API.md` (`/v1/queues`, `queue` and `sha256` fields), `project_structure.txt` regenerated, ROADMAP automation table. The README's changelog link now matches the file name `Changelog.md`.

### Named queues (core, API, CLI)

- **Downloads can belong to named queues**, each with its own parallel-download limit, a pause switch and a weekly time window (days plus start and end time; a window that ends after midnight belongs to the day it started). Items in a paused, closed or full queue wait while other queues keep running. The queue name is saved with the item and restored after a restart; settings are stored in the database.
- **API:** `GET /v1/queues` lists queues with their waiting and running counts and whether each may start now; `PUT /v1/queues` replaces the rules; `POST /v1/downloads` accepts `"queue"`. **CLI:** `--queue NAME`.
- **Window:** a "Queues..." button on the queue page opens a table to add queues and set each one's limit, pause switch, days and time window; waiting items get a "Move to queue" right-click menu. Tests in `tests/test_named_queues.py`.

### Checksum in the window

- **Paste `link HASH` (or `link sha256:HASH`) on one line** and the file download is verified against that SHA-256 when it finishes; a mismatch fails the job. Lines with several links or several hashes are ignored, so a hash can never attach to the wrong file. The paste box placeholder mentions it.

### After-download rules: rename and run a command

- **"Rename (template)"** renames a finished file from a template with `{name}`, `{ext}`, `{site}` and `{date}`; the extension is kept, characters Windows forbids become `_`, an unknown tag leaves the name alone, and an existing file is never overwritten.
- **"Run a command"** runs your own program with `{file}`, `{folder}`, `{name}` or `{site}` as single arguments. No shell is used, so a file name cannot inject extra commands; it stops after five minutes or on cancel. A non-zero exit stops the rule chain and the file is left as it was.
- Both appear in the rule editor with their own fields.

### After-download rule: extract archives

- **New "Extract archive" action and "Archives (zip, tar)" file kind in the after-download rules.** A matching zip or tar is unpacked into a folder named after it (or into the rule's destination folder) and the archive is removed unless "keep original" is set. Archives with paths that would land outside the folder, or with links or device entries, are refused and nothing is left behind. A rule for "Audio or video" never touches archives. Tests in `tests/test_media_processing.py`.

### Per-site proxy verified

- A site profile that holds a proxy applies it to that site's file downloads and no others; covered by a new test in `tests/test_network_policy.py`. No code change was needed: profiles already carry the full settings.

### Checksum for file downloads

- **`--sha256 HASH` on the command line and `"sha256"` in the API** check a single file download when it finishes; a mismatch fails the job. Both reject a value that is not 64 hex digits or is given with more than one link.
- **Tests:** the browser-extension test now closes its page server's socket, which was the source of an occasional `ResourceWarning`.

### Database integrity check and rebuild

- **Diagnostics has a new "Database integrity" check** for the history and queue database (`check_database`). If the file is damaged, `rebuild_database` moves it aside as `mdu.sqlite3.corrupt-<time>` and builds a new one from every row that can still be read. Covered by tests in `tests/test_sqlite_storage.py`. `python main.py --db-check` and `--db-rebuild` do the same from the command line.

### Fixed: app ran with no window

- **`python src/ui/main.py` printed Qt "does not support setting window opacity" lines, showed no window and never exited.** A developer-only `QT_QPA_PLATFORM=offscreen` line from the screenshot tool was left at import level after the file merge, so the real app ran on Qt's invisible platform. It now applies only inside the `screenshot` and `gallery --shots` commands. `tests/test_app_launch.py` imports every UI module with the variable unset and fails if it appears.

### Logged-in file downloads

- **Direct file downloads now use the cookie source you picked** (cookies file, browser, or saved cookie profile), so links that need a login work. Only the source is stored in the queue; cookies are read when the download starts and never saved to the queue file or history.
- **Cookies and Authorization headers are never sent to a different server** after a redirect, in both the redirect handler and the engine's later requests.

### Shared per-host cap for video jobs

- **yt-dlp jobs now count against the same per-server connection cap as direct files.** A running job holds one slot on its host (never refused), and an HTTP 429/503 error halves that host's cap, recovering one connection every 30 s. Direct files and video jobs to the same server now back off together.

### Link routing in the window

- **Pasting a plain-file link (zip, pdf, iso, exe and similar) into the Download page now skips the yt-dlp check.** It gets a card with the file name and size (from a HEAD request) and is queued on the direct engine, with the same pause, resume, retry and per-host cap as other jobs. Media pages still go through yt-dlp. Covered by `tests/test_window_link_routing.py`.

### Fix pass: launch, tests, pyflakes

- **Fixed: `python src/ui/main.py` failed with `ImportError: cannot import name 'i18n_qt' from 'ui'`.** The file merge rewrote `import X` and `from X import`, but left one `from ui import i18n_qt`. Startup now calls `tools.install_qt_translator()` and a launch test (`tests/test_app_launch.py`) starts the real entry point.
- **Fixed: SQLite storage** now writes inside `BEGIN IMMEDIATE` sessions, retries setup on "locked", and always closes connections (no `unclosed database` warnings). Added concurrency and no-ResourceWarning tests.
- **Fixed: `stream.get(field)` in the media info dump** used the dataclass `field` function instead of the loop key, so colour fields were never listed.
- **Tests:** FFmpeg/FFprobe come from the app's own discovery (`tests/_media_tools.py`); the Qt font warning is handled by `_qt_test_setup`; the direct-download server no longer prints WinError 10053 tracebacks; the timezone test is platform independent; the extension test registers the native host per platform.
- **Pyflakes:** `src` and `tests` report no findings.

### 🌟 Highlights

| | |
|---|---|
| 🖥️ **Headless CLI** | Run downloads from a terminal with full profile support and clean exit codes |
| 🎬 **Video and audio tools** | Resize, crop, rotate, split, tone-map, two-pass size targeting, loudness normalisation, ReplayGain |
| 🩺 **Diagnostics** | One-click redacted bundle, crash-recovery report, repair hints, curl-cffi version check |
| 🔐 **Safer imports and updates** | Confirmation for commands *and* webhooks in imported settings, pinned update hosts, SHA-256 verification |
| ♿ **Accessibility** | Colour-blind-safe glyphs and legends, RTL layout, font scaling, Linux accessibility settings |
| 🤖 **Automation** | Recurring schedules, metered-connection hold, bandwidth schedules, site profiles, webhooks |
| 🔁 **After-download rules** | Convert audio, remux or move each finished download automatically |
| 📡 **Subscriptions** | Follow channels and playlists; get notified or auto-queue new uploads |
| 🌐 **Browser extension** | Right-click or button-on-video capture for Chrome, Edge, Brave and Firefox, through a native-messaging host |
| 🔌 **Local API and MCP** | Drive the running app from scripts and AI assistants (opt-in, loopback only, token protected) |
| ✨ **Everyday UX** | Drag-and-drop anywhere, command palette, settings search, fix-it buttons on failures, filename preview |

---

## ✨ Added

- **RSS feeds for videos and audio.** A feed can now hold videos and audio as well as torrents; new items go to the normal download queue.
- **Web console views.** Read-only Torrents and History views next to Downloads.
- **Extension: send all tabs**, and the badge reset no longer depends on a timer the browser can stop.
- **Batch login preflight** in `--dry-run --json`, tray balloon throttle, torrent scan state in the torrent list, queue filter matches the destination folder.

- **Site logins for plain files.** Settings > Authentication > "Manage site logins..." saves a username and password for a site (`files.example.com`, or `*.example.com` for every subdomain). Plain-file downloads, size checks, the site grabber and mirrors then sign in with HTTP Basic, and only for the site the login is saved for (never after a redirect to another host). A link written as `https://user:pass@host/file.zip` works too: the app moves the login into the store and strips it from the address, so it never lands in the queue, history or settings backups. Passwords are encrypted for your Windows account (the Windows Data Protection API); on other systems they are only obscured and the file is readable by its owner alone. yt-dlp jobs also get the saved username and password for sites whose extractor logs in. Digest and NTLM sign-in are not supported and show as a 401 error.
- **Download properties.** Right-click a queued, paused, failed or cancelled download > "Properties..." to change its address (paste a fresh link when the old one expired: what was already downloaded is kept when the new address serves the same file), referer, user agent, speed limit, number of connections, and the site login. Saving restarts the download. Running and finished downloads can't be edited; pause or cancel first.

- **Site grabber.** URL tools > "Grab links from a page..." reads a web page and lists every file it links to (name, type icon, size, address). Filter by type (disc image, archive, installer, document, video, audio, image), by extension, by "must match" and "must not match" patterns, or to this site only; "Get sizes" asks each server for the file size; tick the files you want and they go into the link box like pasted links. It reads the page once and does not follow links to other pages, and pages that build their links with JavaScript may show none. It uses the proxy, user agent, referer and custom headers from Advanced options (cookies and authorization headers are not sent to the page you scan).

- **Numbered batch links.** Write `https://host/img[001-100].jpg` in the link box and the app adds all 100 links. Supports zero padding (`[001-100]`), letters (`[a-e]`), steps (`[1-99:2]`), lists (`[zip,rar]`) and several groups in one link. IPv6 addresses such as `http://[::1]/` are left alone. A pattern is capped at 2,000 links.
- **Files behind addresses with no extension.** When yt-dlp has no extractor for a link, the app asks the server what it sends (Content-Disposition and Content-Type). A `download?id=7` link that serves a zip now gets the file treatment (type icon, no video options). Pages, JSON, audio and video are left to yt-dlp. The API and command line still decide by extension.

- **Plain files get their own look.** A link to a zip, ISO, installer or document is recognised by type. When every link is a plain file the window hides the video and audio choices (Download as, profile, quality picker, Quick preset, and the Format, Audio, Subtitles, Metadata and Processing tabs) and says "Saved as it is: Disc image · 4.7 GB". Adding a video link brings them back. The link card and the queue card show a type icon (a disc for ISO images, a zipped folder for archives, and stock icons for programs, documents, torrents and the rest) where a video would have a thumbnail. Tests now prove that audio and video rules and media verification never run on a plain file.

### 🧲 Torrents page and settings (stage 3 of 3)

- ✅ New **Torrents** page in the window (Ctrl+3; History, Tools and Settings move down one): sortable list with progress bars, state filter and search, status line (rates, torrents, DHT nodes, port), right-click menu (resume, pause, force start, recheck, announce, open folder, copy magnet, export .torrent, set location, queue order, label, remove with or without files).
- ✅ Detail tabs: General (hashes, sizes, ratio, availability, times, piece map), Trackers (add, remove, announce), Peers (address, client, progress, speeds, flags; add and ban), Content (per-file priority) and Options (limits, seeding rules, label, in-order, super seeding).
- ✅ Add dialog (magnet links, .torrent links and files, folder, label, paused, in-order, force start, per-file choice for one .torrent) and Create dialog (piece size, trackers, web seeds, private flag, v1 / hybrid / v2, optional seeding).
- ✅ **Torrent settings** dialog with all ~75 options in five tabs, restore defaults, saved in the database.
- ✅ Magnet links pasted in the link box are offered to the Torrents page and never become video cards. Torrents are saved on exit and resumed on the next start.
- ✅ `tests/test_torrents_ui.py` (19 tests). Fixed on the way: engine paused-on-add no longer shows as Queued.
- ⚠️ Needs `pip install libtorrent`; without it the page explains this. Run only on Linux here: please test on Windows.

### 🧲 Torrents in the API and CLI (stage 2 of 3)

- ✅ `/v1/torrents` routes (list, add, detail with files, trackers, peers and piece map, remove, 14 per-torrent controls, settings) documented in `docs/API.md`. Magnet and `.torrent` links sent to `/v1/downloads` go to the torrent engine.
- ✅ CLI: `--url magnet:...` or a `.torrent` path downloads and exits; `--seed-minutes N` / `--seed-ratio R` keep seeding first; exit code 3 on `--timeout`.
- ✅ Torrent creation defaults to v1 (no padding files); `version="hybrid"` and `"v2"` available. Padding files in downloaded hybrid torrents are hidden from file lists.
- ✅ `tests/test_torrent_api.py` (12 tests) and 2 more engine tests.

### 🧲 BitTorrent engine (stage 1 of 3)

- ✅ `src/core/downloads/torrent.py`: a torrent client on libtorrent 2.1 with no Qt. Magnet links, .torrent files and links to them; per-file priorities (skip, low, normal, high, max); sequential download; trackers (add, remove, replace), peers (list, add, ban), web seeds; per-torrent speed, connection and upload-slot limits; seeding ratio and time limits (global or per torrent) with pause or remove on reaching them; queue limits (downloads, seeds, total, checking) and queue order; force start; recheck and re-announce; move data; labels; export .torrent and magnet; torrent creation (piece size, private flag, trackers, web seeds, comment); fast-resume so a restart carries on.
- ✅ About 75 settings in one table (download, connection, speed, BitTorrent, advanced) for the coming settings dialog: ports, UPnP/NAT-PMP, listen interface binding, proxy types, DHT/PEX/LSD, encryption, anonymous mode, TCP/uTP, alternative speed limits with a weekly window, IP filter file and ban list, disk and hashing threads, timeouts and more.
- ✅ `tests/test_torrent_engine.py`: 19 tests, including a real transfer between two engines on this computer with a checksum comparison.
- ⚠️ Needs the `libtorrent` package (added to `requirements.txt`, build spec updated). The app still starts without it. Not yet connected to the queue, API or window, and not yet run on Windows.

### 🌐 Browser extension: capture while the app is closed, store listing

- ✅ New setting "Start Media Downloader in the background when the browser extension sends a link and the app is closed" (off by default). The browser host then starts a window-less service (`--serve`), waits up to 20 seconds for it, and queues the link. A fresh service's new API token is picked up automatically. Tests in `tests/test_start_on_demand.py`.
- ✅ `docs/STORE_LISTING.md` (descriptions, permission justifications, privacy answers) and `tests/test_extension_package.py` (manifest, icons, referenced files, every permission explained).
- ⚠️ Close the background copy from Task Manager before opening the app window; the two are not yet coordinated.

### ♿ Accessibility names

- ✅ Every interactive control now has a name a screen reader can announce: buttons use their text or tooltip, inputs their label, placeholder or group title, tables and lists their window title, cells their row and column. Applied automatically the first time each window opens (`kit.audit_accessibility`). `tests/test_accessibility.py` checks the main window and the Queues dialog have no unnamed control.

### 🪞 Mirrors for file links

- ✅ A file link can carry alternate addresses (CLI `--mirror URL`, repeatable; API `"mirrors": [...]`, up to 8, one link per request). They are tried in order when the first fails, or serves bytes that fail the SHA-256 check. Each mirror gets only its own cookie. Tests in `tests/test_mirrors.py`.

### 🔎 Sidecar checksum lookup

- ✅ File links can look for `NAME.sha256` or `NAME.sha256sum` beside the link and verify the download against it (CLI `--find-checksum`, API `"find_checksum": true`). A hash is used only when its line names the file (or the file holds one lone hash). Tests in `tests/test_sidecar_checksum.py`.

### 🧱 Source consolidation (94 modules to 13, no behaviour change)

- 🔄 `src/core` is now 6 modules (`base`, `utils`, `media`, `queue_manager`, `services`, `integration`) and `src/ui` is 8 (`kit`, `lists`, `dialogs`, `panels`, `tools`, `main`, `main_parts`, plus the entry point), each a few thousand lines with banner comments marking the old module boundaries. See the table in README.md.
- 🔄 `main.py` (8,700 lines) is split into `main.py` and `main_parts.py` (a mixin class plus the update checker). Methods that tests patch by name stay in `main.py`.
- 🔄 The MCP server now starts with `python src/core/system/integration.py mcp` (was `core/mcp_server.py`); update your MCP client config. The browser native host is unchanged (`main.py --native-host`).
- 🐛 Two helpers that existed twice (`find_ffmpeg`, `format_count`) are now single definitions.
- 🔄 Everything under `ui` now imports flat (`from tools import ...`), so no module can be loaded twice under two names.

### 🔎 Re-audit and a proxy fix

- 📝 The audit doc has a new section 13 (17 November 2026): the other managers as documented now, what we have, 20 gaps with verdicts, and a build order. Roadmap items 23 to 29 added from it; item 8 corrected to partly done.
- 🐛 The proxy setting now reaches plain-file jobs (the job builder did not copy it, so the direct engine ignored it). Test added.
- 🧹 Removed a stray `err.txt` that a smoke test had left in the repository.

### 🌐 Browser extension tested in a real browser

- 🧪 `tests/test_browser_extension.py` loads the unpacked extension into a real Chromium (Playwright, persistent profile) with the native-messaging host registered, and checks: the extension id matches the pinned key; a status request travels extension -> native host -> local API; the video button queues the page; browser-download takeover is off by default, then works when switched on; a wrong API token is reported and nothing is queued. Linux only for now (Windows uses the registry); skipped when Playwright or Chromium is missing.

### 🗄️ SQLite storage for history and the queue

- ✨ Download history and the saved queue now live in one SQLite file (`mdu.sqlite3`, next to the old history file) in WAL mode. Every save is a single transaction, so a crash or power cut can no longer leave a half-written file.
- ✨ The 1,000-entry history cap is now 20,000 entries. Old JSON files are imported once on first start and kept as `.migrated` backups; a stale copy is never imported twice.
- ✨ The headless server appends one row per finished download instead of rewriting the whole history.
- 🔄 Settings, cookie profiles and other small files stay as atomic JSON with backups.
- 🧪 `tests/test_sqlite_storage.py` (9 tests): round trip, order, the new cap, one-time import, concurrent writers, queue state, and a corrupt database file not crashing the app.

### 🖥️ Headless core (no Qt)

- ✨ The download core now runs with no Qt at all: `HeadlessCore` (queue manager, a single dispatcher thread, saved settings) and `SettingsPanel`, which answers the same questions as the options panel straight from the settings file.
- ✨ `python src/core/system/integration.py serve [--port N]` runs the local API with no window (same token file, same routes). `python src/core/system/integration.py cli ...` is the same batch CLI as `--cli`.
- 🔄 `main.py --cli/--url/--urls-file` now exits before PySide6 is imported, so a server or a scheduled task needs no display and no Qt install. Job building (`build_download_job`, `build_direct_job`) moved from `ui/system/tools.py` into `core/downloads/queue_manager.py`.
- ✨ The headless API server writes finished downloads to the history file. (The batch CLI still does not; it reports results on stderr and by exit code.)
- 🧪 `tests/test_headless.py`: options built from settings match the window panel's for six settings sets; a file downloads end to end through the headless core; importing the core never loads Qt.

### 🚦 Shared network policy and per-server connection cap

- ✨ New `HostLimiter`: all direct downloads share one cap on simultaneous connections per server (default 8). Every file always keeps at least one connection, so a busy server slows files down but never starves them.
- ✨ A server that answers 429 or 503 gets its cap halved; it climbs back one connection every 30 seconds without complaints.
- ✨ New `NetworkPolicy` carries proxy, headers, speed limit and cap for a job; the direct engine now honours the proxy setting.
- 🧪 `tests/test_network_policy.py` (6 tests); engine tests reset the shared limiter so one test's 429 cannot throttle the next.

### ⬇️ Direct files in the queue (engine stage 2)

- ✨ Plain files (archives, installers, disk images, documents) now download through our own segmented engine as a normal queue item: progress, pause/resume, cancel, retry, history, speed limit and per-domain cap all work like any other download. New `core/downloads/direct_worker.py` has the same interface as the yt-dlp worker, so `QueueManager` starts either kind.
- ✨ Link routing (`core/net/link_router.py`): a link goes to the direct engine only when its path ends in a known file extension and no yt-dlp site extractor claims it. Everything else still goes to yt-dlp. The CLI and the local API use this automatically.
- ✨ Finished direct files are marked verified (SHA-256 when one was given, size always) so the media verifier is not run on archives.
- 🔄 `ui/job_builder.py` gained `build_direct_job`; credentials-bearing headers (`Cookie`, `Authorization`) are never stored in the queue file for direct jobs.
- 🧪 New `tests/test_direct_queue.py` (11 tests: routing, completion, checksum, cancel, pause/resume, errors).

### ⬇️ Direct-file download engine (stage 1)

- **`core/downloads/direct_download.py`** (Qt-free): plain http(s) downloads with several connections and **work stealing** (an idle
  connection splits the largest remaining part, so every connection stays busy to the last byte), **crash-safe resume**
  (progress in `<file>.mdu`, reused only if the server still reports the same size and ETag/Last-Modified), automatic
  one-connection fallback when a server ignores Range, `429`/`503` back-off that lowers the connection count, retries with
  exponential delay, a total speed limit, cancel, optional SHA-256 check, safe file names (RFC 5987 names, no path
  traversal, Windows reserved names) and an atomic rename at the end. Existing files are never overwritten.
- Tested against a local fault-injecting server (dropped connections, 503s, no Range, redirects, changed file, corrupt
  state). Wiring into the queue, history and UI is the next step.

### 🌐 Browser extension and native-messaging host

- **Extension** (`extension/`, Manifest V3): context-menu entries for links, media and pages; a toolbar popup with
  connection status and **Download this page**; an optional button over videos (on by default, switchable); and an
  optional **Take over browser downloads** mode (off by default) that cancels the browser's own download only after the
  app has accepted the link, so it falls back to the browser when the app is closed.
- **Native host** (`core/native_host.py`, no Qt, standard library only): started by the browser with
  `main.py --native-host`; forwards `status`, `queue` and `add` requests to the Local API using the saved token, so the
  extension never sees the token.
- **One-click setup:** *Settings → Automation → Set up browser integration* writes the host manifests and the per-user
  registry entries for Chrome, Edge, Brave and Firefox (no administrator rights) and enables the Local API. The extension
  id is pinned with a `key`, and the host only accepts that extension. See [docs/BROWSER_EXTENSION.md](docs/BROWSER_EXTENSION.md).
- The extension folder is bundled by the PyInstaller spec.

### 🔌 Local REST API and MCP server

- **Local REST API** (`core/api_server.py`, off by default): *Settings → Automation → Local API*. Listens on
  `127.0.0.1` only (default port 8765) and needs `Authorization: Bearer <token>`; the token is created on first use and
  can be copied with **Copy API token**. Routes under `/v1`: `status`, `downloads` (list, add, get, pause, resume,
  cancel, retry, remove), `queue/{pause,resume,cancel,retry-failed}` and `history`. Details in [docs/API.md](docs/API.md).
- **MCP server** (`core/mcp_server.py`, standard library only): a stdio bridge that lets AI assistants add, list, pause,
  resume, cancel, retry and remove downloads, control the queue and search history through the API.
- **Shared job builder** (`ui/job_builder.py`): the CLI and the API now build downloads from the saved options in one
  place, so a scripted download uses the same format, container, subtitles, proxy, headers and cookies as the window.
- **Roadmap:** new [ROADMAP.md](ROADMAP.md) tracks the plan and progress.
- **Security of the API:** loopback bind, constant-time token check, `Host` check against DNS rebinding, `Origin`
  refused unless allow-listed (web pages cannot drive it), 1 MB body cap, at most 200 links per request, links must be
  valid http(s), and only plain fields of each download are returned.

### 🖥️ Headless CLI and automation

- **Command-line mode:** `python main.py --cli --url URL [--url ...]
  --urls-file FILE --folder PATH --profile NAME --profile-id ID
  --dry-run --quiet --timeout SECONDS`. It reuses `QueueManager` and
  `DownloadJob`, writes history like the GUI, and exits with
  `0` (all succeeded), `1` (any failure) or `2` (bad arguments).
- **Full profile support:** `--profile` / `--profile-id` apply the whole
  profile, not just the folder and filename template. Format, container,
  audio extraction, subtitle, thumbnail, metadata, SponsorBlock and clip
  options come from `OptionsPanel.build_media_options()`; retry policy,
  request pacing, aria2c, HTTP headers, download archive and IP-force
  options are applied too. `builtin:podcast_mp3`, for example, now
  produces an MP3 with embedded cover art instead of a plain video
  download.
- **Dry run:** `--dry-run` prints `would queue: <url>` for each accepted
  URL and exits `0` without downloading.
- **URL lists:** `--urls-file` reads one URL per line; blank lines and
  `#` comments are skipped.
- **`mdu://` links:** `mdu://add?url=<link>` (also `?u=`, case-insensitive
  scheme) is recognised from the clipboard and the command line and
  invalid payloads are rejected. *Registering the scheme with the OS is
  an installer task and is not done yet.*

### 🩺 Diagnostic tooling

- **Diagnostic bundle exporter** (File → "Export diagnostic bundle..."):
  shows exactly what will be included before writing a zip containing
  `versions.txt`, scrubbed settings, a status-only queue summary (no URLs,
  titles or paths; private items shown as `<private>`), cookie profile
  names and sources only, and rotated logs. It uses the same
  `scrub_settings_for_export` as the comprehensive export, so folder,
  download-archive path, source address and all secrets are left out.
  Intended for bug reports.
- **Crash-recovery dialog:** a sentinel file is written at startup and
  removed on clean exit. After an unclean exit, the next launch reports
  how many queue items and history entries were restored. The sentinel is
  written *after* `DownloaderWindow.__init__`, so the dialog only appears
  after a real crash.
- **curl-cffi in Diagnostics:** the yt-dlp check now shows the installed
  curl-cffi version (or "not installed"), and `curl-cffi` is listed in
  `requirements.txt`. A missing or mismatched curl-cffi makes some
  WAF-protected sites answer `410`/`403` in the app while the command
  line works, and this makes that visible.
- **Guided dependency repair hints** in the Diagnostics Center for yt-dlp,
  ffmpeg, FFprobe, aria2c and Deno, shown as an extra line under any
  failed test. Text only; there is no guided install.
- **Error banners with one-click actions:**

  | Error | Action |
  |---|---|
  | Rate limit (429) | Open network options |
  | Region blocked | Open network options |
  | Expired URL | Re-check link |
  | Extraction failed | Update yt-dlp |
  | DRM protected | Open page in browser |

### ♿ Appearance and accessibility

- **Layout direction** (Auto / Left-to-right / Right-to-left) in
  Settings → Appearance. Applied at runtime, saved and restored.
- **Colour-blind-safe status indicators:** queue card, queue tree, history
  card and error chips show a distinct glyph beside the text:

  | `○` queued | `▼` downloading | `◐` verifying | `⏸` paused |
  |---|---|---|---|
  | `✓` done | `✗` failed | `✕` canceled | |

- **Colour-blind-safe chart legends** on the Statistics page: `✓ Success` /
  `✗ Failed` on the trend chart, `▰ Bytes` on the data chart and
  `● Downloads` on the line chart.
- **Banner level chip:** warning and error banners show a text chip
  ("Warning" / "Error") next to the icon, so the level never depends on
  colour alone.
- **Font-size selector** (90 % / 100 % / 115 % / 130 %) in
  Settings → Appearance. Invalid persisted values fall back to 100.
- **Locale-aware numbers and dates** in the Statistics page and history
  (`format_count_localized`, `format_date_localized`), with an English
  fallback when Qt locale data is unavailable.
- **Theme-aware login-success hint** in the in-app browser
  (`_success_color()` reads the current palette) instead of a hardcoded
  light-theme hex.
- **Linux platform polish:**
  - `reduced_motion_enabled()` reads
    `gsettings org.gnome.desktop.a11y.interface reduce-animation` on
    Linux, in addition to the Windows and macOS paths.
  - `high_contrast_enabled()` reads the GNOME high-contrast flag and the
    GTK theme name.
  - `_detect_system_dark_mode()` queries
    `gsettings org.gnome.desktop.interface color-scheme` and
    `kreadconfig6 General ColorScheme`.
  - Sleep and shutdown use `loginctl suspend` / `loginctl poweroff` first
    (no root needed) and fall back to `systemctl`.

### ⬇️ Download options

- **Size cap:** `filesize_approx<=?N` clause applied to both the
  `bestvideo` side and the `best` combined fallback. Unknown sizes pass
  the filter (documented as "may exceed cap"), and a banner reports when
  the cap cannot be enforced.
- **Reverse playlist order:** checkbox in `PlaylistDownloadDialog`;
  reverses queue order while keeping each entry's original
  `%(playlist_index)` for filename templates.
- **Skip already downloaded:** `download_archive` is passed to yt-dlp; the
  path round-trips through settings and download profiles.
- **Channel tabs** (Videos / Shorts / Live) in `PlaylistDownloadDialog`
  for channel URLs; switching a tab triggers a fresh flat extract of that
  listing via `build_channel_tab_url`.
- **Filter-mismatch handling:** when a Simple-mode filter (fps / vcodec /
  acodec) matches no format, a persistent banner names the offending
  values, and a prompt before queueing offers **Relax filter**, **Skip this
  link** or **Cancel** (`Esc` cancels the whole batch). "Reset to Any" is
  available on the tab.
- **Format fallback ladder:** when a link's exact requested `format_id` is
  no longer offered, a dialog appears before any download starts and
  offers the closest substitute (same codec and height, then nearest
  height), skip this link, or cancel the batch. Closing the dialog cancels.
- **Technical format table** in the Link Info dialog: 12 sortable columns
  (ID, type, resolution, fps, video codec, audio codec, bitrate, size,
  channels, sample rate, HDR, container).
- **Chapters tab** in the Link Info dialog, added only when the extractor
  reports chapters. Derives chapter duration when the extractor doesn't
  supply one.
- **Network controls** in Advanced options → Network: Referer, custom
  headers (multi-line, one `Name: value` per line), force IPv4/IPv6 and
  source address. All are re-injected on restart and retry via
  `_current_session_options`, so restored items behave like newly queued
  ones.
- **Request pacing:** `min_request_interval_ms` / `max_request_interval_ms`
  (0 to 60000 ms) in Advanced options → Network, passed to yt-dlp's
  `sleep_interval` / `max_sleep_interval`. Both spin boxes are saved and
  restored; `0` means no artificial delay.
- **Queue size estimate:** the queue summary shows "N GB left", now
  including the estimated size of queued items
  (`estimated_size_bytes` is carried through enqueue, restore and retry).
  The pre-download size chip and the queue total use one source of truth.

### 🎬 Media processing

- **Audio processing tools** (Tools → Audio Processing): channel
  remap/downmix, sample-rate conversion, volume adjustment, fade in/out,
  silence trim (leading and trailing, interior pauses kept), EBU R128
  two-pass loudness normalisation, ReplayGain 2.0 tag writing
  (non-destructive), combination filter chains, and podcast / music /
  audiobook profiles.
- **Video processing tools** (Tools → Video Processing): resize, fps
  conversion, codec/bitrate change, compression presets, crop / rotate /
  flip, split by time or size, HDR→SDR tone-mapping (zscale / libplacebo),
  deinterlace (yadif / bwdif), hardware encoders (NVENC / QSV / AMF /
  VideoToolbox / VAAPI), size-targeted two-pass encoding and frame
  interpolation.
- **Hardware encoders are verified before use:** an encoder that ffmpeg
  lists but cannot actually run (for example NVENC without a GPU) is
  skipped and the job falls back to software encoding.
- **Subtitle delivery modes:** one dropdown for sidecar / embed / burn-in
  replaces the old "Embed subtitles" checkbox. Burn-in uses a custom
  `BurnSubtitlesPP` registered with yt-dlp; it falls back to embed for
  multi-language selections and to sidecar for audio-only downloads.
- **Sidecar and embed options:** comments (`getcomments`), `.info.json`
  (`writeinfojson`), `.description` (`writedescription`) and thumbnail
  format (Original / JPG / PNG via `FFmpegThumbnailsConvertor`).
- **Two-pass loudness analysis**, ReplayGain tag writing via mutagen for
  M4A/MP4, and a two-stage trim-then-fade pipeline so fade-out starts from
  the trimmed length instead of the original.

### 🗂️ Organisation

- **Auto-categorisation** (Settings → Downloads): four category folders
  (Music / Podcasts / Tutorials / Other) with user-editable names.
  `detect_content_category()` prefers the extractor's own category, then
  title keywords (word-bounded, with contextual patterns for
  `ft.` / `ep` / `new single`), then a duration and uploader hint, then
  "other".
- **Auxiliary-file subfolders:** four checkboxes route subtitles,
  thumbnails, info.json and descriptions to `Subs/`, `Thumbnails/` and
  `Metadata/` via yt-dlp's `paths` option.
- **Custom folder names** for the "By type (Videos/Audio)" organisation
  mode in Settings → Downloads. Names are sanitised at use time (path
  traversal is stripped by `sanitize_filename`).
- **Site profiles** (hostname → download profile) with "Default for site"
  on the Download page, File → "Site profiles...", and a
  `_site_profile_applied` context manager wrapping folder resolution,
  duplicate check, option building and playlist enqueues. The `builtin:`
  prefix is preserved for shipped profiles.
- **History improvements:** full-text search now covers video
  descriptions; media files offer **Play** (other files **Open File**);
  dates are localised; the duplicate cleaner suggests which copy to keep.

### 📤 Reports, exports and notifications

- **Queue report** (Queue page → More → Export report): JSON / CSV / HTML.
  Excludes private items; CSV prefixes `=`, `+`, `-`, `@` cells with `'`
  to defuse Excel formula injection; HTML escapes `<script>`; an empty
  queue is handled per format.
- **Job files** (File → "Export job file..." / "Import job file..."): save
  URLs plus a scrubbed options snapshot as `*.jobs.json`. Export strips
  proxy, cookie file, user agent, referer and custom headers; import
  rejects newer schema versions, empty job lists and malformed JSON.
- **Comprehensive export/import** (File → "Export everything..." /
  "Import everything..."): settings (with `folder`,
  `download_archive_path`, `source_address` and all credentials
  stripped), download profiles, cookie profiles (paths stripped), URL
  rules, site profiles and ignored URLs.
- **Storage cleanup dialog** (from the low-disk banner or toast): delete
  only orphaned `.part` files, delete the oldest completed downloads, or
  open the folder. Deleted files are marked
  `verification_status="unavailable"` in history and their `file_path`
  is cleared; the history save is flushed immediately.
- **Optional webhook notifications** (Settings → Automation): HTTPS-only
  URL (plain `http://` is dropped), event checkboxes (per download, queue
  complete, queue failed), POST runs on the heavy pool through the proxy
  opener, failures are logged only, and private items send nothing.
- **Private session indicator:** a `🔒 Private session` chip and a
  "Wipe this session" button appear in the top bar while private mode is
  on. Wipe clears the URL box, the developer log, and the link and
  thumbnail caches; history, settings and cookie profiles are untouched.
- **Queue completion actions** (Settings → Automation): do nothing /
  sleep / shut down, with a configurable delay (10 to 600 s), a
  confirmation dialog on enabling, a cancellable countdown banner, and no
  firing while paused or on a metered hold.

### 🔁 After-download rules and subscriptions

- **After-download rules** (Settings → Automation → "After-download rules..."): ordered rules run on each finished
  download — **convert audio** (mp3 / m4a / opus / flac), **remux** (mp4 / mkv) or **move**. Rules can be limited by
  audio/video, website and minimum size. Output goes to a temporary file first; existing files are never
  overwritten; the original is removed only after success unless "keep original" is set; a failed step stops the
  chain and leaves the download untouched. History and the queue item update to the new path, format and size.
  Private downloads never run rules.
- **Post-download program field:** the long-standing `post_download_command` setting now has a text box in
  Settings → Automation (`{file}` is the finished path; no shell).
- **Subscriptions** (Settings → Automation → "Subscriptions..." or the command palette): watch a channel or
  playlist for new uploads. Per-subscription interval, include/exclude keywords, minimum/maximum length and mode.
  *Tell me* shows a toast with **Review** (puts the links in the link box); *Automatic* queues them when the link
  box is idle and otherwise falls back to the toast. The first check only records what exists (optionally "also
  grab the latest N"). One subscription is checked at a time, about 45 s after start and every 10 minutes for due
  ones; failures retry hourly. Stored in `.ytdlp_gui_subscriptions.json`.

### ✨ Everyday usability

- Drag links, text or files onto the window; the window remembers its size and last page.
- Command palette and **settings search**; compact / comfortable density; contextual help tooltips.
- Failed cards and the queue offer one-click fixes and **Retry with...**; bulk actions on selected items
  (priority, retry); Enter / Ctrl+R shortcuts.
- **Undo** after clearing the link box or the history.
- **Filename template builder** with live preview; **free-space check** before large batches;
  **"New only"** selection in the playlist picker.
- First-run tour with a setup check.

### ⏰ Automation

- **Recurring schedules:** `"22:00 daily"`, `"22:00 weekdays"`,
  `"22:00 weekend"`, `"22:00 mon,wed,fri"`. One-shot `"HH:MM"` is
  unchanged. The pin is stored as an absolute datetime and re-armed after
  a fire drains; stale pins are recomputed on restart.
- **Metered-connection hold** (Settings → Automation): uses
  `QNetworkInformation`'s `isMeteredChanged` signal; "Resume All" clears
  the hold as an explicit override. The status line and tray tooltip show
  "metered".
- **Bandwidth schedules** (time-of-day speed limits) and **per-site speed
  overrides**, with a two-tab editor (Time-based / Per-site). Wrapping
  ranges (for example 22:00–06:00), `limit_kbps = 0` meaning unlimited,
  and a blank limit meaning "inherit" are all supported.
- **Clipboard watch and watch folder** continue to feed the URL box; the
  watch folder also supports `.url` and `.list` files, and paths are
  re-validated on every poll.
- **Search-in-sites dialog** that builds `ytsearchN:query` expressions
  accepted by `validate_url`.

### 🎛️ Presets and profiles

One-click download presets, each a built-in profile in the Profile
dropdown on the Download page:

| Preset | What it does |
|---|---|
| **Podcast MP3** | Mono, 128 kbps, embedded cover art, no sidecars |
| **Phone-friendly MP4** | 720p H.264 + AAC in MP4 |
| **Archive MKV** | Best quality + subtitles + chapters + info.json |
| **Music MP3 320** | 320 kbps, embedded cover art |
| **Podcast Mono** | Mono, embedded cover art |
| **Archive MP4** | Best-compatibility archive: subs + chapters + info.json in MP4 |
| **Phone-friendly MP4 (480p, smallest)** | 480p, smallest files |

Per-site speed limits are editable in the UI (Per-site tab in the
Bandwidth dialog). Blank rows are dropped on save, and `None` values in a
persisted file mean "no override" rather than "unlimited".

### 🧰 Dependency and platform checks

- **Dependency version checks:** yt-dlp ≥ 2024.01.01 and FFmpeg ≥ 5.0 fail
  with an update hint below those versions.
- **Portable mode** (`portable.flag` beside the executable): every state
  file goes under `data/`; the folder is created on first write. Detection
  tests for the `portable.flag` file itself instead of comparing
  `APP_DATA_DIR` to `$HOME`, which would have reported "portable" for
  every Linux user once the XDG data folder was added.
- **Linux data-folder migration:** on the first launch under
  `~/.config/mdu`, the old `~/.ytdlp_gui_*` files and the login-cookie
  folder are copied once (never overwriting, old files left in place),
  with a toast. It only runs on Linux when the new folder has no settings
  file yet and the legacy home folder has one.

### 📎 Misc

- `assets/ICON.ico` is used for the window title bar, Windows taskbar (via
  `AppUserModelID`), Alt+Tab, system tray and the installer's file
  associations.
- Pre-download preview shows the estimated file size in the format summary
  chip under each link card.
- README, `packaging/build.spec` (PyInstaller) and `packaging/installer.iss`
  (Inno Setup).
- **Test suite:** new `tests/test_phase1_regressions.py`,
  `test_phase5_regressions.py`, `test_phase67.py`, `test_part2.py`,
  `test_video_processing.py`, `test_audio_processing.py`,
  `test_queue_manager.py`, `test_stats.py`, `test_persistence.py`,
  `test_utils.py` and `test_ui.py`. The audio and burn-in tests also run
  against real ffmpeg when it is installed (trim keeps the interior pause,
  tag-only keeps audio bytes identical, loudnorm with a volume change
  lands on target, burn-in changes the video).

---

## 🛠️ Fixed

### 🧪 A test that depended on the time of day

- ✅ `test_closed_window_holds_and_open_window_runs` in `test_named_queues.py` read the real clock for its queue window (22:00 to 06:00), so it failed between 06:00 and 22:00. It now fixes the window as open.

### 🧲 Torrent General tab

- ✅ The General tab was a flat list with a blank piece map, empty rows for fields a torrent doesn't have, and "Unknown" shown for 0 bytes downloaded or uploaded. It now has a progress bar and a drawn piece map on top, then two columns (Transfer, Torrent). Comment, Completed and Error rows appear only when they have a value, 0 bytes reads "0 B", and with nothing selected it says so.

### 🪟 X-button choice is saved at once

- ✅ The "When the X button is clicked" setting was written only on a clean exit, so if the app was killed or closed from a terminal (common with tray mode) it reverted to "Always minimize to tray". It is now saved the moment you change it. Test: `CloseBehaviorPersistenceTests`.

- **Subtitle burning with an apostrophe in the file name** (for example `Don't Stop.srt`) no longer breaks the ffmpeg
  filter.
- **Leaked temporary files on HTTP errors:** `HTTPError` responses (such as the expected 404 for a missing checksum
  file) are now closed, which removes the `ResourceWarning` on Python 3.15.
- **Test suite:** ffmpeg-, `tzset`- and Windows-specific cases skip or adapt correctly; the offscreen Qt notices
  *propagateSizeHints* and *window opacity* are silenced.

### ⚠️ Notable fixes

- **Two-pass size-targeted video encoding works again.** The CRF value was
  left behind as a stray argument (`-preset medium 23 -pass 1 ...`) and
  ffmpeg failed with "Error initializing the muxer". A 0.3 MB target now
  produces a valid file.
- **WebM + H.264/H.265 no longer fails.** WebM only holds VP8/VP9/AV1, so
  the output is written to `.mkv` with a note, and the source file is left
  untouched.
- **HDR→SDR tone-mapping no longer fails on untagged sources.** If the
  source has no HDR colour metadata, the tone-map step is skipped with a
  note instead of ffmpeg failing with "no packets".
- **Crash-recovery dialog no longer appears on every launch.** The
  sentinel is written *after* `DownloaderWindow.__init__` rather than
  before, so the constructor reads the previous session's flag instead of
  the one the current launch just wrote.
- **Headless CLI honours `--profile` / `--profile-id`.** Options are built
  through `OptionsPanel.build_media_options()` and the full network /
  retry / archive surface, so a profile's format, container, audio
  extraction, subtitle, thumbnail, metadata, SponsorBlock and clip
  options are actually applied.
- **`Esc` on the filter or format fallback dialog now cancels the batch**
  instead of silently skipping the link.

### 🎛️ Audio and video tools

- **Audio and video processing dialogs no longer hang on completion.**
  Cross-thread progress and done notifications use Qt `Signal`s rather
  than `QTimer.singleShot`, which scheduled on the wrong event loop.
- **Audio tool preserves video streams in video containers.** `-c:v copy`
  is added for `.mp4` / `.mkv` / `.webm` and similar; `-vn` is added for
  audio-only outputs. The previous behaviour re-encoded video to H.264 or
  dropped it, depending on the container.
- **Close button in audio and video dialogs asks before cancelling.**
  `close()` (which fires `closeEvent` and the "cancel the current batch?"
  prompt) replaces `reject()`, which skipped the prompt.
- **Same-name outputs no longer overwrite.** `s.mp3` and `s_1.mp3` are
  produced when two inputs share a basename; the video tool uses the same
  de-duplication.
- **"Copy" codec plus a filter upgrades to H.264 instead of aborting.**
  `_pick_encoder` returns `libx264` (and a log note) when the user chose
  "Copy" but a filter is pending.
- **Splitting with stream copy** now explains in the tooltip that cuts can
  only happen at keyframes, so part lengths may differ from the target.

### 🗂️ Queue, history and categorisation

- Category detection over-categorisation: `"New EP"` is no longer
  misclassified as a podcast and `"6 ft tall shelf"` is no longer
  misclassified as music. `ep` / `ft` are recognised only via contextual
  patterns.
- Verification failures no longer auto-retry.
- Trailing `source_address` / `force_ipv4` / `force_ipv6` are cleared on
  restored items when the user has cleared them.
- Queue reports exclude private items and CSV-escape formula injection.
- Pause during post-processing shows "Pausing... (after
  post-processing)", and a second Pause click no longer downgrades the
  status message.
- `apply_session_options` no longer short-circuits on empty input.
- `retry_policy` defaults no longer need a `QueueManager` instance to
  read.
- HTTP 429 auto-retries again (`rate_limit` maps to "Retry HTTP").
- Site profiles now apply to playlist enqueues and to folder resolution,
  duplicate check and option building for single videos.
- Built-in download profiles apply correctly when set as the default for a
  hostname (the `builtin:` prefix is preserved).

### 🖥️ Interface and platform

- Login-success hint follows the current theme's success green.
- Minimize (button, taskbar icon, `Win+Down`) no longer hides the app to
  the tray. Only the X button hides to tray.
- Channel tab buttons on the playlist dialog no longer crash.
- `VideoTabWidget.set_result` and friends no longer crash with `KeyError`
  on partial result dicts.
- `QNetworkInformation.load()` deprecation warning is gone, and
  `_qnetinfo` is initialised before `_build_ui()`.
- Login browser (`browser_login.py`) deletes its `QWebEnginePage` before
  the `QWebEngineProfile`, silencing the "Release of profile requested but
  WebEnginePage still not deleted" warning and preventing orphaned
  Chromium processes.
- Linux: the app-update path preserves the executable bit on the extracted
  binary.
- Portable detection: `IS_PORTABLE` tests for `portable.flag` instead of
  `APP_DATA_DIR != $HOME`, so Linux users on `~/.config/mdu` are no longer
  falsely reported as portable.

### 🔌 Diagnostics, import and export

- Diagnostics `_probe_url` uses `.open()` when handed an `OpenerDirector`
  and `.urlopen()` only when it wasn't.
- `list_yt_dlp_extractors` no longer prints the
  `YoutubeClipIE does not have attribute WORKING` diagnostic, and the
  Supported Sites dialog shows the full extractor list again.
- Importing "Export everything" preserves local cookie-profile file paths.
- Comprehensive export also strips `folder`, `download_archive_path` and
  `source_address`.

---

## 🔄 Changed

- Dependencies updated: cryptography 51.0.1, yt-dlp 2026.12.6, yt-dlp-ejs 0.9.0, curl-cffi, idna, pyppmd, texttable, playwright, pyinstaller-hooks-contrib; cosign-installer 4.1.4 (cosign itself stays pinned at v3.0.1).

- Diagnostics Center shows per-tool version-mismatch errors with
  actionable upgrade instructions.
- Job files: export scrubs credentials; import rejects future schema
  versions and empty job lists.
- Close-to-tray behaviour is a three-value `close_behavior` setting
  (`tray_always` / `tray_if_active` / `quit`), migrated from the boolean
  `minimize_to_tray`. The old key is kept in sync on save.
- `QueueManager.set_speed_limit_provider` accepts a provider that is
  either zero-argument or one-argument (the item's URL), so per-site
  limits and time-of-day schedules can consult the URL.
- `QueueManager.has_unfinished_work()` is now public.
- `BandwidthScheduleDialog` handles both time-based schedules and per-site
  speed limits (two tabs), and its description now states that a schedule
  or per-site change takes effect on the next download that starts.
- `requirements.txt` now lists `curl-cffi`.

## 🧹 Removed

- Unused `SCHEDULE_RULES_PATH` constant.

## 🔒 Security

- **External review fixes:** folder-picker and integration paths refuse UNC, device and sensitive folders;
  Basic-auth logins are only sent over https (or to local hosts); archive extraction caps member count and
  size; the local API honours URL rules; `--netrc-location` is denied in raw options; file openers refuse
  network paths; Windows password encryption calls have typed prototypes; `.bat`/`.cmd` post-download
  commands refuse file names containing shell characters; a public server can no longer redirect a direct
  download onto an internal address.

- **Settings import asks before keeping a webhook URL**, in addition to the
  existing prompt for `post_download_command`. A hand-made settings file
  could otherwise make the app POST every finished download's title to an
  address you don't control. If you decline, the previous webhook URL and
  events are kept.
- Updates are only fetched from trusted hosts (`github.com`,
  `githubusercontent.com`), verified against a SHA-256 sidecar when the
  release publishes one, and extracted with a zip-slip guard that skips
  entries escaping the app folder.
- Private items are excluded from queue reports, webhooks and the
  diagnostic bundle.
- Webhook URLs are stripped from comprehensive export.
- `post_download_command` is stripped from comprehensive export and
  job files, and re-confirmed on settings import.
- The Windows AppUserModelID is set for the process so taskbar grouping
  cannot be silently reassigned.
- `site_profiles.save_site_profiles` sanitises hostnames the same way
  `load_site_profiles` does.

---

## 0.1.0 — YYYY-MM-DD

🎉 **Initial release.** Everything in the app's Phase 1–5 checklist; see the
project README for the full feature list.