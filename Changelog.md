# Changelog

All notable changes to Media Downloader Ultra will be documented in
this file. Format based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html)
loosely — practical releases use date-based versions in the pattern
`YYYY.MM.DD` for yt-dlp and calendar-style for the app.

The `[Unreleased]` section at the top collects changes since the last
tagged release. When you tag a release, cut the section into a new
dated entry and start a fresh `[Unreleased]` above.

---

## [Unreleased]

### Added
- Recurring schedule syntax: `"22:00 daily"`, `"22:00 weekdays"`,
  `"22:00 weekend"`, `"22:00 mon,wed,fri"`. One-shot `"HH:MM"` is
  unchanged.
- Metered-connection hold (Settings → Automation).
- Bandwidth schedules (time-of-day speed limits) and per-site speed
  overrides.
- Queue completion actions: sleep or shut down after the queue drains,
  with a cancellable countdown banner.
- Site profiles (hostname → download profile) with "Default for site"
  button on the Download page.
- Guided dependency repair hints in the Diagnostics Center.
- Comprehensive export/import of settings, download profiles, cookie
  profiles (file paths stripped), URL rules, site profiles, and
  ignored URLs.
- Optional webhook notifications (HTTPS-only) for download complete,
  queue complete, and queue failed events.
- Portable mode (`portable.flag` beside the executable puts all app
  data under `data/` next to the app).
- Command-line file/URL handling: `python main.py path/to/file`
  imports URLs from `.txt` / `.urls` / `.jobs.json` files.
- Search-in-sites dialog that builds `ytsearchN:query` expressions.
- `README.md` with installation, troubleshooting, and FAQ.
- `packaging/build.spec` (PyInstaller) and `packaging/installer.iss`
  (Inno Setup) templates.
- Pre-download preview now includes the estimated file size in the
  format summary chip shown under each link card; also a pre-enqueue
  FFmpeg check that warns once if the current options need FFmpeg and
  no binary can be found (merging, converting, embedding, chapter
  split, SponsorBlock).
- Format fallback ladder: when a link's exact requested format is no
  longer offered by the source, a dialog appears before any download
  starts and offers the closest available substitute, skip-this-link,
  or cancel-batch. Silent format substitution is prevented.
- New error categories with distinct actionable banners: age-restricted,
  DRM-protected, expired signed URL, and rate-limited (HTTP 429).
  Each has its own title, suggestion, and (where applicable) a
  one-click route to the relevant fix (cookie profile manager for
  age-restricted, wait guidance for rate-limited).
- One-click download presets: **Podcast MP3** (mono, -16 LUFS-ready,
  embedded cover art, 128 kbps), **Phone-friendly MP4** (720p H.264 +
  AAC in MP4), and **Archive MKV** (best + subtitles + chapters +
  info.json). Each is a built-in download profile that appears in the
  Profile dropdown on the Download page.
- What's New dialog after update, keyed off a new
  `last_seen_version` setting; the dialog is only shown once per
  version bump whose notes are present, and only for existing users
  (first run is skipped — the onboarding wizard serves that role).
- Colour-blind-safe status indicators: queue card, queue tree,
  history card, and error chips all show distinct glyphs
  (`○` queued, `▼` downloading, `◐` verifying, `⏸` paused, `✓` done,
  `✗` failed, `✕` canceled) alongside the text, so status is
  distinguishable in greyscale or under any colour-vision deficiency.
- Byte progress and file size in the queue page. Cards show
  `downloaded / total` in the meta line during download and
  verification; the table view has a new **Size** column with the
  same values, plus the final file size once a download completes.
- "Copy URL" is available on Failed and Canceled queue items
  (previously only Done rows exposed it), matching the history card's
  behaviour where every entry offers it.
- App icon: `assets/ICON.ico` is used for the window title bar, the
  Windows taskbar (via a registered AppUserModelID so the process is
  not grouped under `python.exe`), the Alt+Tab switcher, the system
  tray, and the installer's file association and uninstall entry.
  Window and tray fall back gracefully if the file is missing.
- Three-state close-button behavior in Settings → Automation:
  "Always minimize to tray", "Minimize to tray only while downloads
  are running", or "Always quit the app". The middle mode counts
  Queued, Downloading, Verifying, Paused, and Failed-with-retry-
  pending as "unfinished", so a paused queue is never silently lost.
  Explicit File → Exit / Ctrl+Q / tray Exit still quits regardless.
- Folder names for the "By type (Videos/Audio)" organization mode are
  now user-configurable in Settings → Downloads (defaults: `Videos`,
  `Audio`). Names are sanitized against path traversal at use time.
