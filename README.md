::: {align="center"}
`<img src="assets/ICON.ico" width="104" alt="Media Downloader Ultra icon">`{=html}

# Media Downloader Ultra

### A powerful, flexible desktop application for downloading, organizing and processing online media.

Download videos, audio, playlists and channels. Customize formats and
quality, manage queues, process media, and automate recurring tasks ---
all from one desktop application.

`<br>`{=html}

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
![PySide6](https://img.shields.io/badge/PySide6-Qt-41CD52?style=for-the-badge&logo=qt&logoColor=white)
![yt-dlp](https://img.shields.io/badge/Powered%20by-yt--dlp-red?style=for-the-badge)
![FFmpeg](https://img.shields.io/badge/Media%20Processing-FFmpeg-007808?style=for-the-badge&logo=ffmpeg&logoColor=white)
![License](https://img.shields.io/badge/License-GPL--3.0-blue?style=for-the-badge)
![Status](https://img.shields.io/badge/Status-Active%20Development-orange?style=for-the-badge)

[Features](#-features) · [Quick Start](#-quick-start) · [Command
Line](#-command-line-mode) · [Testing](#-testing) · [Roadmap](#-roadmap)
· [Contributing](#-contributing) · [License](#-license)
:::

------------------------------------------------------------------------

## ✨ Overview

**Media Downloader Ultra** is a feature-rich desktop media downloader
built with **Python**, **PySide6 / Qt**, and **yt-dlp**. It brings
downloading, format selection, media processing, queue management,
history, diagnostics and automation together in one application.

The application is designed to provide detailed control without
requiring users to construct complex command-line arguments for everyday
tasks. A headless command-line mode is also available for scripts and
automated workflows.

> **Development status:** Media Downloader Ultra is actively developed.
> Features, supported websites and packaging may change between
> versions. Windows is the primary target; Linux support is in progress.

## 🚀 Features

### 📥 Flexible downloads

-   Download video with audio, video only, or audio only.
-   Select resolutions from 360p up to 2160p when offered by the source.
-   Choose frame rate, video codec, audio codec, bitrate and output
    container (MP4, MKV, WebM).
-   Extract audio to MP3, M4A, AAC, Opus, Vorbis, FLAC or WAV.
-   Download subtitles in available languages; save alongside the video,
    embed them, or burn them in.
-   Embed metadata, thumbnails and chapters; save `.info.json`,
    descriptions and comments.
-   **File-size cap:** prefer the best available quality that stays
    within a chosen size limit.
-   **One-click presets:** Podcast MP3, Music MP3 320, Phone-friendly
    MP4, Archive MKV and more.
-   Save custom **download profiles** and assign a default profile per
    website.

### 📚 Playlists, channels and batch downloads

-   Detect video, playlist, channel and livestream URLs.
-   Browse channel **Videos / Shorts / Live** tabs.
-   Select individual playlist entries, filter and search them, and
    reverse their order.
-   Import multiple URLs from text files or `mdu://add?url=...` links.
-   Preview and clean extracted URLs, expand short links and preview
    redirects.
-   Clipboard monitoring and watch-folder support (`.txt`, `.url`,
    `.list`) can feed new links automatically.
-   Smart fallbacks let you relax a format request, skip an item or
    cancel when a requested format is unavailable or a filter matches
    nothing.

### ⚡ Queue management and performance

-   Live progress, download speed, ETA, elapsed time and a total-queue
    "GB left" estimate.
-   Pause, resume, cancel, retry, restart and reorder individual
    downloads.
-   Pause or resume the entire queue.
-   Concurrent downloads, speed limits, **time-of-day bandwidth
    schedules** and **per-site limits**.
-   Request pacing, retry policies, aria2c support, custom headers,
    Referer, IPv4/IPv6 and source-address options.
-   Persistent queue state and crash recovery with a recovery report.

### 🎞️ Built-in media processing

  -----------------------------------------------------------------------
  Audio processing                    Video processing
  ----------------------------------- -----------------------------------
  Channel remapping and downmixing    Resize, frame-rate conversion,
                                      codec and bitrate changes

  Sample-rate conversion              Compression presets, crop, rotate
                                      and flip

  Volume adjustment and fade in/out   Split by time or file size

  Silence trimming                    HDR-to-SDR tone mapping and
                                      deinterlacing

  EBU R128 loudness normalization     Hardware encoders (NVENC, QSV, AMF,
                                      VideoToolbox, VAAPI), verified
                                      before use

  ReplayGain tags                     Size-targeted two-pass encoding and
                                      frame interpolation
  -----------------------------------------------------------------------

### 🗂️ Organization and history

-   Automatically categorize downloads into Music, Podcasts, Tutorials
    or Other, with configurable folder names.
-   Optional subfolders for subtitles, thumbnails and metadata.
-   Duplicate detection by video ID, filename and file hash, with skip,
    overwrite or download-anyway options.
-   Searchable download history, including descriptions.
-   One-click playback, localized dates, duplicate cleanup, and CSV /
    JSON / HTML export.
-   Storage cleanup for orphaned `.part` files and old downloads.

### 🛡️ Reliability, diagnostics and privacy

-   Diagnostics Center for internet, DNS, proxy, cookies and extractors.
-   Inspect versions and availability of yt-dlp, FFmpeg, FFprobe,
    aria2c, Deno and curl-cffi, with repair hints.
-   Export a one-click **redacted diagnostic bundle** for bug reports.
-   File verification, re-verification, rules and reports.
-   Actionable error banners with shortcuts to network options, link
    checks, yt-dlp updates and browser pages.
-   Private session mode with a **Wipe this session** action.

### 🔔 Automation and notifications

-   Recurring schedules such as `22:00 weekdays` or `22:00 mon,wed,fri`.
-   Pause downloads on metered connections.
-   Sleep or shut down when the queue finishes.
-   Desktop and system-tray notifications.
-   Optional HTTPS webhooks for completed or failed downloads.

### 🖥️ Desktop experience

-   Dark, light and system themes.
-   Font-size scaling and left-to-right / right-to-left layouts.
-   Colour-blind-safe status glyphs and chart legends.
-   Reduced-motion and high-contrast support.
-   System tray controls for pause, resume, status and restore.
-   Statistics page with localized numbers and dates.
-   Portable mode (`portable.flag`) and Linux data-folder migration.
-   Headless **command-line mode** for scripts and servers.

```{=html}
<details>
```
```{=html}
<summary>
```
`<strong>`{=html}Technology stack`</strong>`{=html}
```{=html}
</summary>
```
  Technology               Role
  ------------------------ -----------------------------------------------------
  **Python**               Application logic
  **PySide6 / Qt**         Desktop graphical interface
  **yt-dlp**               Media extraction and downloading
  **curl-cffi**            Browser impersonation for supported protected sites
  **FFmpeg / FFprobe**     Media conversion, processing and inspection
  **aria2** *(optional)*   External download acceleration
  **Deno** *(optional)*    JavaScript runtime for some extractors

```{=html}
</details>
```

------------------------------------------------------------------------

## 🧰 Requirements

-   Windows 10 or 11 (primary target); Linux support is in progress.
-   Python 3.10 or newer to run from source.
-   An internet connection.
-   Python packages listed in `requirements.txt`.
-   FFmpeg and FFprobe available on your `PATH` or configured in the
    application.
-   aria2 and Deno are optional, but may be useful for particular
    workflows.

## 🚀 Quick Start

### 1. Clone the repository

``` bash
git clone https://github.com/haiderikram559-lab/Media-Downloader.git
cd Media-Downloader
```

### 2. Install Python dependencies

``` bash
python -m pip install -r requirements.txt
```

### 3. Run the application

``` bash
python main.py
```

> **Note:** If your checkout uses a `src/` layout, use the entry point
> documented for that version of the project.

### External tools

Install any external tools you need and make sure their executables are
on your system `PATH`, or configure their locations in the application.

  Tool               Download
  ------------------ -----------------------------------------------------------
  FFmpeg / FFprobe   [ffmpeg.org](https://ffmpeg.org/download.html)
  Deno               [deno.com/runtime](https://deno.com/runtime)
  aria2              [aria2 releases](https://github.com/aria2/aria2/releases)

------------------------------------------------------------------------

## ⌨️ Command-Line Mode

Media Downloader Ultra also provides a headless CLI for scripts and
automated workflows.

``` bash
# Download a single URL
python main.py --cli --url https://example.com/video --folder ./downloads

# Download URLs from a text file using a profile
python main.py --cli --urls-file links.txt --profile "Podcast MP3"

# Preview the queue without downloading
python main.py --cli --url URL --dry-run
```

  Option                                 Description
  -------------------------------------- -------------------------------------------------
  `--url URL`                            Add a URL (repeatable)
  `--urls-file FILE`                     Read one URL per line; `#` comments are allowed
  `--folder PATH`                        Output folder
  `--profile NAME` / `--profile-id ID`   Apply a download profile
  `--dry-run`                            Print what would be queued without downloading
  `--quiet`                              Reduce output
  `--timeout SECONDS`                    Stop waiting after the specified duration

**Exit codes:** `0` = all succeeded · `1` = at least one failure · `2` =
invalid arguments.

------------------------------------------------------------------------

## 🧪 Testing

Run the test suite from the repository root:

``` bash
python -m unittest discover -s tests -v
```

Real-FFmpeg tests run automatically when FFmpeg is installed. Before
submitting changes, pay particular attention to regressions in:

-   Queue management and concurrent downloads.
-   Playlist selection and batch imports.
-   Settings, persistence and download profiles.
-   Duplicate handling and download history.
-   File verification and reports.
-   FFmpeg processing and cancellation.
-   Dependency detection and updates.

------------------------------------------------------------------------

## 🗂️ Project Structure

The repository layout may evolve as development continues. The following
is an illustrative overview:

``` text
Media-Downloader/
├── .github/            # GitHub templates and workflows
├── assets/             # Icons and images
├── docs/               # Project documentation
├── packaging/          # Packaging configuration and installer scripts
├── src/                # Application source code
├── tests/              # Automated tests
├── CHANGELOG.md        # Version history
├── LICENSE             # GNU GPL v3.0 license
├── requirements.txt    # Python dependencies
└── README.md
```

------------------------------------------------------------------------

## 🗺️ Roadmap

### Recently implemented

-   Audio and video processing.
-   HDR-to-SDR conversion.
-   Frame interpolation.
-   Size-targeted encoding.
-   Technical format inspection.
-   Recurring download schedules.
-   Headless CLI mode.

### Planned

-   Channel and RSS monitoring.
-   Operating-system registration for the `mdu://` URL scheme.
-   Packaged installers and release automation.
-   Further accessibility and interface improvements.
-   Real-file video tests in the test suite.

Existing features will continue to receive bug fixes, compatibility
updates and regression tests. See the [CHANGELOG](CHANGELOG.md) for
version history.

------------------------------------------------------------------------

## 🤝 Contributing

Contributions, bug reports, suggestions and pull requests are welcome.

When reporting a bug, please include:

1.  A clear description of the problem.
2.  Steps to reproduce it.
3.  Expected and actual behaviour.
4.  Relevant error messages or a **redacted diagnostic bundle**
    (`File → Export diagnostic bundle`).
5.  Your operating system and application version.

Before submitting a pull request:

-   Run the relevant tests.
-   Keep changes focused and describe their purpose.
-   Do not commit credentials, cookies, private configuration or locally
    bundled third-party binaries.
-   Remove credentials, cookies and private URLs before sharing logs or
    diagnostic information.

For substantial changes, consider opening an issue first to discuss the
proposed approach.

------------------------------------------------------------------------

## 📄 License

Media Downloader Ultra is licensed under the **GNU General Public
License v3.0 or later (GPL-3.0-or-later)**.

You may use, study, modify and redistribute this software under the
terms of the GNU GPL v3.0 or any later version published by the Free
Software Foundation.

A copy of the license should be included in the [`LICENSE`](LICENSE)
file. See the [GNU GPL v3.0 license
text](https://www.gnu.org/licenses/gpl-3.0.html) for the complete terms.

**Third-party components:** This project uses third-party libraries and
tools that are distributed under their own licenses. Those licenses and
notices continue to apply to the respective components. Review the
relevant upstream license terms before redistributing builds that bundle
third-party software.

------------------------------------------------------------------------

## ⚠️ Disclaimer

Media Downloader Ultra is a media downloading and management tool. You
are responsible for complying with applicable laws, copyright, website
terms of service and the permissions attached to the content you
download.

Compatibility with any particular website, URL, format or extraction
method is not guaranteed. Website changes and upstream dependency
updates may affect functionality.

------------------------------------------------------------------------

::: {align="center"}
**Made with ☕, Python, Qt and a lot of `yt-dlp`.**

If you find the project useful, consider giving it a ⭐ on GitHub.
:::
