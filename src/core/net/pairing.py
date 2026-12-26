"""Send a link from a phone to the PC: short pairing tokens with limited rights, the network address, and a QR code.

Qt-free. A pairing token is not the API token: it can add links, watch the queue and pause or resume, and nothing
else (no history, no folders, no settings, no removing files). Tokens live in memory only, so closing the app or
choosing "Forget all devices" ends every pairing. The QR code needs the small ``segno`` package; without it the
address and code are still shown as text.
"""

from __future__ import annotations

import os
import re
import secrets
import socket
import threading
import time
from pathlib import Path

PAIRING_DAYS = 7
TOKEN_RE = re.compile(r"[A-Za-z0-9_\-]{16,64}")

# What a paired device may call: (method, route pattern)
DEVICE_ROUTES = (
    ("GET", re.compile(r"/status")),
    ("GET", re.compile(r"/stats")),
    ("GET", re.compile(r"/downloads")),
    ("GET", re.compile(r"/downloads/[\w\-]+/(activity|explain)")),
    ("POST", re.compile(r"/downloads")),
    ("POST", re.compile(r"/downloads/[\w\-]+/(pause|resume|retry)")),
    ("POST", re.compile(r"/queue/(pause|resume)")),
)


READ_ONLY_ROUTES = (
    ("GET", re.compile(r"/status")),
    ("GET", re.compile(r"/stats")),
    ("GET", re.compile(r"/downloads")),
    ("GET", re.compile(r"/downloads/[\w\-]+/(activity|explain)")),
)


def read_only_allowed(method: str, route: str) -> bool:
    return any(method == m and pattern.fullmatch(route) for m, pattern in READ_ONLY_ROUTES)


def device_allowed(method: str, route: str) -> bool:
    return any(method == m and pattern.fullmatch(route) for m, pattern in DEVICE_ROUTES)


class PairingBook:
    """The paired devices of this session. Thread-safe; ``clock`` is injectable for tests."""

    def __init__(self, days: float = PAIRING_DAYS, clock=time.time):
        self._days, self._clock = days, clock
        self._tokens: dict[str, float] = {}
        self._read_only: set[str] = set()
        self._lock = threading.Lock()

    def create(self, read_only: bool = False) -> str:
        """A new device token. A read-only one can look at the status and the queue but change nothing."""
        token = secrets.token_urlsafe(18)
        with self._lock:
            self._purge()
            self._tokens[token] = self._clock() + self._days * 86400
            if read_only:
                self._read_only.add(token)
        return token

    @staticmethod
    def device_id(token: str) -> str:
        """A short public name for a device: it identifies the token without being able to use it."""
        import hashlib

        return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()[:10]

    def devices(self) -> list[dict]:
        """The paired devices, soonest to expire first: ``{"id", "read_only", "expires"}``. No token is shown."""
        with self._lock:
            self._purge()
            rows = [
                {"id": self.device_id(t), "read_only": t in self._read_only, "expires": until}
                for t, until in self._tokens.items()
            ]
        return sorted(rows, key=lambda r: r["expires"])

    def revoke(self, device_id: str) -> bool:
        """End one device by its id. False when no device has that id."""
        with self._lock:
            self._purge()
            for token in list(self._tokens):
                if self.device_id(token) == device_id:
                    del self._tokens[token]
                    self._read_only.discard(token)
                    return True
        return False

    def is_read_only(self, token: str) -> bool:
        with self._lock:
            return token in self._read_only and token in self._tokens

    def valid(self, token: str) -> bool:
        if not token or not TOKEN_RE.fullmatch(token):
            return False
        with self._lock:
            self._purge()
            return any(secrets.compare_digest(token, known) for known in self._tokens)

    def revoke_all(self) -> int:
        with self._lock:
            self._purge()  # expired ones are already gone; do not count them as devices
            count = len(self._tokens)
            self._tokens.clear()
            self._read_only.clear()
            return count

    def count(self) -> int:
        with self._lock:
            self._purge()
            return len(self._tokens)

    def _purge(self) -> None:
        now = self._clock()
        for token in [t for t, until in self._tokens.items() if until <= now]:
            del self._tokens[token]
            self._read_only.discard(token)


