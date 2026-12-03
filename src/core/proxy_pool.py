"""A list of proxies used in turn, with failed ones set aside for a while (no Qt)."""
import re
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

ALLOWED_SCHEMES = ("http", "https", "socks4", "socks4a", "socks5", "socks5h")
MAX_PROXIES = 50
COOLDOWN_SECONDS = 300.0


def _valid_proxy(url: str) -> bool:
    try:
        parts = urlsplit(url)
        return (parts.scheme.lower() in ALLOWED_SCHEMES and bool(parts.hostname)
                and parts.port is not None and not parts.path.strip("/") and not parts.query)
    except ValueError:
        return False


def parse_proxy_list(text) -> Tuple[List[str], List[str]]:
    """Split ``text`` (commas, semicolons, spaces or new lines between entries) into (usable, rejected) proxies.

    A usable proxy is ``scheme://[user:password@]host:port`` with a proxy scheme (http, https, socks4, socks5, ...).
    Duplicates are dropped, order is kept, and at most MAX_PROXIES are used. Anything else (a ``file://`` URL, a bare
    host, a port out of range) is returned as rejected so the caller can say so."""
    if not isinstance(text, str):
        return [], []
    good: List[str] = []
    bad: List[str] = []
    for token in re.split(r"[,;\s]+", text.strip()):
        if not token:
            continue
        if _valid_proxy(token):
            if token not in good:
                good.append(token)
        else:
            bad.append(token)
    return good[:MAX_PROXIES], bad


def mask_proxy(url: str) -> str:
    """The proxy without its credentials, for logs and the interface."""
    try:
        parts = urlsplit(url)
        if parts.username is None and parts.password is None:
            return url
        host = parts.hostname or ""
        if ":" in host:
            host = f"[{host}]"
        port = f":{parts.port}" if parts.port else ""
        return f"{parts.scheme}://***@{host}{port}"
    except ValueError:
        return "(proxy)"


class ProxyPool:
    """Hands out proxies round-robin and skips ones that recently failed.

    When every proxy is cooling down the one that failed longest ago is used: a download never silently goes out
    without a proxy, because that would reveal the real address the proxy was meant to hide."""

    def __init__(self, proxies: List[str], cooldown: float = COOLDOWN_SECONDS,
                 clock: Callable[[], float] = time.monotonic):
        self.proxies: List[str] = list(dict.fromkeys(proxies))[:MAX_PROXIES]
        self.cooldown = cooldown
        self._clock = clock
        self._next = 0
        self._failed_at: Dict[str, float] = {}      # proxy -> time of its last failure
        self._lock = threading.Lock()

    def __bool__(self) -> bool:
        return bool(self.proxies)

    def pick(self) -> Optional[str]:
        with self._lock:
            if not self.proxies:
                return None
            now = self._clock()
            count = len(self.proxies)
            for step in range(count):
                index = (self._next + step) % count
                proxy = self.proxies[index]
                failed = self._failed_at.get(proxy)
                if failed is None or now - failed >= self.cooldown:
                    self._next = (index + 1) % count
                    return proxy
            oldest = min(self.proxies, key=lambda p: self._failed_at.get(p, 0.0))
            self._next = (self.proxies.index(oldest) + 1) % count
            return oldest

    def report_failure(self, proxy: Optional[str]) -> None:
        if proxy in self.proxies:
            with self._lock:
                self._failed_at[proxy] = self._clock()

    def report_success(self, proxy: Optional[str]) -> None:
        if proxy is None:
            return
        with self._lock:
            self._failed_at.pop(proxy, None)

    def healthy(self) -> List[str]:
        with self._lock:
            now = self._clock()
            return [p for p in self.proxies
                    if p not in self._failed_at or now - self._failed_at[p] >= self.cooldown]
