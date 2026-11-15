"""Local REST API (Qt-free).

Lets scripts, a browser extension and the MCP server drive the running app.
Safe by default: bound to 127.0.0.1, every request needs ``Authorization: Bearer <token>``,
requests whose Host is not a loopback address are refused (DNS rebinding), requests carrying an
``Origin`` header are refused unless that origin is allow-listed (a web page cannot drive the API),
and bodies are capped at 1 MB.

The server runs on worker threads; every call into the app goes through ``invoke`` so the GUI
supplies a function that hops to its own thread.

Routes (all JSON, prefix /v1):
    GET    /health                      no auth, {"ok": true}
    GET    /status                      version + queue counts
    GET    /downloads                   [?status=Queued,Downloading,...]
    POST   /downloads                   {"urls": [...], "folder": "optional"} -> queued items
    GET    /downloads/{id}
    POST   /downloads/{id}/pause|resume|cancel|retry
    DELETE /downloads/{id}
    POST   /queue/pause|resume|cancel|retry-failed
    GET    /history                     [?q=text&limit=50]
"""
import hmac
import json
import logging
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

LOG = logging.getLogger("MediaDownloader")
MAX_BODY = 1024 * 1024
MAX_URLS = 200
DEFAULT_PORT = 8765
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1"}

_PUBLIC_ITEM_KEYS = ("status", "title", "url", "folder", "website", "progress", "speed", "eta", "size",
                     "error", "priority", "file_path", "group_id")


def load_or_create_token(path: Path) -> str:
    """Return the saved token, creating a new random one on first use."""
    try:
        token = Path(path).read_text(encoding="utf-8").strip()
        if len(token) >= 24:
            return token
    except OSError:
        pass
    token = secrets.token_urlsafe(32)
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(token, encoding="utf-8")
    except OSError as exc:
        LOG.warning("Could not save the API token: %s", exc)
    return token


def public_item(item_id: str, item: dict) -> Dict[str, Any]:
    out: Dict[str, Any] = {"id": item_id}
    for key in _PUBLIC_ITEM_KEYS:
        if key in item and isinstance(item[key], (str, int, float, bool, type(None))):
            out[key] = item[key]
    return out


def _host_only(value: str) -> str:
    value = value.strip().lower()
    if value.startswith("["):
        return value.split("]")[0] + "]"
    return value.rsplit(":", 1)[0] if ":" in value else value


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


class ApiBackend:
    """What the API needs from the app. The GUI subclasses/duck-types this."""
    version = "0"

    def manager(self):  # QueueManager
        raise NotImplementedError

    def add_urls(self, urls: List[str], folder: Optional[str]) -> List[str]:
        """Queue the links; return the new item ids."""
        raise NotImplementedError

    def history(self, query: str, limit: int) -> List[dict]:
        return []


ITEM_ACTIONS = {"pause": "pause_item", "resume": "resume_item", "cancel": "cancel_item"}
QUEUE_ACTIONS = {"pause": "pause_all", "resume": "resume_all", "cancel": "cancel_all", "retry-failed": "retry_all_failed"}


