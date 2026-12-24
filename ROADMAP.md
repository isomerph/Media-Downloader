# Roadmap

The one plan for Media Downloader Ultra and the **only source of truth for planning**. `Changelog.md` is the only other
file that records project state, and only as history of what shipped. There is no separate backlog, handoff or research
file; earlier versions of this file are in git history.

## How this file works

**Task IDs.** Every task has one ID: a letter for its kind plus a number, such as `S3` or `P2`.

| Letter | Kind |
|---|---|
| S | Security and privacy |
| C | Correctness and reliability (data safety, resume, queue, cleanup) |
| P | Performance and the download engine |
| U | UI, UX, accessibility and localization |
| F | Features |
| A | API, command line and MCP |
| R | Release, packaging and platform checks |
| E | Engineering: tests, CI, code structure |
| D | Documentation |
| B | Reported bugs |

- An ID is given once, **never changes and is never reused**, not even after the task is finished. A task that changes
  scope keeps its ID. A new task takes the next free number of its letter (see "Next free IDs").
- Commit messages, tests and the changelog may name a task by its ID. The old numbers (`R05`, `Q06`, `UI-3`, `P1 #14`,
  `item 24`) appear as "Was" lines so that old references can be traced.
- **Status words:** `planned` (not started), `in progress`, `implemented` (code exists), `tested` (the named test ran),
  `verified` (checked on the real platform), `blocked`, `deferred`. A task is **done** only when it is tested (or
  verified, where the task is about a platform) and nothing is left open; done tasks move to the Done register.
- **Priority:** `now` (do next), `soon`, `later`, `gated` (waits for a decision, hardware or an owner action).
- **Tags:** `(owner)` needs the project owner; `(win)` needs a real Windows or macOS machine; `(decide)` needs a
  decision first (see "Decisions and owner-only items").
- **Layout:** open tasks are blocks with the same fields; finished tasks are one row each in the Done register.
  Update this file in the same change that changes a task, and move the history to `Changelog.md`.

**Next free IDs:** S9, C10, P7, U17, F33, A8, R10, E18, D5, B4.

## Where the project stands

Details are in `Changelog.md`. Released: 0.1.0 to 0.1.6. Work after 0.1.6 is on `unstable` and unreleased (open pull
request from `unstable` to `main`, merged by the owner).

- **Engines and surfaces:** yt-dlp downloads, BitTorrent (libtorrent), FTP/FTPS, headless core, `serve` and `cli`, web
  console, LAN pairing with TLS, browser extension, Docker image, systemd unit, local API, MCP server, `--ctl`.
- **Security:** threat model; folder, path, archive and proxy checks; SSRF checks on redirects and on yt-dlp's own
  requests; local-network links refused from phones and the extension; secrets redacted from logs and diagnostics;
  short-lived pairing tokens; security regression suite.
- **Releases:** SHA-256 checksums signed with Sigstore (keyless); the app verifies the signature before installing an
  update; releases carry a software bill of materials; update integrity is tested.
- **Reliability:** durability suite, measured performance (50,000-row history saves in 0.14 s), API limits and
  deadlines, activity timeline and "why is it waiting" explanations.
- **Quality:** Ruff and mypy pinned and clean, strict test runner (one process per file, a first failure always fails),
  coverage floor 62%, Windows runs `-W error`.

## Do next (in this order)

1. **S8** Dependabot alerts on `main`.
2. **P2** the two untried engine experiments (connection reuse, writer thread), each only if the benchmark gains.
3. **S4** keychain research note, then the owner's approval.
4. **C6** cleanup extras (Recycle Bin or quarantine choice, schedule).
5. **A3** API usability (token UX, OpenAPI file, examples).
6. **F3** cloud upload follow-ups (progress in the queue, per-site folders).
7. **U3 to U8** the UI redesign, in order, alongside the above (an immediate security exposure is never held back for the UI).
8. **E5 to E13** engineering hardening, one small step at a time, never mixed with a feature.

---

# Open tasks

## S. Security and privacy

### S2. RAR passwords typed to `unrar`, not put on its command line
- **Status:** tested (fake `unrar`), unreleased · **Priority:** soon · **Tags:** (win)
- **Goal:** other users on the computer cannot read an archive password in the process list.
- **Done:** the password is typed to `unrar` (`-p` with no value; the RAR source reads the answer from a redirected
  input) and is never an argument. 7-Zip is still used first when installed.
- **Open:** no real `unrar` was available in the sandbox. Check once on Windows with a password-protected RAR; a wrong
  result would show as "password is wrong", not as a leak.
- **Evidence:** `tests/test_site_tools.py::ArchivePasswordNotOnCommandLineTests`.
- **Was:** R09, part of P0 #8.

### S3. Connect-time address check for yt-dlp's own connections
- **Status:** planned · **Priority:** gated · **Tags:** (decide)
- **Goal:** a name that resolves to an internal address after the check (DNS rebinding) cannot reach the local network
  through yt-dlp's own requests.
- **Detail:** redirects are already checked at connect time (`core/net/netpolicy.py`) and yt-dlp's requests are checked
  just before each request (`core/net/ydl_guard.py`, `tests/test_ydl_ssrf.py`). The rebinding window remains because
  yt-dlp has no hook for a connect-time check.
- **Next step:** the owner chooses: patch yt-dlp's socket use, or route yt-dlp through a local checked proxy.
- **Was:** Audit A, P0 #8, Q21.

### S4. OS keychain for saved logins
- **Status:** planned · **Priority:** soon · **Tags:** (decide) (owner)
- **Goal:** saved logins live in Windows Credential Manager, macOS Keychain or the Linux Secret Service. Today they are
  encrypted only on Windows (DPAPI); elsewhere they sit in an owner-only file.
