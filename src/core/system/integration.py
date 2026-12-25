"""Integration: api_server, mcp_server, native_host, browser_integration, cli.

Merged from separate modules; each section keeps its original name in the banner."""

import argparse
import base64
import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import parse_qs, urlparse

# ============================================================================
# api_server - Local REST API (Qt-free).
# ============================================================================

LOG = logging.getLogger("MediaDownloader")
MAX_BODY = 1024 * 1024
MAX_URLS = 200
FINISHED_STATUSES = frozenset({"Done", "Failed", "Canceled"})
DEFAULT_PORT = 8765
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1"}

_PUBLIC_ITEM_KEYS = (
    "status",
    "title",
    "url",
    "folder",
    "website",
    "progress",
    "speed",
    "eta",
    "size",
    "error",
    "priority",
    "queue",
    "file_path",
    "group_id",
)


_ACL_DONE: set[str] = set()


def _restrict_to_current_user(path: Path) -> bool:
    """Windows ignores the 0o600 mode, so remove the inherited permissions and keep only this user.
    True when the file is protected (always on other systems); a failure is logged, not raised."""
    if sys.platform != "win32":
        return True
    user = os.environ.get("USERNAME", "")
    if not user:
        LOG.warning("Could not restrict %s to the current user: no user name is known", path)
        return False
    try:
        domain = os.environ.get("USERDOMAIN", "")
        who = f"{domain}\\{user}" if domain else user
        done = subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", f"{who}:(F)"],
            capture_output=True,
            timeout=15,
            check=False,
            creationflags=0x08000000,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        LOG.warning("Could not restrict %s to the current user: %s", path, exc)
        return False
    if done.returncode != 0:
        LOG.warning("icacls could not restrict %s to the current user (exit code %s)", path, done.returncode)
        return False
    return True


# Values that ship in sample files or are guessed first. A token that contains one of these is refused.
_PLACEHOLDER_TOKEN_WORDS = (
    "change-me",
    "changeme",
    "change_me",
    "replace-me",
    "replaceme",
    "your-token",
    "your_token",
    "example",
)
_WEAK_TOKEN_WORDS = ("password", "secret", "token", "qwerty", "123456", "letmein", "admin")


def check_token_strength(token: str) -> tuple[str, list[str]]:
    """Judge a token given by the user (``MDU_API_TOKEN``). Returns ``(refusal, warnings)``: a non-empty refusal
    means do not start; warnings are shown but the server still starts. An empty token is fine (a random one is
    made)."""
    if not token:
        return "", []
    if len(token) < 16:
        return "MDU_API_TOKEN must be at least 16 characters", []
    low = token.lower()
    if any(word in low for word in _PLACEHOLDER_TOKEN_WORDS):
        return (
            "MDU_API_TOKEN is still a placeholder from a sample file; set your own long random value "
            "(for example the output of: openssl rand -hex 24)",
            [],
        )
    warnings: list[str] = []
    if len(set(token)) < 6:
        warnings.append("MDU_API_TOKEN uses very few different characters and is easy to guess")
    elif any(word in low for word in _WEAK_TOKEN_WORDS):
        warnings.append("MDU_API_TOKEN contains a common word and is easier to guess than a random value")
    if len(token) < 24:
        warnings.append("MDU_API_TOKEN is short; 32 or more random characters is recommended")
    return "", warnings