def _hostname_addresses(timeout: float) -> list[str]:
    """Addresses the computer's name resolves to. The lookup can stall for seconds on Windows, so it runs in a
    helper thread and is given up on after ``timeout`` (the interface address above is usually enough)."""
    result: list[str] = []

    def look() -> None:
        try:
            result.extend(str(info[4][0]) for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
        except OSError:
            pass

    worker = threading.Thread(target=look, daemon=True)
    worker.start()
    worker.join(timeout)
    return list(result)


def lan_addresses(timeout: float = 1.0) -> list[str]:
    """This computer's private network addresses (no packet is sent), best first."""
    found: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))  # a documentation address: only picks the outgoing interface
            found.append(probe.getsockname()[0])
    except OSError:
        pass
    found.extend(_hostname_addresses(timeout))
    out: list[str] = []
    for address in found:
        if address and not address.startswith(("127.", "0.", "169.254.")) and address not in out:
            out.append(address)
    return out


def pairing_url(host: str, port: int, token: str, secure: bool = False) -> str:
    """The link the phone opens. The token is in the fragment, so it is never sent to a server or logged."""
    return f"{'https' if secure else 'http'}://{host}:{port}/#t={token}"


def certificate_fingerprint(cert_path: str | Path) -> str:
    """SHA-256 fingerprint of a PEM certificate as ``AB:CD:...``, to compare with what the phone's browser shows."""
    import hashlib
    import ssl

    der = ssl.PEM_cert_to_DER_cert(Path(cert_path).read_text(encoding="ascii", errors="ignore"))
    digest = hashlib.sha256(der).hexdigest().upper()
    return ":".join(digest[i : i + 2] for i in range(0, len(digest), 2))


def certificate_names(cert_path: str | Path) -> set[str] | None:
    """The host names and addresses a PEM certificate is valid for (its Subject Alternative Names), plus the days it
    has left, as ``(names, days_left)``; None when the file cannot be read or ``cryptography`` is missing."""
    try:
        import datetime

        from cryptography import x509

        cert = x509.load_pem_x509_certificate(Path(cert_path).read_bytes())
        try:
            san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        except x509.ExtensionNotFound:
            return None
        names = {str(ip) for ip in san.get_values_for_type(x509.IPAddress)}
        names |= {n.lower() for n in san.get_values_for_type(x509.DNSName)}
        left = (cert.not_valid_after_utc - datetime.datetime.now(datetime.UTC)).days
        return names | {f"@days:{left}"}
    except (ImportError, OSError, ValueError):
        return None


def ensure_self_signed_certificate(
    cert_path: str | Path, key_path: str | Path, names: list[str], renew_days: int = 30
) -> bool:
    """Make the certificate if it is missing, and make it again when this computer has a name or address the
    certificate does not cover (a new LAN address after a router change) or it expires within ``renew_days``.
    Returns True when a new certificate was written (its fingerprint changed, so a phone must trust it again)."""
    wanted = {n.lower() for n in names if n and n not in ("0.0.0.0", "::")}  # noqa: S104 (a wildcard is not a host name)
    have = certificate_names(cert_path) if Path(cert_path).is_file() and Path(key_path).is_file() else None
    if have is not None:
        days = next((int(n[6:]) for n in have if n.startswith("@days:")), 0)
        if wanted <= have and days > renew_days:
            return False
    make_self_signed_certificate(cert_path, key_path, sorted(wanted))
    return True


def make_self_signed_certificate(
    cert_path: str | Path, key_path: str | Path, names: list[str], days: int = 825
) -> None:
    """Write a self-signed certificate and its key for the given host names or addresses (needs the optional
    ``cryptography`` package). The key file is owner-only. Raises RuntimeError when the package is missing."""
    try:
        import datetime
        import ipaddress

        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID
    except ImportError as error:
        raise RuntimeError("Creating a certificate needs the 'cryptography' package") from error
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Media Downloader Ultra")])
    alt: list = []
    for name in dict.fromkeys(n for n in names if n):
        try:
            alt.append(x509.IPAddress(ipaddress.ip_address(name)))
        except ValueError:
            alt.append(x509.DNSName(name))
    now = datetime.datetime.now(datetime.UTC)
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=days))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
    )
    if alt:
        builder = builder.add_extension(x509.SubjectAlternativeName(alt), critical=False)
    cert = builder.sign(key, hashes.SHA256())
    Path(cert_path).parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(key_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(
            key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )
        )
    Path(cert_path).write_bytes(cert.public_bytes(serialization.Encoding.PEM))


def qr_matrix(text: str) -> list[list[bool]] | None:
    """Dark modules of a QR code for ``text`` (with the quiet zone), or None when ``segno`` is not installed."""
    try:
        import segno
    except ImportError:
        return None
    code = segno.make_qr(text, error="m")  # a full QR code: phone cameras do not all read Micro QR
    return [[bool(cell) for cell in row] for row in code.matrix_iter(border=4)]  # 4 modules is the standard quiet zone
