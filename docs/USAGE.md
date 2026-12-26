# How to use

A walkthrough of everyday tasks, the command line and headless mode. Install steps are in the [README](../README.md#-install); running from a clone is in [RUN_FROM_SOURCE.md](RUN_FROM_SOURCE.md).

## 1. Your first download

1. Open the **Download** page and paste one or more links (or drag them onto the window).
2. Wait for each link card to show its title and options.
3. Pick a **preset** or profile (for example *Music MP3 320*), or choose format and quality yourself.
4. Press **Download**. Progress appears on the **Queue** page.

## 2. Playlists and channels

Paste a playlist or channel link and a picker opens. Tick the entries you want, search, reverse the order, or use
**New only** to skip anything already downloaded. A free-space check runs before big batches.

## 3. Convert files automatically

**Settings → Automation → After-download rules…** → add a rule, for example *"audio from youtube.com → convert to
MP3"* or *"video larger than 500 MB → move to D:\Archive"*. Rules run top to bottom after each download.

## 4. Follow a channel

**Settings → Automation → Subscriptions…** (or press the command palette and type *subscriptions*):

1. **Add**, paste the channel or playlist link (a link on your clipboard is filled in for you).
2. Choose how often to check, keyword / length filters, and the mode:
   - **Tell me** — a notification with a *Review* button that puts the new links in the Download page.
   - **Add to the queue automatically** — only when the link box is empty; otherwise you are told instead.
3. **Check now** to try it. The first check records existing videos so nothing old is downloaded.

## 5. Working with the queue

- **Reorder:** drag a *waiting* card up or down (cards that are already downloading or finished stay put), or use
  right-click → **Move up / down / to top / to bottom**.
- **Select:** click a card to see its details; click it again, or the empty space beside the cards, to clear the selection.
- **Speed graph:** the **Speed graph** button next to Cards / Table shows or hides the combined download speed.
- **Open or find a finished file:** right-click → **Open file** or **Show in folder** (the same two actions as the
  notification when a download finishes). History uses the same names.
- **Checking finished files:** after a download the app can decode the file to make sure it is complete. Only one file
  is checked at a time, so a large batch shows *Verifying* for a while; the tray tooltip says how many are being
  checked. The check, and which files it covers, can be changed in the options (Files → automatic verification).

## 6. When something fails

Failed cards say what went wrong and offer a one-click fix (for example *Use cookies* or *Lower quality*).
Right-click queue items for **Retry with…** and bulk actions.

**Automatic retries.** Only network, proxy, HTTP and rate-limit failures are retried, each under its own toggle in Settings. Errors that will not change on a second try (not found, private or removed video, login required, disk full, verification failed) are never retried automatically; use **Retry** to try again by hand. The delay is the fixed number of seconds you set, or your per-attempt schedule if you entered one.

## 7. Handy shortcuts and tips

| Do this | To get this |
|---|---|
| Command palette | Run any action by typing its name |
| Settings search | Jump to the tab holding an option |
| Drag links onto the window | Add them from anywhere |
| Private session | Nothing is saved to history; wipe it from the top bar |
| Export diagnostic bundle (File menu) | A redacted zip for bug reports |

## 8. Settings explained

### Send finished files to the cloud
Settings > Automation can send each finished download to a cloud service through [rclone](https://rclone.org). Install
rclone (the button in that group does it with winget), run `rclone config` once in a terminal to sign in to your service,
then pick the destination here, for example `mydrive:Downloads`. **Keep my copy** uploads a copy; **Move** deletes your
local file after rclone has uploaded it. The app never sees your cloud password, private downloads are never uploaded,
and the destination is never exported or imported with settings. Failures are shown as a notification and in the log.

### Parallel downloads
How many downloads run at the same time (Queue page, **Queue settings**). More is faster until your connection or the
websites push back. Two to four is a good start.

### Site limit
The most downloads from one website at once. Many sites slow you down or block you when you open too many connections;
lower this if that happens.

### Speed limit
Caps the total download speed so video calls and browsing keep working. Choose *Custom* for values like `500K` or `1.5M`.

### Request pacing
Settings > Downloads > Network. A short pause between requests to the same site (minimum, and an optional maximum for
random variation). Use it when a site says you are making too many requests.

### Proxy rotation
Put several proxies in the proxy box, one per line. Each download uses the next one in turn, and a proxy that keeps
failing is skipped for a while.

### Audio language and several audio tracks
Advanced options > Audio > **Audio language**: type a language code such as `en` to pick that audio when a video offers
several. Type several (`en, de`) to keep one track per language in the same file; each track is tagged with its language
so a player can list them. If the video does not list the language, it downloads with its normal audio. This applies to
the quality list and Audio only downloads, not to the quality presets or a custom format selector. Quality goes up to
8K (4320p) where the site offers it. HDR names (HDR10, HDR10+, HLG, Dolby Vision) are what the site reports about a
stream, not a check of the saved file.

### Proxy policy and per-site rules
Advanced options > Network > **Proxy policy** says what a download does with the proxy: *Automatic* (a proxy you set is
required; none means direct, as before), *Direct only*, *Proxy required*, *Direct first, then proxy* or *Proxy first,
then direct*. **Proxy rules per site** override it for chosen sites, one per line:

    example.com = required
    video.example.org = prefer_proxy via http://p1:8080, socks5://p2:1080
    lan.local = direct

The most specific site wins and a rule covers subdomains. *Proxy required* never connects directly: not when the proxy
is down, not on a retry, not on resume; with no proxy to use the download refuses to start. The route chosen and why
appear in the item's timeline. Rules are not exported with settings because they can hold proxy passwords. Torrents
use their own proxy setting.

### Connections per file
Settings > Downloads > Advanced. With aria2c turned on, a file is fetched in pieces over several connections. More can
be faster, but many servers limit connections per person, and too many gets you slowed down or blocked. Start with
the default. **Fragment downloads** does the same for streamed videos (HLS or DASH): how many pieces are fetched at once.

### SponsorBlock
Skips parts of a video that the community has marked (sponsor reads, intros, outros, self-promotion). Pick which kinds
to skip in the list beside the box. It needs the video to be on a site SponsorBlock knows.

### Cookies and sign-in
Some videos need an account (private, members-only, age-restricted). Save a cookie profile (**Manage...**) from a
browser where you are signed in and choose it here; the downloader then acts as that browser. Cookies stay on your
computer.

### File names
**Filename format** (Download page → Advanced options → **Files**) chooses how files are named. *Custom* takes a yt-dlp
output template, for example `%(uploader)s - %(title)s.%(ext)s`. Characters that are not allowed in file names are
replaced for you, paths that try to leave the folder are neutralised, and Windows device names such as `CON` or `NUL`
get an underscore. The box is greyed out unless *Custom* is chosen; it then shows the preset's template and keeps your
own text for the next time you pick *Custom*.

### Retries and timeouts
**Retries** is how many times a failed download is attempted again. **Stall timeout** is how long a download may make no
progress before it is treated as stalled and retried. The *Retry on* boxes choose which kinds of failure are retried.

### Virus scan
Optionally runs a scanner on each finished file. Pick what happens if the scanner is missing, and whether a flagged file
is deleted.

### Free space and duplicates
**Minimum free space** pauses or stops downloads when the drive is nearly full. **Duplicates** chooses between skipping,
renaming and replacing when a file with the same name already exists.

### Network options
**Force IP version** limits downloads to IPv4 or IPv6, and **User agent** changes the browser name sent to sites. Both are
best left alone unless a site or network needs them.

### Advanced download options
The **Advanced options** window has one tab per area: **Format**, **Audio**, **Subtitles**, **Metadata**, **Files**,
**Authentication**, **Network**, **Extras**, **Processing** and **Developer**. **Apply to all tabs** (on the Format tab) re-applies the preferred quality to every link tab.

**Subtitles or thumbnail only:** on the Metadata tab, **What to download** can be set to *Subtitles only* or *Thumbnail only*. The video is not fetched; the subtitles (languages and format from the Subtitles tab, automatic captions as set there) or the cover image are saved with the usual file name, for one link or a playlist. If nothing is found, the item fails with a reason rather than showing Done.

---

## ⌨️ Command-line mode

```bash
# Download a single URL
uv run python src/ui/main.py --cli --url https://example.com/video --folder ./downloads

# Download URLs from a file using a profile
uv run python src/ui/main.py --cli --urls-file links.txt --profile "Podcast MP3"

# Preview without downloading
uv run python src/ui/main.py --cli --url URL --dry-run
```

| Option | Description |
|---|---|
| `--url URL` | Add a URL (repeatable) |
| `--urls-file FILE` | One URL per line; `#` comments allowed |
| `--folder PATH` | Output folder |
| `--profile NAME` / `--profile-id ID` | Apply a download profile |
| `--queue NAME` | Join a named queue (its limit, pause switch and time window apply) |
| `--sha256 HASH` | Expected SHA-256 of a single file link; the download fails on a mismatch |
| `--dry-run` | Print what would be queued |
| `--doctor` | Check the setup (Python, yt-dlp, ffmpeg, aria2c, database, settings, download folder) and exit; `0` when every required check passes. Add `--json` for machine-readable output |
| `--db-check` | Check the history and queue database, then exit |
| `--db-rebuild` | Rebuild a damaged database from its readable rows, then exit |
| `--quiet` | Reduce output |
| `--timeout SECONDS` | Stop waiting after this long |

**Exit codes:** `0` all succeeded · `1` at least one failure · `2` invalid arguments.

---


---


### Controlling a running app from a script (`--ctl`)

`--cli` downloads on its own and exits. `--ctl` instead talks to an app or server that is already running (Local API on),
so a script can queue links, wait for them and read the result. Every command prints **one JSON document** on stdout and
nothing else there (warnings go to stderr):

```bash
uv run python src/ui/main.py --ctl add https://example.com/a.mp4 --folder ./downloads --wait --timeout 600
uv run python src/ui/main.py --ctl wait ID1 ID2 --timeout 120
uv run python src/ui/main.py --ctl status
```

```json
{"schema": 1, "ok": true,  "command": "add", "result": {"ids": ["a1b2"], "items": [], "rejected": [], "wait": {}}}
{"schema": 1, "ok": false, "command": "get", "error": {"code": "not_found", "message": "API returned 404: ..."}}
```

- Commands: `status`, `list [--status S]`, `get ID`, `explain ID`, `activity ID`, `add URL... [--folder F] [--allow-duplicates] [--wait --timeout N]`, `wait ID... [--timeout N]`, `pause|resume|cancel|retry|remove ID`, `queue pause|resume|cancel|retry-failed`, `history [--query Q] [--limit N]`, `stats`, `show-window`, `projects`, `project ID [--kind K] [--limit N]`, `project-run ID`.
- **Operation IDs** are the download IDs that `add` returns in `result.ids`; pass them to `get`, `wait` and the others. Links the app refused are listed in `result.rejected`.
- `wait` and `add --wait` return when every download is Done, Failed or Canceled, or when the time limit (at most 300 seconds) passes; then each item has `timed_out`.
- **Exit status:** 0 success; 1 a download failed or was canceled, or the app refused the request; 2 wrong arguments; 3 timed out while waiting; 4 the app is not reachable or the token was rejected.
- **Error codes:** `usage`, `unreachable`, `unauthorized`, `not_found`, `rate_limited`, `bad_request`, `server_error`.
- Connection: `MDU_API_TOKEN` (or the token file of the app), `MDU_API_URL` or `MDU_API_PORT` (default 8765).
- The schema number changes only when an existing field changes meaning or is removed; new fields can appear.

## Run headless with the web console or Docker

```
uv run python src/core/system/integration.py serve --host 0.0.0.0 --allowed-host nas.lan
```

Open `http://nas.lan:8765/` and sign in with the API token (the token file path is printed at start, or set `MDU_API_TOKEN`). With Docker: set `MDU_API_TOKEN` in `docker-compose.yml` to a long random value (for example `openssl rand -hex 24`; leave it empty to let the server make one in `/config`; sample placeholders such as "change-me" are refused and short or guessable tokens print a warning), then `docker compose up -d`. The server speaks plain HTTP; put it behind an HTTPS reverse proxy before exposing it to the internet. The Docker image is built from the locked `server` dependency group and smoke-tested by CI on every change to it. For a service at boot see [SYSTEMD.md](SYSTEMD.md).