- New regression test files: `tests/test_phase1_regressions.py`,
  `tests/test_phase5_regressions.py`, `tests/test_phase67.py`.
- Per-site speed limits are now editable in the UI. The Bandwidth
  dialog gained a second tab (**Per-site**) with an Add / Remove
  table; before this the feature worked but required hand-editing
  the settings file.

### Fixed
- Category keywords are word-boundary matched with contextual patterns
  — `"New EP"` no longer misclassified as a podcast, `"6 ft tall
  shelf"` no longer misclassified as music.
- Verification failures no longer auto-retry (they already couldn't
  decode; retrying burns attempts on a file that will fail again).
- Trailing `source_address` / `force_ipv4` / `force_ipv6` are cleared
  on restored items when the user has cleared them in Options.
- Overwriting a running download's file via Download All during
  verification is prevented.
- Queue reports exclude private items and CSV-escape formula
  injection.
- Pause during post-processing shows "Pausing... (after post-
  processing)" so the delay is explicable.
- Login-success hint follows the current theme's success green
  instead of a hardcoded light-theme hex.
- Diagnostics `Internet test` and `Website reachability test` no longer
  fail with `'OpenerDirector' object has no attribute 'urlopen'`.
  `_probe_url` now uses `.open()` when it was handed an opener and
  `.urlopen()` only when it wasn't — the previous code chose the
  method based on truthiness of the opener, which was the module
  object when unset and an `OpenerDirector` when set, and only the
  former has `urlopen`.
- The minimize button (and clicking the app's taskbar icon, and
  `Win+Down`) no longer hides the app to the system tray. Minimize
  now behaves like any other Windows app; only the X button hides to
  tray, as the onboarding tooltip always said it did. The old
  `changeEvent` handler treated every minimize as a close-to-tray
  because Qt reports them indistinguishably.
- A second click on Pause during post-processing no longer downgrades
  the status message from "Pausing... (after post-processing)" to
  plain "Pausing...". `pause_item` was re-reading the transient
  status override, which had already been changed by the first click
  and therefore no longer matched the `"processing"` sentinel.
- Channel tab buttons on the playlist download dialog no longer crash
  with `AttributeError: 'PlaylistDownloadDialog' object has no
  attribute '_switch_channel_tab'`. The four methods
  (`_switch_channel_tab`, `_set_tab_loading`, `_has_valid_choice`,
  `_apply_new_entries`) were defined on `SupportedSitesDialog` by
  mistake; they now live on `PlaylistDownloadDialog` where
  `__init__` already wires the tab buttons to them.
- `VideoTabWidget.set_result`, `refresh_quality_options`,
  `apply_preferred_quality`, and `update_size_estimate` no longer
  crash with `KeyError` on partial result dicts. All direct
  `result[...]` / `self.check_result[...]` accesses have been replaced
  with `.get(...)` where a synthetic or truncated result (test,
  hand-built dict, aborted extraction) could be missing a key. Real
  results always carry the keys, so the rendered output is identical.
- `apply_session_options` no longer short-circuits when
  `session_options` is empty. The empty dict is exactly the case where
  the exclusive-key clearing (`source_address` / `force_ipv4` /
  `force_ipv6`) has to run, so a user who clears those in Options and
  then retries a restored item no longer finds the stale value still
  present on the item.
- `QNetworkInformation.load()` deprecation (Qt 6.7+) no longer
  prints a warning on every launch. The code prefers
  `loadDefaultBackend()` when available, falls back to the deprecated
  `load()` with a scoped `warnings.catch_warnings` block on older
  PySide6.
- `DownloaderWindow.__init__` no longer crashes with
  `AttributeError: '_qnetinfo'` at startup. `self._qnetinfo` is now
  initialized before `_build_ui()`, which is when the Settings →
  Automation checkbox that reads it is constructed.
- Category detection over-categorised music and podcast titles: `"New
  EP"` (a music release) used to be classified as a podcast, `"6 ft
  tall shelf"` (a measurement) used to be classified as music. `ep`
  and `ft` are no longer matched as bare keywords; they're recognised
  via contextual patterns (`ep` followed by a digit for episode
  numbers, `ft.` followed by a capital for featuring credits).
- Diagnostic log no longer prints a "the app's own self-update repo
  is still a placeholder" warning on every launch. The startup
  check runs as before and simply logs once per day at the log
  level, matching its intended design.
- HTTP 429 (Too Many Requests) auto-retries again. When the new
  `rate_limit` category was introduced in the previous release, it
  intercepted 429 before the general HTTP rule but had no entry in
  `RETRY_CATEGORY_KEYS`, so the scheduler saw `retry_key=None` and
  refused to retry. It now inherits the existing "Retry HTTP" toggle,
  which is what governed 429 before the split.
