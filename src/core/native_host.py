"""Native-messaging host for the browser extension (Qt-free, standard library only).

The browser starts this program and talks to it over stdin/stdout using length-prefixed JSON. It forwards the
request to the running app's local API with the access token, so the extension never needs (or sees) the token.

Messages in:   {"type": "status"} | {"type": "queue"} | {"type": "add", "urls": [...], "folder": "optional"}
Reply:         {"ok": true, ...} or {"ok": false, "error": "text"}
"""
import json
import os
import struct
import sys
from pathlib import Path
from typing import Any, BinaryIO, Dict, Optional

MAX_MESSAGE = 1024 * 1024           # browsers cap host -> browser at 1 MB; we cap the other way too
HOST_NAME = "com.mdu.host"


def read_message(stream: BinaryIO) -> Optional[dict]:
    header = stream.read(4)
    if len(header) < 4:
        return None
    (length,) = struct.unpack("<I", header)
    if length > MAX_MESSAGE:
        raise ValueError("message too large")
    data = stream.read(length)
    if len(data) < length:
        return None
    msg = json.loads(data.decode("utf-8"))
    if not isinstance(msg, dict):
        raise ValueError("message must be an object")
    return msg


def write_message(stream: BinaryIO, message: dict) -> None:
    data = json.dumps(message).encode("utf-8")
    if len(data) > MAX_MESSAGE:
        data = json.dumps({"ok": False, "error": "reply too large"}).encode("utf-8")
    stream.write(struct.pack("<I", len(data)) + data)
    stream.flush()


def _client(base: Optional[str] = None, token: Optional[str] = None):
    from core.mcp_server import ApiClient
    if token is None:
        token = os.environ.get("MDU_API_TOKEN", "")
        if not token:
            from core.constants import API_TOKEN_PATH
            try:
                token = Path(API_TOKEN_PATH).read_text(encoding="utf-8").strip()
            except OSError:
                token = ""
    if base is None:
        base = os.environ.get("MDU_API_URL") or f"http://127.0.0.1:{os.environ.get('MDU_API_PORT', '8765')}"
    return ApiClient(base, token, timeout=15.0)


def handle(message: Dict[str, Any], api) -> Dict[str, Any]:
    kind = message.get("type")
    try:
        if kind == "status":
            return {"ok": True, "status": api.request("GET", "/status")}
        if kind == "queue":
            return {"ok": True, **api.request("GET", "/downloads")}
        if kind == "add":
            urls = message.get("urls")
            if not isinstance(urls, list) or not urls or not all(isinstance(u, str) for u in urls):
                return {"ok": False, "error": "urls must be a non-empty list"}
            body: Dict[str, Any] = {"urls": urls}
            if isinstance(message.get("folder"), str) and message["folder"]:
                body["folder"] = message["folder"]
            result = api.request("POST", "/downloads", body)
            accepted = [i for i in result.get("items", []) if i.get("status") != "Rejected"]
            if not accepted:
                return {"ok": False, "error": "The app did not accept those links", **result}
            return {"ok": True, **result}
        return {"ok": False, "error": f"Unknown request: {kind}"}
    except RuntimeError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - never crash the pipe
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def serve(stdin: BinaryIO, stdout: BinaryIO, api=None) -> None:
    api = api or _client()
    while True:
        try:
            msg = read_message(stdin)
        except (ValueError, UnicodeDecodeError) as exc:
            write_message(stdout, {"ok": False, "error": f"Bad message: {exc}"})
            return
        if msg is None:
            return
        write_message(stdout, handle(msg, api))


def main() -> int:
    if sys.platform == "win32":
        import msvcrt
        msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
        msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
    serve(sys.stdin.buffer, sys.stdout.buffer)
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    sys.exit(main())
