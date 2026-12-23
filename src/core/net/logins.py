"""Saved site logins for plain-file downloads (HTTP Basic) and for yt-dlp sites.

A login is matched by host: ``example.com`` matches that host only, ``*.example.com`` matches every subdomain.
Passwords are kept in ``site_logins.json`` in the app data folder:

* on Windows they are encrypted with the Windows Data Protection API, so only the same Windows user can read them;
* elsewhere they are only obscured, and protected by the file being readable by its owner alone.

Logins are never written into the queue file, history, settings backups or support bundles, and are sent only to
the host they were saved for (the direct engine drops the Authorization header on a redirect to another host).
HTTP Basic is sent for plain files, and a server that asks for HTTP Digest (MD5 or SHA-256, `qop=auth`) is answered with
the same saved login; NTLM servers will answer 401.
"""

from __future__ import annotations

import base64
import ipaddress
import json
import logging
import os
import sys
import threading
import time
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from core.base import APP_DATA_DIR
from core.system import suppressed

LOGINS_PATH = APP_DATA_DIR / "site_logins.json"
_lock = threading.RLock()
_cache: dict = {}  # path -> ((mtime_ns, size), stored entries): the file is read once per change


class LoginError(OSError):
    """A login that cannot be saved, with a sentence the user can read."""


# ----- password protection --------------------------------------------------------------------------------


def _dpapi(data: bytes, protect: bool) -> bytes | None:
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class Blob(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        source = Blob(
            len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char))
        )
        out = Blob()
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        func = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
        func.argtypes = [
            ctypes.POINTER(Blob),
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(Blob),
        ]
        func.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        ok = func(ctypes.byref(source), None, None, None, None, 0, ctypes.byref(out))
        if not ok:
            return None
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))
    except Exception:  # noqa: BLE001
        return None


def protect_password(password: str) -> str:
    raw = password.encode("utf-8")
    sealed = _dpapi(raw, True)
    if sealed is not None:
        return "dpapi:" + base64.b64encode(sealed).decode("ascii")
    if sys.platform == "win32":
        # The file is documented as encrypted on Windows; never quietly keep a password readable instead.
        raise LoginError("Windows could not encrypt the password, so it was not saved.")
    return "b64:" + base64.b64encode(raw).decode("ascii")


def reveal_password(stored: str) -> str:
    try:
        kind, _, payload = str(stored).partition(":")
        blob = base64.b64decode(payload)
        if kind == "dpapi":
            opened = _dpapi(blob, False)
            return opened.decode("utf-8") if opened is not None else ""
        if kind == "b64":
            return blob.decode("utf-8")
    except Exception:  # noqa: BLE001
        suppressed.note()
    return ""


# ----- the store --------------------------------------------------------------------------------------------


def _normalise_host(host: str) -> str:
    """``https://User@Example.com:8080/x`` -> ``example.com``; ``[::1]:80`` -> ``::1``; a trailing dot is dropped."""
    host = (host or "").strip().lower()
    if "://" in host:
        host = urlsplit(host).hostname or ""
    host = host.split("/")[0].split("@")[-1]
    if host.startswith("["):
        host = host[1:].split("]")[0]
    elif host.count(":") == 1:
        host = host.rsplit(":", 1)[0]
    return host.rstrip(".")


def _key(host: str) -> str:
    """The name a login is stored under: a wildcard keeps its ``*.``, anything else is normalised."""
    host = (host or "").strip().lower()
    return "*." + _normalise_host(host[2:]) if host.startswith("*.") else _normalise_host(host)


def host_matches(pattern: str, host: str) -> bool:
    pattern, host = _normalise_host(pattern), _normalise_host(host)
    if not pattern or not host:
        return False
    if pattern.startswith("*."):
        return host.endswith(pattern[1:]) and host != pattern[2:]
    return pattern == host


def _stored(path=None) -> list[dict]:
    """The saved entries as they are in the file (passwords still protected), host names normalised."""
    target = path or LOGINS_PATH
    with _lock:
        try:
            stat = target.stat()
            signature = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            return []
        cached = _cache.get(str(target))
        if cached and cached[0] == signature:
            return [dict(entry) for entry in cached[1]]
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        entries = []
        for raw in data if isinstance(data, list) else []:
            if isinstance(raw, dict) and raw.get("host") and raw.get("username") is not None:
                entries.append(
                    {
                        "host": _key(str(raw["host"])),
                        "username": str(raw["username"]),
                        "password": str(raw.get("password", "")),
                    }
                )
        _cache[str(target)] = (signature, entries)
        return [dict(entry) for entry in entries]