- `test_utils.py` no longer prints `QObject::startTimer: current
  thread's event dispatcher has already been destroyed`.
  `ConstantsConsistencyTests.test_retry_policy_keys_match_retry_policy_dict`
  used to instantiate a `QueueManager` to read its default retry
  policy; the constructor starts QTimers, which need an event
  dispatcher that this pure-utils test file (correctly) never creates.
  `QueueManager.DEFAULT_RETRY_POLICY` is now a class attribute, and
  `__init__` copies it into `self.retry_policy` — so the test reads
  the default without construction.
- `list_yt_dlp_extractors` no longer prints yt-dlp's "Falling back to
  normal extractor since lazy extractor YoutubeClipIE does not have
  attribute WORKING; please report this issue on GitHub" diagnostic.
  That message is a note to the yt-dlp maintainers, not actionable in
  this app; stderr around the extractor walk is now filtered to drop
  only those lines, everything else is re-emitted.
- Built-in download profiles (e.g. Archive MKV) now apply correctly
  when set as the default for a hostname. `_set_site_default_for_selected`
  was stripping the `builtin:` prefix, so the stored id no longer
  resolved to a built-in. The prefix is now preserved.
- The Supported Sites dialog shows the full extractor list again.
  The stderr filter added in the previous release left the per-extractor
  block outside its `for` loop, so only the last ("generic") entry
  survived. Two `test_utils.py` tests failed as a result; both pass now.
- Importing an "Export everything" file no longer blanks the file
  paths of cookie profiles that already exist locally. The export
  intentionally strips the path (it points at the exporter's machine),
  but overwriting unconditionally also blanked a working path when
  the import was on the same machine. The importer now preserves the
  local path when a profile with the same id already exists.
- The comprehensive export now also strips `folder`,
  `download_archive_path`, and `source_address` (local path, download
  archive path, and local IP / interface name). These aren't
  credentials, but they're local-only state that shouldn't be in a
  file advertised as "safe to email or commit".
- Site profiles now apply to playlist enqueues too, and to single
  videos more completely: folder resolution, duplicate-check, and
  option-building all run inside the profile's context, so a
  profile's destination and duplicate-avoid setting take effect
  correctly.

### Changed
- Diagnostics Center now shows per-tool version-mismatch errors with
  actionable upgrade instructions.
- Job files: export scrubs credentials; import rejects future schema
  versions and empty job lists.
- The close-to-tray behaviour is now driven by a three-value
  `close_behavior` setting (`tray_always` / `tray_if_active` /
  `quit`) rather than the boolean `minimize_to_tray`. Existing
  settings files are migrated: `minimize_to_tray: true` maps to
  `tray_always`, `false` maps to `quit`. The old key is kept in sync
  on save so any external script that still reads it continues to
  work, and a downgrade to a previous app version doesn't change
  behaviour.
- `QueueManager.set_speed_limit_provider` now accepts a provider that
  is either a zero-argument callable (backward-compatible with the
  old signature) or a callable that takes the item's URL, so per-site
  speed overrides and time-of-day bandwidth schedules can consult the
  URL at start time. Existing callers continue to work unchanged.
- `QueueManager` now exposes `has_unfinished_work()`, a public wrapper
  around the existing internal `_queue_is_complete()` predicate. The
  "tray only while downloading" close mode uses it so the "still
  working" definition stays in one place.
- `BandwidthScheduleDialog` accepts and returns both time-based
  schedules and per-site speed limits. The dialog's description now
  states explicitly that a schedule or per-site change takes effect
  on the next download that starts, not on one already running.

### Removed
- Unused `SCHEDULE_RULES_PATH` constant (recurring schedules use the
  existing `scheduled_start` field).

### Security
- Private items are excluded from queue reports.
- Webhook URLs are stripped from comprehensive export (they contain
  auth tokens).
- `post_download_command` is stripped from comprehensive export and
  re-confirmed on settings import.
- The Windows AppUserModelID is now set for the process so taskbar
  grouping cannot be silently reassigned by another process (an
  AppUserModelID collision would, in principle, let a second app
  impersonate this one's taskbar identity).
- `site_profiles.save_site_profiles` sanitizes hostnames the same way
  `load_site_profiles` does, so a value stored by mistake cannot later
  crash the loader.

---

## [0.1.0] — YYYY-MM-DD

Initial release. Everything in the app's Phase 1–5 checklist; see the
project README for the full feature list.