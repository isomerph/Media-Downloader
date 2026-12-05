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

[Install](#install) · [Features](docs/FEATURES.md) · [How to use](docs/USAGE.md) · [Development](docs/DEVELOPMENT.md) · [Roadmap](ROADMAP.md) · [Contributing](CONTRIBUTING.md) · [License](#license)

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

## Highlights

- **Many sites, many formats:** video, audio or both, up to 2160p, with MP4, MKV, WebM, MP3, M4A, Opus and FLAC output.
- **Playlists and channels:** pick items, follow a channel for new uploads, or paste a list of links.
- **A queue you can trust:** pause, resume, retry, schedules, speed limits and recovery after a crash.
- **Automatic processing:** convert, rename, extract or run a command when a download finishes (FFmpeg).
- **Torrents and direct files:** resumable downloads with checksums, and a built-in torrent engine.
- **Browser extension, command line and local API** for sending links and scripting.
- **Private by design:** private sessions, redacted diagnostic bundles, no accounts and no telemetry.

The complete list is in [docs/FEATURES.md](docs/FEATURES.md).

## Install

**Windows:** download the latest zip from the [Releases](../../releases) page, unzip it and run `MediaDownloaderUltra.exe`.
The portable zip keeps its settings next to the program. Check the download against `SHA256SUMS` on the release.
Builds are not code-signed yet, so Windows SmartScreen may warn the first time.

**Linux and macOS (experimental):** the Releases page also has a Linux tarball and a macOS (Apple silicon) `.app` zip. They are unsigned. On macOS, right-click the app and choose Open the first time. On Linux you may need the Qt system libraries (for example `libegl1` on Debian or Ubuntu).

**From source (Windows, macOS, Linux):**

```bash
git clone https://github.com/isomerph/Media-Downloader.git
cd Media-Downloader
uv sync
uv run python src/ui/main.py
```

You need [uv](https://docs.astral.sh/uv/) (it installs Python 3.13 and the locked packages) and FFmpeg and FFprobe on your `PATH` (or set in the app). aria2 and Deno are optional.
Where to get them: [FFmpeg](https://ffmpeg.org/download.html) · [Deno](https://deno.com/runtime) · [aria2](https://github.com/aria2/aria2/releases).

## Documentation

| | |
|---|---|
| [How to use](docs/USAGE.md) | First download, playlists, automation, command line, headless mode |
| [Features](docs/FEATURES.md) | The full feature list and technology stack |
| [Development](docs/DEVELOPMENT.md) | Tests, automated checks, project structure |
| [Local API and MCP](docs/API.md) | Control the app from scripts and other tools |
| [Browser extension](docs/BROWSER_EXTENSION.md) | Send links from your browser |
| [Roadmap](ROADMAP.md) · [Changelog](Changelog.md) | What is planned and what changed |
| [Releasing](docs/releasing.md) | How a release is made |

## Contributing

Bug reports, ideas and pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) first. Report security
problems privately as described in [SECURITY.md](SECURITY.md), not in a public issue.

## License

Licensed under the **GNU General Public License v3.0 or later**. See [`LICENSE`](LICENSE). Third-party components keep
their own licenses; review them before redistributing builds that bundle third-party software.

## Disclaimer

You are responsible for complying with applicable laws, copyright, website terms of service and the permissions
attached to the content you download. Compatibility with any particular site or format is not guaranteed.

---

<div align="center">

**Made with ☕, Python, Qt and a lot of `yt-dlp`.**

If you find the project useful, consider giving it a ⭐ on [GitHub](https://github.com/isomerph/Media-Downloader).

</div>