- **Detail:** needs migration from the current store, an export rule, and a defined behaviour when no keychain exists
  (headless Linux, Docker).
- **Next step:** write the research note (library, licence, size, what it can reach) and get the owner's approval before
  any library is added.
- **Was:** R10, part of P0 #8.

### S5. Wrong-password retry behaviour
- **Status:** planned · **Priority:** later · **Tags:** (decide)
- **Goal:** state what the intended behaviour is (how many tries, whether to stop the queue item, what the message says)
  for a wrong login or archive password, then test it.
- **Was:** part of P0 #8.

### S6. LAN TLS hardening and certificate trust
- **Status:** in progress · **Priority:** later · **Tags:** (win)
- **Goal:** HTTPS pairing is hard to misuse: trust steps per system, certificate expiry and renewal tested, a way to
  trust the self-signed certificate other than comparing the fingerprint by eye.
- **Done:** HTTPS pairing and certificate renewal exist; `@lan` also accepts 100.64.0.0/10 (Tailscale), tested.
- **Was:** P1 #15.

### S7. Login browser clears cookies on close
- **Status:** implemented, unverified · **Priority:** later · **Tags:** (win)
- **Goal:** prove that closing the login browser leaves no cookies behind.
- **Next step:** needs WebEngine and an interactive login to check.
- **Was:** ledger S04, S05.

### S8. Dependabot alerts on `main`
- **Status:** planned · **Priority:** now · **Tags:** (owner)
- **Goal:** GitHub reports 2 moderate vulnerabilities on the default branch. Read them at
  `github.com/isomerph/Media-Downloader/security/dependabot`, update or dismiss each with a reason.
- **Next step:** the agent can prepare the dependency updates once the owner shares which packages are named.
- **Was:** new.

## C. Correctness and reliability

### C6. Partial-file cleanup extras
- **Status:** in progress · **Priority:** soon
- **Goal:** cleaning stale partial files is safe and visible.
- **Done:** a manual "Clean Up Partial Files" in Tools with a list, confirmation, an age rule, a `_stale` quarantine
  and a recoverable-space preview (`tests/test_partial_cleanup_rules.py::SummaryTests`); an opt-in automatic setting.
- **Open:** a choice of Recycle Bin or quarantine instead of delete; sidecar files; an optional scheduled run (off by
  default).
- **Was:** R14, part of P3 #51.

### C7. Collision tests for Windows junctions and locked files
- **Status:** in progress · **Priority:** later · **Tags:** (win)
- **Goal:** the API and the queue pick safe names when a target exists, even through junctions or locked files.
- **Done:** `tests/test_collisions.py` (taken and hidden names, links including dangling ones, reserved and path-like
  names, read-only folder, a folder path that is an existing file). Arbitrary absolute folders are allowed on purpose.
- **Was:** P1 #18.

### C8. Error taxonomy: an internal code table
- **Status:** planned · **Priority:** later
- **Goal:** one classifier (`error_classify.categorize_error`) already feeds retry, UI and timeline; add a table that
  maps internal codes to category names so the machine codes are documented and tested.
- **Was:** ledger "Error taxonomy".

### C9. Real power-loss and `fsync` check
- **Status:** planned · **Priority:** later · **Tags:** (win)
- **Goal:** confirm on the owner's Windows disk that resume survives a power cut (durable resume is tested with a killed
  process and injected `fsync` failures, but not with real power loss).
- **Was:** open part of Q02.

## P. Performance and the download engine

### P2. Engine tuning experiments
- **Status:** in progress · **Priority:** now
- **Goal:** each experiment is kept only if `benchmarks/benchmark_matrix.py` shows a gain, with a checksum check and a
  tested fallback. No tuning from anecdotes; a higher connection cap stays opt-in and learned per host.
- **Baseline** (`docs/BENCHMARKS.md`): against a server that allows 4 connections and answers 429 above that, the app fell
  to about one connection and never climbed back; a slow first part held the finish back; clean localhost throughput is
  about a fifth of curl's.
- **Done:** a connection that dropped after making progress reopens at once and costs no retry (throttled lossy
  scenario 7.8 to 33.5 MiB/s); slow-tail handling by splitting the slow part with an idle connection (24.6 to
  35.6 MiB/s at 16 connections, no change at 8); host-cap learning, partly (refusal bursts settle the cap at what the
  server accepted and the cap is probed upward: 429 scenario 4.9 to about 6.3 MiB/s, ideal about 16); adaptive request
  size.
- **Tried and dropped (2026-12-24):** a reused `readinto` buffer, no seek when the position matches, 256 KiB chunks. No
  measurable difference on the 2-CPU sandbox (clean localhost 306 to 320 MiB/s before and after); the limit there is
  Python plus the benchmark server sharing two CPUs. Reopen only with numbers from a faster machine.
- **Open:** per-worker keep-alive connection reuse; a dedicated writer thread with a bounded memory budget; a time to
  live and re-probe for the learned host cap.
- **Was:** Q06.

### P4. Per-host speed over time
- **Status:** planned · **Priority:** later
- **Goal:** the Diagnostics Center shows bytes per second over time for each host (the total-speed graph already exists).
- **Was:** open part of R05.

### P5. Real-swarm torrent benchmark
- **Status:** planned · **Priority:** gated · **Tags:** (owner)
- **Goal:** a reproducible torrent benchmark on a network the owner controls. Do not tune libtorrent defaults from the
  unreproduced "1 to 2 vs 5 MB/s" report.
- **Was:** P3 #44.

