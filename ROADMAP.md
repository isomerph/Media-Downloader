# Roadmap and progress

Goal: stay competitive with general download managers (Gopeed, Mister Download Manager) while keeping our edge: yt-dlp
site coverage, rules, subscriptions, media tools and verification.
Effort: S = days · M = 1-2 weeks · L = several weeks · XL = a month or more.
Status: ✅ done · 🟡 partly done · ⬜ not started.

Next steps are planned in [docs/FEATURE_PLAN.md](docs/FEATURE_PLAN.md) (features) and [docs/UX_PLAN.md](docs/UX_PLAN.md) (interface); fixes and maintainability are in [docs/UPGRADE_PLAN.md](docs/UPGRADE_PLAN.md).

## Overall progress

| Phase | Items | Status |
|---|---|---|
| 1. Automation foundation | 1, 3, 5 | 🟡 items 1 and 3 done, 5 partial |
| 2. Capture | 2, 12 | ✅ done (cookies and store listing still open) |
| 3. Direct-file engine | 4, 8 | ✅ engine, queue, window paste box, cookies, checksum (CLI, API, window) and shared cap done; sidecar lookup done |
| 0. Architecture | - | ✅ 13-file layout, headless core, shared network policy, SQLite storage done |
| 4. Parity work | 6, 7, 9, 10, 11 | 🟡 6 (named queues), 7 and 11 done; 9 and 10 open |
| 5. Breadth | 13-19 | ⬜ |
| 6. Later | 20-22 | ⬜ |

## Items

