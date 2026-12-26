# Features

Everything Media Downloader Ultra can do, grouped by area. For a short overview see the [README](../README.md); for step-by-step help see [USAGE.md](USAGE.md).

## 📥 Flexible downloads

- Video with audio, video only, or audio only; resolutions from 360p to 2160p where offered.
- Frame rate, video/audio codec, bitrate and container (MP4, MKV, WebM).
- Extract audio to MP3, M4A, AAC, Opus, Vorbis, FLAC or WAV.
- Subtitles: save beside the video, embed, or burn in; or download only the subtitles (or only the thumbnail) without the video.
- Embed metadata, thumbnails and chapters; save `.info.json`, descriptions and comments.
- **File-size cap:** best quality that stays under a limit.
- **One-click presets:** Podcast MP3, Music MP3 320, Phone-friendly MP4, Archive MKV and more.
- **Download profiles**, with a default profile per website.
- **Filename template builder** with a live preview, so you see the resulting name before downloading.
- **Free-space check:** warns before a batch that would not fit on the disk.
- **Plain file links** (zip, pdf, iso, exe and similar) skip the video check and download on a built-in multi-connection
  engine with resume. Use your browser cookies for links that need a login, and paste `link SHA256` on one line to
  verify the finished file.

## 📚 Playlists, channels and batches

- Detects video, playlist, channel and livestream links; browse a channel's Videos / Shorts / Live tabs.
- Select, filter, search and reverse playlist entries.
- **"New only"** selection skips entries you already downloaded.
- Import links from text files or `mdu://add?url=...` links; clean and expand short links.
- Clipboard monitoring and watch-folder support (`.txt`, `.url`, `.list`).
- **Drag links, text or files onto the window** to add them.
- Format fallbacks let you relax a request, skip an item or cancel when a format is unavailable.

## 🔁 Automation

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

## ⚡ Queue and performance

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

## 🧲 Torrents (needs `pip install libtorrent`)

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

## 🎞️ Built-in media processing

| Audio | Video |
|---|---|
| Channel remap / downmix | Resize, frame-rate, codec and bitrate |
| Sample-rate conversion | Compression presets, crop, rotate, flip |
| Volume and fade in/out | Split by time or size |
| Silence trimming | HDR→SDR tone mapping, deinterlace |
| EBU R128 loudness normalization | Hardware encoders (NVENC, QSV, AMF, VideoToolbox, VAAPI), verified before use |
| ReplayGain tags | Size-targeted two-pass encoding, frame interpolation |

## 🗂️ Organization and history

- Auto-categorize into Music, Podcasts, Tutorials or Other; optional subfolders for subtitles, thumbnails, metadata.
- Duplicate detection by video ID, filename and file hash.
- Searchable history with one-click play, duplicate cleanup, and CSV / JSON / HTML export; **Undo** after clearing.
- Storage cleanup for orphaned `.part` files and old downloads.

## 🛡️ Reliability, diagnostics and privacy

- Audio language choice, several audio tracks in one file, quality up to 8K, HDR names in the format lists.
- Proxy policy per site: direct only, proxy required (never falls back to direct), direct-then-proxy or proxy-then-direct, with per-site rules.
- Diagnostics Center for internet, DNS, proxy, cookies and extractors, with repair hints.
- One-click **redacted diagnostic bundle** for bug reports.
- Database integrity check in Diagnostics; `--db-rebuild` rescues every readable row from a damaged database.
- File verification, re-verification and reports.
- Private session mode with **Wipe this session**.

## 🖥️ Desktop experience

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
| **Deno** or **Node.js 20+** *(optional)* | JavaScript runtime for some extractors; Deno is preferred, Node.js is used when Deno is missing |

</details>