def _write_token(path: Path, token: str) -> bool:
    """Save ``token`` to ``path``: owner-only from the first byte, complete or not at all. False when it could not be saved."""
    temp = Path(str(path) + f".{os.getpid()}.tmp")
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        try:
            temp.unlink()
        except OSError:
            pass
        # Written complete to a private temporary file first, then moved over the old one in a single step: an
        # interrupted write can never leave a half-written token, and the old file's permissions are not inherited.
        fd = os.open(str(temp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # owner-only from the first byte
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(token)
            handle.flush()
            os.fsync(handle.fileno())
        _restrict_to_current_user(temp)
        os.replace(temp, path)
    except OSError as exc:
        LOG.warning("Could not save the API token: %s", exc)
        try:
            temp.unlink()
        except OSError:
            pass
    else:
        return True
    return False


def rotate_token(path: Path) -> str:
    """Make a new random API token and save it over the old one (the old token stops working once the running app or
    server uses the new one). Returns the new token, or "" when it could not be saved (the old one is then unchanged)."""
    token = secrets.token_urlsafe(32)
    return token if _write_token(path, token) else ""


def load_or_create_token(path: Path) -> str:
    """Return the saved token, creating a new random one on first use. On Windows the file's permissions are
    applied to a token that already exists too (once per run), in case an older version left it readable."""
    try:
        token = Path(path).read_text(encoding="utf-8").strip()
        if len(token) >= 24:
            key = os.path.normcase(str(path))
            if sys.platform == "win32" and key not in _ACL_DONE:
                if _restrict_to_current_user(Path(path)):
                    _ACL_DONE.add(key)
            return token
    except OSError:
        pass
    token = secrets.token_urlsafe(32)
    _write_token(path, token)
    return token


def public_item(item_id: str, item: dict) -> dict[str, Any]:
    out: dict[str, Any] = {"id": item_id}
    for key in _PUBLIC_ITEM_KEYS:
        if key in item and isinstance(item[key], (str, int, float, bool, type(None))):
            out[key] = item[key]
    options = item.get("options")
    out["kind"] = "file" if isinstance(options, dict) and options.get("_job_kind") == "direct" else "media"
    return out


_SHARED_ADDRESS_SPACE = None


def _lan_ip(host: str) -> bool:
    """True for an address that can only be reached from the local network: private (RFC 1918, IPv6 unique-local),
    loopback, link-local, or the shared address space 100.64.0.0/10 (carrier-grade NAT, which Tailscale and some
    ISPs use). An address cannot be used for DNS rebinding (that needs a name), so with LAN access on, whatever
    address the PC has now is fine - even one it got after start."""
    import ipaddress

    global _SHARED_ADDRESS_SPACE
    if _SHARED_ADDRESS_SPACE is None:
        _SHARED_ADDRESS_SPACE = ipaddress.ip_network("100.64.0.0/10")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private or (ip.version == 4 and ip in _SHARED_ADDRESS_SPACE)


_private_ip = _lan_ip  # the old name


def _host_only(value: str) -> str:
    """The host part of a Host header, without the port: ``name``, ``1.2.3.4`` or ``[::1]`` (IPv6 in brackets)."""
    value = value.strip().lower()
    if value.startswith("["):
        return value.split("]")[0] + "]"
    if value.count(":") >= 2:  # a bare IPv6 address (not valid in a Host header, but be tolerant)
        return f"[{value}]"
    return value.rsplit(":", 1)[0] if ":" in value else value


MAX_HEADER_CHARS = 8192


def clean_request_headers(raw: Any) -> dict[str, str]:
    """The request details a browser may pass along with a link: ``referer``, ``user_agent``, ``cookie``.

    Anything else is ignored, and a value with a line break (header injection) or that is too long is refused."""
    if raw in (None, {}):
        return {}
    if not isinstance(raw, dict):
        raise ApiError(400, '"headers" must be an object')
    out: dict[str, str] = {}
    for key in ("referer", "user_agent", "cookie"):
        value = raw.get(key)
        if value in (None, ""):
            continue
        if not isinstance(value, str) or len(value) > MAX_HEADER_CHARS or "\r" in value or "\n" in value:
            raise ApiError(400, f'"headers.{key}" must be one line of text under {MAX_HEADER_CHARS} characters')
        out[key] = value
    return out


_STARTUP_PARTS = ("start menu", "programs", "startup")
# Folders where a saved file can run code later or expose credentials; a client may not point a download at them.
_SENSITIVE_PARTS = (".ssh", ".gnupg", ".aws", "autostart", "launchagents", "launchdaemons")


def resolve_folder(folder: str | None, base: str = "") -> str:
    """A save folder from a client, as an absolute path ('' = none given).

    A relative one is placed under ``base`` (default: the Downloads folder) and may not climb out of it with ``..``.
    Refused: network paths (``\\\\host\\share``, which make Windows send the sign-in hash to that host), device paths,
    the Windows Startup folder, and a few folders where a saved file would run later or expose keys (``.ssh``,
    ``.gnupg``, ``.aws``, autostart and launch-agent folders). Any other absolute folder is allowed."""
    text = (folder or "").strip()
    if not text:
        return ""
    if len(text) > 500 or any(ord(c) < 32 for c in text):
        raise ApiError(400, '"folder" is not a usable folder path')
    if text.startswith(("\\\\", "//")):
        raise ApiError(400, "Network and device paths cannot be used as a save folder")
    path = Path(text).expanduser()
    relative = not path.is_absolute()
    base_dir = Path(base).expanduser() if base else Path.home() / "Downloads"
    if relative:
        path = base_dir / text
    resolved = os.path.normpath(str(path if path.is_absolute() else path.resolve()))
    # Links are followed for every check below: a folder link inside Downloads that points at ~/.ssh, a network share
    # or anywhere else is judged by where it leads, not by how its path reads.
    real = os.path.realpath(resolved)
    for candidate in (resolved, real):
        if candidate.startswith(("\\\\", "//")):
            raise ApiError(400, "Network and device paths cannot be used as a save folder")
    if relative:
        root = os.path.realpath(base_dir)
        try:
            inside = os.path.normcase(
                os.path.commonpath([os.path.normcase(real), os.path.normcase(root)])
            ) == os.path.normcase(root)
        except ValueError:  # another drive
            inside = False
        if not inside:
            raise ApiError(400, "A relative folder must stay inside the download folder")
    home = os.path.realpath(Path.home())
    for candidate in (resolved, real):
        if os.path.normcase(candidate) == os.path.normcase(home):
            raise ApiError(400, "The home folder itself cannot be a save folder; pick a folder inside it")
        try:
            below = os.path.relpath(candidate, home)
        except ValueError:  # another drive
            below = ""
        if below and not below.startswith("..") and re.split(r"[\\/]+", below)[0].startswith("."):
            raise ApiError(400, "Hidden configuration folders (such as ~/.config) cannot be a save folder")
    for candidate in (resolved, real):
        parts = [p.lower() for p in re.split(r"[\\/]+", candidate)]
        for i in range(len(parts) - 2):
            if tuple(parts[i : i + 3]) == _STARTUP_PARTS:
                raise ApiError(400, "Files cannot be saved to the Windows Startup folder")
        if any(part in _SENSITIVE_PARTS for part in parts):
            raise ApiError(400, "That folder is protected: a file saved there could run later or expose keys")
    return resolved


_extension_noted = 0.0


def _extension_seen_path() -> Path:
    from core.base import APP_DATA_DIR

    return Path(APP_DATA_DIR) / "extension_seen"


def note_extension_seen(now: float | None = None) -> None:
    """Remember that the browser extension talked to the app (at most once a minute; a plain file, no Qt)."""
    global _extension_noted
    now = time.time() if now is None else now
    if now - _extension_noted < 60:
        return
    _extension_noted = now
    try:
        path = _extension_seen_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(now), encoding="utf-8")
    except OSError:
        pass


def extension_last_seen() -> float | None:
    """When the extension last talked to the app (seconds since 1970), or None if it never has."""
    try:
        return float(_extension_seen_path().read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


class ApiError(Exception):
    def __init__(self, status: int, message: str, retry_after: float = 0.0):
        self.retry_after = retry_after
        super().__init__(message)
        self.status, self.message = status, message


class ApiBackend:
    """What the API needs from the app. The GUI subclasses/duck-types this."""

    @property
    def version(self) -> str:
        from core.constants import __version__

        return __version__

    def manager(self):  # QueueManager
        raise NotImplementedError

    def add_urls(
        self,
        urls: list[str],
        folder: str | None,
        sha256: str = "",
        queue: str = "",
        find_checksum: bool = False,
        mirrors: list[str] | None = None,
        allow_duplicates: bool = False,
        headers: dict | None = None,
    ) -> list[str]:
        """Queue the links; return the new item ids. ``sha256`` (one file link only) is checked after download;
        ``queue`` names the queue they join."""
        raise NotImplementedError

    def last_duplicates(self) -> list[tuple]:
        """(url, reason) for the links the last ``add_urls`` refused as repeats."""
        return []

    def default_folder(self) -> str:
        """The folder a relative ``folder`` from a client is placed under ('' = the Downloads folder)."""
        return ""

    def history(self, query: str, limit: int) -> list[dict]:
        return []

    def show_window(self) -> bool:
        """Bring the main window to the front. False when there is no window (the headless server)."""
        return False

    def torrents(self):
        """The torrent hub (``core.downloads.torrent.TorrentHub``); tests replace it."""
        from core.downloads import torrent

        return torrent.hub()


ITEM_ACTIONS = {"pause": "pause_item", "resume": "resume_item", "cancel": "cancel_item"}
QUEUE_ACTIONS = {
    "pause": "pause_all",
    "resume": "resume_all",
    "cancel": "cancel_all",
    "retry-failed": "retry_all_failed",
}


class ApiService:
    """Pure request -> (status, payload) logic, so it can be tested without sockets."""

    def __init__(
        self,
        backend: ApiBackend,
        token: str,
        invoke: Callable | None = None,
        allowed_origins: Iterable[str] = (),
        allowed_hosts: Iterable[str] = (),
        pairing=None,
        limits: dict[str, Any] | None = None,
        allow_local_links: bool | Callable[[], bool] = False,
    ):
        self.backend, self.token = backend, token
        self.allow_local_links = allow_local_links  # a bool, or a function giving one (so a setting works at once)
        from core.net import api_limits  # not at the top: this file also runs as a script, before the path is set

        self.limits = limits if limits is not None else api_limits.clean_limits(None)  # see core.net.api_limits
        self.rate = api_limits.RateLimiter()
        self.scheme = "http"  # the server sets "https" when it serves TLS; an Origin must match it to be same-origin
        self.pairing = pairing  # core.net.pairing.PairingBook: limited tokens for phones
        self.allowed_hosts = {h.strip().lower() for h in allowed_hosts if h and h.strip()}
        self.invoke = invoke or (lambda fn: fn())
        self.allowed_origins = set(allowed_origins)
        self._idem: dict[str, tuple[float, str, int, Any]] = {}  # see handle(): replayed answers for Idempotency-Key
        self._idem_lock = threading.Lock()

    # ---- security ------------------------------------------------------------------------------------
    def check_headers(self, headers: dict[str, str], needs_auth: bool = True) -> str:
        """Raises ApiError, or returns "full" (the API token), "device" (a pairing token) or "none" (no auth needed)."""
        host = _host_only(headers.get("host") or "")
        if (
            host not in LOOPBACK_HOSTS
            and host not in self.allowed_hosts
            and "*" not in self.allowed_hosts
            and not ("@lan" in self.allowed_hosts and _lan_ip(host))
        ):
            raise ApiError(403, "Host not allowed")
        origin = headers.get("origin")
        parsed_origin = urlparse(origin) if origin else None
        same_origin = (
            parsed_origin is not None
            and parsed_origin.scheme.lower() == self.scheme
            and parsed_origin.netloc.lower() == (headers.get("host") or "").strip().lower()
        )
        if origin and origin not in self.allowed_origins and not same_origin:
            raise ApiError(403, "Origin not allowed")
        if not needs_auth:
            return "none"
        scheme, _, supplied = (headers.get("authorization") or "").strip().partition(" ")
        supplied = supplied.strip()
        if scheme.lower() == "bearer" and supplied:
            if hmac.compare_digest(supplied.encode("utf-8", "replace"), self.token.encode("utf-8", "replace")):
                return "full"
            if self.pairing is not None and self.pairing.valid(supplied):
                return "device"
        raise ApiError(401, "Missing or wrong API token")

    # ---- routing -------------------------------------------------------------------------------------
    IDEMPOTENCY_SECONDS = 600
    IDEMPOTENCY_MAX = 256

    def handle(self, method: str, raw_path: str, headers: dict[str, str], body: bytes = b"") -> tuple[int, Any]:
        """Answer one request. A ``POST /v1/downloads`` that carries an ``Idempotency-Key`` header is run once: a retry
        with the same key (and the same body) gets the first answer back instead of adding the links again."""
        key = (headers.get("idempotency-key") or "").strip()
        if not key or method != "POST" or urlparse(raw_path).path.rstrip("/") != "/v1/downloads":
            return self._handle(method, raw_path, headers, body)
        if len(key) > 80:
            return 400, {"error": "Idempotency-Key may be at most 80 characters"}
        who = (headers.get("authorization") or "") + "\0" + key  # the token is hashed, never stored
        slot = hashlib.sha256(who.encode()).hexdigest()
        digest = hashlib.sha256(body).hexdigest()
        with self._idem_lock:  # keyed requests run one at a time, so a racing retry cannot add twice
            now = time.monotonic()
            for stale in [k for k, v in self._idem.items() if v[0] < now]:
                del self._idem[stale]
            hit = self._idem.get(slot)
            if hit is not None:
                if hit[1] != digest:
                    return 422, {"error": "This Idempotency-Key was already used with different content"}
                return hit[2], dict(hit[3]) if isinstance(hit[3], dict) else hit[3]
            status, payload = self._handle(method, raw_path, headers, body)
            if status == 200:
                while len(self._idem) >= self.IDEMPOTENCY_MAX:
                    self._idem.pop(next(iter(self._idem)))
                self._idem[slot] = (now + self.IDEMPOTENCY_SECONDS, digest, status, payload)
            return status, payload

    def _handle(self, method: str, raw_path: str, headers: dict[str, str], body: bytes = b"") -> tuple[int, Any]:
        try:
            url = urlparse(raw_path)
            path = url.path.rstrip("/") or "/"
            if not path.startswith("/v1"):
                raise ApiError(404, "Unknown route")
            route = path[3:] or "/"
            scope = self.check_headers(headers, needs_auth=route != "/health")
            client = self._client_key(headers, scope)
            limits = self.limits.get(scope)
            if limits is not None:
                self._take(client, "requests", 1, limits.requests_per_minute, "requests")
            if headers.get("x-mdu-client") == "extension":
                note_extension_seen()
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            data = self._json(body) if method in ("POST", "PUT", "DELETE") and body else {}
            if scope == "device":
                from core.net.pairing import device_allowed, read_only_allowed

                supplied = (headers.get("authorization") or "").partition(" ")[2].strip()
                if (
                    self.pairing is not None
                    and self.pairing.is_read_only(supplied)
                    and not read_only_allowed(method, route)
                ):
                    raise ApiError(403, "This device may only look at the status and the queue")
                if not device_allowed(method, route):
                    raise ApiError(403, "This device may only add links, watch the queue and pause or resume")
                if route == "/downloads" and method == "POST":
                    data = {"urls": data.get("urls")}  # no folder, headers, mirrors or other options from a phone
            one_device = route.startswith("/pair/") and method == "DELETE"
            if one_device or (route == "/pair" and method == "GET"):
                if scope != "full" or self.pairing is None:
                    raise ApiError(403, "Pairing is managed with the main API token")
                if method == "GET":
                    return 200, {"devices": self.pairing.devices()}
                if not self.pairing.revoke(route[len("/pair/") :]):
                    raise ApiError(404, "No paired device has that id")
                return 200, {"revoked": 1}
            if route == "/pair" and method in ("POST", "DELETE"):
                if scope != "full" or self.pairing is None:
                    raise ApiError(403, "Pairing is managed with the main API token")
                if method == "DELETE":
                    return 200, {"revoked": self.pairing.revoke_all()}
                return 200, {"token": self.pairing.create(read_only=bool(data.get("read_only")))}
            if limits is not None:
                self._charge_work(client, limits, method, route, query, data)
            max_queued = limits.max_queued if limits is not None else 0
            restricted = scope == "device" or headers.get("x-mdu-client") == "extension"
            if restricted and not self._local_links_allowed() and route == "/downloads" and method == "POST":
                self._refuse_local_links(data)
            if route == "/grab" or route.startswith("/grab/"):
                if restricted:
                    raise ApiError(403, "Site grabber projects are not available to this client")
                if method == "POST" and limits is not None:
                    self._take(client, "expensive", 1, limits.expensive_per_minute, "site scans")
                return 200, self._grab(method, route, query)
            return 200, self.invoke(lambda: self._dispatch(method, route, query, data, max_queued))
        except ApiError as exc:
            payload: dict[str, Any] = {"error": exc.message}
            if exc.retry_after:
                payload["retry_after"] = max(1, math.ceil(exc.retry_after))
            return exc.status, payload
        except ConnectionAbortedError:  # core.net.gui_call.Closing
            return 503, {"error": "Media Downloader is closing"}
        except TimeoutError as exc:  # core.net.gui_call.NotStarted / StillRunning (the app was busy)
            if type(exc).__name__ == "NotStarted":
                return 503, {
                    "error": "The app was busy and did not start this. Nothing was changed; try again.",
                    "retry_after": 2,
                }
            return 504, {"error": "The app is still working on this. Check the queue before trying again."}
        except Exception as exc:  # noqa: BLE001 - never let a bug kill the server thread
            LOG.exception("API error")
            return 500, {"error": f"Internal error: {type(exc).__name__}"}

    @staticmethod
    def _client_key(headers: dict[str, str], scope: str) -> str:
        """Who is calling: the scope plus a short hash of the token, so each paired device is counted on its own."""
        token = (headers.get("authorization") or "").strip().partition(" ")[2].strip()
        return f"{scope}:{hashlib.sha256(token.encode('utf-8', 'replace')).hexdigest()[:12]}"

    def _take(self, client: str, kind: str, amount: int, limit: int, what: str) -> None:
        wait = self.rate.take(client, kind, amount, limit)
        if wait:
            raise ApiError(429, f"Too many {what}: at most {limit} a minute. Try again later.", retry_after=wait)

    def _charge_work(self, client: str, limits, method: str, route: str, query: dict, data: dict) -> None:
        """Count what a request will ask the app to do, before doing any of it."""
        from core.downloads import torrent

        listed = data.get("urls") if "urls" in data else data.get("sources") if "sources" in data else None
        if listed is None:
            single = data.get("url") if "url" in data else data.get("source")
            listed = [single] if single is not None else []
        count = len(listed) if isinstance(listed, list) else 0
        if method == "POST" and route in ("/downloads", "/torrents"):
            self._take(client, "urls", max(count, 1), limits.urls_per_minute, "links")
            torrents = (
                count
                if route == "/torrents"
                else sum(1 for u in listed if isinstance(u, str) and torrent.is_torrent_link(u))
                if isinstance(listed, list)
                else 0
            )
            if torrents:
                self._take(client, "expensive", torrents, limits.expensive_per_minute, "torrent additions")
        elif (method == "PUT" and route == "/torrents/settings") or (
            method == "GET" and route == "/history" and query.get("q")
        ):
            self._take(client, "expensive", 1, limits.expensive_per_minute, "searches and settings changes")

    @staticmethod
    def _json(body: bytes) -> dict:
        try:
            data = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "Body must be JSON") from None
        if not isinstance(data, dict):
            raise ApiError(400, "Body must be a JSON object")
        return data

    def _dispatch(self, method: str, route: str, query: dict, data: dict, max_queued: int = 0) -> Any:
        mgr = self.backend.manager()
        if route == "/health" and method == "GET":
            return {"ok": True}
        if route == "/status" and method == "GET":
            status = {
                "app": "Media Downloader Ultra",
                "version": self.backend.version,
                "counts": mgr.summary_counts(),
                "paused": bool(getattr(mgr, "queue_paused", False)),
            }
            try:
                hub = self.backend.torrents()
                status["torrents"] = hub.activity() if hasattr(hub, "activity") else {}
            except Exception:  # noqa: BLE001 - torrents are optional here
                status["torrents"] = {}
            return status
        if route == "/stats" and method == "GET":
            return self._stats(mgr)
        if route == "/window/show" and method == "POST":
            if not self.backend.show_window():
                raise ApiError(501, "There is no window: this is the headless server")
            return {"shown": True}
        if route == "/downloads" and method == "GET":
            wanted = {s.strip().lower() for s in (query.get("status") or "").split(",") if s.strip()}
            try:
                limit = max(1, min(5000, int(query.get("limit", 1000))))
                offset = max(0, int(query.get("offset", 0)))
            except ValueError:
                raise ApiError(400, "limit and offset must be numbers") from None
            rows = [
                (i, it)
                for i, it in list(mgr.queue_items.items())
                if not wanted or str(it.get("status", "")).lower() in wanted
            ]
            return {"items": [public_item(i, it) for i, it in rows[offset : offset + limit]], "total": len(rows)}
        if route == "/downloads" and method == "POST":
            return {"items": self._add(mgr, data, max_queued)}
        if route == "/queues" and method == "GET":
            return {"queues": mgr.queue_summary()}
        if route == "/queues" and method == "PUT":
            if not isinstance(data.get("queues"), dict):
                raise ApiError(400, '"queues" must be an object of {name: {max_concurrent, paused, days, start, end}}')
            mgr.set_queue_settings(data["queues"])
            return {"queues": mgr.queue_summary()}
        m = re.fullmatch(r"/downloads/([\w\-]+)(?:/(pause|resume|cancel|retry|activity|explain))?", route)
        if m:
            item_id, action = m.groups()
            item = mgr.get_item(item_id)
            if item is None:
                raise ApiError(404, "No such download")
            if action == "explain":
                if method != "GET":
                    raise ApiError(405, "The explanation can only be read")
                return {"id": item_id, "reasons": mgr.explain(item_id)}
            if action == "activity":
                if method != "GET":
                    raise ApiError(405, "The activity list can only be read")
                return {"id": item_id, "events": mgr.activity_for(item_id)}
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
                raise ApiError(400, "limit must be a number") from None
            return {"entries": self.backend.history(query.get("q", ""), limit)}
        if route.startswith("/torrents"):
            return self._torrents(method, route, query, data)
        raise ApiError(404 if route != "/" else 400, "Unknown route or method")

    @staticmethod
    def _stats(mgr) -> dict:
        """Live numbers: the combined speed of what is downloading now, who is downloading, and the counts."""
        active = []
        total = 0.0
        for item_id, item in list(mgr.queue_items.items()):
            if item.get("status") != "Downloading":
                continue
            speed = item.get("speed")
            speed = float(speed) if isinstance(speed, (int, float)) and math.isfinite(speed) and speed > 0 else 0.0
            total += speed
            active.append({"id": item_id, "title": item.get("title"), "speed": speed, "eta": item.get("eta")})
        return {
            "speed_bytes_per_second": total,
            "active": active,
            "counts": mgr.summary_counts(),
            "paused": bool(getattr(mgr, "queue_paused", False)),
        }

    # ---- site grabber projects (they need no window, so they run on the request thread) ---------------
    GRAB_RUN_SECONDS = 120.0

    def _grab(self, method: str, route: str, query: dict) -> Any:
        from core.net import grabber_projects as gp
        from core.net.grabber import GrabError

        def project_json(p) -> dict:
            return {
                "id": p.id,
                "name": p.name,
                "url": p.url,
                "settings": p.settings,
                "last_run": p.last_run,
                "last_report": p.last_report,
            }

        try:
            if route == "/grab/projects" and method == "GET":
                return {"projects": [project_json(p) for p in gp.list_projects()]}
            m = re.fullmatch(r"/grab/projects/(\d+)(/run)?", route)
            if m is None:
                raise ApiError(404, "Unknown route or method")
            pid = int(m.group(1))
            if m.group(2) is None and method == "GET":
                try:
                    limit = max(1, min(5000, int(query.get("limit", 500))))
                except ValueError:
                    raise ApiError(400, "limit must be a number") from None
                links = gp.load_results(pid)
                kind = query.get("kind", "")
                shown = [link for link in links if not kind or link.kind == kind]
                return {
                    "project": project_json(gp.get_project(pid)),
                    "total": len(links),
                    "links": [
                        {"url": l.url, "name": l.name, "kind": l.kind, "size": l.size, "text": l.text}
                        for l in shown[:limit]
                    ],
                }
            if m.group(2) and method == "POST":
                deadline = time.monotonic() + self.GRAB_RUN_SECONDS
                result = gp.run_project(pid, should_stop=lambda: time.monotonic() > deadline)
                finished = time.monotonic() <= deadline
                return {
                    "finished": finished,
                    "saved": finished,
                    "found": len(result.links),
                    "new": result.new,
                    "gone": result.gone,
                    "pages_read": result.report.pages_read,
                    "pages_failed": result.report.pages_failed,
                    "stopped_at_limit": result.report.stopped_at_limit,
                }
            raise ApiError(404, "Unknown route or method")
        except gp.ProjectError as exc:
            raise ApiError(404, str(exc)) from exc
        except GrabError as exc:
            raise ApiError(502, f"The site could not be read: {exc}") from exc

    # ---- torrents ---------------------------------------------------------------------------------
    def _torrent_engine(self):
        from core.downloads import torrent

        try:
            return self.backend.torrents().engine()
        except torrent.TorrentError as exc:
            raise ApiError(501, str(exc)) from exc

    @staticmethod
    def _public_settings(settings: dict) -> dict:
        """Torrent settings for a client: the proxy password is never sent back (only whether one is set)."""
        out = dict(settings)
        out["proxy_password_set"] = bool(out.get("proxy_password"))
        out["proxy_password"] = ""
        return out

    def _torrents(self, method: str, route: str, query: dict, data: dict) -> Any:
        from core.downloads import torrent

        hub = self.backend.torrents()
        try:
            if route == "/torrents/settings":
                if method == "GET":
                    return {"settings": self._public_settings(hub.settings())}
                if method == "PUT":
                    if not isinstance(data.get("settings"), dict):
                        raise ApiError(400, '"settings" must be an object')
                    changes = {k: v for k, v in data["settings"].items() if k != "proxy_password_set"}
                    if (
                        changes.get("proxy_password") == ""
                        and "proxy_password" in changes
                        and data["settings"].get("proxy_password_set")
                    ):
                        changes.pop("proxy_password")  # an unchanged, hidden password is not an order to clear it
                    return {"settings": self._public_settings(hub.update_settings({**hub.settings(), **changes}))}
            if route == "/torrents" and method == "GET":
                engine = self._torrent_engine()
                return {
                    "torrents": [torrent.public_torrent(t) for t in engine.torrents()],
                    "status": engine.global_status(),
                }
            if route == "/torrents" and method == "POST":
                return {"items": self._add_torrents(data)}
            m = re.fullmatch(r"/torrents/([0-9a-f]{40}|[0-9a-f]{64})(?:/([a-z\-]+))?", route)
            if m:
                engine = self._torrent_engine()
                ident, action = m.groups()
                if action is None and method == "GET":
                    return engine.detail(ident)
                if action is None and method == "DELETE":
                    engine.remove(ident, delete_files=query.get("files") in ("1", "true", "yes"))
                    return {"removed": ident}
                if action and method == "POST":
                    extra = torrent.apply_action(engine, ident, action, data)
                    row: dict[str, Any] = next((t for t in engine.torrents() if t["id"] == ident), {})
                    return {**torrent.public_torrent(row), **(extra or {})}
        except torrent.TorrentError as exc:
            raise ApiError(400, str(exc)) from exc
        raise ApiError(404, "Unknown route or method")

    def _add_torrents(self, data: dict, sources: list | None = None) -> list[dict]:
        from core.downloads import torrent

        sources = (
            sources
            if sources is not None
            else data.get("sources")
            if "sources" in data
            else ([data["source"]] if "source" in data else None)
        )
        if not isinstance(sources, list) or not sources or not all(isinstance(s, str) for s in sources):
            raise ApiError(400, '"sources" must be a non-empty list of magnet links, .torrent links or file paths')
        if len(sources) > MAX_URLS:
            raise ApiError(400, f"At most {MAX_URLS} torrents per request")
        folder = data.get("folder")
        if folder is not None and not isinstance(folder, str):
            raise ApiError(400, '"folder" must be text')
        folder = resolve_folder(folder, self.backend.default_folder())
        trackers = data.get("trackers") or []
        if not isinstance(trackers, list) or not all(isinstance(t, str) for t in trackers):
            raise ApiError(400, '"trackers" must be a list of addresses')
        priorities = data.get("file_priorities")
        if priorities is not None and (
            len(sources) != 1
            or not isinstance(priorities, list)
            or not all(isinstance(p, int) and 0 <= p <= 7 for p in priorities)
        ):
            raise ApiError(400, '"file_priorities" is a list of 0-7 and works with exactly one source')
        engine = self._torrent_engine()
        out = []
        for source in sources:
            try:
                ident = engine.add(
                    source.strip(),
                    folder or "",
                    paused=data.get("paused") if isinstance(data.get("paused"), bool) else None,
                    sequential=data.get("sequential") if isinstance(data.get("sequential"), bool) else None,
                    label=str(data.get("label") or ""),
                    file_priorities=priorities,
                    trackers=trackers,
                    force_start=bool(data.get("force_start")),
                )
                row = next((t for t in engine.torrents() if t["id"] == ident), {"id": ident})
                item = torrent.public_torrent({**row, "url": source}) | {"url": source}
                if getattr(engine, "last_add_was_duplicate", False):
                    item["duplicate"] = True  # already in the list: nothing was added
                    item["note"] = "Already in the torrent list"
                out.append(item)
            except torrent.TorrentError as exc:
                out.append({"url": source, "kind": "torrent", "status": "Rejected", "error": str(exc)})
        return out

    def _local_links_allowed(self) -> bool:
        flag = self.allow_local_links
        return bool(flag() if callable(flag) else flag)

    @staticmethod
    def _refuse_local_links(data: dict) -> None:
        """Phones and the browser extension may not make the app fetch from this computer or the local network.

        The desktop user and the main token can (people download from their own NAS); this is the "a paired phone or a
        web page makes the app reach an internal service" case. The setting ``api_allow_local_links`` lifts it.
        """
        from urllib.parse import urlparse

        from core.net.netpolicy import _host_is_internal

        urls = data.get("urls") if "urls" in data else ([data["url"]] if "url" in data else None)
        for u in urls if isinstance(urls, list) else []:
            if not isinstance(u, str):
                continue
            try:
                host = urlparse(u.strip()).hostname or ""
            except ValueError:
                continue
            if _host_is_internal(host):
                raise ApiError(
                    403,
                    "Links to this computer or the local network are not accepted from phones or the browser "
                    'extension. Turn on "Allow local-network links from phones and the extension" in Settings.',
                )

    def _add(self, mgr, data: dict, max_queued: int = 0) -> list[dict]:
        urls = data.get("urls") if "urls" in data else ([data["url"]] if "url" in data else None)
        if not isinstance(urls, list) or not urls or not all(isinstance(u, str) for u in urls):
            raise ApiError(400, '"urls" must be a non-empty list of links')
        if len(urls) > MAX_URLS:
            raise ApiError(400, f"At most {MAX_URLS} links per request")
        from core.downloads import torrent

        torrent_links = [u.strip() for u in urls if torrent.is_torrent_link(u)]
        torrent_items: list[dict] = []
        if torrent_links:
            urls = [u for u in urls if not torrent.is_torrent_link(u)]
            if not urls:
                return self._add_torrents(data, torrent_links)
        from core.utils import validate_url

        good: list[str] = []
        rejected: list[Any] = []
        for u in urls:
            ok, checked = validate_url(u.strip())
            (good if ok else rejected).append(checked if ok else u)
        if not good:
            raise ApiError(400, "No valid http(s) links given")
        if max_queued:
            waiting = sum(1 for it in mgr.queue_items.values() if it.get("status") not in FINISHED_STATUSES)
            if waiting + len(good) > max_queued:
                raise ApiError(
                    429,
                    f"The queue already holds {waiting} unfinished downloads; the API may leave at most "
                    f"{max_queued} waiting. Wait for some to finish or remove some.",
                )
        folder = data.get("folder")
        if folder is not None and not isinstance(folder, str):
            raise ApiError(400, '"folder" must be text')
        folder = resolve_folder(folder, self.backend.default_folder())
        extra = {}
        if data.get("sha256") not in (None, ""):
            from core.utils import normalize_sha256

            if len(good) != 1:
                raise ApiError(400, '"sha256" works with exactly one link')
            extra["sha256"] = normalize_sha256(data["sha256"])
            if not extra["sha256"]:
                raise ApiError(400, '"sha256" must be 64 hexadecimal digits')
        if data.get("queue") not in (None, ""):
            if not isinstance(data["queue"], str):
                raise ApiError(400, '"queue" must be text')
            extra["queue"] = data["queue"]
        if data.get("find_checksum") is True:
            extra["find_checksum"] = True
        if data.get("allow_duplicates") is True:
            extra["allow_duplicates"] = True
        mirrors = data.get("mirrors")
        if mirrors is not None:
            if (
                not isinstance(mirrors, list)
                or len(mirrors) > 8
                or len(good) != 1
                or not all(isinstance(m, str) and m.startswith(("http://", "https://")) for m in mirrors)
            ):
                raise ApiError(400, '"mirrors" must be a list of up to 8 http(s) links and works with exactly one url')
            extra["mirrors"] = mirrors
        headers = clean_request_headers(data.get("headers"))
        if headers:
            extra["headers"] = headers
        if torrent_links:  # everything is checked: only now is anything added
            torrent_items = self._add_torrents(data, torrent_links)
        ids = self.backend.add_urls(good, folder or None, **extra)
        out = [public_item(i, mgr.get_item(i) or {}) for i in ids]
        for u in rejected:
            out.append({"url": u, "status": "Rejected", "error": "Not a valid http(s) link"})
        for u, reason in self.backend.last_duplicates():
            out.append(
                {
                    "url": u,
                    "status": "Rejected",
                    "error": f"Duplicate: {reason}. Send allow_duplicates: true to add it anyway.",
                }
            )
        return out + torrent_items


class _Handler(BaseHTTPRequestHandler):
    service: ApiService = None  # type: ignore[assignment]  # set per server
    protocol_version = "HTTP/1.1"
    timeout = 15  # seconds an idle connection may hold a handler (a body that never arrives, a stalled client)

    def log_message(self, *args):  # silence the default stderr access log
        pass

    def _run(self, method: str) -> None:
        if self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            return self._send(411, {"error": "Send a Content-Length; chunked bodies are not accepted"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self.close_connection = True
            return self._send(400, {"error": "Bad Content-Length"})
        if length < 0:
            self.close_connection = True
            return self._send(400, {"error": "Bad Content-Length"})
        if length > MAX_BODY:
            self.close_connection = True
            return self._send(413, {"error": "Body too large"})
        try:
            body = self.rfile.read(length) if length else b""
        except OSError:  # timed out or the client went away mid-body
            self.close_connection = True
            return
        if len(body) < length:
            self.close_connection = True
            return self._send(400, {"error": "Incomplete body"})
        headers = {k.lower(): v for k, v in self.headers.items()}
        status, payload = self.service.handle(method, self.path, headers, body)
        self._send(status, payload)

    def _send(self, status: int, payload: Any) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        if status == 429 and isinstance(payload, dict) and payload.get("retry_after"):
            self.send_header("Retry-After", str(int(payload["retry_after"])))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):  # noqa: N802
        if self.path.split("?", 1)[0] in ("/", "/console"):
            return self._console()
        self._run("GET")

    def _console(self) -> None:
        """The browser console page: static, holds no data, checked against the same Host rules as the API."""
        from core.net.webconsole import CSP, PAGE

        try:
            self.service.check_headers({k.lower(): v for k, v in self.headers.items()}, needs_auth=False)
        except ApiError as exc:
            return self._send(exc.status, {"error": exc.message})
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(PAGE)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(PAGE)

    def do_POST(self):
        self._run("POST")  # noqa: E704,N802

    def do_DELETE(self):
        self._run("DELETE")  # noqa: E704,N802

    def do_PUT(self):
        self._run("PUT")  # noqa: E704,N802


class _Server(ThreadingHTTPServer):
    """One listener per port (Windows would otherwise let a second program share it) and at most 64 live clients."""

    daemon_threads = True
    request_queue_size = 32
    MAX_CLIENTS = 64

    def __init__(self, *args, **kwargs):
        self._slots = threading.BoundedSemaphore(self.MAX_CLIENTS)
        self._busy = 0
        self._idle = threading.Condition()
        super().__init__(*args, **kwargs)

    def server_bind(self):
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if sys.platform == "win32" and exclusive is not None:
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        super().server_bind()

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self._refuse(request)  # too many open connections
            return
        with self._idle:
            self._busy += 1
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._finished()
            raise

    def _refuse(self, request) -> None:
        """Answer 503 with Retry-After on a plain connection (a TLS client has not shaken hands yet, so it only sees
        the connection close), then close."""
        if not self.socket.__class__.__name__.startswith("SSL"):
            try:
                request.settimeout(1.0)
                request.sendall(
                    b"HTTP/1.1 503 Service Unavailable\r\nRetry-After: 1\r\nContent-Length: 0\r\n"
                    b"Connection: close\r\n\r\n"
                )
            except OSError:
                pass
        self.shutdown_request(request)

    def _finished(self) -> None:
        self._slots.release()
        with self._idle:
            self._busy -= 1
            self._idle.notify_all()

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._finished()

    def wait_idle(self, timeout: float) -> bool:
        """Block until no request is being handled, or ``timeout`` seconds passed; True when idle."""
        with self._idle:
            return self._idle.wait_for(lambda: self._busy == 0, timeout)

    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        if isinstance(error, (ssl.SSLError, ConnectionError, TimeoutError)):  # a failed handshake or a dropped client
            LOG.debug("API connection from %s ended: %s", client_address[0], error)
            return
        super().handle_error(request, client_address)


class ApiServer:
    def __init__(
        self, service: ApiService, port: int = DEFAULT_PORT, host: str = "127.0.0.1", tls: tuple[str, str] | None = None
    ):
        """``tls=(certificate, key)`` serves HTTPS (TLS 1.2 or newer) instead of HTTP."""
        self.service, self.port, self.host, self.tls = service, port, host, tls
        self._httpd: _Server | None = None
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._httpd is not None

    def start(self) -> int:
        """Start listening on 127.0.0.1; returns the real port (use 0 to pick a free one)."""
        if self._httpd:
            return self.port
        handler = type("Handler", (_Handler,), {"service": self.service})
        self._httpd = _Server((self.host, self.port), handler)
        if self.tls:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            try:
                context.load_cert_chain(self.tls[0], self.tls[1])
            except (OSError, ssl.SSLError):
                self._httpd.server_close()
                self._httpd = None
                raise
            # the handshake runs in the connection's own thread (under the handler timeout), not in the accept loop
            self._httpd.socket = context.wrap_socket(
                self._httpd.socket, server_side=True, do_handshake_on_connect=False
            )
        self.port = self._httpd.server_address[1]
        self.service.scheme = "https" if self.tls else "http"
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="mdu-api", daemon=True)
        self._thread.start()
        LOG.info("API listening on %s:%s%s", self.host, self.port, " (HTTPS)" if self.tls else "")
        return self.port

    DRAIN_SECONDS = 10.0

    def stop(self, drain: float | None = None) -> None:
        """Stop accepting, let the requests already being handled finish (up to ``drain`` seconds, default
        ``DRAIN_SECONDS``), then close. Callers shut the queue down after this returns, so no request can still be
        using it. The window passes a short time: a request waiting for the window thread cannot finish while that
        thread is stopping the server."""
        if self._httpd:
            httpd = self._httpd
            wait = self.DRAIN_SECONDS if drain is None else drain
            httpd.shutdown()  # no new connections
            if not httpd.wait_idle(wait):
                LOG.warning("API requests were still running after %.0f s; closing anyway", wait)
            httpd.server_close()
            self._httpd = self._thread = None


# ============================================================================
# mcp_server - MCP (Model Context Protocol) server for Media Downloader Ultra - stdio transport, standard library only.
# ============================================================================

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "media-downloader-ultra", "version": "1"}
WAIT_MAX_SECONDS = 300  # one tool call never blocks longer than this; the caller can ask again
WAIT_DEFAULT_SECONDS = 60
WAIT_POLL_SECONDS = 1.0

