<div align="center">
<img src="assets/ICON.ico" width="104" alt="Media Downloader Ultra icon">

# Media Downloader Ultra

**Download, organize and process online media — from one desktop app.**

Videos, audio, playlists and channels. Pick formats and quality, run a smart queue,
convert files automatically, follow channels for new uploads, and script it all from the command line.

<br>

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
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
> Windows is the primary target; Linux support is in progress.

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
  - move the file to another folder.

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
- Persistent queue and crash recovery with a recovery report.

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

- Windows 10 / 11 (primary); Linux in progress.
- Python 3.10 or newer to run from source.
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
| `--dry-run` | Print what would be queued |
| `--quiet` | Reduce output |
| `--timeout SECONDS` | Stop waiting after this long |

**Exit codes:** `0` all succeeded · `1` at least one failure · `2` invalid arguments.

---

## 🧪 Testing

```bash
python -m unittest discover -s tests -v
```

Real-FFmpeg tests run automatically when FFmpeg is installed. Pay particular attention to: queue and concurrency,
playlist selection, settings and profiles, duplicate handling and history, verification, FFmpeg processing and
cancellation, after-download rules, subscriptions, and dependency detection.

## 🗂️ Project structure

```text
Media-Downloader/
├── .github/            # Templates and workflows
├── assets/             # Icons and images
├── docs/               # Documentation
├── packaging/          # PyInstaller spec and Inno Setup script
├── src/
│   ├── core/           # Qt-free logic (6 modules, see below)
│   └── ui/             # PySide6 interface (8 modules, see below)
├── tests/              # Automated tests
├── CHANGELOG.md
├── LICENSE
├── requirements.txt
└── README.md
```

### Source layout

Each module is a few thousand lines on purpose: fewer files to open, with every section labelled by banner comments.

| Module | Holds |
| --- | --- |
| `core/base.py` | constants, settings and queue persistence, i18n, schedules, timers, subscriptions, site profiles |
| `core/utils.py` | URL, file and network helpers, yt-dlp option building, error text, command search, link routing |
| `core/media.py` | audio and video processing, probing, verification, metadata, duplicates, post-download rules, format and playlist selection |
| `core/queue_manager.py` | the download queue, job files and group tracking |
| `core/services.py` | yt-dlp worker, direct-file engine, history library, statistics, exports, diagnostics |
| `core/integration.py` | local REST API, MCP server, browser native host, CLI (kept small: browsers start it per message) |
| `ui/main.py`, `ui/main_parts.py` | the main window and its mixin (queue, clipboard, watch folder, webhooks, update checks) |
| `ui/kit.py` | theme, fonts, icons, motion, accessibility and the shared widget kit |
| `ui/lists.py` | queue and history lists and cards |
| `ui/dialogs.py` | settings-style and utility dialogs, onboarding, format dialog |
| `ui/panels.py` | options panel, playlist page, video tab, command palette |
| `ui/tools.py` | media tool dialogs, statistics, appearance, Qt bridge, job builder, API bridge |

## 🗺️ Roadmap

**Recently implemented:** audio and video processing · HDR→SDR · frame interpolation · size-targeted encoding ·
recurring schedules · headless CLI · **after-download rules** · **channel subscriptions** · filename preview ·
free-space check · command palette and settings search.

**Planned:**

- Operating-system registration for the `mdu://` URL scheme.
- Packaged installers and release automation.
- RSS / non-video feed subscriptions.
- Further accessibility and interface polish.

The full plan and progress are in [ROADMAP.md](ROADMAP.md). The local API and MCP server are documented in [docs/API.md](docs/API.md).

See the [CHANGELOG](CHANGELOG.md) for version history.

## 🤝 Contributing

Bug reports, suggestions and pull requests are welcome at
[github.com/isomerph/Media-Downloader](https://github.com/isomerph/Media-Downloader).

When reporting a bug, include: what happened, steps to reproduce, expected vs actual behaviour, error text or a
**redacted diagnostic bundle** (*File → Export diagnostic bundle*), and your OS and app version.

Before a pull request: run the relevant tests, keep changes focused, and never commit credentials, cookies,
private configuration or bundled third-party binaries.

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