| # | Item | Priority | Effort | Status | Notes |
|---|---|---|---|---|---|
| 1 | Local REST API over the queue | P0 | M | ✅ | `core/system/integration.py`, Settings toggle, [docs/API.md](docs/API.md), tests |
| 3 | MCP server on the API | P0 | S-M | ✅ | `core/system/integration.py` (mcp), stdio, 11 tools |
| 5 | Release hygiene: signing, auto-update, portable build | P0 | M | 🟡 | Update check, installer, portable mode, a release workflow, a portable zip in the build and an optional signing step (runs when `CODE_SIGN_PFX_BASE64` and `CODE_SIGN_PASSWORD` secrets exist) are in place. Still needs: an actual code-signing certificate, and a first green build run |
| 2 | Browser extension + native-messaging host | P0 | L | ✅ | `extension/`, `core/system/integration.py` (native host), one-click setup, [docs/BROWSER_EXTENSION.md](docs/BROWSER_EXTENSION.md). Open: pass browser cookies, Chrome/Edge store listing, signed Firefox add-on |
| 4 | Direct-file engine (segmented, rebalancing, resume, per-host cap) | P0 | XL | ✅ | Stage 1 done: `core/downloads/direct_download.py` (work stealing, crash-safe resume, 429/503 backoff, speed limit, checksum, 16 tests). Stage 2 done: queue job kind (`core/downloads/direct_worker.py`), link routing, history, verification flag. Stage 3 done: per-host cap shared across files (`HostLimiter`), proxy via `NetworkPolicy`. Window paste box routes file links to the engine; the API reports each item's `kind`. Stage 3 complete |
| 6 | Queue windows (weekday schedules, named queues) | P1 | M | ✅ | Core, API and CLI done: named queues with their own parallel limit, pause switch and weekly window (crossing midnight works), saved and restored with the queue. The window has a Queues dialog and a Move-to-queue menu. Left: a queue picker when adding links, a queue column in the list |
| 7 | Adaptive politeness (429/503 backoff, per-host limits) | P1 | S | ✅ | Shared cap halves on 429/503 and recovers; direct files and yt-dlp jobs use the same limiter |
| 8 | Checksum/size verification for direct files | P1 | S-M | ✅ | Size and SHA-256 in the engine; CLI `--sha256`, API `sha256`, `link HASH` lines in the window; sidecar lookup (`NAME.sha256`, `NAME.sha256sum`) via CLI `--find-checksum` and API `find_checksum`. Left: a window option for the lookup |
| 9 | Internationalisation (catalogs, RTL) | P1 | L | ⬜ | `tr()` hook exists, no catalogs yet |
| 10 | Accessibility pass | P1 | M | 🟡 | Every window gets accessible names on first show (button text or tooltip, buddy or form-layout label, placeholder, group title, table cell column and row); a test proves the main window and the Queues dialog have no unnamed control. Left: keyboard tab-order review, contrast check, testing with a real screen reader (NVDA) on Windows, more dialogs in the audit |
| 11 | Post-download actions (extract archives, move/rename, script) | P1 | S | ✅ | Extract archive, move, rename by template, run a command (no shell, 5-minute limit) |
| 12 | In-page video button | P1 | M | ✅ | Shipped inside the extension (`content.js`); verified in a real Chromium by `tests/test_integration.py` |
| 13 | Plugin interface (Python) | P2 | L | ⬜ | |
| 14 | Headless mode + Docker image | P2 | M | 🟡 | Headless core, `serve` and `cli` commands done (no Qt). Left: Docker image, service/systemd docs |
| 15 | Web UI on the API | P2 | L | 🟡 | Console done (add, list, progress, pause/resume/cancel/retry/remove, queue controls). Left: history, torrent details, settings pages, HTTPS |
| 16 | BitTorrent via a library | P1 | XL | 🟡 | Requested by the owner. Stages 1-3 done: engine on libtorrent (`core/downloads/torrent.py`): magnet, .torrent and web links, file priorities, trackers, peers, per-torrent and global limits, alternative speed with a weekly window, seeding ratio/time rules, queue limits, IP filter and bans, proxy and interface binding, encryption, torrent creation, fast-resume; 19 tests incl. a real loopback transfer. API routes (list, add, detail, 14 controls, settings), magnet and .torrent link routing from `/downloads`, and CLI (`--url magnet:...`, `--seed-minutes`, `--seed-ratio`) done, 33 tests. Torrents page (sortable list, filter, 5 detail tabs, add and create dialogs, context menu) and a settings dialog with every option, paste-box routing and save on exit done; 19 UI tests. Left: browser-extension routing of magnet links, RSS auto-download, MCP tools, per-torrent file selection for magnets after metadata, a Windows run and a real-network test |
| 17 | Per-site mirror and proxy profiles | P2 | S | ✅ | Proxy per site works through site profiles. Mirrors: a file link can carry alternate addresses (CLI `--mirror`, API `mirrors`) tried in order when one fails or serves the wrong bytes. Left: a window field, saved per-site mirror lists |
| 18 | IDM-style CLI switches | P2 | S | ⬜ | |
| 19 | Reproducible benchmarks | P2 | M | ⬜ | |
| 23 | Logged-in direct downloads (cookie profiles in the direct engine, browser proxy handoff) | P0 | M | ✅ | Cookie source reaches direct jobs; only the source is stored, cookies are read at start and never sent to another server after a redirect. Browser-cookie path untested here |
| 24 | Mirrors, checksum lookup, Metalink | P1 | M | ✅ | Metalink 3.0/4 expand into mirrored, SHA-256-verified downloads (`core/net/metalink.py`); SHA-1/MD5 not verified |
| 25 | FTP (then SFTP) in the direct engine | P2 | M | 🟡 | FTP and FTPS done (`core/net/ftp.py`, tested against a local server); SFTP left (needs an SSH library); no proxy support |
| 26 | Browser store listings, Firefox support, capture while the app is closed | P1 | M | 🟡 | Capture while closed done: with the opt-in setting the native host starts a window-less service (`--serve`) and queues the link (tested end to end here on Linux). Store listing text, permission justifications and a manifest check done ([docs/STORE_LISTING.md](docs/STORE_LISTING.md)). Firefox manifest and host registration were already in place, still untested in a real Firefox. Left: owner's store accounts and submission, screenshots, Firefox signing, a real-Firefox test, stopping the background service when the window opens |
| 27 | Network policy for yt-dlp jobs (per-server cap) | P1 | S | ✅ | yt-dlp jobs hold a slot on the shared per-host cap; 429/503 halves it |
| 28 | Database integrity check and rebuild in diagnostics | P2 | S | ✅ | Diagnostics check, `--db-check` and `--db-rebuild` |
| 29 | Docker image and web console | P2 | M-L | 🟡 | Dockerfile and compose written; image never built (no Docker daemon here). Console done |
| 30 | Detect files behind addresses with no extension (headers) | P1 | S | ✅ | `probe_file_link`/`check_link_smart`: when yt-dlp has no extractor, one HEAD request (Content-Disposition, Content-Type) decides. Window only; the API and CLI still route by extension |
| 31 | Numbered batch links (`img[001-100].jpg`, letters, steps, lists) | P1 | S | ✅ | `expand_url_pattern`, applied wherever links are read from text; capped at 2,000 per pattern |
| 32 | Site grabber: list every file link on a page, filter, pick | P1 | M | ✅ | `core/net/grabber.py`, `ui/dialogs/grabber.py`. Depth 1 only. Not yet: following links to sub-pages, pages built by JavaScript, an API/CLI route, cookies from the browser |
| 33 | Virus scan after download (Windows Defender, or any scanner command) | P1 | S | ✅ | Defender with ClamAV fallback, scan gate before completion, Risky files by default; Windows output format unverified |
| 34 | Per-download properties: change address, referer, cookies, login, speed limit, connections; refresh an expired link | P1 | M | ✅ | Queue menu > Properties. Not yet: cookies per download, a "refresh from the browser" button that asks the extension for a new link |
| 35 | Site logins for plain files (HTTP basic/digest, saved per site) | P1 | S-M | ✅ | `core/net/logins.py`. Basic only; Digest/NTLM not supported. Windows encryption (DPAPI) is written but untested here (Linux) |
| 36 | Archive handling: multi-part, 7z/RAR, passwords, delete after extract | P1 | M | ✅ | `core/processing/archives.py`; RAR needs 7-Zip or unrar installed; Windows and real RAR untested |
| 37 | Time-of-day bandwidth schedule for all downloads | P2 | S-M | ✅ | Schedule rules (Tools > Bandwidth) now also pick weekdays, and a running download follows the limit as a window starts or ends (checked every 10 s; the answer is one round behind). yt-dlp and direct downloads both follow it; torrents keep their own schedule. Not tested on Windows |
| 38 | Drop zone / mini window for quick adds | P2 | M | ✅ | `ui/system/drop_zone.py`, `core/downloads/dropped.py`. A small always-on-top target (Settings > Automation, Ctrl+Shift+D, or the tray menu): drop web links, magnets, `.torrent` and link files from anywhere. They go into the link box (or the Add torrents dialog) without bringing the window forward. Remembers its place. Right-click: download added links, open the app, reset the counter. Not tested on Windows or with several monitors |
| 39 | Per-connection / segment view and speed graph | P2 | M | ✅ | `core/downloads/progress_view.py`, `ui/queue_view/progress_graphs.py`. Select a download in the queue: a speed graph (last two minutes, any download) and, for direct downloads split into parts, a map of the file with one bar per part. Not yet: the map for yt-dlp fragment downloads, torrent peers on the same panel, a history of graphs for finished downloads |
| 40 | Packages: a multi-link batch gets a name and its own folder | P2 | S-M | ✅ | `core/downloads/packages.py`; a "Package name" box beside Download. The batch saves into `<folder>/<name>` and shows as one queue group (cancel, remove, progress). Playlists inside a package keep their own group but save in the package folder. Not yet: moving finished files between packages |
| 41 | Proxy list with rotation and failover | P2 | M | ✅ | `core/net/proxy_pool.py`. List several proxies in the proxy box (spaces or commas): each download takes the next one; a proxy that fails is skipped for five minutes and the retry uses another. Proxy errors are their own category, retried like network errors. Test proxy checks every entry. Never falls back to no proxy. Not yet: per-site proxy lists, a health view |
| 42 | Torrent RSS auto-download, magnet capture in the extension | P2 | M | ✅ | RSS was already built (`core/net/rss.py`, Torrents > RSS...: feeds with include/exclude patterns, checked on a timer, new items go to the torrent list). Added now: the extension can send clicked magnet links to the app (popup > "Send magnet links to the app", off by default). Plain left-clicks only; if the app is closed the link opens as usual. Not tested in a real browser. Not yet: RSS for web video links |
| 43 | Clean-scan badge and torrent scanning | P1 | S | ✅ | "Scanned, clean" on queue cards; finished torrents are scanned too (infected: paused, optional delete); shown in the torrent General tab. Not yet: history rows, a full scan report window |
| 44 | Duplicate detection for every download type | P1 | M | ✅ | `core/downloads/guards.py`: queue, history, existing file, same list. Window: setting "When a link is already known"; API `allow_duplicates`; CLI `--allow-duplicates` (headless skips by default); torrents match by info hash and cannot be added twice. Not yet: an "add anyway" prompt in the window (it skips and tells you) |
| 45 | Per-site rules (folder, queue, priority, speed limit, scan) | P1 | M | ✅ | `core/downloads/siterules.py`, File > Site rules. Applies to yt-dlp, plain files, FTP, Metalink and torrent links |
| 46 | Free-disk-space guard, size-aware | P1 | S | ✅ | Setting "Keep this much disk free" (default 500 MB, 0 = off); queue holds items that will not fit; torrents refuse a too-large .torrent and pause/resume as space changes. Unverified on Windows |
| 47 | UI redesign: liquid glass with Material 3 Expressive | P1 | L | 🔶 | Parts 1-7 done (7: settings groups and safety options; 6: glass dialogs, menus, toasts; 5: torrent chips and glass details): presets, glass layer, Appearance controls, glass rail pill, add box and cards. Next: cards, torrents, dialogs, settings, motion, Windows pass |
| 20 | macOS / Linux builds | P3 | L | ✅ | Browser host, start at sign-in, battery rule, folders; CI on Linux and macOS (informational). Packaged builds and default-app registration remain |
| 21 | Mobile or companion app | P3 | XL | ⬜ | Probably not worth it |
| 22 | Cloud storage sources/destinations | P3 | L | ⬜ | After the plugin interface |

