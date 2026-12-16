# Store listing: Media Downloader Ultra extension

Text and answers to paste into the Chrome Web Store, Microsoft Edge Add-ons and Firefox Add-ons (AMO) forms.
Submitting needs the owner's developer accounts; nothing here has been submitted yet.

## Short description (132 characters or fewer)

Send links, pages and videos to Media Downloader Ultra on this computer.

## Long description

Media Downloader Ultra is a download manager for Windows. This extension sends the link you choose (a link, a video,
or the current page) to the app already installed on your computer. It does nothing on its own: without the app it
only shows a notice.

- Right-click a link, a video or a page and pick the Media Downloader entry.
- An optional button on video players.
- "Choose links on this page": lists the magnet, .torrent and media links on the page so you pick which to send.
- Optional: take over the browser's own downloads. Off by default. The browser's download is only cancelled after the
  app has accepted the link, so if the app is closed the browser carries on as normal.

Everything stays on your computer. The extension talks to the app through a native-messaging host on the same machine;
no server of ours is involved.

## Permission justifications

| Permission | Why it is needed |
|---|---|
| `nativeMessaging` | The only way the extension talks to the app: it passes the chosen link to the app on this computer. |
| `contextMenus` | Adds the right-click entries for links, media and pages. |
| `downloads` | Only for the optional "take over browser downloads" switch: it reads a new download's address and cancels the browser's copy once the app has accepted it. |
| `storage` | Remembers that one switch on this device. |
| `alarms` | Clears the small "sent" badge on the toolbar icon a few seconds after a link is sent. A timer alone would be lost when the browser stops the extension's background worker. |
| `scripting` | Only when you press "Choose links on this page": runs one small function in the current tab that lists its links, so you can choose which to send. Nothing runs on its own. |
| `activeTab` | Reads the address of the current tab when you click the toolbar button or the page menu entry. |

Content script on `http://*/*` and `https://*/*`: draws the optional video button and finds the video address on the
page you are on. It sends nothing anywhere until you press the button.

## Single purpose statement

Send a link you choose to the Media Downloader Ultra app on the same computer so the app can download it.

## Privacy

- No data is collected by the extension's author. No analytics, no remote code, no network requests from the extension.
- The links you send go only to the app on your own computer (native messaging).
- The extension never sees the app's access token; the host adds it.
- Remote code: none. Everything runs from the packaged files.

## Before submitting

1. Zip the contents of `extension/` (the files at the root of the zip, not the folder).
2. Chrome and Edge: keep the `key` in `manifest.json` so the id stays the one the app registers; remove it only if
   the store rejects it, and then the id the store assigns must be added to the app's allowed list (not automated yet).
3. Firefox: submit the same zip to AMO for signing; the add-on id is `mdu@isomerph.github.io`.
4. Screenshots (1280x800) are still to be made.
