"""Network policy: one place that decides how a download talks to the network.

Split out of core/utils.py; everything here is still importable from core.utils."""

import http.client
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from core.safe import non_negative_int
from core.utils import (
    QuietLogger,
)


class HostLimiter:
    """Shared cap on simultaneous connections per server, across every file and every engine.

    A server that answers 429 or 503 gets its cap halved; it climbs back one connection every
    `recovery_seconds` without further complaints. Every download is always allowed one connection
    (`force`), so a busy host slows files down but never starves them.
    """

    def __init__(self, default_cap: int = 8, recovery_seconds: float = 30.0, clock: Callable[[], float] | None = None):
        import time as _time

        self._clock = clock or _time.monotonic
        self.default_cap = max(1, int(default_cap))
        self.recovery_seconds = recovery_seconds
        self._lock = threading.Lock()
        self._in_use: dict[str, int] = {}
        self._penalty: dict[str, tuple[int, float]] = {}  # host -> (cap, time of last complaint)

    def set_default_cap(self, cap: int) -> None:
        self.default_cap = max(1, int(cap))

    def _cap_locked(self, host: str) -> int:
        entry = self._penalty.get(host)
        if entry is None:
            return self.default_cap
        cap, when = entry
        cap += int((self._clock() - when) // self.recovery_seconds)
        if cap >= self.default_cap:
            del self._penalty[host]
            return self.default_cap
        return max(1, cap)

    def cap(self, host: str) -> int:
        with self._lock:
            return self._cap_locked(host)

    def in_use(self, host: str) -> int:
        with self._lock:
            return self._in_use.get(host, 0)

    def try_acquire(self, host: str, force: bool = False) -> bool:
        with self._lock:
            if force or self._in_use.get(host, 0) < self._cap_locked(host):
                self._in_use[host] = self._in_use.get(host, 0) + 1
                return True
            return False

    def release(self, host: str) -> None:
        with self._lock:
            left = self._in_use.get(host, 0) - 1
            if left > 0:
                self._in_use[host] = left
            else:
                self._in_use.pop(host, None)

    def penalize(self, host: str, burst_window: float = 0.0) -> int:
        """The server pushed back: halve its cap (never below 1) and return the new cap.

        A download that opens 16 connections at once can get 12 refusals in the same moment. With ``burst_window`` set,
        complaints that arrive within that many seconds of the last halving belong to the same burst and do not halve
        again; otherwise 16 would collapse to 1 although the server allows 4."""
        with self._lock:
            now = self._clock()
            entry = self._penalty.get(host)
            if burst_window > 0 and entry is not None and now - entry[1] < burst_window:
                return self._cap_locked(host)
            new_cap = max(1, self._cap_locked(host) // 2)
            self._penalty[host] = (new_cap, now)
            if len(self._penalty) > self.MAX_REMEMBERED_HOSTS:
                self._forget_recovered_locked()
            return new_cap

    MAX_REMEMBERED_HOSTS = 256

    def _forget_recovered_locked(self) -> None:
        """Drop hosts whose cap has climbed back to the default (they are only read again when someone asks for them),
        then, if the table is still too big, the ones that complained longest ago."""
        for host in list(self._penalty):
            self._cap_locked(host)  # removes the entry once it has recovered
        extra = len(self._penalty) - self.MAX_REMEMBERED_HOSTS
        if extra > 0:
            for host, _entry in sorted(self._penalty.items(), key=lambda kv: kv[1][1])[:extra]:
                del self._penalty[host]


HOST_LIMITER = HostLimiter()


def _legacy_ipv4(host: str):
    """An address written the old ``inet_aton`` way (``2130706433``, ``0x7f000001``, ``017700000001``, ``127.1``), read
    here so the answer does not depend on the system's resolver (Windows does not accept these)."""
    import ipaddress

    parts = host.split(".")
    if not 1 <= len(parts) <= 4:
        return None
    numbers = []
    for part in parts:
        try:
            if part.lower().startswith("0x"):
                numbers.append(int(part, 16))
            elif len(part) > 1 and part.startswith("0"):
                numbers.append(int(part, 8))
            else:
                numbers.append(int(part, 10))
        except ValueError:
            return None
    if any(n < 0 for n in numbers):
        return None
    *head, last = numbers
    if any(n > 255 for n in head) or last >= 256 ** (4 - len(head)):
        return None
    value = last
    for i, n in enumerate(head):
        value += n << (8 * (3 - i))
    return ipaddress.IPv4Address(value)


def _host_is_internal(host: str) -> bool:
    """True when ``host`` is, or resolves to, a loopback, private, link-local or otherwise non-public address."""
    import ipaddress
    import socket

    if not host:
        return False
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        legacy = _legacy_ipv4(host)
        try:
            addresses = [legacy] if legacy else [ipaddress.ip_address(i[4][0]) for i in socket.getaddrinfo(host, None)]
        except (OSError, ValueError):
            return False
    for address in addresses:
        address = getattr(address, "ipv4_mapped", None) or address
        if (
            address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_unspecified
            or address.is_multicast
            or address.is_reserved
        ):
            return True
    return False


def _refuse_internal_peer(sock) -> None:
    """After connecting, look at the address the socket really reached. A name that answered "public" when the
    redirect was checked and "internal" when it was connected (DNS rebinding) is refused here."""
    try:
        peer = sock.getpeername()[0]
    except (OSError, IndexError, AttributeError):
        return
    if _host_is_internal(str(peer).split("%", 1)[0]):
        sock.close()
        raise urllib.error.URLError(f"refused a connection to an internal address ({peer})")


class _PeerCheckedHTTP(http.client.HTTPConnection):
    def connect(self):
        super().connect()
        _refuse_internal_peer(self.sock)


class _PeerCheckedHTTPS(http.client.HTTPSConnection):
    def connect(self):
        super().connect()
        _refuse_internal_peer(self.sock)


class _PeerCheckedHTTPHandler(urllib.request.HTTPHandler):
    """Connects as usual, but a request that a public server redirected here must not reach an internal address."""

    def http_open(self, req):
        return self.do_open(
            _PeerCheckedHTTP if getattr(req, "_mdu_public_origin", False) else http.client.HTTPConnection, req
        )


class _PeerCheckedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(
            _PeerCheckedHTTPS if getattr(req, "_mdu_public_origin", False) else http.client.HTTPSConnection,
            req,
            context=self._context,
        )


def _make_redirect_handler():

    class SameHostCredentialsRedirect(urllib.request.HTTPRedirectHandler):
        """Follows redirects but never sends Cookie or Authorization to a different server, nor on a step down
        from https to http (the same name, but the request would travel in the clear)."""

        def redirect_request(self, req, fp, code, msg, headers, newurl):
            origin, target = urlparse(req.full_url), urlparse(newurl)
            if target.scheme.lower() not in ("http", "https"):  # not ftp, file, data or anything else
                raise urllib.error.URLError(f"refused a redirect to a {target.scheme or 'non-web'} address")
            new = super().redirect_request(req, fp, code, msg, headers, newurl)
            # A public server may not bounce a download onto the user's own machine or network (SSRF); a link the
            # user typed that already points inside the network is still fine.
            came_from_public = getattr(req, "_mdu_public_origin", False) or not _host_is_internal(origin.hostname or "")
            if target.hostname != origin.hostname and came_from_public and _host_is_internal(target.hostname or ""):
                raise urllib.error.URLError(f"refused a redirect to an internal address ({target.hostname})")
            if new is not None and came_from_public and target.hostname != origin.hostname:
                new._mdu_public_origin = True  # checked again against the address the connection really reaches
            if new is not None and (
                target.netloc.lower() != origin.netloc.lower()
                or (origin.scheme.lower() == "https" and target.scheme.lower() != "https")
            ):
                for name in list(new.headers):
                    if name.lower() in ("cookie", "authorization"):
                        del new.headers[name]
                for name in list(new.unredirected_hdrs):
                    if name.lower() in ("cookie", "authorization"):
                        del new.unredirected_hdrs[name]
            return new

    return SameHostCredentialsRedirect


_SameHostCredentialsRedirect = _make_redirect_handler()


def _scoped_redirect(allowed):
    class ScopedRedirect(_SameHostCredentialsRedirect):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            try:
                ok = bool(allowed(newurl))
            except Exception:  # noqa: BLE001 - a broken check must refuse, not allow
                ok = False
            if not ok:
                raise urllib.error.URLError("refused a redirect outside the allowed scope")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    return ScopedRedirect


def cookie_header_for(url: str, cookie_opts: dict | None) -> str:
    """The ``Cookie`` header the user's chosen cookie source holds for this URL ("" when none).

    ``cookie_opts`` has the same shape the window passes to yt-dlp (``cookiefile`` or
    ``cookiesfrombrowser``). Cookies are read when a download starts and are never written to the
    queue file or history.
    """
    if not cookie_opts:
        return ""
    try:
        import yt_dlp

        opts = dict(cookie_opts)
        if opts.get("cookiesfrombrowser"):
            opts["cookiesfrombrowser"] = tuple(opts["cookiesfrombrowser"])
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "logger": QuietLogger(), **opts}) as ydl:
            return ydl.cookiejar.get_cookie_header(url) or ""
    except Exception:  # noqa: BLE001 - unreadable cookie source: download without being logged in
        return ""


