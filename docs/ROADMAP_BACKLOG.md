# Canonical backlog ledger

Audit/reconciliation date: 2026-12-13, updated 2026-12-21 (0.1.6 released; the unreleased work is on `unstable`). Branch `unstable`, reconciled at commit 3e59de7. This file now lists only
what is **not finished**. Finished rows were removed on purpose; their evidence is the named test files, `Changelog.md`
and git history.

## Status rules
Done = verified in code AND a test. Implemented = code exists, not proven on a real system. Partial, Open, Blocked,
Deferred (reason), Candidate. Current code beats old reports. Nothing is marked done without a test or a check.

## Summary of what has been done (75 rows closed)
Closed IDs: Audit G / activity redaction, D04, D11, D15, S07, Q01, Q02, Q14, Q15, U04, U09, Q27, UP05, UP09, S02, S03, S10, U05, U08, D14, D01, D03, D05, D06, D07, D08, D09, D10, D12, D16, Retry delay, Q03, Q04, Q05, Q16, Q19, U01, U10, U02, U07, M06, M08, P08, Q12, Q13, Q25, Q07, Q08, Q10, Q11, Q21, Q22, Q23, Q26, D07, D08, U03, U11, P01, P05, M02, M04, M05, M09, Audit C (activity timeline), "Why slow/stuck", Audit G (diagnostics), Audit E (API deadlines), Idempotency / operation IDs, Cancel truth during verification/post-processing, 6.x done items, P09, D15, M04, D09, UP01, UP03, UP04, Q20, FFmpeg check, Third-party notices, UI10, A11y names, Q28.

By area:
- **Security and data integrity:** yt-dlp requests refuse internal hosts when the link is public (`net/ydl_guard.py`); secrets are redacted from activity text and diagnostics; `%` and drive prefixes in folders and templates are safe; custom file name templates are checked in one function; cookie files are removed with their profile and user-owned files never are; atomic markers and update integrity (traversal, checksum, host, rollback) are tested; the updater now reads `SHA256SUMS` and verifies its Sigstore signature before installing (releases from 0.1.3).
- **Correctness:** "Smallest file" format, thumbnail sidecars, Windows reserved names, link checks send the User-Agent, aria2c pause/cancel while silent, undo keeps queue and size, link inspection never crashes on empty results, drop dedupe, deleted cookie profile warns and sends no cookies, verification CSV opens in Excel, restore starts once, late cancel keeps the file, progress stays within 0 to 100, "Recommended" restores what a profile changed, lossless audio label, ffmpeg `n7.1` tags.
- **Activity and errors:** fixed event kinds with error categories, "why is it waiting" explanations (`/explain`, `/activity`, window dialog), verification steps recorded, timeline dropped with the item.
- **API:** per-request deadlines with 503/504 answers, graceful shutdown release, `Idempotency-Key` for adding downloads, documented in `docs/API.md`.
- **Media processing:** real-file tests with ffmpeg for video (11), audio (7), verification (4) and filters (3: subtitle burn-in, HDR tone mapping, deinterlace); verification now also fails on error text when ffmpeg still exits 0; post-processor order pinned.
- **Release and build:** SBOM (CycloneDX) in releases, cosign 3 pinned, PyInstaller spec collects sigstore data, `docs/THIRD_PARTY.md`, `docs/RESEARCH_SIGSTORE.md`.
- **UX and accessibility:** options panel and History filters have screen-reader names (tested); History measured with up to 50,000 entries (`benchmarks/benchmark_history.py`); exponential retry option.
- **Tests:** about 75 rows are backed by named tests; the full suite (one process per file, `-X dev -W error`) passes on Linux.

