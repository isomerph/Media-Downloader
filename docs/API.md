# Local API

Turn it on in **Settings → Automation → Local API**. It only listens on `127.0.0.1` (port 8765 unless `api_port` is
changed in the settings file). Click **Copy API token** and send it as `Authorization: Bearer <token>`.

```
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/v1/status
curl -H "Authorization: Bearer $TOKEN" -d '{"urls":["https://example.com/video"]}' http://127.0.0.1:8765/v1/downloads
```

The same routes are in [`docs/openapi.json`](openapi.json) (OpenAPI 3.0, made from this table by
`python tools/make_openapi.py`; a test keeps it current). Load it in Swagger UI, Postman or a client generator. It
lists the routes and parameters; the request bodies are described in the table below.

| Method and path | What it does |
|---|---|
| `GET /v1/health` | `{"ok": true}` (no token needed) |
| `GET /v1/status` | App version, queue counts, paused flag |
| `GET /v1/downloads?status=Queued,Failed` | List downloads (optional status filter) |
| `POST /v1/downloads` | `{"urls": [...], "folder": "optional", "queue": "optional name", "sha256": "optional, one file link only", "find_checksum": false, "mirrors": []}` queues links with your saved options; a file download fails if its SHA-256 does not match; `find_checksum: true` looks for `NAME.sha256` or `NAME.sha256sum` beside the link; `mirrors` (up to 8 http(s) links, one url only) are tried in order if the first address fails |
| `GET /v1/downloads/{id}` | One download; `kind` is `file` for a plain-file download and `media` for a yt-dlp one |
| `POST /v1/downloads/{id}/pause` · `resume` · `cancel` · `retry` | Act on one download |
| `GET /v1/downloads/{id}/activity` | The download's timeline. Each event has `time`, `kind` (one of queued, started, paused, resumed, retry, redirect, mirror, verifying, finished, failed, canceled, note), `text` (web addresses, auth headers and user-folder names removed, 300 characters at most) and, for a failure, a stable `category` such as `network`. Kept in memory only: the latest 500 downloads, 60 events each, dropped when the download is removed and lost when the app closes. Private downloads keep the steps but no text and no category |
| `GET /v1/downloads/{id}/explain` | Why the download is waiting, slow or stuck, as `reasons: [{code, text}]` from its real state (paused queue, low disk, concurrency or per-site limit, no data for a while, speed limit, verifying). No addresses or titles in the text. View-only and device tokens may read both this and `activity` |
| `DELETE /v1/downloads/{id}` | Remove from the queue |
| `POST /v1/queue/pause` · `resume` · `cancel` · `retry-failed` | Act on the whole queue |
| `GET /v1/queues` | Named queues: settings, waiting and running counts, whether each may start now |
| `PUT /v1/queues` | `{"queues": {"Night": {"max_concurrent": 2, "paused": false, "days": "weekend", "start": "22:00", "end": "06:00"}}}` replaces the queue rules |
| `GET /v1/history?q=text&limit=50` | Search finished downloads |
| `GET /v1/stats` | Combined speed (bytes per second), the downloads running now, queue counts |
| `POST /v1/window/show` | Bring the app window to the front (501 when the app runs without a window) |
| `GET /v1/grab/projects` | Saved site-grabber projects |
| `GET /v1/grab/projects/{id}?kind=video&limit=500` | The links a project found on its last scan |
| `POST /v1/grab/projects/{id}/run` | Scan the project again (up to two minutes); answers `found`, `new`, `gone`, `pages_read`, `finished`. Not available to the browser extension or paired devices |
| `GET /v1/torrents` | Every torrent (state, progress, speeds, ratio, peers, queue position) plus global status |
| `POST /v1/torrents` | `{"sources": ["magnet:?...", "https://x.test/a.torrent", "C:/files/b.torrent"], "folder": "...", "paused": false, "sequential": false, "label": "", "trackers": [], "file_priorities": [4, 0, 7], "force_start": false}` (`file_priorities` works with one source: one 0-7 value per file, 0 = skip) |
| `GET /v1/torrents/{id}` | Detail: files with priorities, trackers, peers, piece map, info (comment, piece size, magnet link) |
| `DELETE /v1/torrents/{id}?files=1` | Remove (add `files=1` to delete the data too) |
| `POST /v1/torrents/{id}/{action}` | `pause` `resume` `force-start` `recheck` `reannounce` `magnet`; with a body: `sequential` `{"on": true}`, `super-seeding`, `label` `{"label": "x"}`, `limits` `{"download_kib": 100, "upload_kib": 20, "max_connections": 50}`, `seeding` `{"ratio": 2.0, "minutes": 60}` (-2 global, -1 none), `files` `{"priorities": {"1": "skip"}}`, `trackers` `{"mode": "add\|remove\|replace", "urls": []}`, `peer` `{"host": "1.2.3.4", "port": 6881}`, `web-seed`, `move` `{"path": "..."}`, `queue` `{"where": "top\|up\|down\|bottom"}` |
| `GET /v1/torrents/settings` · `PUT /v1/torrents/settings` | All torrent settings (limits, ports, proxy, encryption, queue limits, seeding rules, IP filter...); `PUT {"settings": {...}}` changes only what you send |