_ID = {"type": "string", "description": "Download id from list_downloads"}
TOOLS = [
    {
        "name": "add_downloads",
        "description": "Queue one or more links for download.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "urls": {"type": "array", "items": {"type": "string"}},
                "folder": {"type": "string", "description": "Optional save folder"},
            },
            "required": ["urls"],
        },
    },
    {
        "name": "list_downloads",
        "description": "List downloads in the queue, optionally filtered by status.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "description": "Comma separated: Queued, Downloading, Paused, Done, Failed, Canceled",
                }
            },
        },
    },
    {
        "name": "get_download",
        "description": "Details and progress of one download.",
        "inputSchema": {"type": "object", "properties": {"id": _ID}, "required": ["id"]},
    },
    {
        "name": "pause_download",
        "description": "Pause one download.",
        "inputSchema": {"type": "object", "properties": {"id": _ID}, "required": ["id"]},
    },
    {
        "name": "resume_download",
        "description": "Resume one download.",
        "inputSchema": {"type": "object", "properties": {"id": _ID}, "required": ["id"]},
    },
    {
        "name": "cancel_download",
        "description": "Cancel one download.",
        "inputSchema": {"type": "object", "properties": {"id": _ID}, "required": ["id"]},
    },
    {
        "name": "retry_download",
        "description": "Retry a failed download.",
        "inputSchema": {"type": "object", "properties": {"id": _ID}, "required": ["id"]},
    },
    {
        "name": "remove_download",
        "description": "Remove a download from the queue.",
        "inputSchema": {"type": "object", "properties": {"id": _ID}, "required": ["id"]},
    },
    {
        "name": "wait_for_download",
        "description": (
            "Wait until a download is Done, Failed or Canceled, or until the time limit passes (then the current "
            "state is returned with timed_out true; call again to keep waiting)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": WAIT_MAX_SECONDS},
            },
            "required": ["id"],
        },
    },
    {
        "name": "explain_download",
        "description": "Why a download failed or is waiting: the plain-language reason and what to try.",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
    },
    {
        "name": "download_activity",
        "description": "The timeline of one download (redirects, retries, connection changes).",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
    },
    {
        "name": "get_stats",
        "description": "Live numbers: combined download speed in bytes per second, the downloads running now with their speed and ETA, and the queue counts.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "show_window",
        "description": "Bring the Media Downloader window to the front (not available when the app runs without a window).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_grab_projects",
        "description": "Saved site-grabber projects (address, scan settings, when each was last scanned).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_grab_project",
        "description": "The links a saved site-grabber project found on its last scan.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "integer"},
                "kind": {"type": "string", "description": "Only this kind, such as video, archive or document"},
                "limit": {"type": "integer"},
            },
            "required": ["id"],
        },
    },
    {
        "name": "run_grab_project",
        "description": "Scan a saved site-grabber project again (up to two minutes) and report new and gone links.",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]},
    },
    {
        "name": "queue_status",
        "description": "Queue counts and whether the queue is paused.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "queue_control",
        "description": "Act on the whole queue.",
        "inputSchema": {
            "type": "object",
            "properties": {"action": {"type": "string", "enum": ["pause", "resume", "cancel", "retry-failed"]}},
            "required": ["action"],
        },
    },
    {
        "name": "search_history",
        "description": "Search finished downloads.",
        "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}}},
    },
]


