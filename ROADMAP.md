# Roadmap

The one plan for Media Downloader Ultra and the **only source of truth for planning**. `Changelog.md` is the only other
file that records project state, and only as history of what shipped. There is no separate backlog, handoff or research
file: everything that is open, decided or verified is in this file (earlier versions are in git history).

Items are ranked: do the top first. Update this file when an item changes status; move the history to `Changelog.md`.
Tags: **(owner)** needs the project owner, **(win)** needs a real Windows or macOS machine, **(decide)** needs a decision
first (see "Decisions and owner-only items" at the end).

## What has been done so far (summary)

Details are in `Changelog.md`; finished work keeps its evidence in the named test files, the changelog and git history.
Released: 0.1.0 to 0.1.6. Work after 0.1.6 is on `unstable` and unreleased.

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
- Q01. Done (2026-12-23). `ROADMAP.md` is the only planning file; `Changelog.md` is history only. Keep both consistent with code and tests and add an evidence note to each P0 and P1 item. Each platform has one "last verified" date in the table at the end. Links and named file paths in the docs are checked by `tests/test_docs_links.py`.

### Q1. Correctness first (P0)
- Q02. Done (implemented and tested, unreleased). Durable resume for direct downloads: flush and `fsync` the partial file before a state snapshot; write state to a temporary file, sync, then replace atomically (sync the folder where the OS allows); send `If-Range` with a strong ETag, else Last-Modified; accept a resumed response only if it is a 206 whose Content-Range matches the request; on a 200, a size or validator change or a bad range, restart cleanly instead of mixing bytes; with no validators, compare the last 64 KiB before trusting old bytes. Not covered: a real power-loss test; `fsync` behaviour on the owner's Windows disk is unverified.
- Q03. Done (implemented and tested, unreleased). State hardening: version field in `.mdu`; segments must tile the file with no gaps or overlaps; size and segment-count caps; malformed state is rejected; secrets from URLs are never stored.
- Q04. Done (tests in `tests/test_direct_files.py`: `DurableResumeTests`, `StateHardeningTests`, including a killed-process check). Fault-injection tests: kill at each checkpoint boundary, failed `fsync`, disk full, changed strong ETag, weak ETag, no validators, 200 to a range request, wrong Content-Range, 416, corrupt state, repeated resume.

### Q2. Measure before tuning (P0/P1)
- Q05. Done for this app and curl (aria2c runs when installed; not yet run). Benchmark suite: `benchmarks/benchmark_matrix.py`, results and reading guide in `docs/BENCHMARKS.md`. Public benchmark suite: clean link, per-connection throttle, drops, 429/503 with Retry-After, high latency, slow tail, many small files. Compare this app, aria2c, curl and other managers on the same server in randomized order with SHA-256 checks. Report median and spread plus machine, OS, network, file size, connection count and run count. Localhost numbers are labelled as localhost and never presented as internet speed. Published as a docs page.
- Q06. (Engine metrics: see R05.) Baseline measured (see `docs/BENCHMARKS.md`): against a server that allows 4 connections and answers 429 above that, the app falls to about one connection and never climbs back; a slow first part holds the finish back; clean localhost throughput is about a fifth of curl's. Engine experiments, each kept only if the benchmark shows a gain: per-worker keep-alive connection reuse; adaptive request size (about two seconds of data per request, bounded); slow-tail handling (done as splitting the slow part with an idle connection, which fetches no byte twice: 24.6 -> 35.6 MiB/s at 16 connections, no change at 8; true racing with duplicate bytes is not needed so far); a dedicated writer thread with a bounded memory budget; host-cap learning with a time-to-live and re-probe (partly done: refusal bursts settle the cap at what the server accepted, and the cap is probed upward; 429 scenario 4.9 -> about 6.3 MiB/s, ideal about 16). Already done: a connection that dropped after making progress reopens at once and costs no retry (the throttled, lossy scenario went from 7.8 to 33.5 MiB/s). Per-chunk overhead was tried on 2026-12-24 (a reused `readinto` buffer, no seek when the position matches, 256 KiB chunks) and made no measurable difference on the 2-CPU sandbox (clean localhost 306-320 MiB/s before and after; fsync of 128 MiB costs 0.07 s), so those changes were dropped: the limit there is Python plus the benchmark server sharing two CPUs. Reopen only with numbers from a faster machine. Connection reuse and a writer thread are still untried.

