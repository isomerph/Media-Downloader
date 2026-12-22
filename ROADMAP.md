# Roadmap

> Open-items ledger: [docs/ROADMAP_BACKLOG.md](docs/ROADMAP_BACKLOG.md) (updated 2026-12-18 for 0.1.5 and the UI redesign plan). Handoff notes: [docs/DEVELOPMENT_HANDOFF.md](docs/DEVELOPMENT_HANDOFF.md).

The one plan for Media Downloader Ultra. It replaces `FEATURE_PLAN.md`, `UPGRADE_PLAN.md`, `UX_PLAN.md`,
`IMPROVEMENT_PLAN.md` and the old roadmap table (all still in git history). Items are ranked: do the top first.
Update this file when an item changes status. Tags: **(you)** needs the owner, **(win)** needs a real Windows or macOS
machine, **(decide)** needs a decision first (listed in the backlog file under "Needs something I cannot provide").

## What has been done so far (summary)

Details are in `Changelog.md`; the finished backlog IDs and their evidence are summarised in
[docs/ROADMAP_BACKLOG.md](docs/ROADMAP_BACKLOG.md). Released: 0.1.0 to 0.1.5. Prepared: **0.1.6** (tag it after merging the release PR to `main`; the version is already bumped).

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

## UI. Desktop redesign track (priority; source: the 2026-12-17 Features & Improvement Plan)

A staged redesign of the Qt Widgets interface into one coherent download workbench. It builds on the existing
controllers and core services; it does not rewrite the engines, queue model or storage, and it adds no WebView, QML or
second UI framework. Each phase leaves the app launchable, ships as its own small pull request, and keeps every
existing page route and shortcut working. Advanced controls are grouped, never removed.

| Phase | Scope | Exit gate | Status |
|-------|-------|-----------|--------|
| UI-0 | Audit and experience specification: screen inventory, routes, shortcuts, dialogs, settings ownership, duplicated or dead controls, low-fidelity layouts for Overview, Add/Analyse, Downloads, Details, History, Settings | an inventory in `docs/UI_AUDIT.md` (written, awaiting your review and the open decisions at its end); nothing can disappear by accident | in progress |
| UI-1 | (done: documented in `docs/DESIGN_SYSTEM.md`; tokens, variants, presets and contrast tests already existed) Design foundations: theme tokens, type and spacing scales, surface levels, control variants, icon rules, focus, empty/loading/error patterns, motion rules; a component gallery | existing colour presets still work; contrast and widget tests pass; no per-page copy-pasted styling | implemented (the gallery now has a variants and states section) |
| UI-2 | Application shell and navigation: sidebar, page headers, global search entry (done through the command palette), primary Add Download action, feedback placement; fix navigation highlight alignment (the oval highlight with a rectangular shadow) and resize behaviour | all pages reachable, shortcuts valid, no duplicated navigation state, screenshots at normal and narrow widths | in progress (Feeds page, page names and the shared page title in the top bar done; global search entry, narrow-width pass and the Windows nav highlight still to do) |
| UI-3 | Add/Analyse workflow: URL entry, batch analysis, result selection, advanced options disclosure, destination and filename summary, one queue action; absorbs 24, 25b | single and batch flows work, selected-only queueing correct, tests for cancel, invalid, duplicate, playlist, partial failure | in progress (Add page errors for folder and clip range are now inline banners; the large-playlist, free-space and FFmpeg questions stay dialogs because they need a decision; *Download this* on a link card queues one link; batch result selection still to do) |
| UI-4 | Downloads and detail inspector: compact list, state hierarchy, bulk actions, inspector (overview, activity, files, settings, advanced) | every lifecycle state clear; actions still call existing controllers; tests for selection, reorder, live updates | in progress (a Details button shows a pane for the selected download, beside the list on windows 1000 px or wider and under it otherwise, hidden by default; the inspector tabs for activity, files, settings and advanced are still to do) |
| UI-5 | History, Torrents, Feeds, Tools on the shared shell; cross-view search | the 50,000-entry history benchmark does not regress; torrent and RSS behaviour unchanged | in progress (every page now shows its name in the shared top bar, checked by `tests/test_ui_matrix.py`; cross-view search runs through the command palette; the Torrents status line wraps instead of forcing a wide page; History, Torrents and Tools keep their own toolbars, which still need merging into one pattern) |
| UI-6 | Settings: global defaults separate from per-download properties, searchable groups, safe group resets; absorbs 22b, 27b | settings round-trip tests, reset tests for values and side effects | in progress (searchable groups and per-group "Reset this group" already exist and are tested; Settings now says they are defaults for new downloads and points to Advanced options for one download; still to do: the 22b/27b items) |
| UI-7 | Qualification: motion, density, colour presets, high DPI, narrow windows, keyboard, screen reader, 200% text, title bars; absorbs 26, 28b | screenshot and accessibility evidence; effects degrade gracefully; no startup regression | in progress (`tests/test_ui_matrix.py` runs every page under all six presets, both densities, 100% and 130% text and a wide and a narrow window, and found the Torrents width problem; still needs the manual passes: high DPI, screen reader, title bars, keyboard walk on Windows) |