class ApiRequestError(RuntimeError):
    """The Local API could not be used. ``status`` is the HTTP status the app answered with, or ``None`` when the
    app could not be reached at all."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class ApiClient:
    def __init__(self, base: str, token: str, timeout: float = 30.0, client: str = ""):
        self.base, self.token, self.timeout = base.rstrip("/"), token, timeout
        self.client = client  # "extension" when the browser's native host is calling

    def request(self, method: str, path: str, body: dict | None = None, timeout: float | None = None) -> Any:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            self.base + "/v1" + path,
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
                **({"X-MDU-Client": self.client} if self.client else {}),
            },
        )
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # the app is local: no proxy
            with opener.open(req, timeout=timeout or self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                detail = json.loads(exc.read().decode("utf-8")).get("error", "")
            except Exception:  # noqa: BLE001
                detail = ""
            exc.close()
            raise ApiRequestError(f"API returned {exc.code}: {detail}", exc.code) from None
        except (urllib.error.URLError, OSError) as exc:
            raise ApiRequestError(
                f"Media Downloader is not reachable. Open the app and enable Local API in Settings. ({exc})"
            ) from None


def wait_for_download(
    api: ApiClient,
    item_id: str,
    timeout: float,
    poll: float = WAIT_POLL_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Poll one download until it finishes or ``timeout`` seconds pass. Returns the item plus ``timed_out``.
    A missing download or an unreachable app raises (the caller reports it); the wait never runs past the limit."""
    from urllib.parse import quote

    timeout = max(1.0, min(float(timeout), float(WAIT_MAX_SECONDS)))
    deadline = clock() + timeout
    path = f"/downloads/{quote(str(item_id), safe='')}"
    while True:
        item = api.request("GET", path)
        status = item.get("status") if isinstance(item, dict) else None
        if status in FINISHED_STATUSES:
            return {**item, "timed_out": False}
        remaining = deadline - clock()
        if remaining <= 0:
            return {**(item if isinstance(item, dict) else {}), "timed_out": True}
        sleep(min(poll, remaining))


