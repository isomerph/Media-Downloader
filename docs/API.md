# Local API

Turn it on in **Settings → Automation → Local API**. It only listens on `127.0.0.1` (port 8765 unless `api_port` is
changed in the settings file). Click **Copy API token** and send it as `Authorization: Bearer <token>`.

```
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/v1/status
curl -H "Authorization: Bearer $TOKEN" -d '{"urls":["https://example.com/video"]}' http://127.0.0.1:8765/v1/downloads
```

| Method and path | What it does |
|---|---|
| `GET /v1/health` | `{"ok": true}` (no token needed) |
| `GET /v1/status` | App version, queue counts, paused flag |
| `GET /v1/downloads?status=Queued,Failed` | List downloads (optional status filter) |
| `POST /v1/downloads` | `{"urls": [...], "folder": "optional", "queue": "optional name", "sha256": "optional, one file link only", "find_checksum": false, "mirrors": []}` queues links with your saved options; a file download fails if its SHA-256 does not match; `find_checksum: true` looks for `NAME.sha256` or `NAME.sha256sum` beside the link; `mirrors` (up to 8 http(s) links, one url only) are tried in order if the first address fails |
| `GET /v1/downloads/{id}` | One download; `kind` is `file` for a plain-file download and `media` for a yt-dlp one |
| `POST /v1/downloads/{id}/pause` · `resume` · `cancel` · `retry` | Act on one download |
| `DELETE /v1/downloads/{id}` | Remove from the queue |
| `POST /v1/queue/pause` · `resume` · `cancel` · `retry-failed` | Act on the whole queue |
| `GET /v1/queues` | Named queues: settings, waiting and running counts, whether each may start now |
| `PUT /v1/queues` | `{"queues": {"Night": {"max_concurrent": 2, "paused": false, "days": "weekend", "start": "22:00", "end": "06:00"}}}` replaces the queue rules |
| `GET /v1/history?q=text&limit=50` | Search finished downloads |

Errors are JSON `{"error": "..."}` with 400 (bad input), 401 (token), 403 (host or origin), 404, 413 or 500.

## MCP (AI assistants)

`python src/core/integration.py mcp` speaks MCP over stdio and forwards to this API (the app must be running with the API
on). It reads the token from the app's data folder, or from `MDU_API_TOKEN`; `MDU_API_URL` / `MDU_API_PORT` override the
address.

```json
{"mcpServers": {"media-downloader": {"command": "python", "args": ["C:/path/to/src/core/integration.py", "mcp"]}}}
```

Tools: `add_downloads`, `list_downloads`, `get_download`, `pause_download`, `resume_download`, `cancel_download`,
`retry_download`, `remove_download`, `queue_status`, `queue_control`, `search_history`.


## Running without a window

```
python src/core/integration.py serve --port 8765
```

Starts the same API with no Qt and no display (token file and routes unchanged). `python src/core/integration.py cli --url <link> --folder <dir>` runs the batch CLI the same way.
