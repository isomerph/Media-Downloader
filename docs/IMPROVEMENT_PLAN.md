# Improvement plan (from the December 2026 code review)

Every claim in the external review was checked against the code first. Status: **confirmed** (the code does this),
**partly** (true with a qualification), **open** (needs a reproduction before a fix). Work happens on the `unstable`
branch, one small commit per item, each with a test, and merges to `main` in batches.

## Phase 1: security (High)

| # | Item | Verified | Plan |
|---|------|----------|------|
| 1.1 | `resolve_folder` accepts any absolute path and UNC paths, and a relative path can climb out of the base with `..` | confirmed | Refuse UNC/device paths; keep a relative path inside its base; refuse a short list of sensitive folders (`.ssh`, `.gnupg`, Startup, browser profiles). Any other absolute folder stays allowed, because users choose their own folders. |
| 1.2 | Basic-auth header is sent over plain `http://` | confirmed | Send it only over `https://` (or loopback). |
| 1.3 | Archive extraction checks the tree only after extracting; no size, count or ratio cap; passwords on the command line | confirmed | List members first, cap total bytes and member count, add `--` for `unrar`. Passwords stay on the command line only where the tool offers no alternative (documented). |
| 1.4 | RSS, `.torrent` fetch and FTP probing ignore the configured proxy | confirmed (RSS, torrent); FTP open | Pass the active proxy through. |
| 1.5 | LAN pairing puts the long-lived API token in an `http://` URL | confirmed by design | Short-lived pairing tokens plus a clear warning when binding to the LAN without TLS. Larger change, own PR. |
| 1.6 | No SSRF guard outside `expand_url_redirect` (direct downloads, grabber, RSS, metalink, webhook); DNS-rebinding window | confirmed | One shared "public address" check applied at connect time. Larger change, own PR. |
| 1.7 | Token file mode on Windows; no keyring on macOS/Linux; DPAPI calls lack `argtypes` | partly (documented in SECURITY.md) | Add `argtypes`/`restype`; use the OS keyring when available. |

## Phase 2: medium security and correctness (small fixes)

- MCP `queue/{action}`: allow-list the actions. **confirmed**
- `WindowBackend.add_urls` (API/MCP) skips the URL host rules every other entry point applies. **confirmed**
- `open_file` / `open_folder` / `reveal_file` accept UNC paths. **to check**
- `webbrowser.open` in the update page has no scheme check. **confirmed**
- Metalink XXE guard is a substring test; RSS uses the proper expat handler. **confirmed**
- `raw_options`: `netrc_location` is not denied. **to check**
- Post-download `.bat`/`.cmd` on Windows goes through `cmd.exe`. **open**
- Self-update: cap the extracted size; require the checksum on every channel. **open**
- `HeadlessCore.shutdown()` does not shut the manager down. **confirmed**
- Post-download command is not run through the scheduler. **confirmed**
- Update checks read `options_panel.proxy()` on a worker thread. **confirmed**
- `QueueManagerAdapter` lacks `file_relocated`. **to check**
- Possible shutdown deadlock between `aboutToQuit` and `GuiInvoker`. **open** (needs a reproduction)
- Torrents: `incomplete_path` is created but never used; disk check ignores skipped files; skipped files count as
  "removed" by the scanner. **confirmed**
- `DirectDownloader` replaces the final file without a unique-name re-check. **confirmed**
- Audio tag-only path comparison is case-sensitive on Windows. **confirmed**
- Browser extension: `setTimeout` in the service worker, all cookies sent, cancel after the native round trip. **open**

## Phase 3: speed and reliability

- `ensure_thumbnail` runs `ffprobe` before checking the cache. **confirmed**
- `open_db` re-runs setup on every connection. **partly** (short-lived connections are deliberate; the schema step can be skipped after the first run)
- History and stats held as large JSON blobs; move to indexed SQL. Larger change.
- Watch folder polling on the GUI thread. **open**
- `from unittest.mock import patch` at the top of `ui/system/tools.py`. **confirmed**

## Phase 4: structure

- Split the very large modules (`queue_manager`, `kit`, `utils`, `base`, `panels`, `tools`).
- Replace the window's mixin stack with controller objects.
- Remove duplicated helpers (two post-command runners, three unique-path helpers, two URL normalisers).
- Move `pyinstaller` and `playwright` out of runtime dependencies; widen the Ruff rules (`B`, `I`, `UP`, `S`).

## Phase 5: features and interface

Ordered by value for effort: translation catalogs; inline warnings instead of a chain of dialogs before queuing;
quick download on a link card; group-level controls in the queue; "Process / Edit" from History; non-modal processing
dialogs; torrent sequential mode and tracker list; unified feeds view; web console live updates; code signing and
verified self-update.

