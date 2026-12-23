<div align="center">
<img src="assets/ICON.ico" width="104" alt="Media Downloader Ultra icon">

# Media Downloader Ultra

**Download, organize and process online media — from one desktop app.**

Videos, audio, playlists and channels. Pick formats and quality, run a smart queue,
convert files automatically, follow channels for new uploads, and script it all from the command line.

<br>

![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
![PySide6](https://img.shields.io/badge/PySide6-Qt-41CD52?style=for-the-badge&logo=qt&logoColor=white)
![yt-dlp](https://img.shields.io/badge/Powered%20by-yt--dlp-red?style=for-the-badge)
![FFmpeg](https://img.shields.io/badge/Media%20Processing-FFmpeg-007808?style=for-the-badge&logo=ffmpeg&logoColor=white)
![License](https://img.shields.io/badge/License-GPL--3.0-blue?style=for-the-badge)
![Status](https://img.shields.io/badge/Status-Active%20Development-orange?style=for-the-badge)

[Install](#-install) · [Run from source](docs/RUN_FROM_SOURCE.md) · [Features](docs/FEATURES.md) · [How to use](docs/USAGE.md) · [Development](docs/DEVELOPMENT.md) · [Roadmap](ROADMAP.md) · [Contributing](CONTRIBUTING.md) · [License](#license)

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

## 🚀 Install

Pick the way that suits you. Every release lists a `SHA256SUMS` file; from 0.1.3 on it is also signed
(`SHA256SUMS.sigstore.json`), and the app's own updater checks that signature before it installs an update.

| | Platform | How |
|---|---|---|
| 🪟 **Windows** (main target) | Windows 10 / 11 | Download the zip from [Releases](../../releases), unzip it and run `MediaDownloaderUltra.exe`. The portable zip keeps its settings next to the program. Builds are not code-signed yet, so SmartScreen may warn the first time. |
| 🐧 **Linux** (experimental) | x86-64 | Download the `.tar.gz`, unpack it, run `./MediaDownloaderUltra/MediaDownloaderUltra`. Needs FFmpeg. [Details](docs/INSTALL.md) |
| 🍎 **macOS** (experimental) | Apple silicon | Download the `.app` zip, drag it to Applications, right-click → Open the first time. Needs FFmpeg. [Details](docs/INSTALL.md) |
| 🧑‍💻 **From source** | Windows, macOS, Linux | See below, or the [full guide](docs/RUN_FROM_SOURCE.md). |
| 🐳 **Server** | Docker, systemd | A headless server with a web console: [`docker-compose.yml`](docker-compose.yml), [SYSTEMD.md](docs/SYSTEMD.md). |

### Run from source in four commands

```bash
git clone https://github.com/isomerph/Media-Downloader.git
cd Media-Downloader
uv sync --python 3.13          # a private .venv with Python and every locked package
uv run python src/ui/main.py   # start the app
```

You need **[git](https://git-scm.com/downloads)**, **[uv](https://docs.astral.sh/uv/getting-started/installation/)**
and **[FFmpeg](https://ffmpeg.org/download.html) with FFprobe** on your `PATH`. You do not need to install Python: uv
fetches it. aria2 and Deno are optional.

Installing those three tools, Linux system libraries, running the command line and the server, updating and
troubleshooting are all in **[docs/RUN_FROM_SOURCE.md](docs/RUN_FROM_SOURCE.md)**.

## Documentation

| | |
|---|---|
| [Run from source](docs/RUN_FROM_SOURCE.md) | Clone, install uv and the dependencies, start the app, troubleshooting |
| [Install a release](docs/INSTALL.md) | Linux and macOS builds, checksums and signatures |
| [How to use](docs/USAGE.md) | First download, playlists, automation, command line, headless mode |
| [Features](docs/FEATURES.md) | The full feature list and technology stack |
| [Development](docs/DEVELOPMENT.md) | Tests, automated checks, project structure |
| [Troubleshooting](docs/TROUBLESHOOTING.md) · [Dependencies](docs/DEPENDENCIES.md) | Common problems and what to report; how libraries are pinned, updated and approved |
| [Local API and MCP](docs/API.md) | Control the app from scripts and other tools |
| [Browser extension](docs/BROWSER_EXTENSION.md) | Send links from your browser |
| [Roadmap](ROADMAP.md) · [Changelog](Changelog.md) | What is planned and what changed |
| [Server (systemd)](docs/SYSTEMD.md) | Run the headless server at boot |
| [Security](SECURITY.md) · [Threat model](docs/THREAT_MODEL.md) | Reporting problems and what the app defends against |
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
