<div align="center">

<img src="assets/ICON.ico" width="96" alt="Media Downloader Ultra icon" onerror="this.style.display='none'">

# Media Downloader Ultra

**A fast, friendly desktop media downloader: videos, audio, playlists, processing and automation in one app.**

Built with Python, PySide6 / Qt and yt-dlp.

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Qt](https://img.shields.io/badge/PySide6-Qt-41CD52?logo=qt&logoColor=white)
![yt-dlp](https://img.shields.io/badge/powered%20by-yt--dlp-red)
![FFmpeg](https://img.shields.io/badge/FFmpeg-processing-007808?logo=ffmpeg&logoColor=white)
![Status](https://img.shields.io/badge/status-active%20development-orange)

[Features](#-features) · [Quick start](#-quick-start) · [CLI](#-command-line-mode) · [Tests](#-testing) · [Roadmap](#-roadmap) · [Contributing](#-contributing)

</div>

---

## ✨ Features

### 📥 Download anything, your way

- Video with audio, video only or audio only, from 360p up to 2160p where the source offers it.
- Choose frame rate, video codec, audio codec, bitrate and container (MP4, MKV, WebM).
- Extract audio to MP3, M4A, AAC, Opus, Vorbis, FLAC or WAV.
- Subtitles in any available language: save beside the video, embed, or burn in.
- Embed metadata, thumbnails and chapters; save `.info.json`, descriptions and comments.
- **Size cap:** prefer the best quality that stays under a file-size limit.
- **One-click presets:** Podcast MP3, Music MP3 320, Phone-friendly MP4, Archive MKV and more.
- Save your own **download profiles**, and set a default profile per website.

### 📋 Playlists and batches

- Detects video, playlist, channel and livestream URLs; channel **Videos / Shorts / Live** tabs.
- Pick individual entries, filter and search them, reverse the order.
- Import many URLs from text files, or `mdu://add?url=...` links.
- Preview and clean extracted URLs, expand short links and preview redirects.
- Clipboard monitor and watch folder (`.txt`, `.url`, `.list`) feed new links automatically.
- Smart fallbacks: if a requested format disappears, or a filter matches nothing, you choose to relax, skip or cancel.

### ⚡ Queue and performance

- Live progress, speed, ETA, elapsed time and a "GB left" estimate for the whole queue.
- Pause, resume, cancel, retry, restart and reorder; pause or resume everything at once.
- Concurrent downloads, speed limits, **time-of-day bandwidth schedules** and **per-site limits**.
- Request pacing, retry policy, aria2c support, custom headers, Referer, IPv4/IPv6 and source address.
- Queue survives crashes and restarts, with a crash-recovery report.

### 🎬 Built-in media tools

| Audio | Video |
|---|---|
| Channel remap and downmix | Resize, fps conversion, codec and bitrate change |
| Sample-rate conversion | Compression presets, crop, rotate, flip |
| Volume, fade in / out | Split by time or size |
| Silence trim | HDR → SDR tone-mapping, deinterlace |
| EBU R128 loudness normalisation | Hardware encoders (NVENC, QSV, AMF, VideoToolbox, VAAPI), verified before use |
| ReplayGain tags | Size-targeted two-pass encoding, frame interpolation |

### 🗂️ Organisation and history

- Auto-categorise into Music, Podcasts, Tutorials or Other, with folder names you control.
- Optional subfolders for subtitles, thumbnails and metadata.
- Duplicate detection by video ID, filename and file hash; skip, overwrite or download anyway.
- Searchable history (including descriptions), one-click Play, localised dates, duplicate cleaner, and CSV / JSON / HTML export.
- Storage cleanup dialog for orphaned `.part` files and old downloads.

### 🛡️ Reliability and diagnostics

- Diagnostics Center: internet, DNS, proxy, cookies, extractors, plus yt-dlp, FFmpeg, FFprobe, aria2c, Deno and curl-cffi versions with repair hints.
- One-click **redacted diagnostic bundle** for bug reports.
- File verification, re-verification, rules and reports.
- Error banners with a fix button: open network options, re-check a link, update yt-dlp, open the page in a browser.

### 🔔 Automation and notifications

- Recurring schedules such as `22:00 weekdays`, `22:00 mon,wed,fri`.
- Pause on metered connections; sleep or shut down when the queue finishes.
- Desktop and tray notifications; optional HTTPS webhooks for completed or failed downloads.
- Private session mode with a "Wipe this session" button.

### 🖥️ Desktop experience

- Dark, light and system themes; font-size scaling; left-to-right and right-to-left layouts.
- Colour-blind-safe status glyphs and chart legends; reduced-motion and high-contrast support.
- System tray with pause, resume, status and restore.
- Statistics page with localised numbers and dates.
- Portable mode (`portable.flag`), plus Linux data-folder migration.
- Headless **command-line mode** for scripts and servers.

> Features and supported sites vary by version. Some options depend on the source website, available formats, installed tools and your configuration.

---

## 🧰 Technology

| Technology | Purpose |
|---|---|
| **Python** | Application logic |
| **PySide6 / Qt** | Graphical interface |
| **yt-dlp** | Extraction and downloading |
| **curl-cffi** | Browser impersonation for protected sites |
| **FFmpeg / FFprobe** | Conversion, processing and inspection |
| **aria2** *(optional)* | External download acceleration |
| **Deno** *(optional)* | JavaScript runtime for some extractors |

## 📋 Requirements

- Windows 10 or 11 (primary target); Linux support is in progress.
- Python 3.10 or newer to run from source.
- An internet connection.
- The packages in `requirements.txt`.
- FFmpeg and FFprobe on your `PATH` (or configured in the app); aria2 and Deno are optional.

---

## 🚀 Quick start

```bash
# 1. Get the code
git clone https://github.com/haiderikram559-lab/Media-Downloader.git
cd Media-Downloader

# 2. Install Python dependencies
python -m pip install -r requirements.txt

# 3. Run
python main.py
```

Install the external tools you need:

| Tool | Download |
|---|---|
| FFmpeg | <https://ffmpeg.org/download.html> |
| Deno | <https://deno.com/runtime> |
| aria2 | <https://github.com/aria2/aria2/releases> |

Make sure the executables are on your system `PATH`, or point the app at them in settings. If your checkout uses a `src/` layout, run the entry point documented for that version.

---

## ⌨️ Command-line mode

```bash
python main.py --cli --url https://example.com/video --folder ./downloads
python main.py --cli --urls-file links.txt --profile "Podcast MP3"
python main.py --cli --url URL --dry-run
```

| Option | Meaning |
|---|---|
| `--url URL` | Add a URL (repeatable) |
| `--urls-file FILE` | One URL per line; `#` comments allowed |
| `--folder PATH` | Output folder |
| `--profile NAME` / `--profile-id ID` | Apply a full download profile |
| `--dry-run` | Print what would be queued, download nothing |
| `--quiet` | Less output |
| `--timeout SECONDS` | Stop waiting after this long |

Exit codes: `0` all succeeded · `1` at least one failure · `2` bad arguments.

---

## 🧪 Testing

```bash
cd tests
python -m unittest discover -v
```

Real-ffmpeg tests run automatically when FFmpeg is installed. Before submitting changes, check for regressions in:

- Queue management and concurrent downloads
- Playlist selection and batch imports
- Settings, persistence and download profiles
- Duplicate handling and history
- File verification and reports
- FFmpeg processing and cancellation
- Dependency detection and updates

## 🗂️ Project structure

The layout may change as the project is reorganised; this is illustrative.

```text
Media-Downloader/
├── src/              # Application source
├── tests/            # Automated tests
├── assets/           # Icons and images
├── packaging/        # PyInstaller spec, Inno Setup script
├── docs/             # Documentation and screenshots
├── requirements.txt
├── CHANGELOG.md
├── LICENSE
└── README.md
```

---

## 🗺️ Roadmap

**Done recently** ✅ audio processing · video processing and HDR→SDR · frame interpolation · size-targeted encoding · technical format inspection · recurring schedules · headless CLI

**Next up** 🔜

- Channel and RSS monitoring
- Registering the `mdu://` scheme with the OS
- Packaged installers and release automation
- More accessibility and interface polish
- Real-file video tests in the suite

Shipped features still get bug fixes, compatibility updates and regression tests. See [CHANGELOG.md](CHANGELOG.md) for details.

## 🤝 Contributing

Bug reports, ideas and pull requests are welcome. When reporting a bug, please include:

1. A clear description of the problem
2. Steps to reproduce it
3. Expected and actual behaviour
4. Error messages or the **diagnostic bundle** (File → Export diagnostic bundle)
5. Your operating system and app version

Remove credentials, cookies and private URLs before sharing logs. Run the relevant tests first, and don't commit private configuration, credentials or bundled binaries.

## 📄 License

Add your chosen license and a matching `LICENSE` file before describing the project as released under a specific license.

## ⚠️ Disclaimer

Media Downloader Ultra is a media downloading and management tool. You are responsible for complying with applicable laws, copyright, website terms of service and the permissions attached to the content you download.

Compatibility with any website, URL, format or extraction method isn't guaranteed. Site changes and upstream dependency updates can affect it.

<div align="center">

Made with ☕ and a lot of `yt-dlp`.

</div>