def call_tool(api: ApiClient, name: str, args: dict[str, Any]) -> Any:
    from urllib.parse import quote

    if name == "wait_for_download":
        try:
            seconds = float(args.get("timeout_seconds", WAIT_DEFAULT_SECONDS))
        except (TypeError, ValueError):
            raise RuntimeError('"timeout_seconds" must be a number') from None
        return wait_for_download(api, str(args.get("id", "")), seconds)
    if name in ("explain_download", "download_activity"):
        item_id = quote(str(args.get("id", "")), safe="")
        return api.request("GET", f"/downloads/{item_id}/{'explain' if name == 'explain_download' else 'activity'}")

    if name == "add_downloads":
        return api.request(
            "POST",
            "/downloads",
            {"urls": args.get("urls", []), **({"folder": args["folder"]} if args.get("folder") else {})},
        )
    if name == "list_downloads":
        return api.request(
            "GET", "/downloads" + (f"?status={quote(str(args['status']))}" if args.get("status") else "")
        )
    if name == "get_stats":
        return api.request("GET", "/stats")
    if name == "show_window":
        return api.request("POST", "/window/show", {})
    if name == "list_grab_projects":
        return api.request("GET", "/grab/projects")
    if name in ("get_grab_project", "run_grab_project"):
        try:
            pid = int(args.get("id"))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            raise RuntimeError('"id" must be a project number') from None
        if name == "run_grab_project":
            return api.request("POST", f"/grab/projects/{pid}/run", {}, timeout=ApiService.GRAB_RUN_SECONDS + 30)
        extra = "".join(f"&{k}={quote(str(args[k]))}" for k in ("kind", "limit") if args.get(k) not in (None, ""))
        return api.request("GET", f"/grab/projects/{pid}" + (f"?{extra[1:]}" if extra else ""))
    if name == "queue_status":
        return api.request("GET", "/status")
    if name == "queue_control":
        action = str(args.get("action", ""))
        if action not in ("pause", "resume", "cancel", "retry-failed"):
            raise RuntimeError('"action" must be one of: pause, resume, cancel, retry-failed')
        return api.request("POST", f"/queue/{action}")
    if name == "search_history":
        return api.request("GET", f"/history?q={quote(str(args.get('query', '')))}&limit={int(args.get('limit', 20))}")
    if name in (
        "get_download",
        "pause_download",
        "resume_download",
        "cancel_download",
        "retry_download",
        "remove_download",
    ):
        item_id = quote(str(args.get("id", "")), safe="")
        if name == "get_download":
            return api.request("GET", f"/downloads/{item_id}")
        if name == "remove_download":
            return api.request("DELETE", f"/downloads/{item_id}")
        return api.request("POST", f"/downloads/{item_id}/{name.split('_')[0]}")
    raise KeyError(name)