Magnet links and links ending in `.torrent` sent to `POST /v1/downloads` go to the torrent engine automatically (the item
shows `"kind": "torrent"`). Torrents need the `libtorrent` package; without it these routes answer 501 with a clear message.

Errors are JSON `{"error": "..."}` with 400 (bad input), 401 (token), 403 (host or origin), 404, 413, 429 (a limit, see
below) or 500.

### Limits

Each client is counted on its own: the main token, and every paired phone separately. `/v1/health` and calls that fail
authentication use no allowance.

### Links that point inside your network

**Managing devices.** `GET /v1/pair` lists the paired devices (`id`, `read_only`, `expires`; never the token) and `DELETE /v1/pair/<id>` ends one. Both need the main token.

**Read-only devices.** With the main token, `POST /v1/pair` with `{"read_only": true}` returns a token that can only call
`GET /v1/status` and `GET /v1/downloads`; everything else answers 403. Revoking all pairings ends these tokens too.

A paired phone, or the browser extension (it sends `X-MDU-Client: extension`), cannot add a link whose host is this
computer or a private, link-local or otherwise internal address: the request gets `403` and nothing is queued. This
stops a phone or a web page from making the app fetch from your router or other devices. The main token is not
restricted (people download from their own NAS). The setting `api_allow_local_links` (the checkbox in the "Send from
phone" window) lifts the rule for phones and the extension.

| Limit (per minute unless noted) | Main token | Paired device | What counts |
|---|---|---|---|
| `requests_per_minute` | 1200 | 120 | every authenticated call |
| `urls_per_minute` | 4000 | 300 | links sent to `POST /v1/downloads` and `POST /v1/torrents` |
| `expensive_per_minute` | 120 | 20 | torrent additions, `PUT /v1/torrents/settings`, history searches with `q` |
| `max_queued` (at one time) | 10000 | 500 | unfinished downloads in the queue; a request that would go over is refused whole |

A refused call answers **429** with a `Retry-After` header and `{"error": "...", "retry_after": seconds}`, and adds
nothing. To change a number, set `api_limits` in the settings file, for example
`{"device": {"requests_per_minute": 60}, "full": {"urls_per_minute": 0}}`; `0` turns that limit off. Values that are
missing or invalid keep their defaults. A request body is at most 1 MiB, at most 200 links per request, and at most 64
connections are served at once.

### The token

The token is a random 43-character text kept in a file in the app's data folder (owner-only). It gives **full
control** of the downloader on this computer, so treat it like a password. **Settings → Automation** has **Copy API
token** and **New API token…**: the second one makes a new token after a confirmation, the old one stops working at
once (scripts, the browser extension and AI-assistant setups must get the new one). Paired phones have their own
tokens and are not affected; give a phone or a script that only needs to look a read-only pairing token instead (see
below). Without a window: `python src/core/system/integration.py rotate-token` writes a new token file (a running
`serve` keeps the old token until it is restarted).

### Examples

Set `TOKEN` to the copied token first.

```
# curl (Linux, macOS, Windows 10+)
curl -H "Authorization: Bearer $TOKEN" -H "Idempotency-Key: job-1" \
     -d '{"urls":["https://example.com/video"],"folder":"Movies"}' http://127.0.0.1:8765/v1/downloads
```

```
# PowerShell
$h = @{ Authorization = "Bearer $env:TOKEN" }
Invoke-RestMethod http://127.0.0.1:8765/v1/status -Headers $h
Invoke-RestMethod http://127.0.0.1:8765/v1/downloads -Method Post -Headers $h -ContentType "application/json" `
  -Body '{"urls":["https://example.com/video"]}'
```

```python
# Python (no packages)
import json, os, urllib.request
req = urllib.request.Request(
    "http://127.0.0.1:8765/v1/downloads?status=Queued",
    headers={"Authorization": "Bearer " + os.environ["TOKEN"]},
)
print(json.load(urllib.request.urlopen(req)))
```

```js
// Node.js 18+
const r = await fetch("http://127.0.0.1:8765/v1/stats", { headers: { Authorization: `Bearer ${process.env.TOKEN}` } });
console.log(await r.json());
```

A call that comes back `429` carries `Retry-After`; wait that many seconds and send it again.

### Encrypted connections and proxies

On the loopback address plain HTTP is fine. For a phone or another computer, turn on LAN access and HTTPS in the "Send
from phone" window: the app makes a self-signed certificate in its data folder. To call it from a script, trust that
one certificate instead of switching checking off:

```
curl --cacert /path/to/lan-cert.pem -H "Authorization: Bearer $TOKEN" https://192.168.1.20:8765/v1/status
```

`python src/core/system/integration.py serve --tls-cert cert.pem --tls-key key.pem --host 0.0.0.0 --allowed-host nas.lan`
serves HTTPS without a window, with a certificate you made or bought. Behind a reverse proxy, keep the app on
`127.0.0.1`, let the proxy terminate TLS and pass the request on; this nginx block is a sketch that has not been run
against the app here:

```
location /mdu/ {
    proxy_pass http://127.0.0.1:8765/;
    proxy_set_header Host 127.0.0.1:8765;   # the app only answers its own host names
    proxy_read_timeout 330s;                # wait_for_download style calls can take long
}
```

The proxy must not add an `Origin` header and should not be open to the internet: the token is the only protection.

## MCP (AI assistants)

`python src/core/system/integration.py mcp` speaks MCP over stdio and forwards to this API (the app must be running with the API
on). It reads the token from the app's data folder, or from `MDU_API_TOKEN`; `MDU_API_URL` / `MDU_API_PORT` override the
address.

```json
{"mcpServers": {"media-downloader": {"command": "python", "args": ["C:/path/to/src/core/system/integration.py", "mcp"]}}}
```

Tools: `add_downloads`, `list_downloads`, `get_download`, `pause_download`, `resume_download`, `cancel_download`,
`retry_download`, `remove_download`, `queue_status`, `queue_control`, `search_history`, `wait_for_download` (waits up to 300 s per call, then returns the current state with `timed_out`), `explain_download`, `download_activity`, `get_stats`, `show_window`, `list_grab_projects`, `get_grab_project`, `run_grab_project`.


## Running without a window

```
python src/core/system/integration.py serve --port 8765
```

Starts the same API with no Qt and no display (token file and routes unchanged). `python src/core/system/integration.py cli --url <link> --folder <dir>` runs the batch CLI the same way.

## When the app is busy or closing

Every request that touches the queue is handed to the app's main thread. The wait is bounded:

| Answer | Meaning | What to do |
|---|---|---|
| `503` with `retry_after` and "Nothing was changed" | The main thread did not start the request within 15 seconds (for example a dialog is open). The request was abandoned, not queued for later. | Safe to retry, including `POST /v1/downloads`. |
| `504` "still working" | The request started but had not finished 15 seconds after the first deadline. It cannot be interrupted and may still complete. | Look at `GET /v1/downloads` before retrying, so nothing is added twice. |
| `503` "closing" | The app is shutting down; waiting requests are answered at once. | Start the app again, then retry. |

Pause, resume and cancel are idempotent, so retrying them is always safe.

## Retrying safely: `Idempotency-Key`

Send an `Idempotency-Key` header (any text up to 80 characters) with `POST /v1/downloads`. The first successful answer is kept for 10 minutes. A retry with the same key and the same body gets that answer back and adds nothing; the same key with different content is refused with `422`. Failures are not kept, so a retry after an error runs normally. Use it whenever you might retry after a timeout or a `504`.

If the client hangs up before the answer is written, the work is still done (the request was already accepted); read `GET /v1/downloads` to see it.