## U. UI, UX, accessibility and localization

The redesign is one coherent download workbench built on the existing controllers and core services. It does not rewrite
the engines, queue model or storage, and adds no WebView, QML or second UI framework. Each phase leaves the app
launchable, ships as its own small pull request and keeps every page route and shortcut working. Advanced controls are
grouped, never removed.

**Decisions (owner, 2026-12-17):** destinations are Add (today's Download page, with a compact "active now" strip),
Downloads (today's Queue), Torrents, Feeds (split out of Torrents), History, Tools, Settings; no separate Overview. A
download's details open in a hideable side pane (hidden by default, wide windows only). The density setting
(comfortable or compact) stays and is part of the test matrix. The reference colour preset is Material 3 Expressive
(the default); the other presets get automatic contrast checks and a vibrancy review.

**Guardrails:** no giant cards, no animation of long lists or every progress tick, no translucency that lowers contrast,
no setting that is ambiguous between global default and one download, no removed power-user control.

### U1. UI audit and experience specification
- **Status:** in progress · **Priority:** now · **Tags:** (owner)
- **Goal:** an inventory of screens, routes, shortcuts, dialogs, settings ownership and duplicated or dead controls, so
  nothing can disappear by accident.
- **Done:** `docs/UI_AUDIT.md` is written.
- **Open:** the owner's review and the decisions listed at its end.
- **Was:** UI-0.

### U3. Application shell and navigation
- **Status:** in progress · **Priority:** soon
- **Goal:** sidebar, page headers, global search entry, primary Add Download action and feedback placement, with all
  pages reachable, valid shortcuts, no duplicated navigation state and screenshots at normal and narrow widths.
- **Done:** Feeds page, page names and the shared page title in the top bar; global search through the command palette.
- **Open:** a narrow-width pass; resize behaviour. (The Windows highlight bug is B3.)
- **Was:** UI-2.

### U4. Add and Analyse workflow
- **Status:** in progress · **Priority:** soon
- **Goal:** URL entry, batch analysis, result selection, advanced options disclosure, destination and filename summary
  and one queue action; single and batch flows work, selected-only queueing is correct, with tests for cancel, invalid,
  duplicate, playlist and partial failure.
- **Done:** inline banners for folder and clip-range errors; "Download this" on a link card queues one link (F32).
- **Open:** batch result selection. (The dialogs that should become inline questions are U9.)
- **Was:** UI-3.

### U5. Downloads list and detail inspector
- **Status:** in progress · **Priority:** soon
- **Goal:** compact list, clear state hierarchy, bulk actions and an inspector (overview, activity, files, settings,
  advanced); actions still call the existing controllers; tests for selection, reorder and live updates.
- **Done:** a Details button shows a pane for the selected download, beside the list on windows 1000 px or wider and
  under it otherwise, hidden by default.
- **Open:** the inspector tabs for activity, files, settings and advanced.
- **Was:** UI-4.

### U6. History, Torrents, Feeds and Tools on the shared shell
- **Status:** in progress · **Priority:** later
- **Goal:** one toolbar and layout pattern across these pages; the 50,000-entry history benchmark does not regress;
  torrent and RSS behaviour unchanged.
- **Done:** every page shows its name in the shared top bar (`tests/test_ui_matrix.py`); cross-view search runs through
  the command palette; the Torrents status line wraps instead of forcing a wide page.
- **Open:** History, Torrents and Tools keep their own toolbars; merge them into one pattern.
- **Was:** UI-5.

### U7. Settings: defaults separate from per-download properties
- **Status:** in progress · **Priority:** later
- **Goal:** global defaults are clearly separate from one download's properties; searchable groups; safe group resets;
  round-trip and reset tests.
- **Done:** searchable groups; "Reset this group" for Appearance, Automation, General and Notifications; "?" help on the
  advanced-only controls; Settings says they are defaults for new downloads and points to Advanced options.
- **Open:** the scope labels (U11).
- **Was:** UI-6, 22b, 27b.

### U8. UI qualification
- **Status:** in progress · **Priority:** later · **Tags:** (win)
- **Goal:** motion, density, colour presets, high DPI, narrow windows, keyboard, screen reader, 200% text and title bars
  with screenshot and accessibility evidence; effects degrade gracefully; no startup regression.
- **Done:** `tests/test_ui_matrix.py` runs every page under all six presets, both densities, 100% and 130% text and a
  wide and a narrow window (it found the Torrents width problem).
- **Open:** manual passes on Windows: high DPI, screen reader, title bars, keyboard walk.
- **Was:** UI-7.

### U9. Inline questions instead of dialogs
- **Status:** planned · **Priority:** later · **Tags:** (decide)
- **Goal:** the large-playlist, WebM-thumbnail, dry-run, free-space, FFmpeg and invalid-folder questions move into the
  Add flow, which needs a design for an in-page question. "No links" and "still checking" are already notices.
- **Was:** item 24.

### U10. Colour presets, motion and dialog style by eye
- **Status:** in progress · **Priority:** later · **Tags:** (owner)
- **Goal:** the owner judges the presets on screen. Done after 0.1.5 and confirmed on Windows: Stone has a real orange
  accent on warm surfaces; Obsidian, Graphite and Midnight have more saturated accents and richer surfaces.
- **Open:** a motion pass; dialogs and the first-run tour in card style; the remaining presets checked by eye.
- **Was:** item 26, part of UI-1.

### U11. Settings scope labels
- **Status:** planned · **Priority:** later
- **Goal:** every setting says whether it is global, a queue default or per download.
- **Was:** R15.

### U12. Accessibility testing with real tools
- **Status:** planned · **Priority:** later · **Tags:** (win)
- **Goal:** an NVDA and Narrator walk of the main pages; 200% text; Windows high contrast; focus-order walk; tests for
  status glyphs and reduced motion; Settings horizontal scroll at 700 px. Contrast and names are already tested
  automatically.
- **Was:** P1 #10; `docs/ACCESSIBILITY.md`.

### U13. Web console on a real phone
- **Status:** planned · **Priority:** later · **Tags:** (win)
- **Goal:** the console works at 360 px on iOS and Android browsers (CSS only so far).
- **Was:** P1 #12.

### U14. Locale decimal marks and right-to-left review
- **Status:** planned · **Priority:** later · **Tags:** (decide)
- **Goal:** sizes and speeds use the locale's decimal mark on screen (a display-only layer; the API and the CLI stay in
  English form), and someone who reads a right-to-left language reviews the layout.
- **Was:** item 28b, part of Q21.

### U15. Translation catalogues and a language selector
- **Status:** deferred · **Priority:** gated · **Tags:** (decide)
- **Goal:** Qt's translator and Linguist workflow (no new library), a build step that extracts `.ts` files, loading the
  chosen `.qm` at start and a language box in Settings. See the research note "Translation".
- **Was:** item 55, Q16, decision D4.

### U16. Queue UX extras
- **Status:** planned · **Priority:** later
- **Goal:** optional mini progress window, Windows taskbar progress with a fallback elsewhere, a sortable scheduler
  table, a bounded size preflight when adding many links, opt-in sounds.
- **Was:** Q15.

## F. Features

### F2. Site grabber projects
- **Status:** tested (one part open), unreleased · **Priority:** later
- **Done:** saved projects and their links in SQLite (`core/net/grabber_projects.py`; only known settings kept, URL
  passwords stripped, a stopped run saves nothing); open, save, rerun and delete in the dialog; a rescan reports new and
  gone links; bounded parallel crawl (`workers`, at most 4, request starts spaced by the delay); redirects that leave
  the crawl scope are refused; a pages-at-once control; a sign-in prompt on 401 (login goes to the login store, only
  over https, asked once per scan); Local API routes `/v1/grab/projects` (not for the extension or paired devices),
  MCP tools and `--ctl projects|project|project-run`.
- **Open:** ticked links still join the normal batch; a visible queue group for one scan needs a group ID in the add
  flow.
- **Evidence:** `tests/test_grabber_projects.py`, `tests/test_grabber_dialog_projects.py`, `tests/test_grab_api.py`
  (hostile redirects: other host, outside the folder, non-web scheme, login not sent to the target, a failing scope
  check refuses).
- **Was:** Q07.

### F3. Cloud upload follow-ups (rclone)
- **Status:** in progress · **Priority:** soon · **Tags:** (win)
- **Done:** optional upload of each finished file through rclone (Settings > Automation; copy or move; the destination
  must be a remote already set up in rclone; never exported or imported; `core/system/rclone.py`); the Test button
  really contacts the remote; "move" asks before it deletes the local file (`tests/test_cloud_upload.py`,
  `tests/test_cloud_settings_ui.py`). The app stores no cloud login.
- **Open:** upload progress and state in the queue; per-site destination folders; a folder picker that browses the
  cloud; a real Windows test of the upload.
- **Was:** item 54, R13.

### F4. Browser extension
- **Status:** planned · **Priority:** gated · **Tags:** (owner)
- **Goal:** quality and stream picker (needs a quality field in the add-download API first), capture of all links, images
  and videos, an accept-then-cancel handshake so a browser download is cancelled only after the app accepts it,
  queueing links while the app is closed with a retry state in the popup, Firefox build and store listings (the owner's
  developer accounts).
- **Done:** send all tabs; alarm-based badge reset.
- **Was:** item 30, Q10, R12.

### F5. Web console: live updates and settings
- **Status:** deferred · **Priority:** later
- **Goal:** server-sent events instead of polling (every 2 s while visible; wait until polling shows a cost). Settings
  editing is left out on purpose: a stolen token should not change app behaviour.
- **Done:** read-only Torrents and History views.
- **Was:** item 31.

### F6. Hardware-encoder choice
- **Status:** planned · **Priority:** gated · **Tags:** (win)
- **Goal:** NVENC, Quick Sync, VAAPI or VideoToolbox in presets and post rules, with the software fallback (the only
  part tested). Needs matching hardware.
- **Was:** item 41.

### F7. Global search across queue and history
- **Status:** in progress · **Priority:** later
- **Goal:** one search over queue and history with the privacy rules kept and debounced input.
- **Done:** cross-view search through the command palette.
- **Was:** part of item 51.

### F8. Multi-mirror downloads
- **Status:** planned · **Priority:** later
- **Goal:** probe that mirrors are identical, then spread ranges across them.
- **Was:** Q12.

### F9. Segmented FTP and FTPS
- **Status:** planned · **Priority:** later
- **Goal:** segments for servers that support REST, with a single-stream fallback.
- **Was:** Q13.

### F10. Hugging Face provider
- **Status:** planned · **Priority:** later
- **Goal:** model and dataset picker, quantization choice, SHA verification. The token is never put in URLs, logs or
  state and is never sent to CDN hosts.
- **Was:** Q14.

### F11. Archive and scan polish
- **Status:** planned · **Priority:** later
- **Goal:** RAR5 and Zstd edge cases, a custom scanner command, a clear "scanner unavailable" policy, one
  post-processing event format.
- **Was:** Q11.

### F12. Direct LAN transfer between devices
- **Status:** planned · **Priority:** gated · **Tags:** (decide)
- **Goal:** only after a written threat model (device identity, consent, revocation) and a small first scope.
- **Was:** Q17.

### F13. Dedicated HLS/DASH engine
- **Status:** planned · **Priority:** gated
- **Goal:** only if real yt-dlp gaps appear.
- **Was:** Q20.

### F14. Plugin interface
- **Status:** planned · **Priority:** gated · **Tags:** (decide)
- **Goal:** see the research note "Plugins". Recommendation: wait; the post-download command covers most uses.
- **Was:** item 53, decision D3.

### F15. SFTP destination
- **Status:** planned · **Priority:** gated · **Tags:** (decide)
- **Goal:** see the research note "SFTP destination".
- **Was:** research note.

### F16. Cloud destinations beyond rclone
- **Status:** planned · **Priority:** gated · **Tags:** (decide)
- **Goal:** only after a clear credential and delete-after-upload design.
- **Was:** Q19.

## A. API, command line and MCP

### A2. Per-route API timeouts and operation IDs
- **Status:** planned · **Priority:** later · **Tags:** (decide)
- **Goal:** a stalled client is already cut off after 15 s, but a timeout cannot cancel work that has started. Decide what
  a timed-out request should do, then add per-route timeouts and an operation ID with a status lookup for slow requests.
- **Was:** ledger E, part of R17.

### A3. API usability
- **Status:** in progress · **Priority:** soon
- **Done:** the route table in `docs/API.md` is checked against the service (`tests/test_api_docs.py`).
- **Open:** token creation and rotation UX with a scoped description; an OpenAPI file; request examples; proxy and TLS
  samples.
- **Was:** R17.

### A5. MCP stdio server handles one request at a time
- **Status:** planned · **Priority:** soon
- **Goal:** a long `wait_for_download` must not block other requests; needs a threaded reader and ordered writes.
- **Was:** open part of Q08.

### A7. Stable `--cli --json` schema, `--ctl` for torrents
- **Status:** planned · **Priority:** later
- **Goal:** the older `--cli` mode keeps its own JSON document and exit codes; give it a schema test, and add torrent
  commands to `--ctl`.
- **Was:** open part of Q09.

## R. Release, packaging and platform checks

### R1. Prove the signed-update path
- **Status:** implemented · **Priority:** now · **Tags:** (owner) (win)
- **Goal:** the in-app update prompt says the checksums carry a valid signature, from a real signed release.
- **Done:** the app verifies the signature (`core/system/release_signature.py`, tested with fakes); the real 0.1.3 bundle
  was verified offline; the workflow pins cosign 3 (0.1.2's signature uses cosign 2's old layout and cannot be read).
- **Open:** click "update to latest" once from an older build; confirm the SBOM and the frozen build with the sigstore
  data files in CI; record exact FFmpeg, aria2c and Deno versions and hashes.
- **Evidence:** `tests/test_release_signature.py`, `docs/RESEARCH_SIGSTORE.md`.
- **Was:** P0 #4, ledger B.

### R2. Python 3.12 on CI
- **Status:** in progress · **Priority:** soon · **Tags:** (decide)
- **Goal:** a green CI run on 3.12 for Linux and Windows. The source range is 3.12 to 3.13; packaged builds ship 3.13.
- **Detail:** Linux 3.12 has passed since 2026-12-19 after a long run of a segfault in `test_ui_kit_components` that never
  reproduced under gdb. Windows on 3.12 is not in the matrix yet. If the crash returns, 3.12 support is dropped (owner
  decision).
- **Was:** P0 #5.

### R3. Packaged-app smoke test in CI
- **Status:** in progress · **Priority:** soon
- **Goal:** build, run `--help` and `--db-check` (done), a window self test (`--self-test`, offscreen: required
  packages, icon, extension, settings, tools, main window built and every page shown; informational until it passes on
  a runner), first-run config, update path and clean shutdown; the same on the macOS and Linux builds.
- **Evidence:** `tests/test_selftest.py`; Windows build step "Self test of the packaged program".
- **Was:** P0 #6, ledger "Phase 6".

### R4. Windows pass
- **Status:** planned · **Priority:** soon · **Tags:** (win)
- **Goal:** Mica or acrylic, title bar, 125 to 200% DPI, token file ACL, checked by eye and by test on Windows 10 and 11.
  Verified so far on Linux and by the owner's screenshots only.
- **Was:** P0 #7.

### R5. macOS and Linux desktop checks
- **Status:** planned · **Priority:** later · **Tags:** (win)
- **Goal:** a real check of the macOS and Linux builds by hand (today only the CI build and the sandbox).
- **Was:** last-verified table.

### R6. Packaging and code signing
- **Status:** planned · **Priority:** gated · **Tags:** (owner)
- **Goal:** Windows installer or MSI, macOS Intel and Linux packages, a publisher certificate. A platform is advertised
  only after a real smoke test.
- **Was:** Q18.

### R7. Binary inventory with real binaries
- **Status:** in progress · **Priority:** gated · **Tags:** (owner)
- **Goal:** fill `packaging/binaries.sources.json` (not created yet), put real binaries in `bin/` for a build and run
  `tools/binary_inventory.py check` in the release workflow. The tool exists.
- **Was:** R11, part of P3.

### R9. Tick pre-release on 0.1.6
- **Status:** planned · **Priority:** now · **Tags:** (owner)
- **Goal:** release housekeeping that only the owner can do on GitHub.
- **Was:** new.

## E. Engineering: tests, CI and code structure

Long-term work; do one small step at a time, with tests first, and never mixed with a feature.

### E3. Blocking tests on `unstable`
- **Status:** implemented · **Priority:** now
- **Goal:** the Linux and Windows test jobs have no `continue-on-error`. Done for Linux; keep Windows blocking after its
  first green run; macOS stays informational until a real macOS check exists. Tests run only on pushes to `unstable`.
- **Was:** R04.

### E5. Import seams
- **Status:** planned · **Priority:** later
- **Goal:** `ui/main.py` has a file-wide `# ruff: noqa: F401` and tests patch names through `tests/main_patch.py`.
  Introduce explicit service bundles (settings reader, update service, queue factory, dialogs, clock) passed into the
  window and controllers; migrate tests area by area; then remove the blanket suppression and `main_patch`.
- **Was:** S01 (audit).

### E6. Facade governance
- **Status:** planned · **Priority:** later
- **Goal:** eight modules carry file-wide F401 suppressions and `core.utils` has a lazy `_MOVED` map. Give each an
  explicit `__all__`, an import-surface test and a status (public, or temporary with a removal rule).
- **Was:** S02 (audit).

### E7. Large modules
- **Status:** planned · **Priority:** later
- **Goal:** do not split blindly: write a responsibility map first, extract pure logic, keep a facade. Candidates:
  `queue_manager.py` (3.3k lines), `core/base.py` (2.8k), `system/integration.py` (2.5k plus the new grabber routes),
  `torrent.py` (2.3k), `core/utils.py` (2.0k), `lists_history.py`, `options_panel.py`, `dialogs_playlist.py`.
- **Was:** S03 (audit).

### E8. Large test files
- **Status:** planned · **Priority:** later
- **Goal:** split `test_direct_files.py`, `test_integration.py`, `test_torrents.py` and `test_media_processing.py` by
  failure domain, with shared servers and fixtures in small support modules.
- **Was:** S04 (audit).

### E9. Types beyond `src/core`
- **Status:** planned · **Priority:** later
- **Goal:** mypy covers core-facing tests and Qt-free UI contracts, then controllers; add `warn_unused_ignores`; run a
  POSIX-platform pass besides `win32`; replace `dict[str, Any]` internal contracts with dataclasses or `TypedDict`.
- **Was:** S05 (audit).

### E10. Ruff rules
- **Status:** planned · **Priority:** later
- **Goal:** re-enable `B904` and `B905` first, then `B007` and `B008`; keep the security ignores narrow with reasons.
- **Was:** S06 (audit).

### E11. Pull-request checks
- **Status:** planned · **Priority:** later · **Tags:** (owner) (decide)
- **Goal:** safe read-only `pull_request` runs for tests and quality, once the owner decides that pull requests (not
  only `unstable` pushes) should be tested. Keep `pull_request_target` away from untrusted code. The `main` branch rule
  is the owner's. Investigate why the label workflow (`pr.yml`) shows a startup failure.
- **Was:** S07 (audit).

### E12. Coverage
- **Status:** planned · **Priority:** later
- **Goal:** the coverage run was cancelled on the audited commit; confirm a full run, then only ever raise the floor
  (now 62%), with direct tests for resume, update verification, queue state and network policy.
- **Was:** S08 (audit).

### E13. Quarantine policy for a flaky test
- **Status:** planned · **Priority:** later
- **Goal:** an owner, a reason, an expiry date and a visible report. No silent retries or skips.
- **Was:** S09 (audit).

### E14. Screenshot checks by region
- **Status:** planned · **Priority:** later
- **Goal:** the screenshot check is informational. Before it blocks (main pages only, after two or three releases),
  compare regions or crops of key controls, not a mean over sampled pixels (which can miss a clipped label).
- **Was:** P1 #13, R16.

### E15. Test hygiene
- **Status:** planned · **Priority:** later
- **Goal:** warning budgets (new warnings fail the run, as `-W error` already does locally) and checks for Qt object
  lifetime problems (widgets used after deletion) in the UI matrix.
- **Was:** R19.

### E16. Settings round-trip gaps
- **Status:** planned · **Priority:** later
- **Goal:** `tests/test_settings_roundtrip.py` covers apply, save, apply; add preset-specific stale state and the GUI
  persistence of queue limits (export round trip is tested).
- **Was:** ledger P02, P03, P06, P07, P04.

### E17. Dead code
- **Status:** planned · **Priority:** later
- **Goal:** vulture ran once (one real bug fixed); the rest are facade re-exports (see E6).
- **Was:** ledger C.

## D. Documentation

### D4. Licence texts for bundled binaries
- **Status:** in progress · **Priority:** later
- **Goal:** packages are listed in `docs/THIRD_PARTY.md` and binary licences are named, not bundled as text; ship the
  texts with the binaries.
- **Was:** ledger "Third-party notices".

## B. Reported bugs

Closed unless a report brings one back; do not spend time re-tracing old IDs.

### B1. Playlist misbehaviour
- **Status:** planned · **Priority:** gated
- **Detail:** no failing case found. Needs a report with a playlist link that misbehaves.
- **Was:** ledger Q18 (playlist).

### B2. Repeat requests and a disputed report
- **Status:** planned · **Priority:** gated
- **Detail:** both need steps to reproduce.
- **Was:** ledger U06, D02.

### B3. Navigation highlight on Windows
- **Status:** planned · **Priority:** soon · **Tags:** (win)
- **Detail:** the oval highlight is drawn with a rectangular shadow. Fix and add a screenshot check.
- **Was:** part of UI-2.

---

# Done register

One row per finished task. Evidence is the test file or check that shows it.

| ID | Task | Evidence | Was |
|---|---|---|---|
| S1 | Docker token safety: a placeholder token refuses to start, weak tokens warn, `0.0.0.0` without TLS warns | `tests/test_serve_token.py` | R01 |
| C1 | Durable resume: `fsync` before a state snapshot, atomic state writes, `If-Range` with a strong ETag, a resumed response accepted only as a matching 206, clean restart otherwise, tail comparison when no validators | `tests/test_direct_files.py::DurableResumeTests` | Q02 |
| C2 | State hardening: version field, segments must tile the file, size and count caps, malformed state rejected, no secrets from URLs | `StateHardeningTests` | Q03 |
| C3 | Fault injection: kill at each checkpoint, failed `fsync`, disk full, changed or weak ETag, 200 to a range request, wrong Content-Range, 416, corrupt state, repeated resume | `DurableResumeTests` (includes a killed process) | Q04 |
| C4 | Queue restore report: what was restored, what was dropped and why, with retry or discard | `tests/test_restore_order.py::RestoreReportTests` | R06 |
| C5 | Silent-exception audit: every broad handler records to `suppressed`; counts in the support bundle; a test fails on a new silent handler | `tests/test_suppressed.py`, `tests/test_no_silent_handlers.py` | R07 |
| P1 | Benchmark suite: clean link, throttle, drops, 429/503, latency, slow tail, many small files; compared with curl (aria2c when installed) | `benchmarks/benchmark_matrix.py`, `docs/BENCHMARKS.md` | Q05 |
| P3 | Engine metrics: per-host counters in the support bundle and a Diagnostics Center pane next to the hidden-error counts | `tests/test_engine_metrics.py`, `tests/test_diagnostics_engine_view.py` | R05 |
| P6 | SQL history: measured and closed (SQLite since the JSON migration; 20,000-row save about 90 ms, 50,000-row search near 0.2 s); revisit only on a real slowdown | `benchmarks/benchmark_history_storage.py`, `benchmark_history.py` | item 56 |
| U2 | Design foundations: tokens, variants, presets, contrast tests, component gallery | `docs/DESIGN_SYSTEM.md` | UI-1 |
| F1 | Site grabber crawl: depth up to 4 pages, stay on the site or folder, robots.txt, delay, report; script-rendered pages through the installed Edge, Chrome, Chromium or Brave (no new library; private addresses refused unless a proxy is set). Not covered: sign-in pages through the render mode, links that load after a click or scroll | `tests/test_site_tools.py` | item 52 |
| F17 | First-run dependency wizard: FFmpeg, aria2, Deno or Node.js, PATH help | `tests/test_dependency_install.py`, `tests/test_dependency_wizard.py` | part of item 51, R08 |
| F18 | CLI `--json` for downloads and `--dry-run` | `tests/test_integration.py` | 32 |
| F19 | Retry with a new link | tests in the queue suite | 33 |
| F20 | Torrent scan state in the list | torrent suite | 34 |
| F21 | Activity timeline including redirects and mirror changes | `explain` and `activity` routes | 36, 48 |
| F22 | Total speed graph | `core/downloads/progress_view.py` | 37 |
| F23 | Pairing management | `tests/test_integration.py` | 38b |
| F24 | RSS feeds for videos and audio | feeds tests | 39 |
| F25 | Post-processing on its own background pool | queue suite | 40 |
| F26 | Login preflight in `--dry-run --json` | CLI tests | 42 |
| F27 | Optional folders by file type | settings tests | 45 |
| F28 | Duplicate and conflict dialog plus filename preview | queue suite | 46 |
| F29 | Bandwidth presets | schedule tests | 47 |
| F30 | Queue export and import | queue suite | 49 |
| F31 | Queue filter by destination, tray notification throttle, duplicate detection by file hash | queue suite | part of 51 |
| F32 | One-link quick download from a link card | UI tests | 25b |
| A1 | API hardening: per-token requests per minute, links per minute, queue cap, expensive-operation limit, configurable; 503/504 answers, `Idempotency-Key`, graceful shutdown | `tests/test_api_limits.py` | P1 #14, ledger "Resource caps" |
| A4 | MCP parity: `wait_for_download`, `explain_download`, `download_activity`, `get_stats`, `show_window`, grabber project tools, a contract test for every tool, a clear error when the app or token is missing | `tests/test_mcp_wait.py`, `tests/test_mcp_contract.py` | Q08 |
| A6 | `--ctl`: stable JSON envelope, exit statuses, error codes, `wait`, operation IDs (`docs/USAGE.md`) | `tests/test_ctl.py` | Q09 |
| R8 | Software bill of materials: CycloneDX attached, checksummed, signed and attested on each release | release workflow | ledger SBOM |
| E1 | mypy at a hard zero on `src/core`; plain `mypy` in CI | CI quality job | R02 |
| E2 | `ruff format --check` in CI | CI quality job | R03 |
| E4 | Pinned Ruff and mypy in the `dev` group, locked versions in CI, strict test runner, one canonical runner contract, `AGENTS.md` | `tests/test_suite_contract.py`, `tests/test_run_suite_policy.py` | audit urgent items |
| D1 | `ROADMAP.md` is the only planning file | `tests/test_docs_links.py` | Q01 |
| D2 | Troubleshooting guide and dependency policy | `docs/TROUBLESHOOTING.md`, `docs/DEPENDENCIES.md` | R18 |
| D3 | Docs are checked against the code: links and file names, and the API route table | `tests/test_docs_links.py`, `tests/test_api_docs.py` | new |

---

# Reference

## Rules for the engine and quality work

- Every engine change needs a recorded baseline, a checksum check and a tested fallback. No tuning from anecdotes.
- Behaviour is implemented independently; no code is copied from other projects. The project is GPL-3.0-or-later, so any
  new dependency needs a licence check and a research note.
- A higher connection cap is opt-in and learned per host; it is never the default.
- Localhost numbers are labelled as localhost and never presented as internet speed.

**Not copied on purpose:** a rewrite in another language, 32 connections by default, HTTP/3 by default, a new HLS/DASH
engine, automatically trusted LAN devices, cloud upload before a safe credential lifecycle, visual effects that cost
accessibility, and platform claims based only on a CI artifact.

**Not planned:** mobile app, visual crop and trim editor, built-in torrent search. (`OPTIONS` returns 501 on purpose;
HTTP and HTTPS are treated as the same link for the duplicate warning on purpose.)

## Decisions and owner-only items

Settled (history is in `Changelog.md`): Python 3.12 stays supported (R2); SQL history was measured and closed (P6);
Dependabot's yt-dlp pin is a floor (`>=`) with `uv.lock` fixing the version; narrow windows are covered by
`tests/test_ui_matrix.py`.

Needs the owner:
- Merge the open pull request from `unstable`; set the `main` branch rule (require a pull request, no bypass) (E11).
- Read the Dependabot alerts (S8); tick pre-release on 0.1.6 (R9).
- Click "update to latest" once from an older build (R1).
- Real Windows tests: rclone upload (F3), a password-protected RAR (S2), power loss (C9); macOS and Linux desktop checks
  (R5); a real-swarm torrent benchmark (P5).
- Firefox and Chrome store listings and the extension quality-picker API field (F4); real binaries plus
  `packaging/binaries.sources.json` (not created yet) (R7).
- Decisions: connect-time address check (S3); OS keychain library (S4); wrong-password behaviour (S5); per-route API
  timeouts (A2); SFTP (F15), plugins (F14), translation (U15); in-page questions (U9); right-to-left review (U14);
  default connection cap (stays opt-in unless a benchmark on real hosts says otherwise); LAN transfer (F12).

## Research notes (decisions pending)

Nothing here is built. Each item adds a library, an outside tool or a stability promise, so it needs the owner's approval.

- **SFTP destination (F15).** Options: the system OpenSSH client (`sftp`/`scp`, no new dependency, key login only
  because a background process cannot answer a password prompt), `paramiko` (pure Python, LGPL, supports passwords,
  larger attack surface), `asyncssh` (modern, same trade-offs). Recommendation: system OpenSSH, key login only, a "Test
  connection" button, host-key checking always on (never `StrictHostKeyChecking=no`). Risk: depends on the user's
  OpenSSH version.
- **Cloud destinations (F3, F16).** Done through rclone: the app never sees a cloud password or token. Further
  destinations wait for a credential and delete-after-upload design.
- **Translation (U15).** No new library: Qt's translator and `pyside6-lupdate`/`pyside6-lrelease` ship with PySide6, and
  every visible string already goes through `tr(text, context)`. Missing: a build step that extracts `.ts` files,
  loading the chosen `.qm` at start, and a language box in Settings. The real cost is translators. Recommendation: build
  the extraction and selector with English only, then add one language the owner can check, then more. Right-to-left
  layout is handled by the layout-direction setting (review needs a reader).
- **Plugins (F14).** A plugin is third-party code with the app's permissions (cookies, history, files), needs a new
  section in `docs/THREAT_MODEL.md` and is a stability promise. Recommendation: wait. If wanted later: a user-placed
  folder of Python files, loaded only after an explicit "I trust this folder" switch, three hooks (link found, file
  finished, download failed), and a version number the app refuses to load on mismatch.

## Working agreement and handoff

- **Source layout:** PySide6 + yt-dlp. `src/core` (net, downloads, processing, system, history, theme) and `src/ui`
  (window and controllers, dialogs, pages, queue_view, toolkit). mypy covers `src/core`.
- **Gate:** `python tests/run_suite.py` (one process per test file, `unittest`, strict: a first failure always fails),
  then `ruff check`, `ruff format --check` and `python -m mypy`. The full gate takes about 9 minutes on 2 CPUs. Windows
  CI allows at most 6 skips, Linux 0. Details: `docs/DEVELOPMENT.md`, `AGENTS.md`.
- **Branches:** commit to `unstable` (tests run on every push to it and nowhere else); a pull request from `unstable`
  to `main` is merged by the owner, who also tags releases. No version bump without a release.
- **Constraints:** never disable TLS verification; downloaded files and cloned repositories are untrusted data; no
  secrets in logs, reports or state; no new or replaced library without a research note and approval; do not weaken CI;
  do not tune libtorrent from the unreproduced "1 to 2 vs 5 MB/s" report.
- **Evidence rule:** current code beats old reports. Nothing is marked done without a test or a check.
- **Not verifiable from the agent sandbox:** Windows and macOS runs, the in-app signature prompt, the Windows frozen
  build, screen readers, real phones, real torrent swarms, hardware encoders, a real `unrar`.

## Last verified, per platform

| Platform | Last verified | What was checked | Not checked |
|---|---|---|---|
| Linux (agent sandbox, Python 3.13) | 2026-12-24 | full test gate, mypy on `src/core`, ruff check and format, offscreen UI screenshots | real desktop session, Wayland, packaged build |
| Linux CI (`unstable` pushes) | see the Actions tab | tests, quality, coverage, security, build | Python 3.12 job history beyond R2 |
| Windows (owner, manual) | 2026-12-22 | UI screenshots after the rail, toggle and rounded-corner fixes; earlier: colours, halo, menu bar, Show in folder | rclone upload, installer, DPI 125 to 200%, screen readers, Mica and title bar |
| macOS | never | nothing by hand (CI build only, informational) | everything |
