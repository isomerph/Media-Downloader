# Roadmap

The one plan for Media Downloader Ultra. It replaces `FEATURE_PLAN.md`, `UPGRADE_PLAN.md`, `UX_PLAN.md`,
`IMPROVEMENT_PLAN.md` and the old roadmap table (all still in git history). Items are ranked: do the top first.
Update this file when an item changes status. Tags: **(you)** needs the owner, **(win)** needs a real Windows or macOS
machine, **(decide)** needs a decision first (see the end).

## Done so far (short)

- Released 0.1.1. CI is green (tests on Windows and Linux, code quality, Docker image smoke test). The intermittent
  `test_audit_fixes` crash is fixed (a test started a real worker thread). Windows skip gate allows 6.
- P5 maintainability finished: all window mixins are controllers (methods that call `super()`, `__init__` and static
  methods stay in the mixins on purpose); `OptionsPanel._build` and `TorrentsPage._build` are section methods and the
  torrents detail pane is its own module; `QueueItem` and `HistoryEntry` (`core/history/history_entry.py`) type the
  queue and history dicts in the UI; Windows runs `-W error`; the coverage job fails under 62% (measured 65%, raise
  the floor as it rises).
- Docker image smoke-tested in CI; systemd service unit and guide (`docs/SYSTEMD.md`).
- Threat model written (`docs/THREAT_MODEL.md`). Decisions settled: Python 3.12–3.13, local-network links refused
  from phones and the extension, Sigstore keyless signing, merge commits for release PRs.

- Maintainability: `base.py` split (`subscriptions.py`, `site_profiles.py`); `torrents.py` and `options_panel.py` split
  into page, dialogs, widgets, values and settings I/O; one `unique_path`; typed `QueueItem` for the queue manager;
  Ruff `I`/`UP`/`S` on; code formatted with `ruff format`.
- Shortcut editor swaps two shortcuts; the help links follow the running version (tag for a packaged build, `main`
  from source).
- API limits: per-client requests, links, expensive operations and queue cap, with 429 and `Retry-After`; the rest of
  item 14 is still open (see the table).
- Security passes 1–4: folder and path checks, Basic auth only over https, archive pre-checks and caps, proxy for RSS,
  `.torrent` and FTP probing, SSRF check on redirects, DPAPI prototypes and token ACL, short-lived pairing tokens,
  shutdown, thumbnails, `open_db`, and the rest of the review's Phase 2.
- Structure: `core/` and `ui/` are packages; `kit.py`, `utils.py`, `services.py`, `tools.py`, `panels.py` are facades;
  `QueueManager` split by composition; controllers started.
- Engines: BitTorrent (libtorrent, stages 1–3), FTP/FTPS, headless core, `serve` and `cli`, web console, LAN pairing.
- UX parts U1–U17: queue, torrents, history, settings, download page, tools cards, link-card chips, contrast and
  accessibility checks, finish toasts, pseudo-locale, error fixes, shortcuts editor, history paging, phone web console,
  screenshot baselines, help topics. Details in `Changelog.md` and `docs/ACCESSIBILITY.md`.

## Status model

Items keep their numbers when others are finished and removed, so there are gaps. Every P0 and P1 item has a **status** (planned, in progress, implemented, tested, verified, blocked), an **owner**
(you, agent, or a platform test needed), **acceptance** (what makes it finished) and **evidence** (the test, CI run or
check that shows it). "Implemented" is not "verified": only a CI run or a manual check on the real platform counts.

## P0. Release and platform reliability (do first)