### Q3. Capability gaps (P1/P2)
- Q07. Done so far (tested, unreleased; `tests/test_grabber_projects.py`, `tests/test_grabber_dialog_projects.py`): saved projects and their links in SQLite (`core/net/grabber_projects.py`; only known settings are kept, URL passwords are stripped, a stopped run saves nothing), open/save/delete in the grabber dialog, rescan reports new and gone links, bounded parallel crawl (`workers`, at most 4, request starts spaced by the delay), redirects that leave the crawl scope are refused, and hostile-redirect tests (other host, outside the folder, non-web scheme, login not sent to the redirect target, a scope check that raises refuses). Also done: a pages-at-once control and a Rerun button in the dialog, a sign-in prompt when a page answers 401 (the login goes to the login store, only over https, asked once per scan), project routes in the Local API (`/v1/grab/projects`, not for the extension or paired devices), MCP tools `list_grab_projects`, `get_grab_project`, `run_grab_project`, and `--ctl projects|project|project-run`. Open: ticked links still join the normal batch (a visible queue group for one scan needs a group id in the add flow).
- Q08. Done (tested, unreleased; `tests/test_mcp_wait.py`, `tests/test_mcp_contract.py`): `wait_for_download` (bounded, 300 s per call), `explain_download`, `download_activity`, `get_stats` (`GET /v1/stats`: combined speed, running downloads, counts; readable by paired phones), `show_window` (`POST /v1/window/show`; 501 without a window), grabber project tools, and the same in `--ctl` (`stats`, `show-window`, `projects`, `project`, `project-run`). A contract test checks every tool: definition, route, error reporting, documentation, and the app-absent path (a tool error with a hint; `initialize` and `tools/list` still work). A call with non-object `arguments` is now refused instead of treated as empty. Open: the stdio server handles one request at a time, so a long wait blocks other requests until it returns (fix needs a threaded reader).
- Q09. Done (tested, unreleased; `tests/test_ctl.py`, real-server round trip included): `--ctl` commands with a versioned JSON envelope, documented exit statuses and error codes, a `wait` command with a shared time limit, and the download IDs from `add` as operation IDs (`docs/USAGE.md`). Open: the older `--cli` mode keeps its own `--json` document and exit codes; a stable schema test for it, and `--ctl` for torrents.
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


## R. Audit follow-ups (external audit, verified against the code 2026-12-23)

Each item below was checked against the code before it was added; claims that were stale or already done are not listed.
Order of work: R01, then R02 to R04, then R05 with Q06, then R06 to R08, then the rest.

### R-P0. Do first
- R01. Done (tested, unreleased; `tests/test_serve_token.py`). **Docker token safety.** The sample compose file ships a placeholder token (`change-me-to-a-long-random-value`, 32 characters, so it passes the 16-character minimum). Refuse to start with a known placeholder value, warn on weak tokens (too short, one repeated character, common words), and warn when the server binds `0.0.0.0` without TLS. Tests for each case; document in `docs/INSTALL.md` (Docker section) and `docs/API.md`.
- R02. Done (implemented, unreleased; first CI run pending). **mypy at a hard zero.** `src/core` has 0 errors; the count ratchet script is gone; CI runs plain `mypy` and any error fails.
- R03. Done (implemented, unreleased; first CI run pending). **`ruff format --check` in CI** (the tree is already format-clean), next to `ruff check`.
- R04. Done for Linux (implemented, unreleased; first CI run pending); macOS stays informational. **Blocking Linux and Windows tests on `unstable`.** Remove `continue-on-error` from the Linux and Windows test jobs once they have been green for a run or two; macOS stays informational until a real macOS check exists. Trigger policy stays as decided: tests run only on pushes to `unstable`.

