# Feature plan

What to build next, ordered by value for effort. It builds on [ROADMAP.md](../ROADMAP.md) (what exists and what is open),
[UPGRADE_PLAN.md](UPGRADE_PLAN.md) (fixes and maintainability) and [UX_PLAN.md](UX_PLAN.md) (interface work). Nothing
here is built yet unless a row says so.

Effort: S = days · M = 1-2 weeks · L = several weeks · XL = a month or more.
Each feature ships on `unstable` as small commits with tests, and this file is updated with every commit.

## How the list was made

- Everything already in [FEATURES.md](FEATURES.md) and the ROADMAP is excluded (command palette, drop zone, segment map,
  packages, proxy rotation, torrent RSS, site grabber, per-site rules, duplicate detection, scanning).
- Each ROADMAP row marked open or partly done, and each "not yet" note inside a done row, was reviewed.
- Ideas from the two external reviews and the gap analysis (IDM, JDownloader, Free Download Manager, aria2 front ends)
  were added if they were not already covered.
- Items that are really fixes (signing, keyring, folder limits, SQL history) are in UPGRADE_PLAN.md, not repeated here.

## Tier 1: finish what is half built (highest value, lowest risk)

These are already designed or partly coded. Finishing them removes "partly done" rows and unverified claims.

| # | Feature | Why | Effort | Depends on | Notes |
|---|---------|-----|--------|------------|-------|
| F1 | **Docker image built and tested in CI** (ROADMAP 14, 29) | Headless use (NAS, server, seedbox) is the main reason people choose a web console | S | none | Dockerfile and compose exist but the image has never been built. Add a CI job that builds it, starts `serve`, adds a local file link through the API and checks it finished. Add systemd unit and service docs. |
| F2 | **Web console: history, torrent details, settings** (ROADMAP 15) | Today the console can add, list and control but not look back or change settings | M | F1 | HTTPS for the LAN is already done. Add a phone-sized layout (see UX plan U15). |
| F3 | **Extension: send all open tabs, quality picker, Firefox build, store listings** (ROADMAP 26) | Capture is the entry point for most downloads | M | none | Chrome store text exists. Firefox needs a manifest variant and a native-host manifest in a different folder. |
| F4 | **Per-download cookies and "refresh from browser"** (ROADMAP 34 not-yet) | Expired links are the most common failure of plain-file downloads | S-M | F3 | The extension already sees the fresh link; add a "Refresh link" call (API and window) that replaces the address of a failed item. |
| F5 | **SFTP** (ROADMAP 25) | Completes the file-transfer set (FTP/FTPS already done) | M | decision D1 | Needs an SSH library (`paramiko` or `asyncssh`). Host-key checking must be strict (known-hosts file, ask on first use), never "accept all". |
| F6 | **Torrent history rows and scan badge** (ROADMAP 43 not-yet) | Finished torrents disappear from the story: history does not show scan results for them | S | none | |
| F7 | **SHA-1 / MD5 verification for Metalink; Digest logins** (ROADMAP 24, 35 not-yet) | Many mirrors still publish only SHA-1 or MD5; some servers need Digest | S | none | Mark SHA-1/MD5 as "weak, integrity only" in the UI. |
| F8 | **IDM-style command-line switches** (ROADMAP 18) | Lets other tools call us the way they call IDM (`/d URL /p path /f name /n /s`) | S | none | A thin mapping onto the existing CLI. |
| F9 | **Reproducible benchmarks** (ROADMAP 19) | Lets us show speed claims and catch regressions | M | none | `benchmarks/` exists. Local test server with throttle and loss, run in CI nightly, publish a table. |

## Tier 2: new capability people ask for

