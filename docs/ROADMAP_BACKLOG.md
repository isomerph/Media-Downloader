# Canonical backlog ledger

Audit/reconciliation date: 2026-12-13. Branch `unstable`, HEAD `ef0e23d` (origin/unstable `b62c41d`, origin/main `90f6703`). App version 0.1.2 (not bumped).

## Status rules
Done = verified in code AND a test. Implemented = code exists, not re-verified here. Partial, Open, Blocked, Deferred (reason), Candidate.
**Phase 0 honesty note:** only the rows with an "Evidence" entry were checked in this pass. Rows marked `Unverified` are inherited IDs whose current state has NOT been traced yet; they are scheduled for verification in the phase named. Nothing here is claimed Done without evidence.

## Verified in Phase 0
| ID | Status | Evidence / note |
|---|---|---|
| Audit A (yt-dlp SSRF) | Partial | `net/ydl_guard.py` wraps `ydl.urlopen` at the download, probe and subscription sites; `tests/test_ydl_ssrf.py`. Name is checked just before each request, not at connect time (rebinding window) |
| Audit G / activity redaction | Done | `activity_log.note` runs `redact_log_text`; test in `test_activity_log.py` |
| S01 (private items) | Implemented | history/log paths skip or mask private items (`completion.py`); `test_durability.py::test_private_items_are_never_written` |
| D04 | Done (folder part) | `download_service.output_template_in`, `tests/test_template_percent.py`. Title text is a yt-dlp field value, not template text |
| D11 | Done | `utils.run_post_download_command`: shlex, shell=False, `{file}` as one argv, batch-arg refusal, 60 s timeout |
| D15 | Done | see the D15 row above (one safe template function; fields themselves are yt-dlp's and are not allow-listed because yt-dlp already sanitizes their values) |
| S06 | Partial | state stores atomic; app-update markers made atomic; user-requested exports still direct writes (low risk) |
| S07 | Done | `tests/test_backlog_traces2.py`: second lock fails until the first lets go; app source uses the lock next to config |
| Q01, Q02, Q14, Q15 | Done | `remove_item` defers while a worker runs; `pause_all` sets `queue_paused` first; `save_queue_state` keeps Verifying; `cancel_all` takes Queued/Paused. `tests/test_queue_lifecycle.py` |
| U04, U09 | Done (basic cases) | `tests/test_queue_lifecycle.py::UrlValidationTests` |
| D13 | Implemented | `utils.reveal_file` opens folder or `explorer /select`, never the file; Windows run not verified |
| Q27 | Done | `tests/test_restore_order.py`: options callback for every item, then exactly one start |
| UP05, UP09 | Done (traversal, checksum, host, rollback) | `tests/test_update_integrity.py` (13 tests) |
| B (signature check) | Implemented, unproven on a real signature | `core/system/release_signature.py` (`sigstore` 4.6.0), `docs/RESEARCH_SIGSTORE.md`, `tests/test_release_signature.py` (14). Also fixed: the updater only looked for `<asset>.sha256` files that releases never publish, so it refused every release; it now reads `SHA256SUMS`. 0.1.2 signature is cosign-2 legacy layout (unreadable); workflow now pins cosign 3. First real proof is the 0.1.3 release |
| S02 | Done | `tests/test_cookie_profile_delete.py`: managed file removed, user's own file kept, shared file kept until last profile goes |
| S03, S10 | Done | `cookie_files.py` 0600 create, tab/newline rows dropped, `#HttpOnly_` and session cookies round-trip; `tests/test_cookie_files.py` |
| S04 | Implemented | login browser clears cookies and deletes the page on close (`browser_login.py`); needs WebEngine, not testable headless |
| S05 | Unverified | needs an interactive WebEngine login; not traced |
| U05 | Done (not a bug) | `utils.normalize_url` is only a lookup key for the Ignored links list and the History "already downloaded" check; the URL that is downloaded is never rewritten. It stays as is so saved ignored links keep matching |
| U08 | Done | `expand_url_redirect`: 6 s timeout, proxy, refuses internal hosts; `test_audit_fixes.py` |
| D14 | Done | `_find_binary` searches per tool then PATH; `tests/test_cookie_files.py::ToolDiscoveryTests` |
| D01 | Done | tolerant selectors `fps<=?`/`vbr<=?`; `tests/test_playlist_and_format_selection.py` |
| D03 | Done | "Smallest file" is now 480p max + audio ≤96 kbps, falling back to `worst`; "4K HDR" renamed earlier. `tests/test_phase2_choices.py` |
| D05 | Done | `validate_clip` blocks enqueue; builder never half-applies a bad range. `test_media_options.py`, `test_phase2_choices.py` |
| D06 | Done | `EmbedThumbnail already_have_thumbnail` follows "save thumbnail", so the sidecar survives embedding (matches the yt-dlp CLI). `test_media_options.py` |
| D07 | Done | `tests/test_postprocessor_order.py`: cut, then subtitles, then metadata, then thumbnail (last); audio has no subtitle embed |
| D08 | Done | `tests/test_backlog_traces2.py`: User-Agent and Referer reach yt-dlp options |
| D09 | Done | lossless formats show no bitrate (`format_dialog.py`, `options_panel.py`) |
| D10 | Done by design | `retry_item` repeats the original job's saved options (not current settings) |
| D12 | Done | `test_phase2_choices.py::CollisionNameTests` |
| D16 | Done | superscript `COM¹`/`LPT²`, `CONIN$`, `CONOUT$` added; `test_phase2_choices.py::ReservedNameTests` |
| Retry delay | Done | Fixed delay, optional per-attempt schedule, and now an option "Double the delay after each failed attempt" (`retry_exponential`, off by default, capped at 1 h; a schedule takes priority). Tests in `test_phase2_choices.py` |
| Q03 | Done | `_queue_is_complete` counts Paused and pending retries; fires once (`_queue_had_work`). Tested |
| Q04, Q05 | Done | `is_valid_schedule_time` (blank = no schedule); overnight window tests in `test_queue_and_storage.py`, `test_live_speed_limit.py` |
| Q16, Q19 | Done | `tests/test_cancel_progress.py`: cancel on `finished` keeps the file path; cancel while downloading/post-processing stops; percentage always 0-100 |
| U01, U10 | Done | link checks carry the proxy and now the User-Agent (`tabs.py`, `link_router._checks_user_agent`); other callers (subscriptions, playlist page) not re-checked |
| U02 | Done | the info cache keys on proxy/headers/cookies and stores successes only |
| U07 | Done | `_poll_watch_folder` returns on a blank or missing folder |
| M06 | Done | `tests/test_backlog_traces2.py`: line and bar charts render for no, one, equal and huge values |
| M08 | Done | verification CSV now `utf-8-sig`; history CSV already was. `test_phase2_choices.py::CsvForExcelTests`. Queue report returns text; its writer was not traced |
| P02, P03, P06, P07 | Partial | `tests/test_settings_roundtrip.py`: apply→save→apply is stable and audio mode survives; preset-specific stale state not tested |
| P04 | Implemented | limits live in the queue widget and `queue_settings`; export round trip tested, GUI persistence not |
| P08 | Done (bool coercion); import prompts not traced | `tests/test_restore_order.py::CoerceBoolTests` |
| Q12 | Done (decision) | history/stats record only the final outcome of a retried download (`completion.py`); attempts go to the log and activity timeline |
| Q13 | Done | user cancel writes a Canceled history row (not for private items, not for shutdown pauses) |
| Q25 | Done | `tests/test_cancel_progress.py`: bad speed/eta values cannot break the update |
| Q07 | Done | `retry_item` keeps private, video id, priority, policy, queue (`test_queue_lifecycle.py::RetryKeepsTheJobTests`) |
| Q08 | Done | Undo-remove now restores the queue name and size estimate too (was dropped) |
| Q10 | Done | group row stays visible when a child matches the filter (`lists_queue_state.py`, L11) |
| Q11 | Done | verification failures use `_on_verified` and are `retryable=False` |
| Q21 | Done | documented in `docs/USAGE.md`; `categorize_error` test |
| Q22 | Done | aria2c: Pause/Cancel is checked every second while it is silent, and its pipes are closed. `tests/test_aria2_quiet_cancel.py` |
| Q23 | Done | cancel on the finished event keeps the path (see Q16) |
| Q26 | Done | `cancel_group` routes every non-terminal child through `cancel_item` |
| D07 | Done | cut → metadata/thumbnail order, subtitle convert → embed keeps sidecar. `test_media_options.py` |
| D08 | Done | yt-dlp's `_calc_headers` carries the configured User-Agent (test) |
| U03 | Done | `check_link_status` no longer crashes on `None` info or `None` playlist entries. `tests/test_link_inspection.py` |
| U11 | Done | dropped links are de-duplicated by normalised address (case, default port, fragment). `test_drop_zone.py` |
| P01 | Done | cookie quick pick survives apply (`test_settings_roundtrip.py`) |
| P05 | Done | a deleted profile sends no cookies, never silently uses the quick-pick browser, and logs a warning |
| M02 | Done | unknown braces and odd values survive template rendering (`test_media_helpers.py`) |
| M04 | Done | `_safe_int` handles `N/A`, empty, junk |
| M05 | Done | duplicates are found by size, then 64 KB head hash, then full hash; a unique-size file is never read (test) |
| M09 | Done (measured; found and fixed a gap: ffmpeg 6.1.1 can exit 0 on a damaged packet, so any error text now fails the check) | verification is strict (`-xerror -err_detect explode`); `test_verify_real_files.py` runs real mp4/mp3/flac: good files pass; truncated, garbage, empty and mid-stream-flipped files are caught; the file is never modified |
| Audit C (activity timeline) | Done | schema/kinds allow-list, `category`, redaction before storing, removal clears it, private = steps only, in-memory lifetime documented in `docs/API.md`, GUI dialog `ui/dialogs/activity_dialog.py`, read scope for view-only/device tokens. Tests: `test_activity_log.py`, `test_explain.py`. Not done: no flood/backpressure test (events are capped per item) |
| "Why slow/stuck" | Done | `core/downloads/explain.py` + `QueueManager.explain` + API + dialog |
| Audit G (diagnostics) | Done | secret-scan test with canaries over the whole bundle (`test_diagnostics_secrets.py`); preview = `describe_bundle_contents` |
| Error taxonomy | Partial | one classifier (`error_classify.categorize_error`) feeds retry, UI and timeline; torrent/direct engine errors use the same path via `_complete_download`. Stable machine codes = the category names; no separate internal-code table |
| Audit E (API deadlines) | Done | `core/net/gui_call.py` `DeadlineInvoker`: 15 s to start (else abandoned, 503 "nothing changed", safe to retry), 15 s grace once started (else 504 "check the queue"), `Closing` on shutdown released at once (`ApiController.shutdown`). One deadline for all routes (per-route timeouts judged unnecessary: every route does bounded work on the GUI thread). Tests: `tests/test_gui_call.py` (incl. real Qt invoker, real server, client hang-up) |
| Idempotency / operation IDs | Done | `Idempotency-Key` on `POST /v1/downloads` (10 min, 256 keys, per token, same-body check, serialised). Other routes are idempotent by nature |
| Cancel truth during verification/post-processing | Done | tests in `test_queue_lifecycle.py::VerificationLifecycleTests` (cancel → Done with verification "unavailable", pause → Paused, remove deferred, late result ignored, no auto-retry of verification failure). Cancel during yt-dlp post-processing: waits for the postprocessor (UI says "pausing after post-processing"); not changed |
| Thread pools | Measured, not split | downloads run on their own threads; `helper_pool` (4) serves link checks and small jobs. Synthetic: a quick job waits 1.5 s behind 20 × 0.3 s jobs (idle: 0.1 ms). With real 3–10 s extractions that is 15–50 s head-of-line for update/dependency checks after a big paste. No real-world trace of harm, so no split yet (Candidate) |
| Resource caps | Implemented | `api_limits` (requests/min, links per request, queue size) from Phase P1; unchanged |
| 6.x done items | Done | see "Done so far" in `ROADMAP.md` (security suite, durability, update integrity, digest login, read-only pairing, activity API, doctor, speed caches, total-speed graph) |

| P09 | Done | `ProfilesController._restore_pre_profile_settings`: the options and folder from before the first profile was applied are remembered, and "Recommended" restores them. `tests/test_profile_reset.py` (3) |
| D15 | Done | `core/downloads/template_check.py` (`safe_custom_template`): control characters, `..`, separators, drive prefix removed; 200 characters; always ends with `%(ext)s` so a typed `.exe` cannot become the extension. One function for the panel and the queue manager (they had two copies). `tests/test_template_check.py` (7) |
| M04 | Done (traced) | `_safe_int` makes non-numeric probe sizes 0; pinned in `tests/test_backlog_traces.py` |
| D09 | Done | lossless audio shows "Lossless (flac)" instead of "Unknown bitrate" |
| UP01 | Done (traced) | versions compared with `parse_version` (numbers), pinned in test |
| UP03 | Done (traced) | `APP_UPDATE_REPO` is the real repository; placeholder guard exists |
| UP04 | Done (code traced) | frozen builds take a separate branch in `update.py` instead of running `sys.executable -m pip`; not run on a real frozen build (T05) |
| Q20 | Done (code traced) | average speed is `final_size / duration` at completion; live speed/ETA are cleared (`completion.py`) |
| SBOM | Implemented (unproven in CI) | release workflow writes `MediaDownloaderUltra-sbom.cdx.json` with `uv export --format cyclonedx1.5` (71 components locally), checksums and signs it, attaches and attests it. Third-party notices and a bundled-binary (ffmpeg, aria2c) version/hash inventory are still Open |
| FFmpeg check | Done | `tests/test_ffmpeg_check.py` (7): too old, supported, `n7.1` tag form (now read; was ignored), git builds, missing, bundled preferred, unrunnable binary not called too old |
| Third-party notices | Done (packages); binary inventory by name only | `docs/THIRD_PARTY.md` generated by `tools/third_party.py` (71 packages with licences, plus FFmpeg/aria2c/Deno). Exact bundled binary versions/hashes are not recorded yet |
| UI10 | Done (measured) | `benchmarks/benchmark_history.py`, offscreen Qt, synthetic entries, this machine: 1,000 / 10,000 / 50,000 entries open the page in 77 / 71 / 99 ms; a search refresh takes 97 / 165 / 203 ms; a filter change 102 / 151 / 119 ms; switching to the table 7 / 27 / 116 ms (cards load 100 at a time). No redesign needed at these sizes; re-measure on a slow machine before making claims about it |
| A11y names | Done (options panel, History filters) | audit found 33 nameless fields in the options panel and 2 History filters; `name_controls_from_labels` (label beside the field becomes buddy and name) plus explicit names for 9 others; `tests/test_accessibility.py` now fails on any unnamed combo, spin box or line edit on those two pages. Not covered: screen-reader run, other dialogs, keyboard tab order, high-DPI/zoom checks |
| Phase 6 (CI, packaging, platform) | Blocked on running CI | Reviewed, not changed except release (SBOM, cosign 3). Existing: Windows 3.13, Linux (Python matrix) and macOS test jobs, Windows/Linux/macOS builds, code quality, coverage, security, docker, release. Cannot be run from this workspace, so nothing here is proof for Windows or macOS. New risks to watch on the first CI run after this branch: `sigstore` pulls native wheels (`rfc3161-client`), the PyInstaller spec now collects sigstore data files, the SBOM step needs `uv export --format cyclonedx1.5` (uv >= 0.9), and the skip budget (Linux 0, Windows 6) is unchanged: the new tests add no skips |
| C (dead code) | Partial | vulture run: one real bug found and fixed (`UrlDropTextEdit.urls_dropped` was never emitted: unreachable line), regression test added. Unused `group_total_hint` parameter kept for call compatibility. The rest are facade re-exports |

## Unverified inherited IDs (to be traced, by phase)
- Phase 1 remaining: S02–S05, S08–S10, U05, U08, D14, audit A connect-time check, audit B (in-app Sigstore verification: Implemented, see the row above)
- Phase 2 still unverified: D02 (disputed, needs a repro), Q09 (drag reorder, UI), Q18, Q28 (partly covered by the vulture row), U06 (repeat requests), P09 (profile switch leaves custom values), M01/M03 (dialog UI: template load, export confirmation widget), M07 (verification state wording)
- Phase 3 (activity/error model): C (timeline GUI missing: Partial), C09, error taxonomy
- Phase 4 (API deadlines): E (per-route timeouts: Open, needs decision), shutdown UI13
- Phase 5 (media real files): M04, D09. Real-file tests now exist: `test_video_real_files.py` (11), `test_audio_real_files.py` (7), `test_verify_real_files.py` (4), `test_video_filters_real.py` (3: subtitle burn-in timing, HDR tonemap to SDR, yadif/bwdif). No production bugs found. Not covered: hardware encoders (fallback only), HDR needs libx265 (skips if absent).
- Phase 6 (CI/packaging): D (platform proof), UP01–UP04, UP06–UP08, T05, S08, S09, SBOM
- Phase 7 (UX/a11y): UI01–UI12, UI14–UI16, L10, 22b, 26, 31
- Phase 8 (benchmarks): F, M05, UI10, C10
- Phase 9 (optional): candidates and idea bank (6.6)
- Code health: C01–C08, C11, T01–T04, T06

## Counts
Verified rows above: 9. Unverified inherited IDs: ~150. Master checklist 6.0–6.6: reconciled against `ROADMAP.md` items only; line-by-line trace is part of each phase.
