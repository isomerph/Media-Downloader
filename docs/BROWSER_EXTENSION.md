# Browser extension

Sends links, pages and videos from Chrome, Edge, Brave or Firefox to Media Downloader Ultra on the same computer.

## Set up

1. In the app: **Settings → Automation → Set up browser integration**. This registers the native-messaging host for the
   current user (no administrator rights) and turns the Local API on.
2. Add the extension from the `extension` folder the dialog shows:
   - **Chrome / Edge / Brave:** open the extensions page, switch on *Developer mode*, choose *Load unpacked*, pick the folder.
   - **Firefox:** open `about:debugging`, *This Firefox*, *Load Temporary Add-on*, pick `manifest.json`
     (Firefox support is still in testing; temporary add-ons are removed when Firefox closes).

## What it does

- Right-click a link, a video or a page: **Download with Media Downloader**.
- Toolbar popup: connection status, **Download this page**, and two switches.
- **Show a button on videos** (on by default): a small button over larger videos sends the page to the app; yt-dlp finds
  the media.
- **Take over browser downloads** (off by default): file downloads started in the browser are sent to the app instead.
  The browser's own download is cancelled only after the app accepted the link, so if the app is closed the browser
  carries on as usual.

## How it works and what it can access

```
browser extension -> native host (core/integration.py) -> local API (127.0.0.1) -> queue
```

The extension never sees the API token; the host reads it from the app's data folder. The host manifest only allows this
extension's id (`chrome-extension://<id>/`, pinned by the `key` in `extension/manifest.json`) or the Firefox add-on id.
Nothing is sent anywhere except to the app on your computer.

**App closed?** Turn on *Start Media Downloader in the background when the browser extension sends a link* in Settings.
The browser then starts a window-less copy that queues and downloads the link. Close that copy (Task Manager, process
`MediaDownloaderUltra.exe`) before opening the app window.

Not yet supported: passing the browser's cookies for logged-in sites (use the app's cookie settings), and store
listings (load unpacked for now).