def load_logins(path=None) -> list[dict]:
    """Saved logins as [{"host", "username", "password"}] with the password revealed."""
    return [
        {"host": e["host"], "username": e["username"], "password": reveal_password(e["password"])}
        for e in _stored(path)
    ]


def _write_stored(entries: list[dict], path=None) -> None:
    target = path or LOGINS_PATH
    with _lock:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        try:
            tmp.unlink()  # a stale file would keep its old, maybe wider, permissions
        except OSError:
            pass
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # owner-only from the first byte
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(entries, indent=2))
                handle.flush()
                os.fsync(handle.fileno())
            for attempt in range(5):  # an antivirus scan can hold the file for a moment
                try:
                    os.replace(tmp, target)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.1)
        except OSError:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
        _cache.pop(str(target), None)


def save_logins(logins: list[dict], path=None) -> None:
    payload = [
        {"host": l["host"], "username": l["username"], "password": protect_password(l.get("password") or "")}
        for l in logins
        if l.get("host") and l.get("username") is not None
    ]
    _write_stored(payload, path)


def set_login(host: str, username: str, password: str, path=None) -> None:
    """Save (or replace) the login for ``host``. Other logins are written back exactly as they were stored, so one
    that cannot be read right now (another Windows user, a failed decrypt) is never overwritten with nothing."""
    key = _key(host)
    if not key or key == "*.":
        raise LoginError("Enter the site this login is for.")
    if key.startswith("*.") and "." not in key[2:]:
        raise LoginError("A wildcard needs a whole site name, such as *.example.com, not a bare ending like *.com.")
    with _lock:
        entries = [e for e in _stored(path) if e["host"] != key]
        entries.append({"host": key, "username": username, "password": protect_password(password or "")})
        _write_stored(entries, path)


def remove_login(host: str, path=None) -> bool:
    key = _key(host)
    with _lock:
        before = _stored(path)
        after = [e for e in before if e["host"] != key]
        if len(after) == len(before):
            return False
        _write_stored(after, path)
        return True


def login_for(url: str, path=None) -> tuple[str, str] | None:
    """(username, password) for ``url``: credentials written in the address win, then the most specific saved login."""
    clean, user, password = split_url_credentials(url)
    host = urlsplit(clean).hostname or ""
    if user is not None:
        if password is None:  # https://bob@host/f: the password may already be saved
            for login in load_logins(path):
                if login["username"] == user and host_matches(login["host"], host):
                    return user, login["password"]
        return user, password or ""
    best = None
    for login in load_logins(path):
        if host_matches(login["host"], host):
            specificity = 0 if login["host"].startswith("*.") else 1  # an exact host beats a wildcard
            if best is None or specificity > best[0]:
                best = (specificity, login)
    return (best[1]["username"], best[1]["password"]) if best else None


# ----- URLs and headers -------------------------------------------------------------------------------------


