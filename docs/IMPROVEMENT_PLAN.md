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
- `from unittest.mock import patch` at the top of `ui/tools.py`. **confirmed**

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