### R-P1. Engine and queue
- R05. Done (tested, unreleased; `tests/test_engine_metrics.py`, `tests/test_diagnostics_engine_view.py`): per-host counters (downloads, bytes, retries, 429/503, cap changes, restarts, tail splits, failures, peak connections) in `engine_metrics.txt` of the support bundle and in a pane of the Diagnostics Center next to the hidden-error counts (same text, host names only, secrets already removed). Per-download detail is the activity timeline (`explain` and `activity`: redirects, retries, connection changes). Open: a bytes-per-second-over-time graph per host (the total-speed graph exists).
- R06. Done (tested, unreleased; `tests/test_restore_order.py::RestoreReportTests`; the dialog text is not checked by eye). **Queue restore report.** After a start, say what was restored, what was dropped and why (missing folder, bad state file, changed file), with a button to retry or discard each. Tests for each reason.
- R07. Done (tested, unreleased; `tests/test_suppressed.py`, `tests/test_no_silent_handlers.py`). Every broad `except ...: pass` now calls `suppressed.note()`; the counts are in the support bundle (`suppressed_errors.txt`). **Silent-exception audit.** Find `except ...: pass` paths in `src/` and log each at debug level with context, and count suppressed failures in Diagnostics so repeated hidden errors become visible. A test fails on a new bare silent handler.
- R08. Done (tested, unreleased; `tests/test_node_runtime.py`, `tests/test_dependency_install.py`). Symlinks: audited, and no code in the app creates a symlink or junction (archive extraction refuses them), so there is no privilege to report; if a feature ever creates links it must report a missing privilege and fall back to a copy. Node.js: a working alternative to Deno for yt-dlp (version 20 or newer; Deno is preferred). The Diagnostics list has a Node.js row, the setup wizard offers Deno or Node.js only when neither works, and `docs/RUN_FROM_SOURCE.md`, `docs/FEATURES.md`, `docs/INSTALL.md` and `docs/THIRD_PARTY.md` say so (`docs/DEVELOPMENT.md` already lists Node.js for the extension checks).

### R-P2. Security and data handling
- R09. Done in code (tested with a fake `unrar`, unreleased; `tests/test_site_tools.py::ArchivePasswordNotOnCommandLineTests`). The password is typed to `unrar` (`-p` with no value; the RAR source reads the answer from a redirected input) and is never on the command line. No real `unrar` was available here, so check once on Windows with a password-protected RAR; a wrong result would show as "password is wrong", not as a leak. 7-Zip is still used first when installed.
- R10. **OS keychain for saved logins** (Windows Credential Manager, macOS Keychain, Secret Service on Linux), with migration from the current store, an export rule, and a defined failure behaviour when no keychain exists. Research note and owner approval before any library is added.
- R11. **Binary inventory for real:** fill `packaging/binaries.sources.json` (not created yet), put real binaries in `bin/` for a build and run `tools/binary_inventory.py check` in the release workflow (owner-dependent: binaries and sources).