class ApiService:
    """Pure request -> (status, payload) logic, so it can be tested without sockets."""

    def __init__(self, backend: ApiBackend, token: str, invoke: Optional[Callable] = None,
                 allowed_origins: Iterable[str] = ()):
        self.backend, self.token = backend, token
        self.invoke = invoke or (lambda fn: fn())
        self.allowed_origins = set(allowed_origins)

    # ---- security ------------------------------------------------------------------------------------
    def check_headers(self, headers: Dict[str, str], needs_auth: bool = True) -> None:
        host = _host_only(headers.get("host") or "")
        if host not in LOOPBACK_HOSTS:
            raise ApiError(403, "Host not allowed")
        origin = headers.get("origin")
        if origin and origin not in self.allowed_origins:
            raise ApiError(403, "Origin not allowed")
        if needs_auth:
            sent = headers.get("authorization") or ""
            if not sent.startswith("Bearer ") or not hmac.compare_digest(sent[7:].encode(), self.token.encode()):
                raise ApiError(401, "Missing or wrong API token")

    # ---- routing -------------------------------------------------------------------------------------
    def handle(self, method: str, raw_path: str, headers: Dict[str, str], body: bytes = b"") -> Tuple[int, Any]:
        try:
            url = urlparse(raw_path)
            path = url.path.rstrip("/") or "/"
            if not path.startswith("/v1"):
                raise ApiError(404, "Unknown route")
            route = path[3:] or "/"
            self.check_headers(headers, needs_auth=route != "/health")
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            data = self._json(body) if method in ("POST", "PUT", "DELETE") and body else {}
            return 200, self.invoke(lambda: self._dispatch(method, route, query, data))
        except ApiError as exc:
            return exc.status, {"error": exc.message}
        except Exception as exc:  # noqa: BLE001 - never let a bug kill the server thread
            LOG.exception("API error")
            return 500, {"error": f"Internal error: {type(exc).__name__}"}

    @staticmethod
    def _json(body: bytes) -> dict:
        try:
            data = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "Body must be JSON")
        if not isinstance(data, dict):
            raise ApiError(400, "Body must be a JSON object")
        return data

    def _dispatch(self, method: str, route: str, query: dict, data: dict) -> Any:
        mgr = self.backend.manager()
        if route == "/health" and method == "GET":
            return {"ok": True}
        if route == "/status" and method == "GET":
            return {"app": "Media Downloader Ultra", "version": self.backend.version, "counts": mgr.summary_counts(),
                    "paused": bool(getattr(mgr, "queue_paused", False))}
        if route == "/downloads" and method == "GET":
            wanted = {s.strip().lower() for s in (query.get("status") or "").split(",") if s.strip()}
            items = [public_item(i, it) for i, it in list(mgr.queue_items.items())
                     if not wanted or str(it.get("status", "")).lower() in wanted]
            return {"items": items}
        if route == "/downloads" and method == "POST":
            return {"items": self._add(mgr, data)}
        m = re.fullmatch(r"/downloads/([\w\-]+)(?:/(pause|resume|cancel|retry))?", route)
        if m:
            item_id, action = m.groups()
            item = mgr.get_item(item_id)
            if item is None:
                raise ApiError(404, "No such download")
            if action is None and method == "GET":
                return public_item(item_id, item)
            if action is None and method == "DELETE":
                mgr.remove_item(item_id)
                return {"removed": item_id}
            if action and method == "POST":
                if action == "retry":
                    mgr.retry_item(item_id)
                else:
                    getattr(mgr, ITEM_ACTIONS[action])(item_id)
                return public_item(item_id, mgr.get_item(item_id) or item)
        m = re.fullmatch(r"/queue/(pause|resume|cancel|retry-failed)", route)
        if m and method == "POST":
            result = getattr(mgr, QUEUE_ACTIONS[m.group(1)])()
            return {"affected": result if isinstance(result, int) else (result[0] if result else 0)}
        if route == "/history" and method == "GET":
            try:
                limit = max(1, min(500, int(query.get("limit", 50))))
            except ValueError:
                raise ApiError(400, "limit must be a number")
            return {"entries": self.backend.history(query.get("q", ""), limit)}
        raise ApiError(404 if route != "/" else 400, "Unknown route or method")

    def _add(self, mgr, data: dict) -> List[dict]:
        urls = data.get("urls") if "urls" in data else ([data["url"]] if "url" in data else None)
        if not isinstance(urls, list) or not urls or not all(isinstance(u, str) for u in urls):
            raise ApiError(400, '"urls" must be a non-empty list of links')
        if len(urls) > MAX_URLS:
            raise ApiError(400, f"At most {MAX_URLS} links per request")
        from core.utils import validate_url
        good, rejected = [], []
        for u in urls:
            ok, checked = validate_url(u.strip())
            (good if ok else rejected).append(checked if ok else u)
        if not good:
            raise ApiError(400, "No valid http(s) links given")
        folder = data.get("folder")
        if folder is not None and not isinstance(folder, str):
            raise ApiError(400, '"folder" must be text')
        ids = self.backend.add_urls(good, folder or None)
        out = [public_item(i, mgr.get_item(i) or {}) for i in ids]
        for u in rejected:
            out.append({"url": u, "status": "Rejected", "error": "Not a valid http(s) link"})
        return out


class _Handler(BaseHTTPRequestHandler):
    service: ApiService = None  # set per server
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # silence the default stderr access log
        pass

    def _run(self, method: str) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return self._send(413, {"error": "Body too large"})
        body = self.rfile.read(length) if length else b""
        headers = {k.lower(): v for k, v in self.headers.items()}
        status, payload = self.service.handle(method, self.path, headers, body)
        self._send(status, payload)

    def _send(self, status: int, payload: Any) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self): self._run("GET")        # noqa: E704,N802
    def do_POST(self): self._run("POST")      # noqa: E704,N802
    def do_DELETE(self): self._run("DELETE")  # noqa: E704,N802


class ApiServer:
    def __init__(self, service: ApiService, port: int = DEFAULT_PORT):
        self.service, self.port = service, port
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def running(self) -> bool:
        return self._httpd is not None

    def start(self) -> int:
        """Start listening on 127.0.0.1; returns the real port (use 0 to pick a free one)."""
        if self._httpd:
            return self.port
        handler = type("Handler", (_Handler,), {"service": self.service})
        self._httpd = ThreadingHTTPServer(("127.0.0.1", self.port), handler)
        self._httpd.daemon_threads = True
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="mdu-api", daemon=True)
        self._thread.start()
        LOG.info("Local API listening on 127.0.0.1:%s", self.port)
        return self.port

    def stop(self) -> None:
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = self._thread = None
