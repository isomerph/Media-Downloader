# Upgrade plan (second external review, December 2026)

Two more reviews of the `unstable` branch (snapshot `dcef25c`) were checked claim by claim against the code on
`unstable` after the folder reorganisation (paths below are the new ones). Status words:

- **confirmed**: the code does what the review says.
- **partly**: true with a qualification, written out.
- **already done**: fixed in an earlier pass, or never a bug.

**Progress:** items 1 to 11 are done (see each item). Open: 12 (needs your signing key), 13 (needs design decisions),
17 and 18 (measure first), 16 (decided: no change, the function returns the probe facts, which the cache makes cheap),
and the maintainability and feature lists below.

Items are ordered by priority: data loss and wrong results first, then security hardening, then maintainability and
features. Each item gets its own small commit and a test. Effort: S (hours), M (a day), L (several days).

## Priority 0: wrong results or lost data

### 1. Concurrent direct and FTP downloads can share a `.part` and resume file (confirmed, M) — DONE

`core/downloads/direct_download.py` picks `final` with `unique_path()`, which only looks for a finished file, then
derives `video.zip.part` and `video.zip.mdu` from it. The queue reserves output names for yt-dlp jobs
(`QueueManager.reserve_unique_title`) but direct and FTP jobs never call it. Two jobs for `video.zip` that start before
either finishes use the same partial file and state file and corrupt each other. `core/net/ftp.py` does the same.

Done: `claim_output`/`release_output` in `direct_download.py` hold the final name of every running direct and FTP
download (process-wide, released in a `finally`); a second job for the same name gets `name (1).ext`, with its own `.part`
and `.mdu`; a resume never adopts the state of a name another running job holds. Tests: `ConcurrentSameNameTests`.
Original plan:
- Reserve the final name when the job is created or started, for direct, FTP, Metalink and torrent-to-web jobs, using
  the same reservation set as media jobs; release it on finish, cancel or failure.
- Make the reservation also claim the `.part` and `.mdu` names, so a leftover state file from another job is never adopted.
- Test: two jobs, same folder and name, started together; assert two distinct finals, two distinct parts, correct contents.

### 2. Archive extraction budgets are uneven (confirmed, M) — DONE

What exists: ZIP and py7zr have path, member-count, size and free-space checks; `7z l -slt` pre-checks run before
7-Zip. What is missing:
- TAR: `core/processing/post_rules._safe_extract` checks paths only (no member count, total size or free-space check).
  `archives._extract_tar` delegates to it.
- Standalone `.gz`/`.bz2`/`.xz`: `archives._extract_single` copies with `shutil.copyfileobj`; no size cap, no free-space
  check, no cancellation.
- `unrar` is run with no listing pre-check.
- `_precheck_listing` fails open: if listing errors or returns an unexpected code it returns silently and extraction
  proceeds. (Intentional for password-protected listings, but it should refuse when the failure is not a password one.)
- `post_rules._safe_extract` ZIP branch has no budget either.

Done (in `core/processing/archives.py`): TAR now counts members as it reads (stopping at `MAX_MEMBERS`), checks names,
links and the declared size against the free-space budget, and checks for cancel between members; the single-stream
`.gz/.bz2/.xz` path copies in chunks with a free-space cap and a cancel check; `unrar` gets a `lt` listing pre-check
(names, links, size, member count); a 7-Zip listing that fails is refused unless the archive only needs a password; the
duplicate `post_rules._safe_extract` was removed. Failed extractions already clear the target folder. Tests:
`ArchiveBudgetTests`. Not done here: a per-file size cap (the free-space budget is the limit) and passwords on the
command line (item 7). Original plan: one streaming extractor with total-bytes, per-file, member-count and free-space limits, a cancel check between
chunks, and cleanup of partial output; route ZIP, TAR, single-stream and the post-rule extractor through it. Add a
listing pre-check for `unrar` (`unrar lt`), and make the 7-Zip pre-check refuse unless the failure is a password one.
Tests: a decompression bomb for each format, a cancel in the middle of a `.gz`, a failing listing.

### 3. Torrent virus scan can stay "running" after shutdown (confirmed, S-M) — DONE

`core/downloads/torrent.py` `_scan_files` returns on `self._closed` without updating `scan_status`, so the saved meta
keeps `running` for a scan that no longer exists. The scanner subprocess also gets no abort event.

Done: `shutdown()` sets a scan-abort event (passed to `scan_file`) and saves running scans as `interrupted`; a scan left
`running` by a crash loads as `interrupted`; `rescan_interrupted()` restarts them when the engine starts; the torrent
state column shows "scan interrupted". Tests: two new ones in `test_torrents.py`. Original plan: states pending, running, done, interrupted, failed; a per-scan `threading.Event` passed to `scan_file`; on shutdown
set it and mark `interrupted`; on restore re-queue interrupted scans. Test: shut down mid-scan with a fake scanner.

