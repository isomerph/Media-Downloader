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
- Toolbar popup: connection status, **Download this page**, and the capture settings below.
- **Show a button on videos** (on by default): a small button over larger videos sends the page to the app; yt-dlp finds
  the media.
- **Take over browser downloads** (on by default): file downloads started in the browser are sent to the app instead.
  The browser's own download is cancelled only after the app accepted the link, so if the app is closed or says no,
  the browser carries on as usual.

### Which downloads are taken over

Set these in the toolbar popup. They are checked before anything is sent:

| Setting | Effect |
| --- | --- |
| Not from this site | The browser keeps every download from this site, its sub-sites, and downloads started from a page on it |
| Leave files smaller than N MB to the browser | Default 1 MB; 0 takes everything. A file whose size the server does not announce is taken |
| Pass my logins to the app | Off by default. Sends the browser's cookies for the download's site (and its address as referrer) so files behind a login work |

Downloads started by another extension, and anything that is not an http(s) link (blob:, data:), always stay with the browser.

**About the logins switch.** The cookies permission is optional: the browser asks you the first time you switch it on, and
the extension has no cookie access until then. The cookie goes to the app on your computer, is used for that one
download, and is never written to the queue file or history (after a restart a resumed download uses the app's own cookie
settings). Only the cookies for that download's address are sent.

## Magnet links, .torrent files and mdu:// links

**Settings → Automation → Open magnet links, .torrent files and mdu:// links with this app → Register** (Windows).
It needs no administrator rights. It adds the app to Windows' *Default apps* list and claims every type nobody has chosen
yet. Windows keeps the last choice you made for each type and a program may not overwrite it, so a type that is already
set to another program shows a cross: use **Open Default apps** and pick Media Downloader Ultra there.

Clicking a magnet link or a .torrent file while the app is open hands it to the open window (the Add torrents dialog
opens); with the app closed, the app starts and opens the same dialog.

## How it works and what it can access

```
browser extension -> native host (core/system/integration.py) -> local API (127.0.0.1) -> queue
```

The extension never sees the API token; the host reads it from the app's data folder. The host manifest only allows this
extension's id (`chrome-extension://<id>/`, pinned by the `key` in `extension/manifest.json`) or the Firefox add-on id.
Nothing is sent anywhere except to the app on your computer.

**App closed?** Turn on *Start Media Downloader in the background when the browser extension sends a link* in Settings.
The browser then starts a window-less copy that queues and downloads the link. Close that copy (Task Manager, process
`MediaDownloaderUltra.exe`) before opening the app window.

Not yet supported: store listings (load unpacked for now).

## Checking the capture rules

`node extension/rules.test.js` runs the rule checks (the test suite runs them too, so it needs Node.js).