_non_negative_int = non_negative_int  # shared helper in core/safe.py


_default_proxy = ""


def set_default_proxy(proxy: str) -> None:
    """The proxy chosen in the options panel, for code that has no job options of its own (RSS polling, fetching a
    ``.torrent`` address). Without it those requests would leave the computer directly while a proxy is set."""
    global _default_proxy
    _default_proxy = str(proxy or "").strip()


def default_proxy() -> str:
    return _default_proxy


@dataclass(frozen=True)
class NetworkPolicy:
    """Proxy, extra headers, speed limit and per-host cap for one job, read once from its options.

    Both download engines build their requests from this, so a setting added here reaches yt-dlp
    jobs and direct-file jobs alike.
    """

    proxy: str = ""
    headers: tuple[tuple[str, str], ...] = ()
    rate_limit: int = 0  # bytes per second, 0 = unlimited
    max_per_host: int = 0  # 0 = use the shared HostLimiter default

    @classmethod
    def from_options(cls, options: dict) -> "NetworkPolicy":
        headers = options.get("direct_headers") or options.get("http_headers") or {}
        return cls(
            proxy=str(options.get("proxy") or "").strip(),
            headers=tuple(sorted((str(k), str(v)) for k, v in dict(headers).items())),
            rate_limit=_non_negative_int(options.get("ratelimit")),
            max_per_host=_non_negative_int(options.get("host_connection_cap")),
        )

    def header_dict(self) -> dict[str, str]:
        return dict(self.headers)

    def opener(self, redirect_allowed=None):
        """urllib opener that honours the proxy; used by the direct-file engine.

        ``redirect_allowed(url) -> bool`` is asked before every redirect is followed; a refusal stops the request
        (the site grabber uses it to keep a crawl inside the site it was started on)."""
        handlers: list = [_SameHostCredentialsRedirect()]
        if redirect_allowed is not None:
            handlers = [_scoped_redirect(redirect_allowed)()]
        if self.proxy:
            handlers.append(urllib.request.ProxyHandler({"http": self.proxy, "https": self.proxy}))
        else:  # with a proxy the peer is the proxy itself, and the redirect check ran on the URL
            handlers += [_PeerCheckedHTTPHandler(), _PeerCheckedHTTPSHandler()]
        return urllib.request.build_opener(*handlers)