### 4. Resume state is not checked for a clean partition (confirmed, S) — DONE

`DirectDownloader._load_state` checks bounds and that lengths add up, but not that segments are contiguous. An overlap
plus a gap passes, and a preallocated file would then be finalised with missing data.

Done in `_load_state`; tests: `ResumeStateValidationTests`. Plan was: sort by start; require the first start 0, each start equal to the previous end, last end equal to the size;
otherwise discard the state and start over. Test: overlapping and gapped state files.

## Priority 1: security hardening

### 5. `resolve_folder` does not resolve symlinks (confirmed, S) — DONE

`core/system/integration.py`: for a relative folder the candidate is `base_dir / text`, which is absolute, so it is only
`normpath`-ed, never `resolve()`-d. A symlink inside Downloads pointing outside passes the containment check.
(Correction to the review: paired phones cannot send a folder at all, only URLs. Only the full API token and MCP can.)

Done: `realpath` of the candidate and of the base is used for the containment, network-path, Startup and protected-folder
checks (the returned path is unchanged). Tests: `ResolveFolderSymlinkTests`. Original plan: `resolve()` both candidate and base before the containment check and before the sensitive-folder check. Keep
absolute folders allowed for the full-access API. Decision for you: should the full API and MCP also be limited to
folders under Downloads unless a setting allows more? Default proposed: no change.

### 6. Windows `.bat`/`.cmd` in post-rule commands (confirmed, S) — DONE

`core/utils.run_post_download_command` refuses shell metacharacters for batch files; `post_rules._run_command` (a
separate runner with `{file}`, `{name}`, `{site}` substitution) does not. It uses `shell=False`, but Windows runs
`.bat`/`.cmd` through `cmd.exe`, which re-parses the arguments.

Done: the check moved to one shared helper, `core.utils.batch_args_unsafe`, used by both runners; the two runners
themselves are still separate (merging them stays on the maintainability list). Tests: `PostRuleBatchCommandTests`. Original plan: share one runner (this also removes a duplicate); refuse substituted values with `& | < > ^ % ! "` when the target
is `.bat`/`.cmd` on Windows. Test with the platform mocked.

### 7. Archive passwords appear on the command line (confirmed, M) — DONE for 7-Zip; `unrar` still uses `-p`

Done: 7-Zip now gets the password typed to its input when it asks (checked against a real 7-Zip on Linux, including
encrypted headers; tests use a fake extractor that fails if it sees `-p`). `unrar` keeps `-p<password>` because reading
it from a pipe is not reliable across systems and I had no `unrar` to check; RAR passwords therefore stay visible in the
process list for the length of an extraction. Original description: `7z ... -p<password>` and `unrar -p<password>` are visible to other local users in the process list. Plan: for 7-Zip,
feed the password through stdin at its prompt (check this per version); for `unrar`, same with `-p` and stdin. If a
tool cannot, keep the argument and say so in `SECURITY.md`.

### 8. Windows token ACL: result not checked, existing token not rechecked (confirmed, S) — DONE (needs a check on real Windows)

`_restrict_to_current_user` ignores `icacls`'s return code, and `load_or_create_token` returns an existing token before
applying it. Done: `_restrict_to_current_user` returns whether it worked and logs a warning for a failed `icacls` (non-zero exit, missing
user name, error); `load_or_create_token` applies it to an existing token once per run, retrying after a failure. Original
plan: apply on every load, check the exit code, log a visible warning in Diagnostics when it fails.
Windows-only behaviour is tested with mocks here; it needs a run on a real Windows machine.

### 9. LAN access over plain HTTP (confirmed, L) — DONE (opt-in)

