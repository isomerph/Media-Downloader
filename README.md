# Media Downloader Ultra

A powerful, feature-rich desktop media downloader built with Python and PySide6. Download videos, extract audio, customize media quality, manage download queues, and organize your media from one desktop application.

> **Project status:** Active development

## ✨ Features

- **Flexible downloads** — Download video, video-only, or audio-only.
- **Quality controls** — Choose resolution, frame rate, video codec, audio codec, bitrate, and output format.
- **Audio extraction** — Extract audio in supported formats such as MP3, M4A, FLAC, WAV, and Opus.
- **Playlist support** — Detect playlists and channels and select which videos to download.
- **Subtitle support** — Select available subtitles and languages.
- **Download queue** — Track progress, speed, remaining time, and queued downloads.
- **Download management** — Pause, resume, retry, and manage downloads.
- **Duplicate detection** — Identify previously downloaded videos and choose how duplicates should be handled.
- **Download profiles** — Reuse presets for common download tasks.
- **URL tools** — Clean, normalize, validate, and process multiple URLs.
- **Media processing** — Embed metadata, thumbnails, and chapters where supported.
- **Modern desktop interface** — A graphical interface built with Python and PySide6.

Features and supported sites may vary by version.

## 🖥️ Technology Stack

- Python
- PySide6 / Qt
- yt-dlp
- FFmpeg
- aria2
- Deno

## 📋 Requirements

- Windows 10 or Windows 11
- A compatible Python installation
- Internet connection
- Required Python packages and external media tools

FFmpeg, aria2, and Deno may need to be installed separately, depending on your application configuration.

## 🚀 Getting Started

### 1. Download the source code

Clone the repository:

```bash
git clone https://github.com/haiderikram559-lab/Media-Downloader.git
cd Media-Downloader
```

Alternatively, download the source as a ZIP file from GitHub.

### 2. Install dependencies

Install the Python dependencies required by the project. Once a `requirements.txt` file is provided, run:

```bash
python -m pip install -r requirements.txt
```

### 3. Install external tools

Download the required tools from their official websites:

- [FFmpeg](https://ffmpeg.org/download.html)
- [Deno](https://deno.com/runtime)
- [aria2](https://github.com/aria2/aria2/releases)

Follow the application's setup instructions to make these tools available to the downloader.

### 4. Run the application

From the project directory, run:

```bash
python main.py
```

## 📸 Screenshots

Screenshots of the application will be added here.

<!-- Add screenshots by placing image files in a docs/screenshots/ directory. -->

## 🛠️ Development

Contributions, bug reports, and suggestions are welcome.

Before submitting changes, please test the affected features and ensure that no credentials, cookies, private configuration files, or bundled runtime binaries are committed.

## 📄 License

A license has not yet been specified. See this repository for future licensing information.

## ⚠️ Disclaimer

This project is intended for legitimate downloading and personal media management. Users are responsible for complying with the applicable laws, website terms, and copyright requirements when downloading content.
