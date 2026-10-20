# Media Downloader Ultra

A powerful, feature-rich desktop media downloader built with **Python, PySide6, and Qt**. Download videos, extract audio, customize media quality, manage playlists, organize downloads, and process media through a desktop application.

**Project status:** Active development

## ✨ Features

### 📥 Downloading and media formats

- Download video with audio, video-only, or audio-only.
- Select video resolutions, including options from 360p to 2160p where available.
- Customize frame rate, video codec, audio codec, bitrate, and output container.
- Support common containers, including MP4, MKV, and WebM.
- Extract audio to formats such as MP3, M4A, AAC, Opus, Vorbis, FLAC, and WAV.
- Download subtitles and select available subtitle languages.
- Embed metadata, thumbnails, and chapters where supported.
- Use predefined download profiles or customize yt-dlp format selections.

### 📋 Playlists and batch downloads

- Detect video, playlist, channel, and livestream URLs.
- Select individual videos from playlists.
- Filter and search playlist entries before downloading.
- Import multiple URLs from text and batch files.
- Preview and clean extracted URLs before adding them to the queue.
- Expand shortened URLs and preview redirects.
- Monitor clipboard and watch folders for new download links.

### ⚡ Download queue and performance

- Monitor download progress, speed, remaining bytes, ETA, and elapsed time.
- View average and peak download speeds and connection counts.
- Pause, resume, cancel, restart, retry, and reorder downloads.
- Pause or resume all downloads and clear completed queue entries.
- Configure concurrent downloads and speed limits.
- Resume supported partial downloads and configure retry behavior.
- Track progress for playlist groups and individual downloads.

### 🔁 Duplicate detection and history

- Detect duplicate videos using video IDs, filenames, and file hashes.
- Choose whether to skip, overwrite, or download a duplicate anyway.
- Receive duplicate warnings and notifications for previously downloaded content.
- Reuse previous download settings.
- Clone or repeat previous downloads.
- Browse, search, filter, and export download history.

### 🎛️ Download profiles and customization

- Save and reuse download configuration profiles.
- Configure quality, formats, output options, and other download settings.
- Use URL allowlists and blocklists.
- Customize retry behavior and supported network options.
- Import and export configuration settings.

### 🛠️ Diagnostics and reliability

- Diagnose internet connectivity, DNS, proxy, cookie, and extractor issues.
- Check dependencies such as yt-dlp, FFmpeg, FFprobe, aria2c, and Deno.
- Generate diagnostic reports.
- Verify downloaded files and inspect verification history.
- Re-verify selected files and configure automatic verification rules.
- Export verification reports.
- Recover queued downloads using persistent application state.

### 🔔 Notifications and system tray

- Receive download-complete, download-failure, and queue-complete notifications.
- Receive relevant scheduled-download, storage, and update notifications.
- Minimize the application to the system tray.
- Access tray controls for pausing, resuming, monitoring, restoring, and exiting the application.

### 📊 Statistics and analytics

- Review download statistics and analytics.
- Inspect download activity and performance trends.
- Use historical download information to monitor application usage.

### 🖥️ Desktop application

- Graphical interface built with Python and PySide6/Qt.
- Dark, light, and system theme options.
- Queue context menus and keyboard navigation.
- Separate download, history, diagnostics, and configuration workflows where supported by the current build.

Features and supported sites may vary by version. Some options depend on the source website, available media formats, installed dependencies, and the application's configuration.

## 🧰 Technology stack

| Technology | Purpose |
|---|---|
| Python | Application logic |
| PySide6 / Qt | Desktop graphical interface |
| yt-dlp | Media extraction and downloading |
| FFmpeg | Media conversion and post-processing |
| FFprobe | Media stream and file inspection |
| aria2 | Optional external download acceleration |
| Deno | JavaScript runtime for supported yt-dlp extractors |

## 📋 Requirements

- Windows 10 or Windows 11
- A compatible Python installation for running from source
- An internet connection
- The Python packages required by the project
- External media tools required by your configuration

**External dependencies:** FFmpeg/FFprobe, aria2, and Deno may need to be installed separately, depending on the version and configuration of the application.

## 🚀 Getting started

### 1. Download the source code

Clone the repository:

```bash
git clone https://github.com/haiderikram559-lab/Media-Downloader.git
cd Media-Downloader
```

Alternatively, download the source code as a ZIP archive from GitHub.

### 2. Install Python dependencies

If the repository includes `requirements.txt`, run:

```bash
python -m pip install -r requirements.txt
```

If a requirements file is not available in your current branch, install the dependencies documented by that version of the project.

### 3. Install external tools

Install the tools needed by your configuration:

- **FFmpeg:** https://ffmpeg.org/download.html
- **Deno:** https://deno.com/runtime
- **aria2:** https://github.com/aria2/aria2/releases

Make sure the required executables can be found by the application, either through your system `PATH` or the application's configured tool locations.

### 4. Run the application

Use the entry-point file specified by your current source tree. For a flat source layout where `main.py` is in the repository root:

```bash
python main.py
```

If your checkout uses a `src/` layout, follow the entry-point instructions provided for that version.

## 🧪 Testing

Run the tests included in the repository using the project's documented test command.

For a standard Python `unittest` test suite, an example is:

```bash
python -m unittest discover -s tests -v
```

The exact command depends on the repository's current test organization.

Before submitting changes, test the affected functionality and check for regressions involving:

- Queue management and concurrent downloads
- Playlist selection and batch imports
- Persistence, settings, and download profiles
- Duplicate handling and download history
- File verification and reporting
- FFmpeg processing and cancellation
- Dependency detection and application updates

## 🗂️ Project structure

The source layout may change as the project is reorganized. A modular layout can separate application code, tests, resources, and documentation:

```text
Media-Downloader/
├── src/                 # Application source code
├── tests/               # Automated tests
├── docs/                # Documentation and screenshots
├── requirements.txt     # Python dependencies
├── README.md
├── LICENSE
└── .gitignore
```

This is an illustrative layout, not a guarantee of the exact files in every branch.

## 🗺️ Roadmap

Planned or still-being-refined areas include:

- Audio processing: volume adjustment, fade effects, sample-rate conversion, channel mapping, and loudness normalization.
- Advanced video processing: compression presets, cropping, splitting, and HDR-to-SDR conversion.
- Frame interpolation for generating intermediate frames.
- Best-quality downloads under a target file-size limit.
- Improved media inspection and advanced format information.
- Recurring schedules and channel/RSS monitoring.
- Further accessibility, interface polish, and packaging improvements.

Items already implemented may continue to receive bug fixes, compatibility updates, and regression testing.

## 🤝 Contributing

Contributions, bug reports, feature suggestions, and improvements are welcome.

When reporting a bug, include:

- A clear description of the problem
- Steps to reproduce it
- The expected and actual behavior
- Relevant error messages or sanitized diagnostic logs
- Your operating system and application version

Please remove credentials, cookies, private URLs, and other sensitive information before sharing logs.

Before submitting changes, run the relevant tests and avoid committing private configuration files, credentials, or bundled runtime binaries unless the repository explicitly requires them.

## 📄 License

The project is intended to be open-source-friendly, with contributions and forks welcome. Add the chosen license and its corresponding `LICENSE` file before describing the project as officially licensed under a particular license.

## ⚠️ Disclaimer

Media Downloader Ultra is a media downloading and management tool. Users are responsible for complying with applicable laws, copyright requirements, website terms of service, and the permissions associated with the content they download.

The project does not guarantee that every website, URL, media format, or extraction method will work indefinitely. Website changes and upstream dependency updates may affect compatibility.
