# Roadmap

> Open-items ledger: [docs/ROADMAP_BACKLOG.md](docs/ROADMAP_BACKLOG.md) (updated 2026-12-15 for 0.1.3). Handoff notes: [docs/DEVELOPMENT_HANDOFF.md](docs/DEVELOPMENT_HANDOFF.md).

The one plan for Media Downloader Ultra. It replaces `FEATURE_PLAN.md`, `UPGRADE_PLAN.md`, `UX_PLAN.md`,
`IMPROVEMENT_PLAN.md` and the old roadmap table (all still in git history). Items are ranked: do the top first.
Update this file when an item changes status. Tags: **(you)** needs the owner, **(win)** needs a real Windows or macOS
machine, **(decide)** needs a decision first (listed in the backlog file under "Needs something I cannot provide").

## What has been done so far (summary)

Details are in `Changelog.md`; the finished backlog IDs and their evidence are summarised in
[docs/ROADMAP_BACKLOG.md](docs/ROADMAP_BACKLOG.md). Released: 0.1.0, 0.1.1, 0.1.2. Prepared: **0.1.3**.

- **Engines and surfaces:** yt-dlp downloads, BitTorrent (libtorrent), FTP/FTPS, headless core, `serve` and `cli`, web
  console, LAN pairing with TLS, browser extension, Docker image, systemd unit.
- **Security:** threat model; folder, path, archive and proxy checks; SSRF checks on redirects and, new in 0.1.3, on
  yt-dlp's own requests; local-network links refused from phones and the extension; secrets redacted from logs and
  diagnostics; short-lived pairing tokens; security regression suite.
- **Releases:** SHA-256 checksums signed with Sigstore (keyless); from 0.1.3 the app verifies that signature before
  installing an update, and releases carry a software bill of materials. Update integrity is tested (tampered, cut-off,
  half-finished and rolled-back installs).
- **Reliability:** durability suite, performance measured (history of 50,000 rows saves in 0.14 s; the History page
  opens in about 100 ms at 50,000 entries), API limits and deadlines (503/504 answers, `Idempotency-Key`, graceful
  shutdown), per-download activity timeline and "why is it waiting" explanations.
- **Media:** real-file tests with ffmpeg for video, audio, verification and filters; stricter verification; fixed
  post-processing order; FFmpeg version check.
- **UX and accessibility:** queue, torrents, history, settings, download page, tools cards, undo, reset buttons,
  shortcuts editor, history paging, help topics, contrast checks, screen-reader names on settings fields, exponential
  retry option, "Recommended" restores what a profile changed.
- **Maintainability:** `core/` and `ui/` packages, controllers, typed queue and history items, Ruff and mypy clean,
  coverage floor 62%, Windows runs `-W error`, one test process per file.

## Status model

Items keep their numbers when others are finished and removed, so there are gaps. Every P0 and P1 item has a **status** (planned, in progress, implemented, tested, verified, blocked), an **owner**
(you, agent, or a platform test needed), **acceptance** (what makes it finished) and **evidence** (the test, CI run or
check that shows it). "Implemented" is not "verified": only a CI run or a manual check on the real platform counts.

## P0. Release and platform reliability (do first)

| # | Item | Status | Owner | Acceptance | Evidence / note |
|---|------|--------|-------|-----------|-----------------|
| 4 | Prove the signed-update path | implemented | you + CI | the app verifies the signature (done, `core/system/release_signature.py`, tested with fakes); still to do: the first real signature. Publish 0.1.3, then check for an update from 0.1.2 and confirm the prompt says the checksums carry a valid signature; confirm the SBOM and the frozen build with the sigstore data files in CI; record exact FFmpeg, aria2c and Deno versions and hashes | 0.1.2's signature uses cosign 2's old layout and cannot be read; the workflow now pins cosign 3 |
| 5 | Python 3.12 on CI | planned | CI | a first green CI run on 3.12 (Linux) and Windows on 3.12 | Python range is 3.12 to 3.13 for source installs; packaged builds ship 3.13 |
| 6 | Packaged-app smoke test in CI | in progress | agent | build, run `--help` and `--db-check` (done), a window self test (`--self-test`: required packages, bundled icon and extension, settings, tools, main window built and every page shown, offscreen; added, informational until it passes on a runner), first-run config, update path, clean shutdown; the same on macOS and Linux builds | `tests/test_selftest.py`; Windows build step `Self test of the packaged program` |
| 7 | Windows pass (Mica/acrylic, title bar, 125–200% DPI, token file ACL) | planned | platform test | checked by eye and by test on Windows 10 and 11 | only verified on Linux so far |
| 8 | Security leftovers | in progress | agent | see the list below | LAN TLS exists (see P1 #15) |

Security leftovers under #8: DNS rebinding is already stopped for redirects (the address the socket really reached is
checked after connecting, `core/net/netpolicy.py`); what is left is the first host of a link and yt-dlp's own
connections. Policy decided and done for the API: links that point inside the network are refused from paired phones
and the browser extension unless the setting `api_allow_local_links` is on; the desktop user and the main token may
use them. Still open: the same check at connect time for yt-dlp's own connections; RAR password (`unrar` still takes `-p`; needs a
real `unrar` to test a stdin route, none is installed here); wrong-password retries (state what the intended
behaviour is first); OS keyring for saved logins (decide migration and export first).

## P1. Prove what is built, and harden the API