def handle_message(msg: dict, api: ApiClient) -> dict | None:
    """One JSON-RPC message in, one response (or None for notifications) out."""
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:  # notification (notifications/initialized, ...)
        return None

    def ok(result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def err(code, text):
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": text}}

    if method == "initialize":
        return ok({"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {}}, "serverInfo": SERVER_INFO})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": TOOLS})
    if method == "tools/call":
        raw_params = msg.get("params")
        params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
        name, args = params.get("name"), params.get("arguments")
        if args is None:
            args = {}
        if name not in {t["name"] for t in TOOLS}:
            return err(-32602, f"Unknown tool: {name}")
        if not isinstance(args, dict):
            return err(-32602, "arguments must be an object")
        try:
            result = call_tool(api, name, args)
            return ok({"content": [{"type": "text", "text": json.dumps(result, indent=2)}], "isError": False})
        except Exception as exc:  # noqa: BLE001 - report tool failures to the model, not as protocol errors
            text = str(exc)
            if isinstance(exc, ApiRequestError) and exc.status in (401, 403) and not text.endswith("."):
                text += ". The API token was missing or refused: set MDU_API_TOKEN, or start the app so its token file exists."
            return ok({"content": [{"type": "text", "text": text}], "isError": True})
    return err(-32601, f"Method not found: {method}")


def default_token_path() -> Path:
    from core.base import API_TOKEN_PATH

    return API_TOKEN_PATH


def mcp_main(stdin=None, stdout=None) -> int:
    streams: Any = (sys.stdin, sys.stdout) if stdin is None and stdout is None else ()
    for stream in streams:
        try:
            stream.reconfigure(encoding="utf-8")  # the Windows console default (cp1252) breaks non-Latin titles
        except (AttributeError, ValueError, OSError):
            pass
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
            incoming = json.loads(line)
            if isinstance(incoming, list):  # a JSON-RPC batch
                replies = [r for r in (handle_message(m, api) for m in incoming) if r is not None]
                response = replies or (
                    {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
                    if not incoming
                    else None
                )
            else:
                response = handle_message(incoming, api)
        except ValueError:
            response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if response is not None:
            stdout.write(json.dumps(response) + "\n")
            stdout.flush()
    return 0


# ============================================================================
# native_host - Native-messaging host for the browser extension (Qt-free, standard library only).
# ============================================================================

MAX_MESSAGE = 1024 * 1024  # browsers cap host -> browser at 1 MB; we cap the other way too
HOST_NAME = "com.mdu.host"


def read_message(stream: BinaryIO) -> dict | None:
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


def _read_token() -> str:
    token = os.environ.get("MDU_API_TOKEN", "")
    if not token:
        from core.base import API_TOKEN_PATH

        try:
            token = Path(API_TOKEN_PATH).read_text(encoding="utf-8").strip()
        except OSError:
            token = ""
    return token


def _client(base: str | None = None, token: str | None = None):
    from core.system.integration import ApiClient

    if token is None:
        token = _read_token()
    if base is None:
        base = os.environ.get("MDU_API_URL") or f"http://127.0.0.1:{os.environ.get('MDU_API_PORT', '8765')}"
    return ApiClient(base, token, timeout=15.0, client="extension")


def start_command() -> list[str]:
    """How to start the app's headless service (no window) from the native host."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--serve"]
    return [sys.executable, str(Path(__file__).resolve()), "serve"]


def start_on_demand_enabled() -> bool:
    """The opt-in setting; read straight from the settings file because the host loads no Qt or app code."""
    try:
        from core.base import CONFIG_PATH

        return bool(json.loads(Path(CONFIG_PATH).read_text(encoding="utf-8")).get("start_app_for_browser", False))
    except (OSError, ValueError, ImportError, AttributeError):
        return False


def start_service(command: list[str] | None = None) -> bool:
    """Start the headless service detached from the browser; True if the process started."""
    import subprocess

    flags: Any = 0
    if sys.platform == "win32":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    try:
        process = subprocess.Popen(
            command or start_command(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            close_fds=True,
            **({} if sys.platform == "win32" else {"start_new_session": True}),
        )  # type: ignore[call-overload]
        # Reap the child when it ends (no zombie, no "still running" warning); it stays detached and keeps
        # running if this process exits first.
        threading.Thread(target=process.wait, daemon=True).start()
        return True
    except OSError:
        return False


def ensure_running(
    api,
    wait: float = 20.0,
    starter: Callable[[], bool] | None = None,
    enabled: bool | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """True when the app answers; with the opt-in on, starts the service when it does not and waits for it."""
    try:
        api.request("GET", "/status")
        return True
    except RuntimeError as exc:
        if "not reachable" not in str(exc):
            return True  # it answered with an error (bad token, etc.): not our case to fix
    if not (start_on_demand_enabled() if enabled is None else enabled):
        return False
    if not (starter or start_service)():
        return False
    waited = 0.0
    while waited < wait:
        sleep(0.5)
        waited += 0.5
        try:
            api.request("GET", "/status")
            return True
        except RuntimeError as exc:
            if "401" in str(exc) or "token" in str(exc).lower():
                # A service that has just started creates the token file; a host started before that has none.
                fresh = _read_token()
                if fresh and fresh != getattr(api, "token", fresh):
                    api.token = fresh
            continue
    return False


def handle(message: dict[str, Any], api) -> dict[str, Any]:
    kind = message.get("type")
    try:
        if kind == "add" and not ensure_running(api):
            return {
                "ok": False,
                "error": "Media Downloader is not running. Open the app, or turn on "
                '"Start Media Downloader for the browser extension" in Settings.',
            }
        if kind == "status":
            return {"ok": True, "status": api.request("GET", "/status")}
        if kind == "queue":
            return {"ok": True, **api.request("GET", "/downloads")}
        if kind == "add":
            urls = message.get("urls")
            if not isinstance(urls, list) or not urls or not all(isinstance(u, str) for u in urls):
                return {"ok": False, "error": "urls must be a non-empty list"}
            body: dict[str, Any] = {"urls": urls}
            if isinstance(message.get("folder"), str) and message["folder"]:
                body["folder"] = message["folder"]
            if isinstance(message.get("headers"), dict) and message["headers"]:
                body["headers"] = message["headers"]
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


def native_host_main() -> int:
    if sys.platform == "win32":
        import msvcrt

        msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
        msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
    protocol_in, protocol_out = sys.stdin.buffer, sys.stdout.buffer
    # stdout carries the protocol: anything else that prints (a library at import time) must not corrupt it.
    sys.stdout = sys.stderr if sys.stderr is not None else open(os.devnull, "w")
    serve(protocol_in, protocol_out)
    return 0


# ============================================================================
# browser_integration - Registers the native-messaging host with Chrome, Edge, Brave and Firefox (Windows registry; manifest files elsewhere).
# ============================================================================

FIREFOX_ID = "mdu@isomerph.github.io"
CHROMIUM_KEYS = {
    "Chrome": r"Software\Google\Chrome\NativeMessagingHosts",
    "Edge": r"Software\Microsoft\Edge\NativeMessagingHosts",
    "Brave": r"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts",
    "Firefox": r"Software\Mozilla\NativeMessagingHosts",
}

_LINUX_HOST_DIRS = {
    "Chrome": ".config/google-chrome/NativeMessagingHosts",
    "Edge": ".config/microsoft-edge/NativeMessagingHosts",
    "Brave": ".config/BraveSoftware/Brave-Browser/NativeMessagingHosts",
    "Firefox": ".mozilla/native-messaging-hosts",
}
_MAC_HOST_DIRS = {
    "Chrome": "Library/Application Support/Google/Chrome/NativeMessagingHosts",
    "Edge": "Library/Application Support/Microsoft Edge/NativeMessagingHosts",
    "Brave": "Library/Application Support/BraveSoftware/Brave-Browser/NativeMessagingHosts",
    "Firefox": "Library/Application Support/Mozilla/NativeMessagingHosts",
}


def host_manifest_dirs(platform: str | None = None, home: Path | None = None) -> dict[str, Path]:
    """Where each browser looks for native-messaging manifests on macOS and Linux (Windows uses the registry: empty)."""
    platform = sys.platform if platform is None else platform
    if platform == "darwin":
        table = _MAC_HOST_DIRS
    elif platform.startswith("linux"):
        table = _LINUX_HOST_DIRS
    else:
        return {}
    root = Path(home) if home is not None else Path.home()
    return {browser: root / rel for browser, rel in table.items()}


def extension_dir() -> Path:
    """The unpacked extension that ships next to the app."""
    here = Path(__file__).resolve()
    for base in (here.parents[3], Path(getattr(sys, "_MEIPASS", here.parents[3])), Path(sys.executable).parent):
        if (base / "extension" / "manifest.json").exists():
            return base / "extension"
    return here.parents[3] / "extension"


def extension_id(manifest_key_b64: str) -> str:
    """Chromium derives an extension's id from its public key: sha256, first 16 bytes, hex digits -> a..p."""
    digest = hashlib.sha256(base64.b64decode(manifest_key_b64)).hexdigest()[:32]
    return "".join(chr(ord("a") + int(c, 16)) for c in digest)


def chromium_extension_ids() -> list[str]:
    """Every Chromium extension id the host may serve: the one derived from the manifest key (an unpacked copy),
    plus any listed one per line in ``extension/store_ids.txt`` (a Web Store build, which has no key)."""
    ids: list[str] = []
    folder = extension_dir()
    try:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        if manifest.get("key"):
            ids.append(extension_id(manifest["key"]))
    except (OSError, ValueError):
        pass
    try:
        for line in (folder / "store_ids.txt").read_text(encoding="utf-8").splitlines():
            line = line.strip().lower()
            if re.fullmatch(r"[a-p]{32}", line) and line not in ids:
                ids.append(line)
    except OSError:
        pass
    return ids


def chromium_extension_id() -> str:
    ids = chromium_extension_ids()
    if not ids:
        raise OSError("The extension has no key and no store id, so its browser id is unknown.")
    return ids[0]


def host_command() -> list[str]:
    """How the browser should start the host."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--native-host"]
    main_py = Path(__file__).resolve().parents[2] / "ui" / "main.py"
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").exists():
        exe = exe.with_name("python.exe")  # pythonw has no stdin/stdout, which the host needs
    return [str(exe), str(main_py), "--native-host"]


def launcher_text(windows: bool | None = None) -> str:
    cmd = host_command()
    if sys.platform == "win32" if windows is None else windows:
        return "@echo off\r\n" + " ".join(f'"{c}"' for c in cmd) + "\r\n"
    import shlex

    return "#!/bin/sh\nexec " + " ".join(shlex.quote(c) for c in cmd) + "\n"  # a path may hold a quote


def _same_text(a: str, b: str) -> bool:
    """Equal apart from line endings (Windows turns \\n into \\r\\n on write and back on read)."""
    return a.replace("\r\n", "\n") == b.replace("\r\n", "\n")


def write_launcher(directory: Path) -> Path:
    """A tiny .cmd (Windows) / shell script that starts the host; browsers need a single executable path."""
    directory.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        path = directory / "mdu_native_host.cmd"
        path.write_text(launcher_text(True), encoding="utf-8", newline="")
    else:
        path = directory / "mdu_native_host.sh"
        path.write_text(launcher_text(False), encoding="utf-8")
        path.chmod(0o755)
    return path


def _launcher_ok(manifest_path: str) -> bool:
    try:
        if manifest_path and Path(manifest_path).is_file():
            launcher = Path(json.loads(Path(manifest_path).read_text(encoding="utf-8")).get("path", ""))
            return launcher.is_file() and _same_text(
                launcher.read_text(encoding="utf-8"), launcher_text(launcher.suffix.lower() == ".cmd")
            )
    except (OSError, ValueError):
        pass
    return False


def host_status(reg=None, dirs: dict[str, Path] | None = None) -> dict[str, bool]:
    """``{browser: True}`` for each browser whose native-host entry exists and points at a launcher that still
    starts this copy of the app (it breaks when the app is moved or reinstalled elsewhere)."""
    if reg is None:
        if sys.platform != "win32":
            folders = host_manifest_dirs() if dirs is None else dirs
            return {
                browser: _launcher_ok(str(folders[browser] / f"{HOST_NAME}.json")) if browser in folders else False
                for browser in CHROMIUM_KEYS
            }
        from core.system.associations import WinRegistry

        reg = WinRegistry()
    return {browser: _launcher_ok(reg.get(key + "\\" + HOST_NAME, "")) for browser, key in CHROMIUM_KEYS.items()}


def host_manifest(launcher: Path, chromium: bool, ext_id="") -> dict:
    base: dict[str, Any] = {
        "name": HOST_NAME,
        "description": "Media Downloader Ultra browser integration",
        "path": str(launcher),
        "type": "stdio",
    }
    if chromium:
        ids = [ext_id] if isinstance(ext_id, str) else list(ext_id)
        base["allowed_origins"] = [f"chrome-extension://{i}/" for i in ids if i]
    else:
        base["allowed_extensions"] = [FIREFOX_ID]
    return base


def install(data_dir: Path, dirs: dict[str, Path] | None = None) -> dict[str, str]:
    """Write the manifests and the registry entries (Windows) or per-browser manifest files (macOS, Linux).
    Returns {browser: manifest path}."""
    data_dir = Path(data_dir)
    launcher = write_launcher(data_dir / "native_host")
    ext_ids = chromium_extension_ids()
    written: dict[str, str] = {}
    errors: list[str] = []
    for browser in CHROMIUM_KEYS:  # one browser failing must not stop the others
        firefox = browser == "Firefox"
        if not firefox and not ext_ids:
            errors.append(f"{browser}: the extension has no key and no store id")
            continue
        try:
            manifest_path = data_dir / "native_host" / f"{HOST_NAME}.{'firefox' if firefox else 'chromium'}.json"
            manifest_path.write_text(
                json.dumps(host_manifest(launcher, not firefox, ext_ids), indent=2), encoding="utf-8"
            )
            if sys.platform == "win32":
                import winreg

                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, CHROMIUM_KEYS[browser] + "\\" + HOST_NAME) as key:
                    winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(manifest_path))
            else:
                folders = host_manifest_dirs() if dirs is None else dirs
                if browser in folders:
                    folders[browser].mkdir(parents=True, exist_ok=True)
                    manifest_path = folders[browser] / f"{HOST_NAME}.json"
                    manifest_path.write_text(
                        json.dumps(host_manifest(launcher, not firefox, ext_ids), indent=2), encoding="utf-8"
                    )
            written[browser] = str(manifest_path)
        except OSError as exc:
            errors.append(f"{browser}: {exc}")
    if errors:
        LOG.warning("Browser integration: %s", "; ".join(errors))
        if not written:
            raise OSError("; ".join(errors))
    return written


def uninstall(data_dir: Path | None = None, dirs: dict[str, Path] | None = None) -> None:
    """Remove the registry entries / browser manifest files and, when ``data_dir`` is given, the manifests and launcher written there."""
    if sys.platform != "win32":
        for folder in (host_manifest_dirs() if dirs is None else dirs).values():
            try:
                (folder / f"{HOST_NAME}.json").unlink()
            except OSError:
                pass
    if sys.platform == "win32":
        import winreg

        for sub in CHROMIUM_KEYS.values():
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub + "\\" + HOST_NAME)
            except OSError:
                pass
    if data_dir is not None:
        folder = Path(data_dir) / "native_host"
        for name in (
            f"{HOST_NAME}.chromium.json",
            f"{HOST_NAME}.firefox.json",
            "mdu_native_host.cmd",
            "mdu_native_host.sh",
        ):
            try:
                (folder / name).unlink()
            except OSError:
                pass


# ============================================================================
# cli - Command-line interface for headless batch downloads.
# ============================================================================

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_TIMEOUT = 0, 1, 2, 3


def _non_negative_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number") from None
    if value < 0:
        raise argparse.ArgumentTypeError("must be 0 or more (0 = no timeout)")
    return value


def _port(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a port number") from None
    if not 0 <= value <= 65535:
        raise argparse.ArgumentTypeError("a port is 0-65535")
    return value


def _non_negative_float(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number") from None
    if value < 0 or value != value:
        raise argparse.ArgumentTypeError("must be 0 or more")
    return value


def find_profile(profile_id: str, name: str, custom_profiles: list, builtin_profiles: dict) -> tuple[dict | None, str]:
    """Resolve --profile-id / --profile (the id wins).

    Returns (profile, warning). `warning` is non-empty when a profile was
    asked for but does not exist, so the caller can say so instead of
    silently downloading with default settings."""
    if profile_id:
        if profile_id.startswith("builtin:"):
            profile = builtin_profiles.get(profile_id.split(":", 1)[1])
        else:
            profile = next((p for p in custom_profiles if p.get("id") == profile_id), None)
        if profile is None:
            return None, f"no download profile with id {profile_id!r}; using the saved settings"
        return profile, ""
    if name:
        needle = name.casefold()
        profile = next((p for p in custom_profiles if str(p.get("name", "")).casefold() == needle), None)
        if profile is None:
            profile = next((p for p in builtin_profiles.values() if str(p.get("name", "")).casefold() == needle), None)
        if profile is None:
            return None, f"no download profile named {name!r}; using the saved settings"
        return profile, ""
    return None, ""


def exit_code(failures, timed_out: bool) -> int:
    """3 when the timeout cut the run short, else 1 on any failure, else 0."""
    if timed_out:
        return EXIT_TIMEOUT
    return EXIT_FAILED if failures else EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="mdu",
        description="Media Downloader Ultra — headless batch download",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python main.py --cli --url https://x.test/v --folder ~/Downloads\n"
            "  python main.py --cli --urls-file urls.txt --profile-id builtin:archive\n"
        ),
    )
    p.add_argument(
        "--seed-minutes",
        type=_non_negative_int,
        default=0,
        metavar="N",
        help="For torrents: keep seeding for N minutes after the download finishes (default: stop at once)",
    )
    p.add_argument(
        "--seed-ratio",
        type=_non_negative_float,
        default=0.0,
        metavar="R",
        help="For torrents: keep seeding until the share ratio reaches R (combine with --seed-minutes as a cap)",
    )
    p.add_argument(
        "--mirror",
        action="append",
        default=[],
        metavar="URL",
        help="Alternate address for a single file link; tried in order if the first fails (repeatable)",
    )
    p.add_argument(
        "--find-checksum",
        action="store_true",
        help="For file links, look for a NAME.sha256 or NAME.sha256sum file beside the link and verify against it",
    )
    p.add_argument(
        "--allow-duplicates",
        action="store_true",
        help="add links that are already in the queue or were already downloaded",
    )
    p.add_argument(
        "--queue",
        metavar="NAME",
        default="",
        help="Named queue to join (its limit, pause switch and time window apply)",
    )
    p.add_argument(
        "--sha256",
        metavar="HASH",
        default="",
        help="Expected SHA-256 of a single file link; the download fails if it does not match",
    )
    p.add_argument(
        "--doctor", action="store_true", help="Check the setup (tools, folders, database, settings) and exit"
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="Print the result as JSON on stdout: the doctor report, or for downloads one document with every result",
    )
    p.add_argument("--db-check", action="store_true", help="Check the history/queue database and exit (0 = healthy)")
    p.add_argument(
        "--db-rebuild",
        action="store_true",
        help="Rebuild a damaged history/queue database from its readable rows and exit",
    )
    p.add_argument("--cli", action="store_true", help="Run headless (implied by --url / --urls-file)")
    p.add_argument("--url", action="append", default=[], help="URL to download; may be repeated")
    p.add_argument(
        "--urls-file", metavar="PATH", default="", help="Text file with one URL per line; # starts a comment"
    )
    p.add_argument("--folder", metavar="PATH", default="", help="Destination folder (default: from settings)")
    p.add_argument(
        "--profile-id", metavar="ID", default="", help="Download profile id (custom:<hex> or builtin:<name>)"
    )
    p.add_argument("--profile", metavar="NAME", default="", help="Download profile display name (case-insensitive)")
    p.add_argument("--quiet", action="store_true", help="Suppress per-item progress on stderr")
    p.add_argument("--dry-run", action="store_true", help="Print what would be queued; do not download")
    p.add_argument(
        "--timeout",
        type=_non_negative_int,
        default=0,
        metavar="SECONDS",
        help="Overall timeout in seconds (0 = no timeout); remaining downloads are cancelled and the exit code is 3",
    )
    return p


def urls_from_args(args) -> list:
    urls = list(args.url or [])
    if args.urls_file:
        try:
            text = Path(args.urls_file).read_text(
                encoding="utf-8-sig",
                errors="ignore",
            )
        except OSError as e:
            print(f"mdu: cannot read --urls-file: {e}", file=sys.stderr)
            return []
        for line in text.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                urls.append(line)
    return urls


# ============================================================================
# headless - batch CLI and the API server without Qt
# ============================================================================


def _is_torrent_arg(text: str) -> bool:
    from core.downloads import torrent

    return torrent.is_torrent_link(text) or (text.lower().endswith(".torrent") and Path(text).is_file())


def run_torrents_cli(sources: list, folder: str, args, hub=None) -> int:
    """Download magnet links / .torrent files and wait. 0 = all finished, 1 = a failure, 3 = timeout."""
    from core.downloads import torrent

    own_hub = hub is None
    hub = hub or torrent.hub()
    try:
        engine = hub.engine()
    except torrent.TorrentError as exc:
        print(f"mdu: {exc}", file=sys.stderr)
        return EXIT_FAILED
    ids, failed = [], False
    for source in sources:
        try:
            ids.append(engine.add(source, folder or ""))
        except torrent.TorrentError as exc:
            print(f"mdu: {source[:60]}: {exc}", file=sys.stderr)
            failed = True
    seed_for = max(0, args.seed_minutes) * 60
    seed_until_ratio = max(0.0, args.seed_ratio)
    started = time.monotonic()
    finished_at: dict[str, float] = {}
    done_states = {"Seeding", "Completed"}
    code = EXIT_FAILED if failed else EXIT_OK
    try:
        while ids:
            rows = {t["id"]: t for t in engine.torrents()}
            for ident in list(ids):
                row = rows.get(ident)
                if row is None or row["state"] == "Error":
                    print(f"mdu: torrent failed: {(row or {}).get('error') or ident}", file=sys.stderr)
                    code = EXIT_FAILED
                    ids.remove(ident)
                elif row["state"] in done_states or row["progress"] >= 100:
                    finished_at.setdefault(ident, time.monotonic())
                    elapsed = time.monotonic() - finished_at[ident]
                    if seed_for and elapsed >= seed_for:
                        holding = False  # the minutes are a cap on the ratio
                    elif seed_until_ratio:
                        holding = row["ratio"] < seed_until_ratio
                    else:
                        holding = bool(seed_for)
                    if not holding:
                        if not args.quiet:
                            print(f"mdu: finished {row['name']}", file=sys.stderr)
                        engine.remove(ident, delete_files=False)
                        ids.remove(ident)
                elif not args.quiet:
                    print(
                        f"mdu: {row['name'][:40]} {row['progress']:.1f}% {row['down_rate'] // 1024} KiB/s "
                        f"{row['peers']} peers",
                        file=sys.stderr,
                    )
            if args.timeout and time.monotonic() - started > args.timeout:
                print("mdu: timeout reached, stopping torrents", file=sys.stderr)
                return EXIT_TIMEOUT
            if ids:
                time.sleep(1.0)
    finally:
        if own_hub:
            hub.shutdown()
    return code


def doctor_report(folder: str = "") -> list[dict]:
    """Checks of the setup, each ``{"name", "ok", "detail", "required"}``. Never raises."""
    import shutil

    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str, required: bool = True) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail, "required": required})

    add("Python", sys.version_info >= (3, 12), sys.version.split()[0])
    try:
        import yt_dlp

        add("yt-dlp", True, getattr(yt_dlp.version, "__version__", "installed"))
    except Exception as e:  # noqa: BLE001
        add("yt-dlp", False, f"not importable: {e}")
    try:
        from core.utils import find_ffmpeg

        path = find_ffmpeg()
    except Exception:  # noqa: BLE001
        path = shutil.which("ffmpeg")
    add("ffmpeg", bool(path), path or "not found (merging and converting need it)")
    add("aria2c", bool(shutil.which("aria2c")), shutil.which("aria2c") or "not found (optional)", required=False)
    try:
        from core.base import check_database, load_settings

        report = check_database()
        add("Database", report["ok"], report["detail"])
        add("Settings", isinstance(load_settings(), dict), "readable")
    except Exception as e:  # noqa: BLE001
        add("Database and settings", False, str(e))
    target = Path(folder).expanduser() if folder else Path.home() / "Downloads"
    try:
        target.mkdir(parents=True, exist_ok=True)
        probe = target / ".mdu_doctor_probe"
        probe.write_text("x")
        probe.unlink()
        free = shutil.disk_usage(target).free / 1e9
        add("Download folder", True, f"{target} is writable, {free:.1f} GB free")
    except OSError as e:
        add("Download folder", False, f"{target}: {e}")
    return checks


def run_doctor(args) -> int:
    checks = doctor_report(args.folder or "")
    failed = [c for c in checks if not c["ok"] and c["required"]]
    if args.json:
        print(json.dumps({"ok": not failed, "checks": checks}, indent=2))
    else:
        for c in checks:
            mark = "ok  " if c["ok"] else ("FAIL" if c["required"] else "warn")
            print(f"[{mark}] {c['name']}: {c['detail']}")
    return 1 if failed else 0


def _json_result(entry: dict) -> dict:
    """The few fields of a finished download that a script needs (never cookies, headers or options)."""
    keys = ("status", "title", "url", "file_path", "folder", "size", "error", "category")
    return {key: entry.get(key) for key in keys if entry.get(key) not in (None, "")}


def _json_report(results: list, failures: list, timed_out: bool, code: int) -> dict:
    return {
        "exit_code": code,
        "ok": code == EXIT_OK,
        "timed_out": timed_out,
        "failed": len(failures),
        "results": results,
    }


def cli_main(argv: list) -> int:
    """Headless batch download. 0 = all succeeded, 1 = a failure, 2 = bad arguments, 3 = timeout."""
    args = build_parser().parse_args(argv)
    if args.doctor:
        return run_doctor(args)
    if args.db_check or args.db_rebuild:
        from core.base import check_database, rebuild_database

        if args.db_rebuild:
            result = rebuild_database()
            print(result["detail"])
            return 0 if result["ok"] else 1
        report = check_database()
        print(report["detail"])
        return 0 if report["ok"] else 1
    urls = urls_from_args(args)
    if not urls:
        print("mdu: no URLs given (use --url or --urls-file)", file=sys.stderr)
        return 2
    torrent_args = [u for u in urls if _is_torrent_arg(u)]
    torrent_code = EXIT_OK
    if torrent_args:
        urls = [u for u in urls if u not in torrent_args]
        if args.dry_run:
            for t in torrent_args:
                print(f"torrent: {t}")
        else:
            torrent_code = run_torrents_cli(torrent_args, args.folder, args)
            if not urls:
                return torrent_code
            if torrent_code != EXIT_OK:
                print("mdu: continuing with the other links", file=sys.stderr)
        if not urls:
            return EXIT_OK
    from core.utils import validate_url

    accepted, invalid = [], 0
    for url in urls:
        ok, checked = validate_url(url)
        if ok:
            accepted.append(checked)
        else:
            invalid += 1
            print(f"mdu: skipping invalid URL {url!r}: {checked}", file=sys.stderr)
    if not accepted:
        return 2
    expected = ""
    if args.sha256:
        from core.utils import normalize_sha256

        expected = normalize_sha256(args.sha256)
        if not expected or len(accepted) != 1:
            print("mdu: --sha256 needs 64 hexadecimal digits and exactly one URL", file=sys.stderr)
            return 2

    from core.base import BUILTIN_DOWNLOAD_PROFILES, configure_logging, load_download_profiles
    from core.downloads.queue_manager import HeadlessCore, build_download_job, build_metalink_jobs
    from core.downloads.services import DIRECT_KIND
    from core.net.metalink import MetalinkError, is_metalink_url

    if args.dry_run:  # nothing is started for a dry run
        # Still read the saved settings and look the profile up, so a mistyped --profile is reported
        # (and the settings that would apply are validated) without starting a queue or touching disk.
        from core.base import load_settings
        from core.downloads.queue_manager import SettingsPanel

        dry_panel = SettingsPanel(load_settings())
        dry_profile, dry_warning = find_profile(
            args.profile_id, args.profile, load_download_profiles(), BUILTIN_DOWNLOAD_PROFILES
        )
        if dry_warning:
            print(f"mdu: warning: {dry_warning}", file=sys.stderr)
        if dry_profile:
            dry_panel.apply_settings(dry_profile.get("settings") or {})
        dry_panel.current_settings_dict()
        if args.json:
            from core.net.login_preflight import check_batch

            report = {"dry_run": True, "would_queue": list(accepted), "logins": check_batch(list(accepted))}
            print(json.dumps(report, indent=2, ensure_ascii=False))
        else:
            for url in accepted:
                print(f"would queue: {url}")
        return 0
    configure_logging()
    core = HeadlessCore()
    panel = core.panel
    profile, warning = find_profile(args.profile_id, args.profile, load_download_profiles(), BUILTIN_DOWNLOAD_PROFILES)
    if warning:
        print(f"mdu: warning: {warning}", file=sys.stderr)
    if profile:
        panel.apply_settings(profile.get("settings") or {})
    folder = Path(args.folder or panel.current_settings_dict().get("folder") or Path.home() / "Downloads").expanduser()
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f"mdu: cannot create folder {folder}: {e}", file=sys.stderr)
        core.shutdown()
        return 2

    failures: list = []
    results: list = []

    def on_history(entry):
        results.append(_json_result(entry))
        if entry.get("status") == "Failed":
            failures.append(entry.get("title") or entry.get("url") or "?")
        if not args.quiet:
            print(f"{entry.get('status')}: {entry.get('title') or entry.get('url')}", file=sys.stderr)

    core.manager.history_entry.connect(on_history)
    retry = panel.retry_policy()
    core.manager.set_retry_policy(retry)
    base = panel.current_outtmpl()

    queued_ids: list = []

    def on_dup(url, reason):
        print(f"skipped (duplicate: {reason}): {url}   use --allow-duplicates to add it anyway", file=sys.stderr)

    core.manager.duplicate_skipped.connect(on_dup)

    def queue_all():
        for url in accepted:
            if is_metalink_url(url):
                try:
                    for job in build_metalink_jobs(panel, folder, retry, url, "CLI"):
                        if args.queue:
                            job.queue = args.queue
                        if args.allow_duplicates:
                            job.options["_allow_duplicate"] = True
                        if job.enqueue_with(core.manager, auto_start=True):
                            queued_ids.append(1)
                            if not args.quiet:
                                print(f"queued: {job.url}", file=sys.stderr)
                except MetalinkError as exc:
                    print(f"error: {url}: {exc}", file=sys.stderr)
                    failures.append(url)
                continue
            job = build_download_job(panel, folder, base, retry, url, "CLI", use_site_folder=not args.folder)
            if args.allow_duplicates:
                job.options["_allow_duplicate"] = True
            if args.queue:
                job.queue = args.queue
            if args.mirror and job.options.get("_job_kind") == DIRECT_KIND:
                job.options["direct_mirrors"] = list(args.mirror)
            if args.find_checksum and job.options.get("_job_kind") == DIRECT_KIND:
                job.options["direct_find_checksum"] = True
            if expected and job.options.get("_job_kind") == DIRECT_KIND:
                job.options["direct_sha256"] = expected
            if job.enqueue_with(core.manager, auto_start=True):
                queued_ids.append(1)
                if not args.quiet:
                    print(f"queued: {url}", file=sys.stderr)

    core.scheduler.call(queue_all)
    if not queued_ids:
        core.shutdown()
        code = EXIT_FAILED if failures or invalid or torrent_code != EXIT_OK else EXIT_OK
        if args.json:
            print(json.dumps(_json_report(results, failures, False, code), indent=2, ensure_ascii=False))
        return code

    finished = core.run_until_done(float(args.timeout))
    timed_out = []
    if not finished:
        timed_out.append(True)
        print("mdu: timeout reached; cancelling the remaining downloads", file=sys.stderr)
        core.scheduler.call(core.manager.cancel_all)
        time.sleep(3)
    core.shutdown()
    code = exit_code(failures, bool(timed_out))
    if code == EXIT_OK and (torrent_code != EXIT_OK or invalid):
        code = torrent_code if torrent_code != EXIT_OK else EXIT_FAILED
    if args.json:
        print(json.dumps(_json_report(results, failures, bool(timed_out), code), indent=2, ensure_ascii=False))
    return code


def acquire_process_lock(path: Path):
    """Hold an exclusive OS lock on ``path`` for the life of the process. Returns the open file (keep it
    referenced) or None when another process holds it. The OS drops the lock if the process dies, so a crash
    never leaves a stale lock behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+b")
    try:
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except Exception:  # a lock held elsewhere (OSError) or anything else: do not leak the handle
        handle.close()
        return None
    return handle


def _env_flag(name: str) -> bool:
    """An on/off environment variable: 1, true, yes or on (any case) is on; 0, false, no, off, empty or unset is off."""
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _saved_api_limits():
    from core.base import load_settings
    from core.net import api_limits

    return api_limits.clean_limits(load_settings().get("api_limits"))


def _saved_allow_local() -> bool:
    from core.base import load_settings

    return bool(load_settings().get("api_allow_local_links", False))


def rotate_token_main() -> int:
    """``python integration.py rotate-token``: make a new API token file. A running app or server keeps the old token
    until it is restarted (the app has its own "New API token" button that switches at once)."""
    from core.base import API_TOKEN_PATH

    if not rotate_token(Path(API_TOKEN_PATH)):
        print("The new token could not be saved; the old one is unchanged.", file=sys.stderr)
        return 1
    print(f"A new API token was saved to {API_TOKEN_PATH}. Restart a running server to use it.")
    return 0


def serve_main(argv: list) -> int:
    """Run the local API with no window: ``python integration.py serve [--port N]``."""
    import argparse

    ap = argparse.ArgumentParser(prog="mdu serve", description="Media Downloader Ultra - headless API server")
    ap.add_argument(
        "--port",
        type=_port,
        default=os.environ.get("MDU_PORT") or DEFAULT_PORT,
        help="port to listen on (0-65535; env MDU_PORT)",
    )
    ap.add_argument(
        "--host",
        default=os.environ.get("MDU_HOST", "127.0.0.1"),
        help="address to listen on (default 127.0.0.1; 0.0.0.0 for Docker or a LAN)",
    )
    ap.add_argument(
        "--allowed-host",
        action="append",
        default=[],
        help="a Host name the API accepts besides localhost (repeatable; env MDU_ALLOWED_HOSTS, "
        "comma separated; * accepts any)",
    )
    ap.add_argument(
        "--download-dir",
        default=os.environ.get("MDU_DOWNLOAD_DIR", ""),
        help="default save folder for added links (env MDU_DOWNLOAD_DIR)",
    )
    ap.add_argument("--tls-cert", default=os.environ.get("MDU_TLS_CERT", ""), help="PEM certificate: serve HTTPS")
    ap.add_argument("--tls-key", default=os.environ.get("MDU_TLS_KEY", ""), help="PEM private key for --tls-cert")
    ap.add_argument(
        "--tls-self-signed",
        action="store_true",
        default=_env_flag("MDU_TLS_SELF_SIGNED"),
        help="serve HTTPS with a self-signed certificate kept in the data folder (needs 'cryptography'; "
        "env MDU_TLS_SELF_SIGNED=1)",
    )
    ap.add_argument(
        "--no-restore",
        action="store_true",
        default=_env_flag("MDU_NO_RESTORE"),
        help="start with an empty queue instead of resuming the one saved by the last run "
        "(env MDU_NO_RESTORE=1; 0, false and no leave it off)",
    )
    args = ap.parse_args(argv)
    allowed_hosts = list(args.allowed_host) + [
        h for h in os.environ.get("MDU_ALLOWED_HOSTS", "").split(",") if h.strip()
    ]
    allowed_hosts = [h.strip() for h in allowed_hosts]
    from core.base import APP_DATA_DIR, append_history, configure_logging, load_history

    token = os.environ.get("MDU_API_TOKEN", "").strip()
    refusal, token_warnings = check_token_strength(token)
    if refusal:
        print(f"mdu: {refusal}", file=sys.stderr)
        return 2
    for warning in token_warnings:
        print(f"mdu: warning: {warning}", file=sys.stderr)
    # Take the instance lock before anything loads the saved queue: a second server must not resume the same downloads.
    instance_lock = acquire_process_lock(Path(APP_DATA_DIR) / "mdu_serve.lock")
    if instance_lock is None:
        print("mdu: another headless server is already running with this data folder", file=sys.stderr)
        return 3
    from core.downloads import services as library
    from core.downloads.queue_manager import HeadlessCore

    configure_logging()
    core = HeadlessCore(persist=True, restore=not args.no_restore)

    core.manager.history_entry.connect(lambda entry: append_history(dict(entry)))

    class Backend(ApiBackend):
        def manager(self):
            return core.manager

        def add_urls(
            self,
            urls,
            folder,
            sha256="",
            queue="",
            find_checksum=False,
            mirrors=None,
            allow_duplicates=False,
            headers=None,
        ):
            return core.add_urls(
                urls,
                folder or args.download_dir or None,
                sha256=sha256,
                queue=queue,
                find_checksum=find_checksum,
                mirrors=mirrors,
                allow_duplicates=allow_duplicates,
                headers=headers,
            )

        def last_duplicates(self):
            return list(core.last_duplicates)

        def default_folder(self):
            return args.download_dir or str(core.default_folder())

        def history(self, query, limit):
            rows = library.filter_entries(load_history(), query=query)[-limit:][::-1]
            return [
                {k: e.get(k) for k in ("id", "title", "url", "website", "status", "date", "file_path", "format")}
                for e in rows
            ]

    token = token or load_or_create_token(default_token_path())
    tls = None
    if args.tls_cert or args.tls_key or args.tls_self_signed:
        from core.net import pairing

        try:
            if args.tls_self_signed and not (args.tls_cert and args.tls_key):
                folder = default_token_path().parent
                args.tls_cert, args.tls_key = str(folder / "server-cert.pem"), str(folder / "server-key.pem")
                pairing.ensure_self_signed_certificate(
                    args.tls_cert, args.tls_key, ["localhost", "127.0.0.1", args.host, *pairing.lan_addresses()]
                )
            if not (args.tls_cert and args.tls_key):
                raise RuntimeError("--tls-cert and --tls-key go together")
            tls = (args.tls_cert, args.tls_key)
            fingerprint = pairing.certificate_fingerprint(args.tls_cert)
        except (RuntimeError, OSError, ValueError) as exc:
            print(f"mdu: cannot set up HTTPS: {exc}", file=sys.stderr)
            core.shutdown()
            return 1
    server = ApiServer(
        ApiService(
            Backend(),
            token,
            invoke=core.scheduler.call,
            allowed_hosts=allowed_hosts,
            limits=_saved_api_limits(),
            allow_local_links=_saved_allow_local(),
        ),
        args.port,
        args.host,
        tls=tls,
    )
    try:
        port = server.start()
    except (OSError, ssl.SSLError) as exc:
        print(f"mdu: cannot listen on {args.host}:{args.port}: {exc}", file=sys.stderr)
        core.shutdown()
        return 1
    scheme = "https" if tls else "http"
    print(
        f"mdu: API and web console on {scheme}://{args.host}:{port}/  token file: {default_token_path()}",
        file=sys.stderr,
    )
    if tls:
        print(f"mdu: certificate SHA-256 {fingerprint} (compare it with what the browser shows)", file=sys.stderr)
    elif args.host not in ("127.0.0.1", "localhost", "::1"):
        print(
            "mdu: listening beyond this computer over plain HTTP. Use --tls-self-signed (or --tls-cert and "
            "--tls-key), or put it behind HTTPS, before using it on a shared network.",
            file=sys.stderr,
        )
    stop = threading.Event()

    def request_stop(*_args):
        stop.set()

    import signal

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):  # Docker and systemd stop with SIGTERM
        if hasattr(signal, name):
            try:
                signal.signal(getattr(signal, name), request_stop)
            except (ValueError, OSError):
                pass
    try:
        while not stop.wait(1.0):
            pass
    finally:
        server.stop()
        core.shutdown()
    return 0


if __name__ == "__main__":
    # `python integration.py mcp` runs the MCP server; `python integration.py native-host` the browser host.
    _command = sys.argv[1] if len(sys.argv) > 1 else ""
    _src = str(Path(__file__).resolve().parent.parent.parent)  # so `core.*` imports resolve when run as a script
    if _src not in sys.path:
        sys.path.insert(0, _src)
    from core.system import integration as _module  # one copy of the classes, not a second one as __main__

    if _command == "mcp":
        sys.exit(_module.mcp_main())
    if _command == "native-host":
        sys.exit(_module.native_host_main())
    if _command == "serve":
        sys.exit(_module.serve_main(sys.argv[2:]))
    if _command == "cli":
        sys.exit(_module.cli_main(sys.argv[2:]))
    if _command == "rotate-token":
        sys.exit(_module.rotate_token_main())
    if _command == "ctl":
        from core.system.ctl import ctl_main

        sys.exit(ctl_main(sys.argv[2:]))
    sys.exit("usage: python integration.py {mcp|native-host|serve|cli|ctl|rotate-token}")