## Automation (GitHub Actions)

Workflows live in `.github/workflows/`; each does one job. Nothing here has run on GitHub yet, so every row is
"written, waiting for its first run" until a green run is seen.

| Bot | Workflow | Status | Notes |
|---|---|---|---|
| Tests | `tests.yml` | 🟡 | Windows (blocking) and Linux (informational); FFmpeg check; fails on unexpected skips; log upload |
| Code quality | `code-quality.yml`, `pyproject.toml` | 🟡 | Ruff with pyflakes rules only; passes locally. Formatting check waits for a one-time format commit |
| Security | `security.yml` | 🟡 | CodeQL and `pip-audit` (no known issues locally); weekly schedule |
| Dependency updates | `dependabot.yml` | 🟡 | Weekly, grouped: Python packages and the actions |
| Coverage | `coverage.yml` | 🟡 | Coverage and JUnit uploaded as an artifact; no minimum yet (about 14% in a single-file run, measure the full suite first) |
| Build | `build.yml` | 🟡 | PyInstaller, file check, starts `mdu-cli.exe --help` and `--db-check`, uploads a zip |
| Release | `release.yml` | 🟡 | Tag `v*`: tests, build, GitHub release with generated notes |
| Pull requests | `pr.yml`, `labeler.yml`, template | 🟡 | Labels by changed files, title check; uses `pull_request_target` and never runs pull request code |
| Branch protection | repository settings | ⬜ | Owner must set it: require pull requests, the test, code-quality and security checks, no force push or deletion on `main` |
| Type checking | `mypy` on `core/` | 🟡 | CI job `mypy`: the error count (120, as Windows code) may only go down; see `.github/scripts/check_mypy_count.py` |
| Warnings as errors | `-W error` | 🟡 | The Linux test job runs with `-W error` and the suite is clean there. Turn it on in the Windows job after one clean run there |
| `requirements-dev.txt` | | ⬜ | Split test and tooling packages (playwright, pyflakes, ruff, coverage) from the runtime list |

