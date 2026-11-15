"""MCP (Model Context Protocol) server for Media Downloader Ultra - stdio transport, standard library only.

It is a thin bridge: every tool call is forwarded to the running app's local REST API
(core.api_server), so the app must be open with "Local API" enabled in Settings.

    python src/core/mcp_server.py            (env MDU_API_URL, MDU_API_TOKEN override the defaults)

Add to an MCP client, e.g.:
    {"mcpServers": {"media-downloader": {"command": "python", "args": ["<path>/src/core/mcp_server.py"]}}}
"""
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Optional

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "media-downloader-ultra", "version": "1"}

_ID = {"type": "string", "description": "Download id from list_downloads"}
TOOLS = [
    {"name": "add_downloads", "description": "Queue one or more links for download.",
     "inputSchema": {"type": "object", "properties": {"urls": {"type": "array", "items": {"type": "string"}},
                                                      "folder": {"type": "string", "description": "Optional save folder"}},
                     "required": ["urls"]}},
    {"name": "list_downloads", "description": "List downloads in the queue, optionally filtered by status.",
     "inputSchema": {"type": "object", "properties": {"status": {"type": "string",
                     "description": "Comma separated: Queued, Downloading, Paused, Done, Failed, Canceled"}}}},
    {"name": "get_download", "description": "Details and progress of one download.",
     "inputSchema": {"type": "object", "properties": {"id": _ID}, "required": ["id"]}},
    {"name": "pause_download", "description": "Pause one download.", "inputSchema": {"type": "object", "properties": {"id": _ID}, "required": ["id"]}},
    {"name": "resume_download", "description": "Resume one download.", "inputSchema": {"type": "object", "properties": {"id": _ID}, "required": ["id"]}},
    {"name": "cancel_download", "description": "Cancel one download.", "inputSchema": {"type": "object", "properties": {"id": _ID}, "required": ["id"]}},
    {"name": "retry_download", "description": "Retry a failed download.", "inputSchema": {"type": "object", "properties": {"id": _ID}, "required": ["id"]}},
    {"name": "remove_download", "description": "Remove a download from the queue.", "inputSchema": {"type": "object", "properties": {"id": _ID}, "required": ["id"]}},
    {"name": "queue_status", "description": "Queue counts and whether the queue is paused.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "queue_control", "description": "Act on the whole queue.",
     "inputSchema": {"type": "object", "properties": {"action": {"type": "string", "enum": ["pause", "resume", "cancel", "retry-failed"]}},
                     "required": ["action"]}},
    {"name": "search_history", "description": "Search finished downloads.",
     "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}}}},
]


class ApiClient:
    def __init__(self, base: str, token: str, timeout: float = 30.0):
        self.base, self.token, self.timeout = base.rstrip("/"), token, timeout

    def request(self, method: str, path: str, body: Optional[dict] = None) -> Any:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + "/v1" + path, data=data, method=method,
                                     headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                detail = json.loads(exc.read().decode("utf-8")).get("error", "")
            except Exception:  # noqa: BLE001
                detail = ""
            exc.close()
            raise RuntimeError(f"API returned {exc.code}: {detail}")
        except (urllib.error.URLError, OSError) as exc:
            raise RuntimeError("Media Downloader is not reachable. Open the app and enable Local API in Settings. "
                               f"({exc})")


def call_tool(api: ApiClient, name: str, args: Dict[str, Any]) -> Any:
    from urllib.parse import quote
    if name == "add_downloads":
        return api.request("POST", "/downloads", {"urls": args.get("urls", []), **({"folder": args["folder"]} if args.get("folder") else {})})
    if name == "list_downloads":
        return api.request("GET", "/downloads" + (f"?status={quote(str(args['status']))}" if args.get("status") else ""))
    if name == "queue_status":
        return api.request("GET", "/status")
    if name == "queue_control":
        return api.request("POST", f"/queue/{args.get('action', '')}")
    if name == "search_history":
        return api.request("GET", f"/history?q={quote(str(args.get('query', '')))}&limit={int(args.get('limit', 20))}")
    if name in ("get_download", "pause_download", "resume_download", "cancel_download", "retry_download", "remove_download"):
        item_id = quote(str(args.get("id", "")), safe="")
        if name == "get_download":
            return api.request("GET", f"/downloads/{item_id}")
        if name == "remove_download":
            return api.request("DELETE", f"/downloads/{item_id}")
        return api.request("POST", f"/downloads/{item_id}/{name.split('_')[0]}")
    raise KeyError(name)


def handle_message(msg: dict, api: ApiClient) -> Optional[dict]:
    """One JSON-RPC message in, one response (or None for notifications) out."""
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:                         # notification (notifications/initialized, ...)
        return None

    def ok(result): return {"jsonrpc": "2.0", "id": mid, "result": result}
    def err(code, text): return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": text}}

    if method == "initialize":
        return ok({"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {}}, "serverInfo": SERVER_INFO})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": TOOLS})
    if method == "tools/call":
        params = msg.get("params") or {}
        name, args = params.get("name"), params.get("arguments") or {}
        if name not in {t["name"] for t in TOOLS}:
            return err(-32602, f"Unknown tool: {name}")
        try:
            result = call_tool(api, name, args)
            return ok({"content": [{"type": "text", "text": json.dumps(result, indent=2)}], "isError": False})
        except Exception as exc:  # noqa: BLE001 - report tool failures to the model, not as protocol errors
            return ok({"content": [{"type": "text", "text": str(exc)}], "isError": True})
    return err(-32601, f"Method not found: {method}")


def default_token_path() -> Path:
    from core.constants import API_TOKEN_PATH
    return API_TOKEN_PATH


def main(stdin=None, stdout=None) -> int:
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    token = os.environ.get("MDU_API_TOKEN", "")
    if not token:
        try:
            token = default_token_path().read_text(encoding="utf-8").strip()
        except Exception:  # noqa: BLE001
            token = ""
    port = os.environ.get("MDU_API_PORT", "8765")
    api = ApiClient(os.environ.get("MDU_API_URL", f"http://127.0.0.1:{port}"), token)
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            response = handle_message(json.loads(line), api)
        except ValueError:
            response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if response is not None:
            stdout.write(json.dumps(response) + "\n")
            stdout.flush()
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    sys.exit(main())
