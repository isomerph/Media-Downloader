# Development

See also: [TROUBLESHOOTING.md](TROUBLESHOOTING.md) (symptoms and what to report), [DEPENDENCIES.md](DEPENDENCIES.md) (pinning, updates, approving a new library).

How to set up a working copy, run the tests, what the automated checks do, and where things live. Contribution rules are in [CONTRIBUTING.md](../CONTRIBUTING.md); releases are in [releasing.md](releasing.md).

## 🛠️ Set up

Follow [RUN_FROM_SOURCE.md](RUN_FROM_SOURCE.md) (git, uv, FFmpeg, `uv sync --python 3.13`). Then, for development:

```bash
uv pip install pytest ruff mypy vulture   # the checks CI runs (uvx/uv run --with works too)
# CI runs the suite with `python tests/run_suite.py` (unittest, one process per file); use that for the final check, not a single pytest run
git switch unstable                       # work happens here; release PRs go to main
```

The server needs no Qt and has its own locked group: `uv sync --no-default-groups --only-group server`.

## 🧪 Testing

```bash
uv sync
uv run python tests/run_suite.py        # the whole suite, one process per test file (what CI runs)
uv run python -m pytest tests/test_reach.py -q   # one file, run from the repo root with src on the path
uvx ruff check src tests
uvx ruff format --check src tests tools benchmarks   # CI fails on unformatted files; fix with `ruff format`
uv run python -m mypy                   # run from the repo root
```

`tests/run_suite.py` runs each test file in its own process. A file that fails is run once more for
diagnosis; if the retry passes it is logged as FLAKY, but the first failure still fails the run (a flaky test is a bug). Do not use
`unittest discover`: tests rely on one process per file.

The suite has a warning budget of zero: a test file fails if it prints a Qt message that `tests/_testkit.py` does not
silence on purpose, or if an exception escapes a Qt slot or a thread, even when every test in it passes. CI also runs
with `-W error`, so Python warnings fail too (run it like CI with `--dev-flags "-X dev -W error"`). A flaky test file
can be quarantined openly in `tests/quarantine.json` (owner, reason, expiry within 60 days; it still runs and is
reported); see `tests/quarantine.py`.

