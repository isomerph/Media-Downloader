# Run from source

A complete walk-through for running Media Downloader Ultra straight from its source code on **Windows, macOS or
Linux**: what to install, how to clone, how the dependencies are set up with [uv](https://docs.astral.sh/uv/), how to
start the app and how to fix the usual problems. No Python knowledge is needed.

> **Short version**
> ```bash
> git clone https://github.com/isomerph/Media-Downloader.git
> cd Media-Downloader
> uv sync --python 3.13
> uv run python src/ui/main.py
> ```
> You need **git**, **uv** and **FFmpeg** first. The steps below show how.

---

## 1. What you need

| Tool | Why | Required |
|---|---|---|
| **git** | to download the source | yes (or download the ZIP from GitHub) |
| **uv** | installs the right Python and every locked package into a private `.venv` | yes |
| **FFmpeg and FFprobe** | merging, converting, verifying and the media tools | yes |
| aria2 | optional external download engine | no |
| Deno or Node.js 20+ | optional, needed by yt-dlp for some sites (one of them is enough) | no |
| Node.js | only to run the full test suite | developers only |

You do **not** need to install Python yourself: uv downloads it. Python **3.12 or 3.13** works; use **3.13**. Python 3.14
is not supported yet because the torrent library (libtorrent) has no wheel for it.

## 2. Install the tools

### Windows (PowerShell)

```powershell
winget install --id Git.Git -e
winget install --id astral-sh.uv -e
winget install --id Gyan.FFmpeg -e
```

Close and reopen PowerShell afterwards so the new programs are on your `PATH`. Check with `git --version`,
`uv --version` and `ffmpeg -version`.

### macOS

```bash
xcode-select --install                 # git, if you do not have it
brew install uv ffmpeg-full            # the plain "ffmpeg" formula has no subtitle (libass) support
```

No Homebrew? Install uv with `curl -LsSf https://astral.sh/uv/install.sh | sh` and get FFmpeg from
[ffmpeg.org](https://ffmpeg.org/download.html).

### Linux

```bash
# Debian / Ubuntu
sudo apt install git ffmpeg libegl1 libgl1 libxkbcommon0 libdbus-1-3 libfontconfig1 libglib2.0-0 libxcb-cursor0
curl -LsSf https://astral.sh/uv/install.sh | sh
```

On Fedora use `sudo dnf install git ffmpeg` (FFmpeg needs RPM Fusion) and on Arch `sudo pacman -S git ffmpeg uv`. The
extra `lib…` packages are the system libraries Qt needs to open a window; the error message names a missing one.

## 3. Get the code

```bash
git clone https://github.com/isomerph/Media-Downloader.git
cd Media-Downloader
```

Without git: on the GitHub page choose **Code → Download ZIP**, unzip it and open a terminal in that folder.

Branches: `main` is the latest release, `unstable` is where work in progress lands. Use `git switch unstable` to try
the newest changes.

## 4. Install the dependencies

```bash
uv sync --python 3.13
```

This creates a `.venv` folder inside the project, installs Python 3.13 if it is missing, and installs the exact
package versions from `uv.lock` (Qt, yt-dlp, libtorrent and the rest). It also installs the build and test tools.
Nothing is installed system-wide, so removing the folder removes everything. The first run downloads a few hundred
megabytes (Qt is large).

To skip the build and test tools: `uv sync --python 3.13 --no-dev`.

## 5. Start the app

```bash
uv run python src/ui/main.py
```

`uv run` always uses the project's `.venv`, so you never need to "activate" anything. If you prefer to activate it
yourself: `source .venv/bin/activate` (macOS, Linux) or `.venv\Scripts\Activate.ps1` (Windows), then
`python src/ui/main.py`.

If FFmpeg is not on your `PATH`, the app can still find it in a `bin/` folder in the project, or you can set its
location in **Settings → Dependencies**.

## 6. The command line and the server

The same source also runs without a window:

```bash
uv run python src/ui/main.py --help                       # command line options
uv run python src/ui/main.py --url "https://…" --dry-run  # try a link without downloading
uv run python src/core/system/integration.py --help       # the local API, MCP server and "serve"
```

The headless server (web console and API, no Qt) needs only a small set of packages:

```bash
uv sync --python 3.13 --no-default-groups --only-group server
MDU_API_TOKEN="a-long-random-token-16-chars-or-more" uv run python src/core/system/integration.py serve
```

Run it as a service: [SYSTEMD.md](SYSTEMD.md) (Linux) or `docker-compose.yml` (Docker).

## 7. Update

```bash
git pull
uv sync --python 3.13
```

## 8. Run the tests

```bash
uv run python tests/run_suite.py          # everything, one process per test file (what CI runs)
```

More in [DEVELOPMENT.md](DEVELOPMENT.md).

## 9. Troubleshooting

| Problem | Fix |
|---|---|
| `uv: command not found` | Reopen the terminal. If it persists, add uv's folder to `PATH` (the installer prints it). |
| `No solution found … libtorrent` or a Python 3.14 error | Use `uv sync --python 3.13`. |
| `ffmpeg` / `ffprobe` not found in the app | Install FFmpeg (section 2) and restart the app, or set the path in Settings → Dependencies. |
| Linux: `Could not load the Qt platform plugin "xcb"` | `sudo apt install libxcb-cursor0` (see section 2 for the full list). |
| Linux: `libEGL.so.1` not found | `sudo apt install libegl1`. |
| Linux, Wayland: the window looks wrong | Start with `QT_QPA_PLATFORM=xcb uv run python src/ui/main.py`. |
| macOS: subtitles cannot be burned in | Install `ffmpeg-full` instead of `ffmpeg`. |
| Windows: PowerShell refuses to run `Activate.ps1` | You do not need it; use `uv run …`. |
| A stale or broken environment | Delete the `.venv` folder and run `uv sync --python 3.13` again. |

Still stuck? Open an issue and attach **File → Export diagnostic bundle**; it redacts private data.

## Settings and data

From source, settings and history live in your user profile (the same place as the installed app), not in the project
folder. Delete that folder for a fresh start. The portable Windows zip keeps its data next to the program instead.