## Not finished
| ID | Status | Evidence / note |
|---|---|---|
| Audit A (yt-dlp SSRF) | Partial | `net/ydl_guard.py` wraps `ydl.urlopen` at the download, probe and subscription sites; `tests/test_ydl_ssrf.py`. Name is checked just before each request, not at connect time (rebinding window) |
| S01 (private items) | Implemented | history/log paths skip or mask private items (`completion.py`); `test_durability.py::test_private_items_are_never_written` |
| S06 | Done | state stores and app-update markers were atomic; user-requested exports (link list, playlist set-up, history CSV, media reports) now use `core/system/atomic_file.py`; `tests/test_atomic_file.py`. Settings export already wrote through a temporary file |
| D13 | Verified on Windows by the user (Show in folder) | `utils.reveal_file` opens folder or `explorer /select`, never the file; Windows run not verified |
| B (signature check) | Implemented, unproven on a real signature | `core/system/release_signature.py` (`sigstore` 4.6.0), `docs/RESEARCH_SIGSTORE.md`, `tests/test_release_signature.py` (14). Also fixed: the updater only looked for `<asset>.sha256` files that releases never publish, so it refused every release; it now reads `SHA256SUMS`. 0.1.2 signature is cosign-2 legacy layout (unreadable); workflow now pins cosign 3. The real 0.1.3 bundle was verified offline by this verifier; the in-app prompt needs a release after 0.1.3 (0.1.4) |
| S04 | Implemented | login browser clears cookies and deletes the page on close (`browser_login.py`); needs WebEngine, not testable headless |
| S05 | Unverified | needs an interactive WebEngine login; not traced |
| P02, P03, P06, P07 | Partial | `tests/test_settings_roundtrip.py`: apply→save→apply is stable and audio mode survives; preset-specific stale state not tested |
| P04 | Implemented | limits live in the queue widget and `queue_settings`; export round trip tested, GUI persistence not |
| Error taxonomy | Partial | one classifier (`error_classify.categorize_error`) feeds retry, UI and timeline; torrent/direct engine errors use the same path via `_complete_download`. Stable machine codes = the category names; no separate internal-code table |
| Thread pools | Done | a separate `quick_pool` (2 threads) now serves the update and dependency checks, so a big paste of links on `helper_pool` cannot make them wait; `tests/test_quick_pool.py` keeps every helper thread busy and shows a quick check still runs at once |
| Resource caps | Implemented | `api_limits` (requests/min, links per request, queue size) from Phase P1; unchanged |
| SBOM | Implemented (unproven in CI) | release workflow writes `MediaDownloaderUltra-v<version>-sbom.cdx.json` with `uv export --format cyclonedx1.5` (71 components locally), checksums and signs it, attaches and attests it. Third-party notices and a bundled-binary (ffmpeg, aria2c) version/hash inventory are still Open |
| Phase 6 (CI, packaging, platform) | Blocked on running CI | Reviewed, not changed except release (SBOM, cosign 3). Existing: Windows 3.13, Linux (Python matrix) and macOS test jobs, Windows/Linux/macOS builds, code quality, coverage, security, docker, release. Cannot be run from this workspace, so nothing here is proof for Windows or macOS. New risks to watch on the first CI run after this branch: `sigstore` pulls native wheels (`rfc3161-client`), the PyInstaller spec now collects sigstore data files, the SBOM step needs `uv export --format cyclonedx1.5` (uv >= 0.9), and the skip budget (Linux 0, Windows 6) is unchanged: the new tests add no skips |
| Q18 | Open | no concrete failing case found; playlist tests pass. Needs a report with a playlist that misbehaves |
| C (dead code) | Partial | vulture run: one real bug found and fixed (`UrlDropTextEdit.urls_dropped` was never emitted: unreachable line), regression test added. Unused `group_total_hint` parameter kept for call compatibility. The rest are facade re-exports |
| U06 | Open | repeat requests; needs hands-on UI use |
| D02 | Open | disputed; needs steps to reproduce |
| E (per-route API timeouts) | Open | needs a decision on what a timed-out request should do |
| Hardware encoders | Open | only the fallback path is tested; needs a machine with NVENC, QuickSync or VideoToolbox |
| Bundled binary inventory | Tool done, release step open | `tools/binary_inventory.py` writes and checks `packaging/binaries.json` (version, SHA-256, source, licence), `tests/test_binary_inventory.py`; still to do: fill `packaging/binaries.sources.json`, put the real binaries in `bin/` for a build and run `check` in the release workflow |
| Third-party notices for binaries | Partial | packages are listed in `docs/THIRD_PARTY.md`; binary licences are named, not bundled as text |
| 22b, 27b | Done | "Reset this group" on Appearance, Automation, Notifications and General (`_reset_applied_group`); "?" help on eight more advanced controls |
| 24, 26, 28b | Open, need a design or a person | 24: the playlist, free-space and FFmpeg questions remain dialogs because they ask for a decision and need an in-page design. 26: a look by eye at the presets (Windows run confirmed colours, halo, menu bar and presets). 28b: sizes and speeds with the locale's decimal mark are shared with the API and CLI, which must stay in English form, so it needs a display-only layer; a right-to-left review needs a reader of that language. 25b is done: *Download this* on a link card (`tests/test_quick_download.py`) |
| 31 | Partly done | read-only Torrents and History views exist; the console polls every 2 s while the tab is visible, which is enough, so SSE is deferred until polling shows a real cost; settings editing excluded on purpose |

## Not yet traced (inherited IDs with no row above)
Phase 1: S08, S09, , , . Phase 2: M01, M03, M07. Phase 3: C09. Phase 4: UI13. Phase 5: video items 32 to 41. Phase 6: UP02, UP06, UP07, UP08, T05, S08, S09. Phase 7: UI01 to UI09, UI11, UI12, UI14 to UI16, L10. Phase 8: F. Phase 9: candidates and idea bank. Code health: C01 to C08, C11, T01 to T04, T06.

## Needs something I cannot provide from the agent workspace
- **Release 0.1.6:** click "update to latest" once from an older build to test the install step after the signature prompt.
- **A person or device:** drag reorder, screen readers, tab order, high-DPI, interactive login browser (S05), hardware encoders.
- **Your decisions:** connect-time SSRF check for yt-dlp's own connections (yt-dlp has no hook for a connect-time address check, so it needs either a patch of its socket use or a local proxy), per-route API timeouts, binary inventory sources and a release step, SFTP, translation, plugins (see `docs/RESEARCH_REMAINING.md`).

## Quality and parity programme (open)
Tracked in `ROADMAP.md` section Q (Q01 to Q21): durable resume and `If-Range` (Q02 to Q04), public benchmark suite (Q05), measured engine experiments (Q06), site grabber projects (Q07), MCP and CLI parity (Q08, Q09), extension stream picker (Q10), archive and scan polish (Q11), mirrors and segmented FTP (Q12, Q13), Hugging Face provider (Q14), queue UX (Q15), localization (Q16), and gated items (Q17 to Q21). Q02 to Q04 are done (implemented and tested, unreleased); the rest are open.