Unchecked assumption: the workflows use `actions/checkout@v7` and `actions/setup-python@v7` as recommended in the
review notes; those versions could not be confirmed from the sandbox. If a run fails at "Set up job", check the tag
first (Dependabot also proposes the real latest versions).

## Gap analysis (19 Nov 2026): what other download managers have that we lack

Compared against Internet Download Manager, JDownloader, Free Download Manager and the aria2 front ends (Motrix, AriaNg). Already covered and not listed: clipboard watch, categories by type, speed limits, queue windows, shutdown when done, folder watch, extraction and rules, torrents, mirrors, checksums.
Skipped on request: other languages (item 9) and code signing (part of item 5).

Ranked by value for effort (the item numbers are in the table above):

1. 30 and 31, done. They make the file-type work complete and match IDM's batch downloads.
2. 32 Site grabber, done: the biggest everyday gap, the way people collect many files from one page.
3. 34 and 35, done. Per-download properties and site logins: expired links and password-protected servers are the common reasons a download fails in the other tools.
4. 33 Virus scan after download, done.
5. 36 Archives: multi-part and password archives, done.
6. 25 FTP/FTPS and 24 Metalink, done (SFTP left).
7. 15 / 29 Web UI and Docker: first version done, Docker build unverified.
8. 37-42: schedule, drop zone, connection view, packages, proxy rotation, torrent RSS.