Decisions (owner, 2026-12-17): destinations become Add (today's Download page, with a compact "active now" strip),
Downloads (today's Queue), Torrents, Feeds (new, split out of Torrents), History, Tools, Settings; no separate Overview.
A download's details open in a hideable side pane (hidden by default, wide windows only), built after the shell and the
Add flow. The existing density setting (comfortable or compact) stays; it is part of the redesign's test matrix, not removed.
The reference colour preset is Material 3 Expressive (the default). The other presets get automatic contrast checks only
and a vibrancy review: Warm Stone + Orange and the other dark presets were reported as washed out and need richer
accents and less grey surfaces. Done after 0.1.5 (unreleased, confirmed on Windows by the owner: colour fix, halo, menu bar, presets): Stone has a real orange accent on warm surfaces, and Obsidian, Graphite and Midnight have more saturated accents and richer surfaces; the owner still needs to judge them on screen.

Guardrails: no giant cards, no animation of long lists or every progress tick, no translucency that lowers contrast,
no setting that is ambiguous between global default and one download, no removed power-user control.

## Status model

Items keep their numbers when others are finished and removed, so there are gaps. Every P0 and P1 item has a **status** (planned, in progress, implemented, tested, verified, blocked), an **owner**
(you, agent, or a platform test needed), **acceptance** (what makes it finished) and **evidence** (the test, CI run or
check that shows it). "Implemented" is not "verified": only a CI run or a manual check on the real platform counts.

## P0. Release and platform reliability (do first)

| # | Item | Status | Owner | Acceptance | Evidence / note |
|---|------|--------|-------|-----------|-----------------|
| 4 | Prove the signed-update path | implemented | you + CI | the app verifies the signature (done, `core/system/release_signature.py`, tested with fakes); still to do: the first real signature. Publish 0.1.3, then check for an update from 0.1.2 and confirm the prompt says the checksums carry a valid signature; confirm the SBOM and the frozen build with the sigstore data files in CI; record exact FFmpeg, aria2c and Deno versions and hashes | 0.1.2's signature uses cosign 2's old layout and cannot be read; the workflow now pins cosign 3 |
| 5 | Python 3.12 on CI | in progress | CI | a first green CI run on 3.12 (Linux) and Windows on 3.12 | Linux 3.12 has passed since 2026-12-19 after a long run of a segfault in `test_ui_kit_components` that never reproduced under gdb; Windows on 3.12 is not in the matrix yet; if the crash returns, 3.12 support is dropped (owner decision). Python range is 3.12 to 3.13 for source installs; packaged builds ship 3.13 |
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

Still open (each is mapped to a UI phase above, not a separate project):

22b. (done) "Reset this group" for Appearance, Automation, General and Notifications.
24. Inline warnings instead of dialogs before queuing: "no links" and "still checking" are notices now; the large
    playlist, WebM thumbnail, dry-run, free-space and invalid-folder questions are still dialogs because they ask
    for a decision and need a design for an in-page question.
25b. Quick download on a link card (needs a way to queue one link of a batch).
26. Look: motion pass; dialogs and the first-run tour in card style; check the other colour presets by eye (needs a
    person looking at the screen).
27b. (done) "?" help on the remaining advanced-only controls.
28b. i18n: sizes and speeds with the locale's decimal mark (they are shared with the API and the CLI, which must stay
    in English form), a right-to-left review by someone who reads it.

## P3. Features, by value for effort

Done (code and tests; see `Changelog.md`): 32 CLI `--json` for downloads and `--dry-run`; 33 retry with a new link;
34 torrent scan state in the list; 36 and 48 activity timeline including redirects and mirror changes (window view
exists); 37 speed graph; 38b pairing management; 39 RSS feeds for videos and audio; 40 post-processing runs on its own
background pool; 42 login preflight in `--dry-run --json`; 45 optional folders by file type; 46 duplicate and
conflict dialog plus filename preview; 47 bandwidth presets; 49 queue export and import; 51 queue filter by
destination, tray notification throttle, duplicate detection by file hash; one-link quick download; atomic writes for
exports; age rules and a quarantine folder for stale partial files; bundled-binary inventory tool (release step open).

Still open:

30. **Browser extension:** quality picker (needs a quality field in the add-download API), Firefox build and store
    listings (need Firefox and your developer accounts), capture while the app is closed, cancel after the native
    round trip. Done: send all tabs, alarm-based badge reset.
31. **Web console:** settings editing (left out on purpose: a stolen token should not change app behaviour) and live
    updates over SSE. Done: read-only Torrents and History views.
41. **Hardware-encoder choice** (NVENC, Quick Sync, VAAPI) in presets and post rules, with software fallback. Needs
    matching hardware to test.
44. **Benchmarks:** two reproducible scripts exist (`benchmarks/`); a real-swarm torrent benchmark needs a network
    you control. Do not tune libtorrent defaults from the unreproduced "1 to 2 vs 5 MB/s" report.
51. **Smaller ideas still open:** global search across queue and history; automatic cleanup of stale partial files (done: opt-in setting, manual stays default)
    and sidecars (the manual partial-file cleanup exists); first-run dependency wizard.

### New or sharpened items from the 2026-12-17 plan

- **P1 security and trust:** connect-time check for yt-dlp's own connections (see #8; test the real networking path);
  API timeout and cancellation semantics with an operation ID and status lookup; saved-login storage on Linux and macOS
  (research, migration and failure behaviour first); RAR password handling
  (document the limit if no safe interface exists); bundled-binary inventory (the tool exists: `tools/binary_inventory.py`; fill the sources file and run it in the release
  workflow).
- **P2 features:** global search across Queue and History (privacy rules kept, debounced); safe cleanup of stale
  partial files and sidecars (a manual "Clean Up Partial Files" with a list, confirmation, an age rule and a `_stale` quarantine now exists in Tools;
  still open: sidecar files and any automatic run, which stays off by default); first-run dependency and capability wizard
  built on the Diagnostics Center; remaining Settings reset groups (inside UI-6).
- **P3 companion:** extension quality picker (API contract first), Firefox build and store preparation (owner
  publishes), capture while the app is closed, web console SSE (read-only), hardware encoders (needs hardware),
  reproducible torrent benchmark (no libtorrent tuning before it).

Execution order: 0.1.4 release proof; roadmap reconciliation; UI-0 to UI-7 in order; security and reliability work
alongside where practical (an immediate exposure is never held back for the UI); then binary inventory, global search
and cleanup; then extension and web console; then hardware encoders and the benchmark.

## P4. Large or decision-gated

52. Site grabbing. Recursive part done after 0.1.5: the grabber follows links up to two pages deep with a page limit, can stay on the site or below the start folder, follows robots.txt by default, waits between requests, and reports what it read, skipped and could not open (`crawl_site`, standard library only, no new dependency). Script-rendered pages are done too, without a new library or a download: "Run the page's scripts" opens each page in the already-installed Edge, Chrome, Chromium or Brave, hidden, with a throw-away profile, via `core/net/rendered_page.py` (standard library only; Edge ships with Windows 10 and 11). It keeps the app's rule against private addresses unless a proxy is set. Not covered: pages that need a sign-in (the profile is empty on purpose) and pages that load links only after a click or scroll.
53. Plugin interface (decide D3).
54. Cloud destinations. Done after 0.1.6: optional upload of each finished file through rclone (Settings > Automation; copy or move; destination must be a remote already set up in rclone; never exported or imported; `core/system/rclone.py`). No cloud login is stored by the app. Not done: upload progress in the queue, per-site folders, and a folder picker that browses the cloud.
55. Translation catalogues and a language selector (on hold, D4; U10 groundwork comes first).
56. SQL-backed history and statistics: measured and closed. History has been stored in SQLite (`mdu.sqlite3`, WAL, indexes on
    URL and status) since the migration from JSON. `benchmarks/benchmark_history_storage.py` on the 20,000-row cap: full save
    about 90 ms, load about 50 ms, one append about 1 ms; the page benchmark (`benchmark_history.py`) shows search and filter
    near 0.2 s at 50,000 rows. No further change is worth the risk; revisit only if a real slowdown is reported.

## Q. Quality and parity programme (from the 2026-12 comparison with Prism and an independent audit)

Goal: be measurably better, not just feature-equal. "Better" means agreed acceptance criteria: correct files, safe resume, repeatable speed under realistic conditions, workflow completion, accessibility, supportability and release trust. Order matters: correctness first, then measurement, then engine tuning, then new capabilities.

Rules for this programme:

- Every engine change needs a recorded baseline, a checksum check and a tested fallback. No tuning from anecdotes.
- Behaviour is implemented independently; no code is copied from other projects. The project is GPL-3.0-or-later, so any new dependency needs a licence check and a research note.
- Status words are strict: implemented = code exists; tested = the named test ran; verified = checked on a real device or platform.
- Each phase ends with a short report: files changed, tests run, benchmark before and after, and manual steps.
- A higher connection cap is opt-in and learned per host; it is never the default.

### Q0. Housekeeping
- Q01. Keep `ROADMAP.md`, `docs/ROADMAP_BACKLOG.md` and `Changelog.md` consistent with code and tests; add an evidence note to each P0 and P1 item.

### Q1. Correctness first (P0)
- Q02. Done (implemented and tested, unreleased). Durable resume for direct downloads: flush and `fsync` the partial file before a state snapshot; write state to a temporary file, sync, then replace atomically (sync the folder where the OS allows); send `If-Range` with a strong ETag, else Last-Modified; accept a resumed response only if it is a 206 whose Content-Range matches the request; on a 200, a size or validator change or a bad range, restart cleanly instead of mixing bytes; with no validators, compare the last 64 KiB before trusting old bytes. Not covered: a real power-loss test; `fsync` behaviour on the owner's Windows disk is unverified.
- Q03. Done (implemented and tested, unreleased). State hardening: version field in `.mdu`; segments must tile the file with no gaps or overlaps; size and segment-count caps; malformed state is rejected; secrets from URLs are never stored.
- Q04. Done (tests in `tests/test_direct_files.py`: `DurableResumeTests`, `StateHardeningTests`, including a killed-process check). Fault-injection tests: kill at each checkpoint boundary, failed `fsync`, disk full, changed strong ETag, weak ETag, no validators, 200 to a range request, wrong Content-Range, 416, corrupt state, repeated resume.

### Q2. Measure before tuning (P0/P1)
- Q05. Done for this app and curl (aria2c runs when installed; not yet run). Benchmark suite: `benchmarks/benchmark_matrix.py`, results and reading guide in `docs/BENCHMARKS.md`. Public benchmark suite: clean link, per-connection throttle, drops, 429/503 with Retry-After, high latency, slow tail, many small files. Compare this app, aria2c, curl and other managers on the same server in randomized order with SHA-256 checks. Report median and spread plus machine, OS, network, file size, connection count and run count. Localhost numbers are labelled as localhost and never presented as internet speed. Published as a docs page.
- Q06. Baseline measured (see `docs/BENCHMARKS.md`): against a server that allows 4 connections and answers 429 above that, the app falls to about one connection and never climbs back; a slow first part holds the finish back; clean localhost throughput is about a fifth of curl's. Engine experiments, each kept only if the benchmark shows a gain: per-worker keep-alive connection reuse; adaptive request size (about two seconds of data per request, bounded); slow-tail handling (done as splitting the slow part with an idle connection, which fetches no byte twice: 24.6 -> 35.6 MiB/s at 16 connections, no change at 8; true racing with duplicate bytes is not needed so far); a dedicated writer thread with a bounded memory budget; host-cap learning with a time-to-live and re-probe (partly done: refusal bursts settle the cap at what the server accepted, and the cap is probed upward; 429 scenario 4.9 -> about 6.3 MiB/s, ideal about 16). Already done: a connection that dropped after making progress reopens at once and costs no retry (the throttled, lossy scenario went from 7.8 to 33.5 MiB/s).

### Q3. Capability gaps (P1/P2)
- Q07. Site grabber projects: saved projects and results in SQLite, rerun and restore, bounded concurrency, per-site sign-in, scope and credential checks on every redirect, tests with hostile redirects.
- Q08. MCP parity: wait, stats, queue list, speed and show-window tools; app-absent and headless behaviour; contract tests.
- Q09. CLI: stable JSON for every key command, a `wait` command and operation IDs.
- Q10. Browser extension: stream and quality picker, all-links/images/videos capture, accept-then-cancel handshake so a browser download is cancelled only after the app accepts it; store releases (needs the owner's accounts).
- Q11. Archive and scan polish: RAR5 and Zstd edge cases, custom scanner command, clear "scanner unavailable" policy, one post-processing event format.
- Q12. Multi-mirror downloads: probe that mirrors are identical, then spread ranges across them.
- Q13. Segmented FTP/FTPS: feature-gated for servers that support REST, with single-stream fallback.
- Q14. Hugging Face provider: model and dataset picker, quantization choice, SHA verification; the token is never put in URLs, logs or state and is never sent to CDN hosts.
- Q15. Queue UX: optional mini progress window, Windows taskbar progress with a fallback elsewhere, sortable scheduler table, bounded size preflight when adding many links, opt-in sounds.
- Q16. Localization: Qt translator with a language selector and the Qt Linguist workflow (no new library), plus the right-to-left review. Replaces the hold on item 55 once the UI text is stable.

### Q4. Later or decision-gated (P3)
- Q17. Direct LAN transfer between devices: only after a written threat model (device identity, consent, revocation) and a small first scope.
- Q18. Packaging: Windows installer or MSI, macOS Intel and Linux packages. A platform is advertised only after a real smoke test.
- Q19. Cloud destinations beyond rclone: only after a clear credential and delete-after-upload design.
- Q20. Dedicated HLS/DASH engine: only if real yt-dlp gaps appear.
- Q21. Carried over: SFTP, translation and plugin decisions, connect-time address check for yt-dlp's own connections, locale decimal marks, item 24 dialogs, web console server-sent events (polling is enough for now).

### Not copied on purpose
A rewrite in another language, 32 connections by default, HTTP/3 by default, a new HLS/DASH engine, automatically trusted LAN devices, cloud upload before a safe credential lifecycle, visual effects that cost accessibility, and platform claims based only on a CI artifact.

## Not planned

Mobile app, visual crop and trim editor, built-in torrent search. (`OPTIONS` returns 501 on purpose; HTTP and HTTPS
are treated as the same link for the duplicate warning on purpose.)

## Decisions and status after 0.1.5 (owner notes)

- Done, unreleased: first-run helper-tool wizard (winget install of chosen tools plus user PATH), automatic stale-partial cleanup setting (manual default), batch result selection, Details pane tabs, nav highlight fix for compact density.
- Dependabot: `dependabot.yml` has no requirements-server entry; the stale branches were deleted by the owner.
- Python 3.12 on Linux: the old segfault in `test_ui_kit_components` did not reproduce under gdb or a core-dump run, and the Linux 3.12 job has passed since commit 99b8ea2 (cause unknown; the temporary debug workflow is removed). 3.12 stays supported; if the crash comes back, 3.12 support is dropped (owner approved).
- Narrow windows: `tests/test_ui_matrix.py` already checks every page at 760 px, 6 presets, 2 densities and 130% text; a by-eye pass on a real Windows screen is still the owner's.
- Done after 0.1.5: History, Torrents and Queue toolbars share one "More" overflow button helper (`more_button`); 22b: "Reset this group" now also on Appearance, Automation, Notifications and General (light/dark, commands, webhook, folders, server address and hotkey are never reset); 27b: "?" help on retries, stall timeout, virus scan, free space, duplicates, fragment downloads, IP version and user agent.
- Research notes for SFTP, cloud destinations, translation and plugins are in `docs/RESEARCH_REMAINING.md`, each with a recommendation and what needs the owner's approval.
- Dependabot's yt-dlp bump failed because the server group pinned `yt-dlp[default]` with `==` as well; it is now a floor (`>=`), and uv.lock still fixes the version.
- Release 0.1.6 published (7 files). Also done after 0.1.6: a separate quick thread pool for update and dependency checks; an opt-in "also leftover .info.json and .description files" choice in the partial-file cleanup; the navigation collapse button is a three-dot icon. Owner decisions recorded: SQL history first (measured, closed); SFTP, cloud destinations, plugins, translation and site grabbing each need a short research note and the owner's approval before any library is added; plugins wait for an API-stability promise.
- Owner-only items: merge PR #40, tag and release, click update-to-latest once to test the install step, macOS and Linux desktop checks, a real-swarm torrent benchmark, Firefox build and store listings, real binaries plus `packaging/binaries.sources.json` for the inventory check, extension quality-picker API field.
- Owner still to check: update-to-latest through the signature prompt.