Done: `ApiServer(tls=(cert, key))` serves TLS 1.2+ (handshake in the connection's own thread); `serve` takes `--tls-cert`/`--tls-key`
or `--tls-self-signed` and prints the certificate fingerprint; the phone dialog has an "Encrypt the connection (HTTPS)"
switch (setting `lan_https`, off by default because the phone's browser warns once about a self-signed certificate), a
HTTPS pairing link and the fingerprint to compare. Certificates are made with the new `cryptography` dependency
(ECDSA P-256, key file owner-only). Tests: `HttpsServerTests`, `PairDialogHttpsTests`. Original description: the app already says "unencrypted" next to the pairing code. What is left is real encryption. Plan: optional HTTPS with
a self-signed certificate created on first use, its fingerprint shown in the pairing dialog and the QR code so the
phone can pin it. Own PR.

### 10. Actual-peer validation for normal downloads (confirmed, M-L) — DONE (redirect case)

Done: a request that a public server redirected is marked, and `NetworkPolicy.opener()` checks the address the socket
really connected to for marked requests (not when a proxy is used, where the peer is the proxy). Links the user typed,
including LAN and NAS addresses, are not checked. Not covered: a URL that arrives by API/MCP and is a name that
rebinds on its own, with no redirect involved (there is no check to race against, so there is nothing to compare to).
Tests: in `RedirectToInternalTests`. Original description: only the preview opener checks the connected address (`core/utils._refuse_unsafe_peer`). `NetworkPolicy` opens
connections without that check, so DNS rebinding between the redirect check and the connect is possible. LAN and NAS
downloads must keep working, so the rule is the existing one: refuse public to internal, allow internal to internal and
direct user-entered internal URLs; apply it at connect time. Highest value for URLs arriving through the API or MCP.

### 11. `HeadlessCore` does not save or restore the queue (confirmed, M) — DONE

`HeadlessCore` loads settings but never calls `QueueManager.restore_state()`/`save_state()`. A server-only run loses its
queue on restart. Done: `HeadlessCore(persist=True)` (used by `serve`) restores the saved queue at start (re-applying proxy, user agent and
headers like the window does), saves every 30 s and after the drain at shutdown; `serve --no-restore` (or `MDU_NO_RESTORE`)
starts empty. One-shot CLI runs leave the saved queue alone. Tests: `HeadlessRunTests`. Original plan: restore on start, save on change and on shutdown, behind an option so Docker users can choose.

## Priority 2: improvements, no immediate risk

| # | Item | Status | Plan |
|---|------|--------|------|
| 12 | Signed update manifests | confirmed (checksum is required on every channel, but comes from the same release) | Ed25519 signature over a release manifest; public key in the app; offline signing key. Needs the release workflow and your key. |
| 13 | OS keyring for saved logins on macOS/Linux | confirmed (Base64 plus file mode 0600; DPAPI on Windows) | `keyring` as an optional dependency, with migration and export/delete behaviour. |
| 14 | Direct downloader "temporary-file collisions" | same as item 1 | n/a |
| 15 | HTTP and HTTPS treated as the same link (`core/downloads/guards.py` normalisation) | confirmed, probably intentional (duplicate warning) | Keep; document it. Revisit only if someone reports a wrong duplicate warning. |
| 16 | `ensure_thumbnail` probes before checking the thumbnail file | partly (LRU cache makes it cheap); no change: the function returns the probe facts to every caller | none |
| 17 | History filtering and pagination in SQL; statistics JSON rewritten per completion | confirmed, no measured problem | Measure with a large history first; then SQL queries with `LIMIT`. |
| 18 | Per-download security report | new idea | Show why a link or file was blocked or flagged. |

## Priority 3: maintainability (small, behaviour-preserving steps)

Current sizes after the split: `ui/toolkit/kit.py` 4,946 lines, `core/downloads/queue_manager.py` about 4,600,
`ui/pages/torrents.py` 2,169, `core/downloads/torrent.py` 1,979, `core/utils.py` about 2,050, `core/base.py` 2,854,
`ui/pages/options_panel.py` 1,763.

0. DONE: lazy-import repair is called once (`ui/__init__.py`, `ui/main.py`, download workers) instead of in 10 window modules; the five queue-view `_FacadeProxy` copies are one `ui/queue_view/facade.py:FacadeProxy`. The `_MOVED` `__getattr__` in `core/utils.py` stays (compatibility facade). Not tested on a lazy-imports Python (3.15); CI runs 3.13.
1. DONE: `kit.py` (4,946 lines) is now a 168-line facade. The code is in `ui/toolkit/` `theme` (1,055), `fonts`, `icons` (734), `motion`, `accessibility`, `ui_kit` (690), `kit_base`, `kit_widgets` (985), `surfaces` (559), `status_widgets`, `card_nav`, `sidebar_nav`. Every old name still resolves through `kit`; the four module-level states (`_loaded`, `_cached_at`/`_cached_reduced`, `_state_object`/`_theme_name`, `_menu_styler`) each stayed with their only writer. The icon regeneration command (`python icons.py --regenerate`) moved into `icons.py`. One test now reads `_menu_styler` from `surfaces` directly, since a re-exported variable is a copy.
2. DONE (first pass): `QueueManager` (4,665 lines) is split by composition into collaborator classes; the manager keeps thin delegating methods with the same names (so callers do not change) and keeps all state and locks. `partial_files.PartialFiles` (orphan search, partial cleanup), `state_store.StateStore` (save/restore, history snapshot), `schedule_control.ScheduleControl` (start window, wake timer, schedule parsing), `retry_control.RetryControl` (auto-retry policy and timers), `completion.CompletionPipeline` (verify, scan, post rules, history entry, notifications; 13 methods, about 750 lines). `queue_manager.py` is now about 2,960 lines. Still in the manager: enqueue and title reservation, the start loop (`_try_start_next`, `_start_worker`), pause/resume/cancel/restart, shutdown. Calls inside one collaborator no longer go through the manager's stub, so a test that replaced a manager method now replaces it on the collaborator (`m._completion._maybe_run_post_download_command`).
3. Split persistence, subscriptions and site profiles out of `base.py`.
4. Split `torrents.py` (dialogs, delegates, details tab) and `options_panel.py` (one module per settings group).
5. Typed models (dataclasses or `TypedDict`) for queue state in place of loose dicts.
6. IN PROGRESS: window mixins become controllers (`ui/window/controllers/`). Done: `UpdateController` (update), `ExportsController` (exports), `ChecksController` (checks), `ServicesController` (services: API, LAN, hotkey, clipboard, watch folder, metered, battery). Each old mixin is a thin forwarder (`window._update`, `_exports`, `_checks`, `_services` create the controller on first use), so callers, menus and signal connections are unchanged. The window's own attributes are still read as `self._w.<name>` (state has not moved yet). `tests/test_controllers.py` checks that every forwarder reaches its controller. Not converted (many shared attributes, mostly UI building): the `main_win_*` mixins, `tabs`, `profiles`, `options`, `enqueue`, `completion`, `theme`, `fallbacks`.
7. Remove duplicate helpers: post-command runners (see item 6), ffmpeg discovery, `siterules`.
8. Run `ruff format` once, as its own commit, when no other branches are open.

## Priority 4: features (not bugs; pick by value)

Already present, so not on the list: command palette (Ctrl+K), torrent tracker/peer/limit controls, per-download speed
graph and segment map, drop zone, library grid, multi-link selection in the extension, accessible names.

Worth doing, roughly by value: Python plugin interface (roadmap item 13), SFTP, translation catalogues and a language
selector, live web console over SSE, aggregate queue speed graph, send all open tabs and a quality selector in the
extension, hardware-encoder profiles (NVENC, Quick Sync, VAAPI) with software fallback, unified RSS for video and
torrents, JavaScript-rendered and recursive site grabbing, background media-processing queue. A visual crop and trim
editor is large and does not improve reliability; leave it last.

## Claims in the reviews that are already handled

Shutdown deadlock (not reproducible; `stop()` does not join request threads, covered by a test), updater reading Qt
widgets from threads, post-download command scheduler, headless `shutdown()`, `file_relocated` signal, torrent
`incomplete_path`, disk check and scan using file priorities, `scan_status` metadata save, Windows audio path
comparison, extension cookie format and magnet double-trigger, SQLite schema set up once per file, history already in
SQLite, Basic auth only over HTTPS, MCP action allow-list, UNC paths in file opening, update size and member limits,
checksum required on every update channel, Metalink entity guard, unsafe release URLs, `netrc_location` denied, proxy
use for RSS and `.torrent` fetches, watch-folder settle delay and read limit.

## Fourth review (commit a965e519): status

Fixed: frozen-build start (PyInstaller `No module named 'core'`), HTTPS toggle restarts the server and certificates renew
when an address is missing or expiry is near (D1/D2), graceful API stop with drain and 503 + Retry-After, headless restore
saves at once and shutdown runs on the dispatcher thread, atomic claims for post-rule rename/move/extract/convert and for
the direct-download fallback name, worker-spawn back-off, HostLimiter cap, private-mode writes for the token and staged
updates, env flags (`MDU_PORT`, `MDU_TLS_SELF_SIGNED`, `MDU_NO_RESTORE`), Docker health check follows the transport, home
folder and hidden home folders refused by the API, Windows/macOS torrent test path-alias failure, docs and editor config.
D7 was already fixed earlier. The review's CGNAT remark was wrong: `ipaddress.is_private` is False for 100.64.0.1.
`OPTIONS` still returns 501 (no handler added on purpose).
Not done, undecided: API request rate limiting, RAR password on the unrar command line, wrong-password retries, the
initial-host DNS rebinding gap, pairing tokens kept in memory only, and the review's feature recommendations
(pairing management, `mdu-cli doctor`, JSON CLI output).

## Suggested order of work

1. Items 1, 4 and 3 (download correctness; small, with tests). 2. Item 2 (archives). 3. Items 5, 6, 8 (small security fixes).
4. Item 11 (headless persistence). 5. Items 7, 10, 9 (larger security changes, own PRs). 6. Items 12 and 13 (need your decisions and key).
7. Priority 3 refactors one module per commit. 8. Features by your choice.
