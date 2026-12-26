# Install on Linux and macOS (experimental)

Each release can include a Linux and a macOS build next to the Windows one. They are built by GitHub Actions, are
**not signed**, and are only checked by starting the packaged program in the build job. Treat them as experimental and
please report problems with your system and the app's log. If a build is missing from a release, that platform's build
failed that time; [run from source](RUN_FROM_SOURCE.md) instead.

You always need **FFmpeg and FFprobe** installed. They are not bundled.

Some sites need yt-dlp to run JavaScript to find the media link. For that, install **Deno** or **Node.js 20 or newer** (either one is enough; the app prefers Deno). The setup wizard offers one of them when neither is found.

## Linux (x86-64)

1. Download `MediaDownloaderUltra-v<version>-linux-x86_64.tar.gz` from the release and check it against `SHA256SUMS`:
   `sha256sum -c SHA256SUMS --ignore-missing`
   From 0.1.3 on the checksums are also signed by this project's release workflow (Sigstore). To check that yourself
   (needs [cosign](https://docs.sigstore.dev/cosign/installation/)), download `SHA256SUMS.sigstore.json` too:
   `cosign verify-blob SHA256SUMS --bundle SHA256SUMS.sigstore.json --certificate-identity-regexp '^https://github.com/isomerph/Media-Downloader/\.github/workflows/release\.yml@refs/tags/v' --certificate-oidc-issuer https://token.actions.githubusercontent.com`
   The app's built-in update check does the same verification for you.
2. Unpack and run:
   ```bash
   tar -xzf MediaDownloaderUltra-v<version>-linux-x86_64.tar.gz
   ./MediaDownloaderUltra/MediaDownloaderUltra          # the window
   ./MediaDownloaderUltra/mdu-cli --help                # the command line
   ```
3. Install FFmpeg: `sudo apt install ffmpeg` (Debian, Ubuntu), `sudo dnf install ffmpeg` (Fedora, with RPM Fusion),
   or `sudo pacman -S ffmpeg` (Arch).
4. If the window does not open and the message mentions `xcb`, install the missing Qt library:
   `sudo apt install libxcb-cursor0` (Debian, Ubuntu). If it complains about `libEGL`, install `libegl1` the same way.

The build is made on Ubuntu 22.04, so it needs a system at least that recent. Wayland sessions run through XWayland.
Start at sign-in (Settings) writes `~/.config/autostart/media-downloader-ultra.desktop`.

## macOS (Apple silicon)

1. Download `MediaDownloaderUltra-v<version>-macos-arm64.zip`, check it against `SHA256SUMS` (`shasum -a 256 <file>`), and unzip it.
2. Drag `MediaDownloaderUltra.app` to Applications.
3. The app is not signed or notarized, so macOS blocks the first launch. Right-click the app, choose **Open**, then
   **Open** again. If macOS still refuses, run `xattr -dr com.apple.quarantine /Applications/MediaDownloaderUltra.app`.
4. Install FFmpeg, for example with [Homebrew](https://brew.sh): `brew install ffmpeg-full`. The plain `ffmpeg` formula has no subtitle support (libass), so "burn subtitles" would fail with it.

The command-line program is inside the app: `/Applications/MediaDownloaderUltra.app/Contents/MacOS/mdu-cli --help`.
Intel Macs are not built; [run from source](RUN_FROM_SOURCE.md) there.

## What does not work yet

Default-app registration for links and files, the global hotkey, and Windows Defender scanning are Windows only (see
the Changelog). Notifications, the browser integration and start at sign-in are supported.