## Status (updated after the second pass)

**Done, with tests:** 1.1 folders; 1.2 Basic auth over http; 1.3 archive pre-checks (zip, py7zr, 7z listing) and
caps; 1.4 proxy for RSS, `.torrent` and FTP probing (skipped when a proxy is set); 1.6 partly (redirect onto an
internal address is refused for direct downloads and webhooks); 1.7 DPAPI prototypes and a Windows ACL for the token
file; all of Phase 2 except the two notes below; `ensure_thumbnail` (the probe is cached); `open_db` schema once per
file; watch-folder settle delay; `ui/system/tools.py` import; Ruff bugbear on; build tools in a dev group; torrents'
incomplete folder; extension holds the browser download while the app is asked.

**Checked and not a bug (or smaller than reported):**
- Shutdown deadlock: handler threads are daemon threads, so `stop()` does not wait for them. A regression test keeps it that way.
- Pairing (1.5): phones already get separate, limited, in-memory tokens, not the API token. Their life is now 7 days and the dialog says the link is not encrypted. TLS for the LAN is still open.
- Extension: magnet clicks already call `preventDefault`; cookies are already sent as plain `name=value`; a service worker lives about 30 s idle, so the 4 s badge timer is fine.
- `raw_options` uses yt-dlp's private parser inside a `try` and falls back to the typed tokens; kept.

**Still open (each is its own change):** OS keyring on macOS/Linux; DNS-rebinding pinning and the SSRF check for the
site grabber and yt-dlp; SQL-backed history and stats; splitting the large modules and the mixin window; removing
the duplicated helpers; Ruff `I`/`UP`/`S`; all of Phase 5.

## Module split (third pass)

Split along each file's own section banners; the old file stays as a thin hub that re-exports every name, so
`from core.utils import X`, `from core.base import X`, `from core.downloads.services import X`, `from tools import X` and
`from panels import X` still work.

- `core/utils.py` 4,703 -> about 2,000 lines: `formatting`, `format_selection`, `app_update`, `error_classify`,
  `content_category`, `extractor_info`, `cookie_files`.
- `core/base.py`: `constants`, `events`, `design_tokens`, `bandwidth_schedule`, `dynamic_color`.
- `core/downloads/services.py` 3,500 -> 190 lines: `workers`, `direct_download`, `direct_worker`, `download_service`,
  `library`, `library_thumbs`, `stats_analytics`, `comprehensive_export`, `diagnostics_bundle`.
- `core/downloads/queue_manager.py`: `group_tracker`, `download_job`, `job_files`, `output_paths` (the `QueueManager` class and
  `headless` stay together).
- `ui/system/tools.py` 4,400 -> 290 lines: `stats_dashboard`, `appearance`, `ui_gallery`, `qt_bridge`, and the video, audio
  and media-tools dialogs. `ui/pages/panels.py` 3,900 -> 46 lines: `options_panel`, `playlist_page`, `video_tab`,
  `link_info_dialog`, `simple_panel`, `command_palette`.

Not split: `ui/toolkit/kit.py` (its sections share module-level aliases and need a hand-made order), the `QueueManager`
class (one 3,900-line class: splitting it means mixins or composition), `core/downloads/torrent.py`, `core/base.py` persistence
(tests patch its paths on `core.base`).

## Folder layout (fourth pass)

`src/core/` and `src/ui/` were flat folders of 70 and 80 modules. Both are now packages with subpackages, and every
module is imported by its full name (`from core.net import netpolicy`, `from ui.toolkit import kit`). `src/ui/` is no
longer put on `sys.path`.

- `core/`: `base`, `utils`, `constants`, `events`, `formatting`, `safe` (the foundation), plus
  `net/` (network policy, proxies, FTP, Metalink, RSS, grabber, link routing, pairing, web console, logins, cookie files),
  `downloads/` (queue manager, jobs, direct and torrent engines, services, guards, packages, site rules, schedules),
  `processing/` (media, audio and video processing, probing, post-download rules, archives, scanner),
  `system/` (integration, autostart, associations, defaults, app update, diagnostics, privacy, comprehensive export),
  `history/` (library, statistics, error classification, extractor info, command search), `theme/` (tokens, dynamic
  colour, presets, system theme).
- `ui/`: `main.py` (entry point), `window/` (main window and its mixins), `dialogs/`, `pages/` (download page panels,
  torrents, statistics), `queue_view/` (queue, history, library lists), `toolkit/` (kit, glass, appearance, gallery),
  `system/` (Qt bridge, tools hub, hotkey, single instance, drop zone).
- Moved with `git mv`, so history follows the files. Packaging, CI, the release script, tests and docs use the new paths.