Dependencies come from `pyproject.toml` and `uv.lock` (there is no `requirements.txt`; the headless server is the `server` group in the same file). After editing dependencies run `uv lock` and commit both files. Python 3.12 or newer is required (the packaged builds ship 3.13).
Install [Node.js](https://nodejs.org) too (it checks the browser extension's capture rules). FFmpeg and FFprobe are
found the same way the app finds them (the `bin/` folder, the project root, your Downloads folder, `PATH`).
Everything the tests share lives in `tests/_testkit.py`: it makes Qt run without opening windows, quiets the cosmetic
Qt and FTP-server output, finds FFmpeg, and builds the stand-in command-line tools the scanner and archive tests use.

There are no skipped tests: a missing tool or package makes the test that needs it fail with a message saying what to
install, because a skipped test proves nothing.

### Speed benchmark

`python benchmarks/benchmark_downloads.py` compares one connection (what a browser uses) with several. By default it
uses a local server that gives every connection the same fixed speed, the way many file hosts do. With
`--url https://...` it times your own file on a real server; some servers already give one connection your full speed,
and then extra connections gain nothing. The result is written to `benchmarks/last_run.md` (not created yet; the file appears when you run it).

### Benchmark matrix

`python benchmarks/benchmark_matrix.py` runs six server behaviours (clean, per-connection throttle, random drops,
429 limits, latency, slow first part) against this app, curl and aria2c (when installed), in random order, with a
SHA-256 check on every result. See [BENCHMARKS.md](BENCHMARKS.md) for how to read it and the latest numbers.

### Automated checks (GitHub Actions)

Every check except the release and the pull-request labels runs only when a change is pushed to `unstable`. Nothing re-runs
them for the pull request to `main`, on `main`, on a schedule or for a release: the pull request shows the results of its
latest `unstable` commit, and a release is built from code that already passed.

| Workflow | What it does |
|---|---|
| `tests.yml` | `tests/run_suite.py` on Windows, Linux and macOS, FFmpeg check, skipped-test check, log upload |
| `code-quality.yml` | Ruff lint (F, E9, B, I, UP, S rules), Ruff format check, mypy (zero errors allowed) and a compile check |
| `security.yml` | CodeQL for Python and `pip-audit` on the locked dependencies (one advisory without a fix, CVE-2026-137940 in Pillow's `ImageMath`, is ignored on purpose; see the comment in the workflow) |
| `docker.yml` | Builds the server image from the locked `server` group and runs a smoke test |
| `coverage.yml` | Coverage report and JUnit results uploaded as an artifact |
| `build.yml` | PyInstaller build of the Windows app, file check, starts `mdu-cli.exe`, uploads a zip |
| `release.yml` | Push a tag such as `v1.0.0`: version check, build (no tests; they ran on `unstable`), then a GitHub release with the zips, checksums, a Sigstore signature, an SBOM, notes and build provenance (see [releasing.md](releasing.md)) |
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
├── docs/               # API.md, USAGE.md, the single ranked plan is ROADMAP.md in the repo root, BROWSER_EXTENSION.md
├── extension/          # Browser extension (Chromium)
├── packaging/          # PyInstaller spec and Inno Setup script
├── src/
│   ├── core/           # Qt-free logic (subpackages: net, downloads, processing, system, history, theme)
│   └── ui/             # PySide6 interface (subpackages: window, dialogs, pages, queue_view, toolkit, system)
├── tests/              # Automated tests (one file per area, plus small helpers starting with _)
├── Changelog.md
├── Dockerfile / docker-compose.yml   # the headless server image
├── LICENSE
├── project_structure.txt
├── pyproject.toml      # dependencies, Ruff, mypy and coverage settings
├── uv.lock
├── ROADMAP.md
└── README.md
```

### Source layout

Large modules were split by responsibility. Old module names remain as facades that re-export the moved names, so
`from core.utils import ...` and similar imports keep working.

| Area | Holds |
| --- | --- |
| `core/base.py`, `core/utils.py`, `core/constants.py`, `core/events.py`, `core/formatting.py`, `core/safe.py` | settings and the SQLite store, helpers (URL, file, yt-dlp options), constants, events, number/size formatting, junk-number guards |
| `core/net/` | url rules, link routing, network policy and per-host limiter, pairing certificates, FTP/FTPS, Metalink, site grabber, saved logins, web console, thumbnails, proxy pool |
| `core/downloads/queue_manager.py` | the queue manager and the Qt-free `HeadlessCore` (restore, run until done, shutdown) |
| `core/downloads/partial_files.py`, `state_store.py`, `schedule_control.py`, `retry_control.py`, `completion.py` | collaborators of the queue manager: partial files, saved state, schedules, retries, the completion pipeline (the manager keeps delegating stubs) |
| `core/downloads/services.py`, `direct_download.py` | yt-dlp worker, direct-file engine (shared per-host cap, free-name claims, spawn back-off), history library, statistics, exports |
| `core/downloads/torrent.py`, `guards.py`, `siterules.py`, `packages.py`, `dropped.py` | BitTorrent engine (libtorrent), duplicate and free-disk guards, per-site rules, packages, drop-zone handling |
| `core/processing/` | ffmpeg audio and video, probing, verification, metadata, duplicates, post rules (with atomic claims), archives, scanner, format choice, playlists |
| `core/system/integration.py` | local REST API (drain on stop, 503 when stopping), MCP server, native host, CLI; `app_update.py` for updates |
| `core/history/`, `core/theme/` | history helpers; colour presets and system theme |
| `ui/main.py` | window class, entry point and CLI bootstrap (path set-up is skipped in a frozen build) |
| `ui/window/` | main window mixins (`main_win_*`, `main_*`) and `controllers/` (update, exports, checks, services); the mixins forward to the controllers |
| `ui/dialogs/`, `ui/pages/` | settings-style and utility dialogs; options panel, playlists, torrents page |
| `ui/queue_view/` | queue and history lists and cards; `facade.py` holds the shared lazy facade proxy |
| `ui/toolkit/` | theme, fonts, icons, motion, accessibility and widgets; `kit.py` is a facade over them |
| `ui/system/` | Qt bridge (API server, HTTPS certificates), drop zone, tools dialogs |

`tests/main_patch.py` patches a name in every window module and controller, so tests do not depend on where a name lives.