## Log

- 2026-11-20: torrents can stop as soon as they finish (global setting and per-torrent option); item 36 archives, items 24/25 FTP and Metalink, items 15/29 web console and Docker files shipped.

- 2026-11-19: items 34 and 35 shipped; item 32 (site grabber) shipped; items 30 and 31 shipped; gap analysis added above.
- 2026-11-19: file-type detection for plain downloads: video/audio menus hidden when every link is a file, type icons instead of thumbnails (link card and queue card). Not yet detected: files behind links with no extension (a download page that serves a zip).
- 2026-11-15: item 4 stage 2: direct files run as queue items; the link router and job builder send plain-file links to the engine. Item 6 corrected: shutdown/sleep on finish already existed.
- 2026-11-15: item 4 stage 1: the direct-file transfer engine is in and tested; it is not connected to the queue yet.
- 2026-11-15: items 2 and 12 shipped (browser extension, native host, video button). Next: item 4 (direct-file engine), preceded by item 5 packaging work.
- 2026-11-15: items 1 and 3 shipped (API + MCP). Item 5 started (nothing signed yet; needs a certificate).
- Fix pass: launch import fixed, tests recovered (FFmpeg discovery, Qt font handler, SQLite sessions), pyflakes clean in src and tests. Windows runs still to be confirmed by the user.
- Link routing: the window paste box sends file links to the direct engine (check_direct_link) and media links to yt-dlp. Next: apply the network policy to yt-dlp jobs.
- Network policy: yt-dlp jobs share the per-host cap and 429/503 back-off with direct files. Proxy, headers and rate limit already reached yt-dlp through its options. Next: logged-in direct downloads (cookies), named queues.
- Logged-in direct downloads: cookie source reaches file jobs; cookies stay out of the queue file and off cross-host redirects. Next: named queues.
- Item 28: integrity check in Diagnostics and a rebuild function done; button and CLI switch left. Items 7, 23 and 27 are done (shared cap for yt-dlp, cookies for direct files).
- Item 8 (checksum): CLI `--sha256` and API `sha256` done for single file links.
- 2026-11-18: named queues (core, API, CLI, window), after-download extract, rename and command rules, window `link HASH` checksum. Item 6 done, 11 done, 8 mostly done.
- 2026-11-18: GitHub automation written: tests (Windows and Linux, skip check), Ruff, CodeQL and pip-audit, coverage and JUnit, PyInstaller build, release on tag, PR labels and title check, Dependabot, PR template. README, project structure and API docs brought up to date.
- 2026-11-18: sidecar checksum lookup for file links (CLI `--find-checksum`, API `find_checksum`); a hash is only used when its line names the file.
- 2026-11-18: mirrors for file links (CLI `--mirror`, API `mirrors`): the next address is tried on failure or a checksum mismatch; cookies never go to a mirror's different host.
- 2026-11-18: accessibility pass started: automatic accessible names for every control (`kit.audit_accessibility`, installed for the whole app), tested on the main window and Queues dialog.
- 2026-11-18: item 26: the browser host can start the headless service when the app is closed (opt-in); store listing text and a manifest check added.
- 2026-11-18: item 16 stage 1: BitTorrent engine (libtorrent 2.1) with detailed controls, tested over loopback. Next: API/CLI/link routing, then the window.
- 2026-11-18: item 16 stage 2: torrents in the API and CLI; magnet and .torrent links route to the engine.
- 2026-11-19: item 16 stage 3: Torrents page and torrent settings dialog in the window; magnet links in the paste box go to the Torrents page.
- 2026-11-21: items 43-46: scan badge and torrent scanning, duplicate detection, per-site rules and a free-disk guard across yt-dlp, direct, FTP, Metalink and torrents.
- 2026-11-21: redesign parts 1-2: colour presets, glass layer and Appearance controls.