### R-P2. Features and workflow
- R12. **Browser extension (extends Q10):** queue links while the app is closed and retry when it returns, instead of failing; show the retry state in the popup.
- R13. Partly done: Test button really contacts the remote and the move mode asks first (`tests/test_cloud_upload.py`, `tests/test_cloud_settings_ui.py`); queue progress and per-site folders are open. **Cloud upload follow-ups** (rclone upload exists): upload progress and state in the queue, a health check button for the chosen remote, per-site destination folders, a confirmation for "move" (it deletes the local file after upload).
- R14. Partly done: the cleanup dialog shows recoverable space (`tests/test_partial_cleanup_rules.py::SummaryTests`); recycle/quarantine choice and the schedule are open. **Cleanup extras:** a preview that shows recoverable space, send to Recycle Bin or quarantine instead of delete, an optional scheduled run (off by default).
- R15. **Settings scope labels:** every setting says whether it is global, a queue default or per download (feeds UI-6).
- R16. **Screenshot checks by region** (see P1 #13): crops of key controls instead of a mean over sampled pixels.
- R17. Part done: the route table in `docs/API.md` is checked against the service by `tests/test_api_docs.py`; token UX, operation IDs, OpenAPI file, examples and proxy/TLS samples are open. **API usability:** token creation and rotation UX with a scoped description, an operation ID and status lookup for slow requests (with the per-route timeout decision), `docs/API.md` with an OpenAPI file, request examples, and proxy and TLS samples.
- R18. Done: `docs/TROUBLESHOOTING.md`, `docs/DEPENDENCIES.md`. **Docs:** a troubleshooting guide (symptom, cause, fix, what to put in a bug report) and a dependency policy (what is pinned, how updates are reviewed, how a new library is approved).
- R19. **Test hygiene:** warning budgets (new warnings fail the run, as `-W error` already does locally), and checks for Qt object lifetime problems (widgets used after deletion) in the UI matrix.

### Already covered elsewhere (kept as references, not new work)
Connect-time address check for yt-dlp's own connections (P0 #8, Q21; owner decision), signed-update real test (P0 #4),
hardware encoders (P3 #41), macOS and Linux platform checks (last-verified table), code signing and store listings
(Q18, P3 #30), benchmarks and aria2c comparison (Q05), localization (Q16), UI redesign leftovers (UI-0 to UI-7), per-route API
timeouts (decision list), server-sent events (deferred), OS packaging (Q18).

## S. Engineering hardening (from the 2026-12-23 code-quality audit; verified against the code)

The audit's urgent items are done: the CI test failure (a pytest-only test file), one canonical runner contract
(`tests/test_suite_contract.py`), first failures are no longer hidden by a retry, Ruff and mypy are pinned in the `dev`
group and CI uses the locked versions, the test-only FTP server and an unused linter left the runtime dependencies, and
`AGENTS.md` records the rules for agents. The rest is long-term work; do one small step at a time, with tests first, and
never mixed with a feature.

- S01. **Import seams.** `ui/main.py` has a file-wide `# ruff: noqa: F401` and tests patch names through `tests/main_patch.py`, which scans every window module. Introduce explicit service bundles (settings reader, update service, queue factory, dialogs, clock) passed into the window and controllers; migrate tests area by area; then remove the blanket suppression and `main_patch`.
- S02. **Facade governance.** Eight modules carry file-wide F401 suppressions (`ui.main`, `ui.window.main_parts`, `ui.toolkit.kit`, `ui.dialogs.dialogs`, `ui.queue_view.lists`, `core.processing.media`, ...) and `core.utils` has a lazy `_MOVED` map. Give each an explicit `__all__`, an import-surface test and a status (public or temporary with a removal rule).
- S03. **Large modules** (do not split blindly; extract pure logic first, keep a facade): `queue_manager.py` (3.3k lines), `core/base.py` (2.8k: settings schema, persistence, migrations, logging), `system/integration.py` (2.5k: API, HTTP server, MCP, native host, CLI), `torrent.py` (2.3k), `core/utils.py` (2.0k), `lists_history.py`, `options_panel.py`, `dialogs_playlist.py`. Write a responsibility map first.
- S04. **Large test files.** Split `test_direct_files.py`, `test_integration.py`, `test_torrents.py`, `test_media_processing.py` by failure domain, with shared servers and fixtures in small support modules.
- S05. **Types.** Grow mypy beyond `src/core`: first core-facing tests and Qt-free UI contracts, then controllers; add `warn_unused_ignores`; run a POSIX-platform pass besides `win32`; replace `dict[str, Any]` internal contracts with dataclasses or `TypedDict`.
- S06. **Ruff rules.** Re-enable `B904` (exception chaining) and `B905` (strict zip) first, then `B007`, `B008`; keep the security ignores narrow with reasons; extend the lint scope to `tools` and `benchmarks` in CI.
- S07. **PR checks.** Safe `pull_request` runs (read-only) for tests and quality, once the owner decides that pull requests, not only `unstable` pushes, should be tested; the `main` branch rule is an owner item. Keep `pull_request_target` away from untrusted code. Investigate the `pr.yml` startup failure.
- S08. **Coverage** is shown but its run was cancelled on the audited commit; confirm a full run, then only ever raise the floor, with direct tests for resume, update verification, queue state and network policy.
- S09. **Quarantine policy** for a genuinely flaky test: an owner, a reason, an expiry date and a visible report. No silent retries or skips.

## Open ledger (inherited items, still not finished)

| ID | Status | Evidence / note |
|---|---|---|
| Audit A (yt-dlp SSRF) | Partial | `core/net/ydl_guard.py` wraps `ydl.urlopen` at the download, probe and subscription sites; `tests/test_ydl_ssrf.py`. The name is checked just before each request, not at connect time (rebinding window). yt-dlp has no hook for a connect-time check, so closing it needs a patch of its socket use or a local checked proxy (decision) |
| B (signature check) | Implemented, unproven on a real signature | `core/system/release_signature.py`, `docs/RESEARCH_SIGSTORE.md`, `tests/test_release_signature.py`. The real 0.1.3 bundle was verified offline; the in-app prompt still needs a click on "update to latest" from an older build |
| S01 (private items) | Implemented | `tests/test_durability.py::test_private_items_are_never_written` |
| S04, S05 | Implemented, unverified | the login browser clears cookies on close; needs WebEngine and an interactive login to verify |
| D13 | Verified on Windows by the owner | Show in folder opens the folder or `explorer /select`, never the file |
| P02, P03, P06, P07 | Partial | `tests/test_settings_roundtrip.py` covers apply, save, apply; preset-specific stale state is not tested |
| P04 | Implemented | limits live in the queue widget and `queue_settings`; export round trip tested, GUI persistence not |
| Error taxonomy | Partial | one classifier (`error_classify.categorize_error`) feeds retry, UI and timeline; category names are the machine codes; no separate internal-code table |
| Resource caps | Implemented | `api_limits` (requests per minute, links per request, queue size) |
| SBOM | Implemented, proven on a release | CycloneDX file attached, checksummed, signed and attested on each release |
| Phase 6 (CI, packaging) | Partly proven | Linux and Windows jobs and builds run on `unstable`; macOS is informational and unverified by hand; the skip budget is Linux 0, Windows 6 |
| Q18 (playlist) | Open | no failing case found; needs a report with a playlist that misbehaves |
| C (dead code) | Partial | vulture run once (one real bug fixed); the rest are facade re-exports |
| U06, D02 | Open | repeat requests and a disputed report; both need steps to reproduce |
| E (per-route API timeouts) | Open | needs a decision on what a timed-out request should do (see R17) |
| Hardware encoders | Open | only the software fallback is tested; needs NVENC, Quick Sync or VideoToolbox hardware |
| Third-party notices for binaries | Partial | packages are in `docs/THIRD_PARTY.md`; binary licences are named, not bundled as text |
| 24, 26, 28b | Open, need a design or a person | 24: playlist, free-space and FFmpeg questions stay dialogs (need an in-page design); 26: presets judged by eye; 28b: locale decimal marks need a display-only layer (API and CLI stay in English form) and a right-to-left review by a reader |
| 31 (web console) | Partly done | read-only Torrents and History exist; polling every 2 s while visible; SSE deferred until polling shows a cost; settings editing excluded on purpose |

Not yet traced (old IDs with no row): S08, S09, M01, M03, M07, C09, UI13, UP02, UP06 to UP08, T05, UI01 to UI09, UI11,
UI12, UI14 to UI16, L10, F, C01 to C08, C11, T01 to T04, T06, and video items 32 to 41. Treat them as closed unless a
report or an audit brings one back; do not spend time re-tracing them.

## Research notes (decisions pending)

Nothing here is built. Each item adds a library, an outside tool or a stability promise, so it needs the owner's approval.

- **SFTP destination.** Options: the system OpenSSH client (`sftp`/`scp`, no new dependency, key login only because a
  background process cannot answer a password prompt), `paramiko` (pure Python, LGPL, supports passwords, larger attack
  surface), `asyncssh` (modern, same trade-offs). Recommendation: system OpenSSH, key login only, a "Test connection"
  button, host-key checking always on (never `StrictHostKeyChecking=no`). Risk: depends on the user's OpenSSH version.
- **Cloud destinations.** Done through rclone (see P4 #54): the app never sees a cloud password or token. Further
  destinations wait for a credential and delete-after-upload design (Q19).
- **Translation.** No new library: Qt's translator and `pyside6-lupdate`/`pyside6-lrelease` ship with PySide6, and every
  visible string already goes through `tr(text, context)`. Missing: a build step that extracts `.ts` files, loading the
  chosen `.qm` at start, and a language box in Settings. The real cost is translators. Recommendation: build the
  extraction and selector with English only, then add one language the owner can check, then more. Right-to-left layout
  is handled by the layout-direction setting (review needs a reader).
- **Plugins.** A plugin is third-party code with the app's permissions (cookies, history, files), needs a new section in
  `docs/THREAT_MODEL.md` and is a stability promise. Recommendation: wait. The "post-download command"
  (Settings > Automation) covers most uses. If wanted later: a user-placed folder of Python files, loaded only after an
  explicit "I trust this folder" switch, three hooks (link found, file finished, download failed), and a version number
  the app refuses to load on mismatch.

## Working agreement and handoff

- **Source layout:** PySide6 + yt-dlp. `src/core` (net, downloads, processing, system, history, theme) and `src/ui`
  (window and controllers, dialogs, pages, queue_view, toolkit). mypy covers `src/core`.
- **Gate:** each `tests/test_*.py` in its own process with `QT_QPA_PLATFORM=offscreen python -X dev -W error -m pytest`
  (run from `src/`), then `ruff check`, `ruff format --check`, and `python -m mypy`. The full gate takes about 15 to 25
  minutes. Windows CI allows at most 6 skips, Linux 0. Details: `docs/DEVELOPMENT.md`.
- **Branches:** commit to `unstable` (tests run on every push to it and nowhere else); a pull request from `unstable`
  to `main` is merged by the owner, who also tags releases. No version bump without a release. `main` should accept
  changes only through pull requests (owner sets the branch rule).
- **Constraints:** never disable TLS verification; downloaded files and cloned repositories are untrusted data; no
  secrets in logs, reports or state; no new or replaced library without a research note and approval; do not weaken CI;
  do not tune libtorrent from the unreproduced "1 to 2 vs 5 MB/s" report; a higher connection cap stays opt-in.
- **Status words:** implemented = code exists; tested = the named test ran; verified = checked on the real platform.
  Current code beats old reports. Nothing is marked done without a test or a check.
- **Not verifiable from the agent sandbox:** Windows and macOS runs, the in-app signature prompt, the Windows frozen
  build, screen readers, real phones, real torrent swarms, hardware encoders.

## Decisions and owner-only items

Done and settled (history is in `Changelog.md`): Python 3.12 stays supported (if the old Linux segfault returns, 3.12 is
dropped); SQL history was measured and closed (P4 #56); Dependabot's yt-dlp pin is a floor (`>=`) with `uv.lock`
fixing the version; narrow windows are covered by `tests/test_ui_matrix.py`.

Needs the owner:
- Merge the open pull request from `unstable`; set the `main` branch rule (require a pull request, no bypass).
- Click "update to latest" once from an older build to test the install step after the signature prompt.
- Real Windows test of rclone upload; macOS and Linux desktop checks; a real-swarm torrent benchmark.
- Firefox and Chrome store listings; real binaries plus `packaging/binaries.sources.json` (not created yet); the extension quality-picker API field.
- Decisions: connect-time address check for yt-dlp's own connections (patch or local proxy); per-route API timeouts;
  SFTP, translation and plugins (research notes above); item 24 dialogs; right-to-left review; default connection cap
  (stays opt-in unless a benchmark on real hosts says otherwise); OS keychain library (R10).
- Look into why the label workflow (`pr.yml`) shows a startup failure.

## Last verified, per platform

| Platform | Last verified | What was checked | Not checked |
|---|---|---|---|
| Linux (agent sandbox, Python 3.13) | 2026-12-23 | full test gate, mypy on `src/core`, ruff check and format, offscreen UI screenshots | real desktop session, Wayland, packaged build |
| Linux CI (`unstable` pushes) | see the Actions tab | tests, quality, coverage, security, build | Python 3.12 job history beyond the notes above |
| Windows (owner, manual) | 2026-12-22 | UI screenshots after the rail, toggle and rounded-corner fixes; earlier: colours, halo, menu bar, Show in folder | rclone upload, installer, DPI 125 to 200%, screen readers, Mica and title bar |
| macOS | never | nothing by hand (CI build only, informational) | everything |