| # | Item | Status | Owner | Acceptance | Evidence / note |
|---|------|--------|-------|-----------|-----------------|
| 10 | Accessibility testing | planned | platform test | NVDA and Narrator walk of the main pages; 200% text; Windows high contrast; focus-order walk; tests for status glyphs and reduced motion; Settings horizontal scroll at 700 px | contrast and names are tested automatically; the rest is not |
| 12 | Web console on a real phone | planned | platform test | works at 360 px on iOS and Android browsers | CSS only so far |
| 13 | Screenshot check: implemented (informational for two or three releases, then blocking for the main pages only) | implemented | agent | before blocking: region-based comparison or crops of key controls, not only a mean over sampled pixels | the mean-difference check can miss a clipped label |
| 14 | API hardening as one task | implemented | agent | per-token requests per minute, links per minute, queue cap, expensive-operation limit (done); configurable in settings (done); tests for the limiter, the service and over the wire, plus shutdown with an idle client and with a request finishing during the drain (done); separate drain times (window 2 s, headless 10 s) and shutdown with a request waiting on the GUI thread are tested (done); still to do: request timeouts per route (a stalled client is already cut off after 15 s; a timeout cannot cancel work already started, so this needs a decision on what a timed-out request should do) | `tests/test_api_limits.py` (22 tests); not yet verified in CI or on Windows |
| 15 | LAN TLS: hardening, certificate trust UX, platform checks | in progress | agent + platform test | trust steps documented per system; expiry and renewal tested | HTTPS pairing and certificate renewal exist; `@lan` now also accepts 100.64.0.0/10 (Tailscale, carrier-grade NAT), tested |
| 18 | Folder and file collision tests for the API | in progress | agent | done: `tests/test_collisions.py` (taken names, hidden names, links including dangling ones, reserved and path-like names, read-only folder, the overwrite rule written in its docstring); a folder path that is an existing file is tested; still to do: Windows junctions and locked files (platform test) | arbitrary absolute folders are allowed on purpose; a link in the target name is now treated as taken |

## P2. UX gaps (user-visible polish)

Still open:

22b. "Reset this group" for the other pages (Appearance, Automation, General, Notifications): their controls act at
    once somewhere else, so each needs a "set to default" function before a reset can be offered.
24. Inline warnings instead of dialogs before queuing: "no links" and "still checking" are notices now; the large
    playlist, WebM thumbnail, dry-run, free-space and invalid-folder questions are still dialogs because they ask
    for a decision and need a design for an in-page question.
25b. Quick download on a link card (needs a way to queue one link of a batch).
26. Look: motion pass; dialogs and the first-run tour in card style; check the other colour presets by eye (needs a
    person looking at the screen).
27b. "?" help on the remaining advanced-only controls.
28b. i18n: sizes and speeds with the locale's decimal mark (they are shared with the API and the CLI, which must stay
    in English form), a right-to-left review by someone who reads it.

## P3. Features, by value for effort

30. **Browser extension:** send all open tabs, quality picker, Firefox build, store listings (`docs/STORE_LISTING.md`),
    capture while the app is closed. Also: `setTimeout` in the service worker, cancel after the native round trip.
31. **Web console:** history, torrent details, settings; live updates over SSE.
32. **CLI:** IDM-style switches, JSON output for downloads (`--doctor --json` exists).
33. **Per-download cookies and "refresh link"** for expired URLs.
34. **Torrent history rows and scan badge;** sequential mode and tracker list if missing.
36. **Per-download report:** why a link or file was blocked or flagged.
37. **Aggregate queue speed graph.**
38b. **Per-device pairing management in the window** (the API can list and revoke one device).
39. **Unified RSS feeds** for video and torrents.
40. **Background media-processing queue.**
41. **Hardware-encoder choice** (NVENC, Quick Sync, VAAPI) in presets and post rules, with software fallback.
42. **Batch with different logins** (pre-flight check).
43. **SFTP** (decide D1).
44. **Reproducible benchmarks.**
45. **Download categories and smart destinations** (media, archives, documents, installers into folders).
46. **Filename preview and conflict policy** (overwrite, skip, rename, version) shown before starting.
47. **Bandwidth profiles and queue presets** (unrestricted, balanced, background, scheduled; parallelism, per-site
    limits, speed, schedule and destination saved together).
48. **Per-download activity log** (the timeline is kept and served at `/v1/downloads/{id}/activity`; redirects, mirror changes and a window view are still to do) (redirects, retries, mirror changes, rate-limit replies, failures as a timeline);
    this and the per-download report above can share one view with the integrity details.
49. **Queue import and export** between machines, without secrets; portable-mode migration.
51. **Smaller ideas:** retry presets with a countdown; throttle or disable progress notifications; queue filter by
    source, type, status and destination; global search across queue and history; duplicate detection by file hash;
    automatic cleanup of stale partial files and sidecars; redacted diagnostic report; first-run dependency wizard.

## P4. Large or decision-gated

52. Recursive and script-rendered site grabbing (decide D2).
53. Plugin interface (decide D3).
54. Cloud destinations.
55. Translation catalogues and a language selector (on hold, D4; U10 groundwork comes first).
56. SQL-backed history and statistics (measure first, item 11).

## Not planned

Mobile app, visual crop and trim editor, built-in torrent search. (`OPTIONS` returns 501 on purpose; HTTP and HTTPS
are treated as the same link for the duplicate warning on purpose.)
