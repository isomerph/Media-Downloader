<div align="center">
<img src="assets/ICON.ico" width="104" alt="Media Downloader Ultra icon">

# Media Downloader Ultra

**Download, organize and process online media — from one desktop app.**

Videos, audio, playlists and channels. Pick formats and quality, run a smart queue,
convert files automatically, follow channels for new uploads, and script it all from the command line.

<br>

![Python](https://img.shields.io/badge/Python-3.11%20to%203.13-3776AB?style=for-the-badge&logo=python&logoColor=white)
![PySide6](https://img.shields.io/badge/PySide6-Qt-41CD52?style=for-the-badge&logo=qt&logoColor=white)
![yt-dlp](https://img.shields.io/badge/Powered%20by-yt--dlp-red?style=for-the-badge)
![FFmpeg](https://img.shields.io/badge/Media%20Processing-FFmpeg-007808?style=for-the-badge&logo=ffmpeg&logoColor=white)
![License](https://img.shields.io/badge/License-GPL--3.0-blue?style=for-the-badge)
![Status](https://img.shields.io/badge/Status-Active%20Development-orange?style=for-the-badge)

[Features](#-features) · [Quick start](#-quick-start) · [How to use](#-how-to-use) · [Command line](#%EF%B8%8F-command-line-mode) · [Testing](#-testing) · [Roadmap](#%EF%B8%8F-roadmap) · [Contributing](#-contributing) · [License](#-license)

</div>

---

## ✨ Overview

**Media Downloader Ultra** is a desktop media downloader built with **Python**, **PySide6 / Qt** and **yt-dlp**.
Downloading, format selection, media processing, queue management, history, diagnostics and automation live in one place.

Everyday tasks need no command-line arguments; power users get raw yt-dlp options, profiles and a headless CLI.

> **Status:** actively developed. Features, supported sites and packaging may change between versions.
> Windows is the primary target. macOS and Linux run from source with browser integration and start at sign-in; some Windows-only features are listed in the Changelog.

## 🧭 At a glance

| | |
|---|---|
| 📥 **Download** | Video, audio or both · up to 2160p · MP4 / MKV / WebM · MP3, M4A, Opus, FLAC and more |
| 📚 **Batch** | Playlists, channels, link lists, clipboard and watch-folder intake, drag-and-drop anywhere |
| ⚡ **Queue** | Pause / resume / retry, ETA, speed limits, schedules, crash recovery |
| 🔁 **Automate** | After-download rules, subscriptions to channels, webhooks, recurring schedules |
| 🎞️ **Process** | Built-in audio and video tools powered by FFmpeg |
| 🛡️ **Trust** | Diagnostics, file verification, private sessions, redacted bug-report bundles |

## 🚀 Features

### 📥 Flexible downloads

- Video with audio, video only, or audio only; resolutions from 360p to 2160p where offered.
- Frame rate, video/audio codec, bitrate and container (MP4, MKV, WebM).
- Extract audio to MP3, M4A, AAC, Opus, Vorbis, FLAC or WAV.
- Subtitles: save beside the video, embed, or burn in.
- Embed metadata, thumbnails and chapters; save `.info.json`, descriptions and comments.
- **File-size cap:** best quality that stays under a limit.
- **One-click presets:** Podcast MP3, Music MP3 320, Phone-friendly MP4, Archive MKV and more.
- **Download profiles**, with a default profile per website.
- **Filename template builder** with a live preview, so you see the resulting name before downloading.
- **Free-space check:** warns before a batch that would not fit on the disk.
- **Plain file links** (zip, pdf, iso, exe and similar) skip the video check and download on a built-in multi-connection
  engine with resume. Use your browser cookies for links that need a login, and paste `link SHA256` on one line to
  verify the finished file.

### 📚 Playlists, channels and batches

- Detects video, playlist, channel and livestream links; browse a channel's Videos / Shorts / Live tabs.
- Select, filter, search and reverse playlist entries.
- **"New only"** selection skips entries you already downloaded.
- Import links from text files or `mdu://add?url=...` links; clean and expand short links.
- Clipboard monitoring and watch-folder support (`.txt`, `.url`, `.list`).
- **Drag links, text or files onto the window** to add them.
- Format fallbacks let you relax a request, skip an item or cancel when a format is unavailable.

### 🔁 Automation

- **After-download rules** — when a download finishes, automatically:
  - convert audio to MP3 / M4A / Opus / FLAC,
  - remux to MP4 / MKV,
  - move the file to another folder,
  - extract zip and tar archives (unsafe archives are refused),
  - rename by template (`{name}`, `{ext}`, `{site}`, `{date}`),
  - run your own command with the file as an argument (no shell, five-minute limit).

  Limit each rule by audio/video, website or minimum size. Files are never overwritten, and the original is only
  removed after the new file succeeds (unless you keep it).
- **Subscriptions** — follow a channel or playlist. The app checks for new uploads in the background and either
  tells you ("Review") or queues them automatically. Filter by keywords and length; the first check only notes
  what already exists.
- Run your own program after each download (`{file}` is the finished path; never run for private downloads).
- Recurring schedules such as `22:00 weekdays` or `22:00 mon,wed,fri`.
- Pause on metered connections; sleep or shut down when the queue finishes.
- Desktop / tray notifications and optional HTTPS webhooks.

### ⚡ Queue and performance

- Live progress, speed, ETA and a total "GB left" estimate.
- Pause, resume, cancel, retry, restart and reorder; bulk actions on selected items.
- **Retry with a fix:** failed items offer targeted fixes (use cookies, lower quality, different format).
- Concurrent downloads, speed limits, time-of-day bandwidth schedules, per-site limits.
- Request pacing, retry policies, aria2c, custom headers, Referer, IPv4/IPv6 and source address.
- **Named queues**, each with its own parallel limit, pause switch and weekly time window (for example "Night downloads",
  weekends 22:00–06:00). Move waiting items between queues from the right-click menu.
- One shared per-site connection cap for video and file downloads; a "too many requests" answer lowers it and it
  recovers on its own.
- Persistent queue and crash recovery with a recovery report; history and queue live in a local SQLite database.

### 🧲 Torrents (needs `pip install libtorrent`)

- A **Torrents** page with a client's full controls: magnet links, .torrent files and links, a list you can sort and
  filter, and tabs for General, Trackers, Peers, Content (per-file priority: skip, low, normal, high, max) and Options.
- Per torrent: speed and connection limits, share-ratio and seeding-time limits, in-order download, super seeding,
  labels, trackers (add, remove, announce), peers (add, ban), web seeds, move data, force start, recheck, queue order,
  magnet copy and .torrent export. Create your own .torrent (piece size, private flag, v1 / hybrid / v2).
- About 75 settings in tabs: port, UPnP / NAT-PMP, bind to one network adapter (for a VPN), proxies, DHT / PEX / LSD,
  encryption, anonymous mode, TCP / uTP, queue limits, alternative speed limits with a weekly schedule, block list and
  banned addresses, disk and timeout tuning.
- Paste a magnet link anywhere in the link box and it is offered to the Torrents page; the API (`/v1/torrents`) and
  command line (`--url magnet:...`, `--seed-minutes`) handle torrents too. Progress is saved and resumes after a restart.

### 🎞️ Built-in media processing

| Audio | Video |
|---|---|
| Channel remap / downmix | Resize, frame-rate, codec and bitrate |
| Sample-rate conversion | Compression presets, crop, rotate, flip |
| Volume and fade in/out | Split by time or size |
| Silence trimming | HDR→SDR tone mapping, deinterlace |
| EBU R128 loudness normalization | Hardware encoders (NVENC, QSV, AMF, VideoToolbox, VAAPI), verified before use |
| ReplayGain tags | Size-targeted two-pass encoding, frame interpolation |

### 🗂️ Organization and history

- Auto-categorize into Music, Podcasts, Tutorials or Other; optional subfolders for subtitles, thumbnails, metadata.
- Duplicate detection by video ID, filename and file hash.
- Searchable history with one-click play, duplicate cleanup, and CSV / JSON / HTML export; **Undo** after clearing.
- Storage cleanup for orphaned `.part` files and old downloads.

### 🛡️ Reliability, diagnostics and privacy

- Diagnostics Center for internet, DNS, proxy, cookies and extractors, with repair hints.
- One-click **redacted diagnostic bundle** for bug reports.
- Database integrity check in Diagnostics; `--db-rebuild` rescues every readable row from a damaged database.
- File verification, re-verification and reports.
- Private session mode with **Wipe this session**.

### 🖥️ Desktop experience

- Dark, light and system themes; compact or comfortable density; font scaling; LTR / RTL.
- **Command palette** and **settings search** to find any option fast.
- Remembers window size and last page; guided first-run tour with a setup check.
- Colour-blind-safe status glyphs, reduced motion and high-contrast support.
- System tray controls, Statistics page, portable mode (`portable.flag`).

<details>
<summary><strong>Technology stack</strong></summary>

| Technology | Role |
|---|---|
| **Python** | Application logic |
| **PySide6 / Qt** | Desktop interface |
| **yt-dlp** | Extraction and downloading |
| **curl-cffi** | Browser impersonation for protected sites |
| **FFmpeg / FFprobe** | Conversion, processing and inspection |
| **aria2** *(optional)* | External download acceleration |
| **Deno** *(optional)* | JavaScript runtime for some extractors |

</details>

---

## 🧰 Requirements

- Windows 10 / 11 (primary); macOS and Linux from source.
- Python 3.11, 3.12 or 3.13 to run from source. 3.11 is the minimum because current yt-dlp needs it; 3.13 is the maximum because libtorrent (the torrent engine) has no wheels for newer versions yet.
- FFmpeg and FFprobe on your `PATH` (or configured in the app).
- Packages from `requirements.txt`. aria2 and Deno are optional.

## 🚀 Quick start

```bash
git clone https://github.com/isomerph/Media-Downloader.git
cd Media-Downloader
python -m pip install -r requirements.txt
python src/main.py        # or: python main.py, depending on your checkout layout
```

| Tool | Download |
|---|---|
| FFmpeg / FFprobe | [ffmpeg.org](https://ffmpeg.org/download.html) |
| Deno | [deno.com/runtime](https://deno.com/runtime) |
| aria2 | [aria2 releases](https://github.com/aria2/aria2/releases) |

Prefer an installer? See [`packaging/`](packaging/) to build one with PyInstaller and Inno Setup.

---

## 📖 How to use

### 1. Your first download

1. Open the **Download** page and paste one or more links (or drag them onto the window).
2. Wait for each link card to show its title and options.
3. Pick a **preset** or profile (for example *Music MP3 320*), or choose format and quality yourself.
4. Press **Download**. Progress appears on the **Queue** page.

### 2. Playlists and channels

Paste a playlist or channel link and a picker opens. Tick the entries you want, search, reverse the order, or use
**New only** to skip anything already downloaded. A free-space check runs before big batches.

### 3. Convert files automatically

**Settings → Automation → After-download rules…** → add a rule, for example *"audio from youtube.com → convert to
MP3"* or *"video larger than 500 MB → move to D:\Archive"*. Rules run top to bottom after each download.

### 4. Follow a channel

**Settings → Automation → Subscriptions…** (or press the command palette and type *subscriptions*):

1. **Add**, paste the channel or playlist link (a link on your clipboard is filled in for you).
2. Choose how often to check, keyword / length filters, and the mode:
   - **Tell me** — a notification with a *Review* button that puts the new links in the Download page.
   - **Add to the queue automatically** — only when the link box is empty; otherwise you are told instead.
3. **Check now** to try it. The first check records existing videos so nothing old is downloaded.

### 5. When something fails

Failed cards say what went wrong and offer a one-click fix (for example *Use cookies* or *Lower quality*).
Right-click queue items for **Retry with…** and bulk actions.

### 6. Handy shortcuts and tips

| Do this | To get this |
|---|---|
| Command palette | Run any action by typing its name |
| Settings search | Jump to the tab holding an option |
| Drag links onto the window | Add them from anywhere |
| Private session | Nothing is saved to history; wipe it from the top bar |
| Export diagnostic bundle (File menu) | A redacted zip for bug reports |

---

## ⌨️ Command-line mode

```bash
# Download a single URL
python main.py --cli --url https://example.com/video --folder ./downloads

# Download URLs from a file using a profile
python main.py --cli --urls-file links.txt --profile "Podcast MP3"

# Preview without downloading
python main.py --cli --url URL --dry-run
```

| Option | Description |
|---|---|
| `--url URL` | Add a URL (repeatable) |
| `--urls-file FILE` | One URL per line; `#` comments allowed |
| `--folder PATH` | Output folder |
| `--profile NAME` / `--profile-id ID` | Apply a download profile |
| `--queue NAME` | Join a named queue (its limit, pause switch and time window apply) |
| `--sha256 HASH` | Expected SHA-256 of a single file link; the download fails on a mismatch |
| `--dry-run` | Print what would be queued |
| `--db-check` | Check the history and queue database, then exit |
| `--db-rebuild` | Rebuild a damaged database from its readable rows, then exit |
| `--quiet` | Reduce output |
| `--timeout SECONDS` | Stop waiting after this long |

**Exit codes:** `0` all succeeded · `1` at least one failure · `2` invalid arguments.

---

## 🧪 Testing

```bash
python -m unittest discover -s tests -v      # the whole suite
python -m pyflakes src tests                  # or: ruff check src tests
```

Install the dependencies first (`pip install -r requirements.txt -r requirements-dev.txt`) and install [Node.js](https://nodejs.org) (it checks the browser extension's capture rules). FFmpeg and FFprobe are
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
| `release.yml` | Push a tag such as `v1.0.0`: tests, build, then a GitHub release with the zip |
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
| `core/url_ops.py`, `filename_preview.py`, `error_display.py`, `error_actions.py`, `command_search.py` | pasted-link rules, output-name preview, error text, retry actions, command palette ranking |
| `core/link_router.py`, `core/netpolicy.py` | media-versus-file link routing and plain-file checks; the shared network policy and per-host limiter |
| `core/safe.py` | helpers for reading numbers that may be junk (NaN, infinity, odd digits) |
| `core/media.py` | re-exports the media modules below so `from core.media import ...` keeps working |
| `core/audio_processing.py`, `video_processing.py` | ffmpeg audio and video processing |
| `core/media_probe.py`, `media_verify.py`, `media_metadata.py`, `media_duplicates.py` | probing, verification, metadata writing, duplicate finding |
| `core/post_rules.py`, `format_choice.py`, `playlist_selection.py`, `raw_options.py`, `queue_report.py` | after-download rules, format choice, playlist selection, raw yt-dlp options, queue reports |
| `core/queue_manager.py` | the download queue, named queues, job builders, and the Qt-free headless core (`HeadlessCore`) |
| `core/services.py` | yt-dlp worker, direct-file engine with the shared per-host cap, history library, statistics, exports, diagnostics |
| `core/integration.py` | local REST API, MCP server, browser native host, CLI (kept small: browsers start it per message) |
| `ui/main.py`, `ui/main_win_*.py`, `ui/main_parts.py`, `ui/main_*.py` | the main window, assembled from mixins (queue, clipboard, watch folder, webhooks, update checks); `main_support.py` has the shared helpers |
| `ui/glass.py` | glass surfaces and the reduce-transparency switch |
| `ui/kit.py`, `ui/kit_input.py` | theme, fonts, icons, motion, accessibility and the shared widget kit |
| `ui/lists.py` | queue and history lists and cards |
| `ui/dialogs.py` | settings-style and utility dialogs, onboarding, format dialog |
| `ui/panels.py` | options panel, playlist page, video tab, command palette |
| `core/torrent.py` | BitTorrent engine on libtorrent (no Qt): torrents, settings table, torrent creation, fast-resume |
| `ui/torrents.py` | Torrents page, add and create dialogs, torrent settings dialog |
| `core/grabber.py` | Site grabber (no Qt): reads a page, lists its file links, filters them, probes sizes |
| `ui/grabber.py` | Site grabber dialog |
| `core/webconsole.py` | Browser console served by the API |
| `core/ftp.py` | FTP and FTPS downloads |
| `core/metalink.py` | Metalink parsing (mirrors and checksums) |
| `core/archives.py` | Multi-part, 7z/RAR and password archive extraction |
| `core/presets.py` | colour presets (full palettes) for the Appearance dialog |
| `core/guards.py` | duplicate detection and the free-disk check, used by every download type |
| `core/siterules.py` | per-site rules (folder, queue, priority, speed limit, scan) |
| `core/scanner.py` | Virus scan after download (Defender, ClamAV fallback) |
| `core/logins.py` | Saved site logins (HTTP Basic for plain files), `user:pass@` handling |
| `ui/logins.py` | Site logins dialog and the per-download Properties dialog |
| `ui/tools.py` | media tool dialogs, statistics, appearance, Qt bridge, job builder, API bridge |

## 🗺️ Roadmap

**Recently implemented:** direct file downloads with resume, cookies, SHA-256 check and a shared per-site cap ·
named queues with weekly windows · after-download extract, rename and run-a-command rules · SQLite history and queue
with integrity check and rebuild · headless core, local API and MCP server · browser extension · automated checks on
GitHub (tests, Ruff, CodeQL, pip-audit, coverage, build, release).

**Planned:**

- Mirror hosts (try another server when one fails), a queue picker when adding links, `.sha256` sidecar files.
- Translations, accessibility pass and further interface polish.
- Docker image with a web console; a plugin interface; FTP / SFTP.
- Code-signed installers, a portable build and operating-system registration for the `mdu://` URL scheme.
- RSS / non-video feed subscriptions.

The full plan and progress are in [ROADMAP.md](ROADMAP.md). The local API and MCP server are documented in [docs/API.md](docs/API.md).

See the [changelog](Changelog.md) for version history.

## 🤝 Contributing

Bug reports, suggestions and pull requests are welcome at
[github.com/isomerph/Media-Downloader](https://github.com/isomerph/Media-Downloader).

When reporting a bug, include: what happened, steps to reproduce, expected vs actual behaviour, error text or a
**redacted diagnostic bundle** (*File → Export diagnostic bundle*), and your OS and app version.

Before a pull request: run the whole suite and `ruff check src tests`, keep changes focused, update `Changelog.md`
and `ROADMAP.md`, and never commit credentials, cookies, private configuration or bundled third-party binaries.
Pull requests run the test, code-quality, security, coverage and build workflows; the repository owner should require
the test, code-quality and security checks on `main` (Settings → Branches → branch protection) so a failing change
cannot be merged.

## 📄 License

Licensed under the **GNU General Public License v3.0 or later**. See [`LICENSE`](LICENSE) and the
[GPL text](https://www.gnu.org/licenses/gpl-3.0.html).

**Third-party components** are distributed under their own licenses, which continue to apply; review them before
redistributing builds that bundle third-party software.

## ⚠️ Disclaimer

You are responsible for complying with applicable laws, copyright, website terms of service and the permissions
attached to the content you download. Compatibility with any particular site or format is not guaranteed.

---

<div align="center">

**Made with ☕, Python, Qt and a lot of `yt-dlp`.**

If you find the project useful, consider giving it a ⭐ on [GitHub](https://github.com/isomerph/Media-Downloader).

</div>

## Run headless with the web console or Docker

```
python src/core/integration.py serve --host 0.0.0.0 --allowed-host nas.lan
```

Open `http://nas.lan:8765/` and sign in with the API token (the token file path is printed at start, or set `MDU_API_TOKEN`). With Docker: edit the token in `docker-compose.yml`, then `docker compose up -d`. The server speaks plain HTTP; put it behind an HTTPS reverse proxy before exposing it to the internet. The Docker files have not been built or run yet.