| # | Feature | Why | Effort | Depends on | Notes |
|---|---------|-----|--------|------------|-------|
| F10 | **Per-download report ("why was this blocked or flagged")** (UPGRADE_PLAN 18) | Users see "failed" and do not know whether it was the duplicate guard, a site rule, the disk guard, the scanner or the network | M | none | One structured record per item: every guard that ran, its decision and the reason. Show it in Properties and in the API (`GET /v1/items/{id}/report`). Also feeds "retry with a fix" with accurate suggestions. |
| F11 | **Aggregate queue speed graph and live console stream** | Shows the whole picture; a graph per download already exists | S-M | none | Window: small graph in the status bar and tray tooltip. Console: server-sent events instead of polling. |
| F12 | **Unified RSS** for video channels and torrents | Subscriptions (video) and RSS (torrents) are two different screens for one idea | M | none | One "Feeds" list with a type per feed; shared rules (include/exclude, folder, queue). Keep the old screens as views. |
| F13 | **Background media-processing queue** | Converting a long video blocks nothing today only because it runs in a thread; there is no queue, pause or priority for conversions | M | none | A second queue for post-processing jobs with its own parallel limit (CPU heavy), pause, cancel and progress. |
| F14 | **Hardware-encoder choice in presets and post rules, with software fallback** | The media tools already know NVENC, QSV, AMF, VideoToolbox and VAAPI and verify them before use; presets and rules do not use that choice yet (verify this first) | S-M | none | "Auto" picks a verified encoder and falls back to software; the report says which was used. |
| F15 | **Recursive and script-rendered site grabbing** | The grabber lists links on one page (depth 1) | L | decision D2 | Depth 2-3 with a same-host rule, page cap and politeness delay is easy. Pages built by JavaScript need a browser engine: use the browser extension (it already sees the rendered page) before bundling one. |
| F16 | **Download from a list of sites with different logins in one go** | Logins are saved per site; batches mixing sites should "just work" and say which site lacks a login | S | none | Pre-flight check in the add box: "2 links need a login (example.com)". |

## Tier 3: platform features (larger, more risk)

| # | Feature | Why | Effort | Depends on | Notes |
|---|---------|-----|--------|------------|-------|
| F17 | **Plugin interface** (ROADMAP 13) | Lets others add sites, post-actions and destinations without forking | L | decision D3 | See "Plugin design" below. Do after F10, because plugins should be able to read and add to the report. |
| F18 | **Cloud destinations** (ROADMAP 22) | Send finished files to S3-compatible storage, WebDAV, or a rclone remote | L | F17 | Start with "run rclone" and WebDAV; both are small. |
| F19 | **Translation catalogues and language picker** (ROADMAP 9) | Wider audience | L | decision D4 | The `tr()` hook exists and about 2,800 strings go through it. Skipped on request earlier; on hold until you say otherwise. See UX plan U10 for the engineering side. |

## Not planned

- Mobile or companion app: the web console on a phone covers the need (ROADMAP 21, "probably not worth it").
- A visual crop and trim editor: large, and it does not improve reliability. Command-line trimming already exists in the media tools.
- Built-in torrent search or indexer: legal and maintenance risk.

## Plugin design (for F17, to agree before any code)

Python plugins are arbitrary code, so they can read tokens, cookies and saved logins. The plan keeps that honest:

1. **Entry points, not free-for-all.** Plugins register functions for named hooks: `link_resolver(url) -> items`,
   `post_action(file, context)`, `destination(file, settings)`. They do not get the window or the queue object.
2. **Trust model.** Plugins live in one folder, are off by default, and each is enabled by name after a prompt that shows
   its file hash. A changed file is disabled until re-approved. The docs say plainly that a plugin can do anything the
   user can do.
3. **Process isolation later.** First version runs in-process; a second version runs each plugin in a subprocess with a
   small JSON protocol, so a crash or hang does not take the app down.
4. **Versioned API** (`plugin_api = 1`) and a tested example plugin in `examples/`.

## Decisions needed from you

| # | Question | My default if you do not answer |
|---|----------|----------------------------------|
| D1 | SFTP: add `paramiko` (pure Python, widely used) or `asyncssh`? | `paramiko`, optional dependency |
| D2 | Site grabber: depth only, or also pages built by JavaScript? | depth only; JavaScript pages come through the extension |
| D3 | Plugins: in-process first, or subprocess from day one? | in-process first, behind the approval prompt |
| D4 | Translations: still on hold? | on hold |
| D5 | Is the Docker image a supported way to run the app, or only an example? | supported, with the CI job from F1 |

## Suggested order

1. F1 (Docker in CI), F6, F7, F8 - small and finish open rows.
2. F10 (report) - most useful for support and it improves retry suggestions.
3. F3, F4 (extension and link refresh) - biggest everyday effect.
4. F2, F11 (web console and live stream).
5. F5 (SFTP), F12 (unified feeds), F13 (processing queue), F14.
6. F15, F16, then F17-F19 once the earlier items are stable.

## Progress

None started.