def _on_battery_posix(root: str = "/sys/class/power_supply", pmset=None) -> bool:
    """Linux: every mains supply reports offline and a battery exists. macOS: ``pmset -g batt`` says "Battery Power"."""
    try:
        if sys.platform == "darwin":
            if pmset is None:
                import subprocess

                pmset = lambda: (
                    subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=3).stdout
                )  # noqa: E731
            return "battery power" in pmset().lower()
        base = Path(root)
        kinds = {}
        for entry in base.iterdir():
            kinds[entry.name] = (entry / "type").read_text().strip().lower()
        if "battery" not in kinds.values():
            return False
        mains = [n for n, k in kinds.items() if k == "mains"]
        return bool(mains) and all((base / n / "online").read_text().strip() == "0" for n in mains)
    except Exception:  # noqa: BLE001
        return False


def on_battery(status=None) -> bool:
    """True when this computer runs on battery power (Windows, Linux and macOS; when unknown, False).
    ``status`` is a test hook: a function returning the AC line status byte (0 battery, 1 mains, 255 unknown)."""
    try:
        if status is None:
            if sys.platform != "win32":
                return _on_battery_posix()
            import ctypes

            class _Power(ctypes.Structure):
                _fields_ = [
                    ("ACLineStatus", ctypes.c_ubyte),
                    ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte),
                    ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", ctypes.c_ulong),
                    ("BatteryFullLifeTime", ctypes.c_ulong),
                ]

            power = _Power()
            if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(power)):
                return False
            return power.ACLineStatus == 0
        return status() == 0
    except Exception:  # noqa: BLE001
        return False
