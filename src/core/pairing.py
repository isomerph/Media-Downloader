"""Send a link from a phone to the PC: short pairing tokens with limited rights, the network address, and a QR code.

Qt-free. A pairing token is not the API token: it can add links, watch the queue and pause or resume, and nothing
else (no history, no folders, no settings, no removing files). Tokens live in memory only, so closing the app or
choosing "Forget all devices" ends every pairing. The QR code needs the small ``segno`` package; without it the
address and code are still shown as text.
"""
from __future__ import annotations

import re
import secrets
import socket
import threading
import time
from typing import Dict, List, Optional

PAIRING_DAYS = 30
TOKEN_RE = re.compile(r"[A-Za-z0-9_\-]{16,64}")

# What a paired device may call: (method, route pattern)
DEVICE_ROUTES = (
    ("GET", re.compile(r"/status")),
    ("GET", re.compile(r"/downloads")),
    ("POST", re.compile(r"/downloads")),
    ("POST", re.compile(r"/downloads/[\w\-]+/(pause|resume|retry)")),
    ("POST", re.compile(r"/queue/(pause|resume)")),
)


def device_allowed(method: str, route: str) -> bool:
    return any(method == m and pattern.fullmatch(route) for m, pattern in DEVICE_ROUTES)


class PairingBook:
    """The paired devices of this session. Thread-safe; ``clock`` is injectable for tests."""

    def __init__(self, days: float = PAIRING_DAYS, clock=time.time):
        self._days, self._clock = days, clock
        self._tokens: Dict[str, float] = {}
        self._lock = threading.Lock()

    def create(self) -> str:
        token = secrets.token_urlsafe(18)
        with self._lock:
            self._purge()
            self._tokens[token] = self._clock() + self._days * 86400
        return token

    def valid(self, token: str) -> bool:
        if not token or not TOKEN_RE.fullmatch(token):
            return False
        with self._lock:
            self._purge()
            return any(secrets.compare_digest(token, known) for known in self._tokens)

    def revoke_all(self) -> int:
        with self._lock:
            self._purge()                    # expired ones are already gone; do not count them as devices
            count = len(self._tokens)
            self._tokens.clear()
            return count

    def count(self) -> int:
        with self._lock:
            self._purge()
            return len(self._tokens)

    def _purge(self) -> None:
        now = self._clock()
        for token in [t for t, until in self._tokens.items() if until <= now]:
            del self._tokens[token]


def _hostname_addresses(timeout: float) -> List[str]:
    """Addresses the computer's name resolves to. The lookup can stall for seconds on Windows, so it runs in a
    helper thread and is given up on after ``timeout`` (the interface address above is usually enough)."""
    result: List[str] = []

    def look() -> None:
        try:
            result.extend(str(info[4][0]) for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
        except OSError:
            pass

    worker = threading.Thread(target=look, daemon=True)
    worker.start()
    worker.join(timeout)
    return list(result)


def lan_addresses(timeout: float = 1.0) -> List[str]:
    """This computer's private network addresses (no packet is sent), best first."""
    found: List[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))          # a documentation address: only picks the outgoing interface
            found.append(probe.getsockname()[0])
    except OSError:
        pass
    found.extend(_hostname_addresses(timeout))
    out: List[str] = []
    for address in found:
        if address and not address.startswith(("127.", "0.", "169.254.")) and address not in out:
            out.append(address)
    return out


def pairing_url(host: str, port: int, token: str) -> str:
    """The link the phone opens. The token is in the fragment, so it is never sent to a server or logged."""
    return f"http://{host}:{port}/#t={token}"


def qr_matrix(text: str) -> Optional[List[List[bool]]]:
    """Dark modules of a QR code for ``text`` (with the quiet zone), or None when ``segno`` is not installed."""
    try:
        import segno
    except ImportError:
        return None
    code = segno.make_qr(text, error="m")            # a full QR code: phone cameras do not all read Micro QR
    return [[bool(cell) for cell in row] for row in code.matrix_iter(border=4)]    # 4 modules is the standard quiet zone
