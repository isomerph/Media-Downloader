# Development

How to run the tests, what the automated checks do, and where things live. Contribution rules are in [CONTRIBUTING.md](../CONTRIBUTING.md); releases are in [releasing.md](releasing.md).

## 🧪 Testing

```bash
uv run python -m unittest discover -s tests -v      # the whole suite
uvx ruff check src tests
```

Install the dependencies first (`uv sync`) and install [Node.js](https://nodejs.org) (it checks the browser extension's capture rules). FFmpeg and FFprobe are
found the same way the app finds them (the `bin/` folder, the project root, your Downloads folder, `PATH`).
Everything the tests share lives in `tests/_testkit.py`: it makes Qt run without opening windows, quiets the cosmetic
Qt and FTP-server output, finds FFmpeg, and builds the stand-in command-line tools the scanner and archive tests use.

There are no skipped tests: a missing tool or package makes the test that needs it fail with a message saying what to
install, because a skipped test proves nothing.

### Speed benchmark

`python benchmarks/benchmark_downloads.py` compares one connection (what a browser uses) with several. By default it
uses a local server that gives every connection the same fixed speed, the way many file hosts do. With
`--url https://...` it times your own file on a real server; some servers already give one connection your full speed,
and then extra connections gain nothing. The result is written to `benchmarks/last_run.md`.

### Automated checks (GitHub Actions)

| Workflow | What it does |
|---|---|
| `tests.yml` | Whole suite on Windows (blocking), Linux and macOS (informational), FFmpeg check, skipped-test check, log upload |
| `code-quality.yml` | Ruff (pyflakes rules and syntax errors) and a compile check |
| `security.yml` | CodeQL for Python and `pip-audit` on `requirements.txt`; also runs weekly |
| `coverage.yml` | Coverage report and JUnit results uploaded as an artifact |
| `build.yml` | PyInstaller build of the Windows app, file check, starts `mdu-cli.exe`, uploads a zip |
| `release.yml` | Push a tag such as `v1.0.0`: version check, tests, build, then a GitHub release with the zips, checksums, notes and build provenance (see [releasing.md](releasing.md)) |
| `pr.yml` | Labels pull requests by the files they change and checks the title |
| `dependabot.yml` | Weekly update pull requests for Python packages and for the actions themselves |

## 🗂️ Project structure

```text
Media-Downloader/
├── .github/
│   ├── workflows/      # tests, code-quality, security, coverage, build, release, pr
│   ├── scripts/        # check_test_log.py (fails CI on unexpected skipped tests)
│   ├── dependabot.yml
│   ├── labeler.yml
│   └── pull_request_template.md
├── assets/             # Icon and fonts
├── docs/               # API.md, BROWSER_EXTENSION.md
├── extension/          # Browser extension (Chromium)
├── packaging/          # PyInstaller spec and Inno Setup script
├── src/
│   ├── core/           # Qt-free logic (6 modules, see below)
│   └── ui/             # PySide6 interface (8 modules, see below)
├── tests/              # Automated tests (one file per area, plus small helpers starting with _)
├── Changelog.md
├── LICENSE
├── project_structure.txt
├── pyproject.toml      # Ruff and coverage settings
├── requirements.txt
├── ROADMAP.md
└── README.md
```

### Source layout

The large modules are being split by responsibility; code that moved out of `core/utils.py` is still importable from it.

| Module | Holds |
| --- | --- |
| `core/base.py` | constants, settings, the SQLite store for history and queue (with integrity check and rebuild), i18n, schedules, timers, subscriptions, site profiles, named-queue settings |
| `core/utils.py` | URL, file and formatting helpers, yt-dlp option building, update checks |
| `core/net/url_ops.py`, `filename_preview.py`, `error_display.py`, `error_actions.py`, `command_search.py` | pasted-link rules, output-name preview, error text, retry actions, command palette ranking |
| `core/net/link_router.py`, `core/net/netpolicy.py` | media-versus-file link routing and plain-file checks; the shared network policy and per-host limiter |
| `core/safe.py` | helpers for reading numbers that may be junk (NaN, infinity, odd digits) |
| `core/processing/media.py` | re-exports the media modules below so `from core.processing.media import ...` keeps working |
| `core/processing/audio_processing.py`, `video_processing.py` | ffmpeg audio and video processing |
| `core/processing/media_probe.py`, `media_verify.py`, `media_metadata.py`, `media_duplicates.py` | probing, verification, metadata writing, duplicate finding |
| `core/processing/post_rules.py`, `format_choice.py`, `playlist_selection.py`, `raw_options.py`, `queue_report.py` | after-download rules, format choice, playlist selection, raw yt-dlp options, queue reports |
| `core/downloads/queue_manager.py` | the download queue, named queues, job builders, and the Qt-free headless core (`HeadlessCore`) |
| `core/downloads/services.py` | yt-dlp worker, direct-file engine with the shared per-host cap, history library, statistics, exports, diagnostics |
| `core/system/integration.py` | local REST API, MCP server, browser native host, CLI (kept small: browsers start it per message) |
| `ui/main.py`, `ui/main_win_*.py`, `ui/window/main_parts.py`, `ui/main_*.py` | the main window, assembled from mixins (queue, clipboard, watch folder, webhooks, update checks); `main_support.py` has the shared helpers |
| `ui/toolkit/glass.py` | glass surfaces and the reduce-transparency switch |
| `ui/toolkit/kit.py`, `ui/toolkit/kit_input.py` | theme, fonts, icons, motion, accessibility and the shared widget kit |
| `ui/queue_view/lists.py` | queue and history lists and cards |
| `ui/dialogs/dialogs/dialogs/dialogs.py` | settings-style and utility dialogs, onboarding, format dialog |
| `ui/pages/panels.py` | options panel, playlist page, video tab, command palette |
| `core/downloads/torrent.py` | BitTorrent engine on libtorrent (no Qt): torrents, settings table, torrent creation, fast-resume |
| `ui/pages/torrents.py` | Torrents page, add and create dialogs, torrent settings dialog |
| `core/net/grabber.py` | Site grabber (no Qt): reads a page, lists its file links, filters them, probes sizes |
| `ui/dialogs/dialogs/dialogs/grabber.py` | Site grabber dialog |
| `core/net/webconsole.py` | Browser console served by the API |
| `core/net/ftp.py` | FTP and FTPS downloads |
| `core/net/metalink.py` | Metalink parsing (mirrors and checksums) |
| `core/processing/archives.py` | Multi-part, 7z/RAR and password archive extraction |
| `core/theme/presets.py` | colour presets (full palettes) for the Appearance dialog |
| `core/downloads/guards.py` | duplicate detection and the free-disk check, used by every download type |
| `core/downloads/siterules.py` | per-site rules (folder, queue, priority, speed limit, scan) |
| `core/processing/scanner.py` | Virus scan after download (Defender, ClamAV fallback) |
| `core/net/logins.py` | Saved site logins (HTTP Basic for plain files), `user:pass@` handling |
| `ui/dialogs/dialogs/dialogs/logins.py` | Site logins dialog and the per-download Properties dialog |
| `ui/system/tools.py` | media tool dialogs, statistics, appearance, Qt bridge, job builder, API bridge |
