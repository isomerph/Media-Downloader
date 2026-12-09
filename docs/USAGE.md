# How to use

A walkthrough of everyday tasks, the command line and headless mode. Install steps are in the [README](../README.md#install).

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

## 5. When something fails

Failed cards say what went wrong and offer a one-click fix (for example *Use cookies* or *Lower quality*).
Right-click queue items for **Retry with…** and bulk actions.

## 6. Handy shortcuts and tips

| Do this | To get this |
|---|---|
| Command palette | Run any action by typing its name |
| Settings search | Jump to the tab holding an option |
| Drag links onto the window | Add them from anywhere |
| Private session | Nothing is saved to history; wipe it from the top bar |
| Export diagnostic bundle (File menu) | A redacted zip for bug reports |

## 7. Settings explained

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

---

## ⌨️ Command-line mode

```bash
# Download a single URL
python main.py --cli --url https://example.com/video --folder ./downloads

# Download URLs from a file using a profile
python main.py --cli --urls-file links.txt --profile "Podcast MP3"

# Preview without downloading
python main.py --cli --url URL --dry-run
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
| `--db-check` | Check the history and queue database, then exit |
| `--db-rebuild` | Rebuild a damaged database from its readable rows, then exit |
| `--quiet` | Reduce output |
| `--timeout SECONDS` | Stop waiting after this long |

**Exit codes:** `0` all succeeded · `1` at least one failure · `2` invalid arguments.

---


---

## Run headless with the web console or Docker

```
python src/core/system/integration.py serve --host 0.0.0.0 --allowed-host nas.lan
```

Open `http://nas.lan:8765/` and sign in with the API token (the token file path is printed at start, or set `MDU_API_TOKEN`). With Docker: edit the token in `docker-compose.yml`, then `docker compose up -d`. The server speaks plain HTTP; put it behind an HTTPS reverse proxy before exposing it to the internet. The Docker files have not been built or run yet.