def split_url_credentials(url: str) -> tuple[str, str | None, str | None]:
    """``https://user:pw@host/f`` -> (``https://host/f``, "user", "pw"). No credentials: (url, None, None)."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url, None, None
    if "@" not in parts.netloc:
        return url, None, None
    userinfo, _, hostport = parts.netloc.rpartition("@")
    user, colon, password = userinfo.partition(":")
    return (
        urlunsplit((parts.scheme, hostport, parts.path, parts.query, parts.fragment)),
        unquote(user),
        (unquote(password) if colon else None),
    )


def strip_url_credentials(url: str) -> str:
    return split_url_credentials(url)[0]


def with_url_credentials(url: str, username: str, password: str = "") -> str:
    clean = strip_url_credentials(url)
    parts = urlsplit(clean)
    userinfo = quote(username, safe="") + (":" + quote(password, safe="") if password else "")
    return urlunsplit((parts.scheme, f"{userinfo}@{parts.netloc}", parts.path, parts.query, parts.fragment))


def basic_auth_header(username: str, password: str) -> str:
    token = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
    return "Basic " + token


def _safe_for_basic_auth(url: str) -> bool:
    """Basic auth is only a base64 copy of the password, so it goes over https, or over http to a machine on this
    computer or home network (localhost, a private address, a single-label or .local/.lan name), never over http
    to a host on the public internet where anyone on the path can read it."""
    parts = urlsplit(url)
    if parts.scheme.lower() == "https":
        return True
    if parts.scheme.lower() != "http":
        return False
    host = (parts.hostname or "").lower()
    if not host:
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host == "localhost" or "." not in host or host.endswith((".local", ".lan", ".home.arpa", ".internal"))
    return address.is_loopback or address.is_private or address.is_link_local


def auth_headers_for(url: str, path=None) -> dict:
    """``{"Authorization": "Basic ..."}`` for ``url`` when a login applies, otherwise {}.
    Nothing is sent over plain http to a public host."""
    found = login_for(url, path)
    if not found:
        return {}
    if not _safe_for_basic_auth(url):
        logging.getLogger(__name__).warning(
            "Not sending the saved login for %s over plain http; use https.", urlsplit(url).hostname or "that host"
        )
        return {}
    return {"Authorization": basic_auth_header(*found)}


def adopt_url_credentials(url: str, path=None) -> str:
    """Move ``user:pass@`` out of an address and into the login store, so it never lands in the queue or history."""
    clean, user, password = split_url_credentials(url)
    if user is None:
        return url
    host = urlsplit(clean).hostname or ""
    if host:
        if password is None and any(l["username"] == user and host_matches(l["host"], host) for l in load_logins(path)):
            return clean  # nothing new to remember; do not blank the saved password
        try:
            set_login(host, user, password or "", path)
        except OSError as error:
            logging.getLogger(__name__).warning("Could not save the login for %s: %s", host, error)
    return clean


# ----- HTTP Digest (RFC 7616 / 2617) -----------------------------------------------------------------------


def parse_digest_challenge(header: str) -> dict | None:
    """The fields of a ``WWW-Authenticate: Digest ...`` header, or None when it is some other scheme."""
    text = (header or "").strip()[:4096]
    if not text.lower().startswith("digest "):
        return None
    body = text[7:]
    fields: dict[str, str] = {}
    pos, size = 0, len(body)
    while pos < size:
        while pos < size and body[pos] in " \t,":
            pos += 1
        eq = body.find("=", pos)
        if eq < 0:
            break
        key = body[pos:eq].strip().lower()
        pos = eq + 1
        while pos < size and body[pos] in " \t":
            pos += 1
        if pos < size and body[pos] == '"':
            pos += 1
            chars: list[str] = []
            while pos < size and body[pos] != '"':
                if body[pos] == "\\" and pos + 1 < size:
                    pos += 1
                chars.append(body[pos])
                pos += 1
            pos += 1
            value = "".join(chars)
        else:
            end = pos
            while end < size and body[end] not in " \t,":
                end += 1
            value = body[pos:end]
            pos = end
        if key and key.replace("-", "").replace("_", "").isalnum():
            fields[key] = value
    return fields if fields.get("nonce") and fields.get("realm") is not None else None


def digest_authorization(
    challenge: dict, method: str, url: str, username: str, password: str, nc: int = 1, cnonce: str = ""
) -> str | None:
    """The ``Authorization`` value that answers ``challenge`` (MD5, SHA-256, their ``-sess`` forms, ``qop=auth``).
    None when the server asks for something not supported (``auth-int``, an unknown algorithm)."""
    import hashlib
    import secrets

    algorithm = (challenge.get("algorithm") or "MD5").upper()
    base = algorithm.removesuffix("-SESS")
    hash_name = {"MD5": "md5", "SHA-256": "sha256"}.get(base)
    if hash_name is None:
        return None
    qops = [q.strip().lower() for q in (challenge.get("qop") or "").split(",") if q.strip()]
    if qops and "auth" not in qops:
        return None

    def h(text: str) -> str:
        return hashlib.new(hash_name, text.encode("utf-8"), usedforsecurity=False).hexdigest()

    parts = urlsplit(url)
    uri = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    realm, nonce = challenge["realm"], challenge["nonce"]
    cnonce = cnonce or secrets.token_hex(8)
    ha1 = h(f"{username}:{realm}:{password}")
    if algorithm.endswith("-SESS"):
        ha1 = h(f"{ha1}:{nonce}:{cnonce}")
    ha2 = h(f"{method.upper()}:{uri}")
    ncv = f"{nc:08x}"
    if qops:
        response = h(f"{ha1}:{nonce}:{ncv}:{cnonce}:auth:{ha2}")
    else:
        response = h(f"{ha1}:{nonce}:{ha2}")

    def q(value: str) -> str:
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

    out = [
        f"username={q(username)}",
        f"realm={q(realm)}",
        f"nonce={q(nonce)}",
        f"uri={q(uri)}",
        f"response={q(response)}",
    ]
    if challenge.get("algorithm"):
        out.append(f"algorithm={challenge['algorithm']}")
    if qops:
        out += ["qop=auth", f"nc={ncv}", f"cnonce={q(cnonce)}"]
    if challenge.get("opaque") is not None:
        out.append(f"opaque={q(challenge['opaque'])}")
    return "Digest " + ", ".join(out)