| # | Item | Status | Owner | Acceptance | Evidence / note |
|---|------|--------|-------|-----------|-----------------|
| 1 | Release 0.1.2 (serve and Docker fixes, local-link policy, Python 3.12, signed checksums) | planned | you + agent | CI green on `unstable` incl. the new 3.12 job; PR to `main` merged with a merge commit; tag `v0.1.2`; release workflow green (first run of the signing step) | v0.1.1 is released but its `serve` script mode and Docker start-up fail |
| 4 | Signed update manifests and release provenance | in progress | agent | done: `SHA256SUMS` is signed with Sigstore keyless signing in the release workflow (0.1.2); still to do: the app verifies a signed manifest before installing an update; rollback if an update fails half way; tests for corrupted, missing and tampered files; SBOM and third-party notices published | decision taken: keyless (no private key to keep); the first signed release will show whether the workflow step works |
| 5 | Python support matrix | in progress | agent | decision taken: source installs and CI cover 3.12 and 3.13; packaged builds ship 3.13; 3.11 is not supported | done: `requires-python >=3.12`, lockfile re-resolved, Linux CI runs 3.12 and 3.13; still to do: a first green CI run on 3.12, Windows on 3.12 |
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
| 11 | Performance numbers | planned | agent | queue of 2,000 items and history of 50,000 rows measured; virtualisation only if the numbers need it | history paging measured at 20,000 rows |
| 12 | Web console on a real phone | planned | platform test | works at 360 px on iOS and Android browsers | CSS only so far |
| 13 | Screenshot check: implemented (informational for two or three releases, then blocking for the main pages only) | implemented | agent | before blocking: region-based comparison or crops of key controls, not only a mean over sampled pixels | the mean-difference check can miss a clipped label |
| 14 | API hardening as one task | implemented | agent | per-token requests per minute, links per minute, queue cap, expensive-operation limit (done); configurable in settings (done); tests for the limiter, the service and over the wire, plus shutdown with an idle client and with a request finishing during the drain (done); still to do: separate drain times for the GUI and headless servers, a request waiting on the GUI thread at shutdown, request timeouts per route | `tests/test_api_limits.py` (22 tests); not yet verified in CI or on Windows |
| 15 | LAN TLS: hardening, certificate trust UX, platform checks | in progress | agent + platform test | trust steps documented per system; expiry and renewal tested | HTTPS pairing and certificate renewal exist; `@lan` now also accepts 100.64.0.0/10 (Tailscale, carrier-grade NAT), tested |
| 16 | Security regression suite in one place | planned | agent | one suite for SSRF and redirect chains, rebinding, symlink and junction traversal, TOCTOU, Host/Origin checks, token scopes, revocation and expiry, archive traversal and bombs, filename spoofing, proxy and cookie leaks | tests are scattered across files |
| 18 | Folder and file collision tests for the API | in progress | agent | done: `tests/test_collisions.py` (taken names, hidden names, links including dangling ones, reserved and path-like names, read-only folder, the overwrite rule written in its docstring); still to do: Windows junctions and locked files (platform test), a folder path that is an existing file | arbitrary absolute folders are allowed on purpose; a link in the target name is now treated as taken |
| 19 | Durability: crash during save or restore, disk full, corrupt queue state, upgrade from an old format, interrupted update or cleanup | planned | agent | a test for each; the queue and history never disappear silently | restore keeps the old state on a failed save |
| 20 | Settings backup and restore (no tokens, cookies or logins by default) | planned | agent | export and import settings, profiles, subscriptions, site rules and queue setup | |

## P2. UX gaps (user-visible polish)

Done: 21 undo for cancel (queued and paused items go through the undo bar); 22 "Reset this group to the defaults" on the
Downloads, Network, Authentication and Privacy pages; 23 "Try as a file download" for links yt-dlp does not know
(failed items and link cards; torrent links already have their button); 25 History "Convert or edit video/audio"
and non-modal processing dialogs (group menus already existed); 27 "?" help beside four more advanced controls
(connections per file, SponsorBlock, cookie profile, filename format); 28 dates shown on screen follow the locale
(`format_timestamp_localized`) and the cookie sentence is translatable (RTL layout direction was already handled);
29 the design-system gallery is in the screenshot set (light and dark).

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
32. **CLI:** IDM-style switches, `mdu-cli doctor` / `--check`, JSON output.
33. **Per-download cookies and "refresh link"** for expired URLs.
34. **Torrent history rows and scan badge;** sequential mode and tracker list if missing.
35. **SHA-1/MD5** for Metalink and Digest logins.
36. **Per-download report:** why a link or file was blocked or flagged.
37. **Aggregate queue speed graph.**
38. **Per-device pairing management** and API rate/queue limits.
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
48. **Per-download activity log** (redirects, retries, mirror changes, rate-limit replies, failures as a timeline);
    this and the per-download report above can share one view with the integrity details.
49. **Queue import and export** between machines, without secrets; portable-mode migration.
50. **Read-only API mode** (monitor without permission to add, pause or remove).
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

## Decisions (settled; the defaults are in use)

| ID | Question | Default |
|----|----------|---------|
| D1 | SFTP library | paramiko, optional |
| D2 | Site grabbing scope | depth only, no script rendering |
| D3 | Plugin model | in-process first |
| D4 | Translations | on hold |
| D5 | Docker | supported |
| E1 | UX decision 1 | yes |
| E2 | UX decision 2 | yes |
| E3 | Package name field | hide it, keep Private |
| E4 | Screenshot check in CI | informational only |
| P1 | Python range | source 3.12–3.13, packaged builds 3.13 |
| P2 | Local-network links from phones and the extension | refused unless a setting allows them; desktop and main token allowed |
| P3 | Update signing | Sigstore keyless, no private key |
| P4 | Release PRs | merge commit for `unstable` to `main` (turn on "Allow merge commits"), squash for the rest |
