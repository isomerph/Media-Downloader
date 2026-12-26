"""Saved site logins for plain-file downloads (HTTP Basic) and for yt-dlp sites.

A login is matched by host: ``example.com`` matches that host only, ``*.example.com`` matches every subdomain.
Passwords are kept in ``site_logins.json`` in the app data folder:

* on Windows they are encrypted with the Windows Data Protection API, so only the same Windows user can read them;
* on macOS and Linux they go into the system keychain (macOS Keychain, Secret Service) through the ``keyring``
  library, and the file keeps only the marker ``keyring:``; saved passwords from older versions are moved there the
  first time the logins are read, entry by entry, and an entry that cannot be moved stays as it was;
* with no usable keychain (headless Linux, Docker, a locked or missing service) they are only obscured, and protected
  by the file being readable by its owner alone. ``storage_status()`` says which of these is in use.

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


KEYRING_SERVICE = "Media Downloader Ultra site login"
KEYRING_MARK = "keyring:"
_keyring_state: dict = {"backend": None, "checked": False, "migrated": False}


def _discover_keyring():
    """The system keychain, or None: not on Windows (DPAPI is used there), not when the package is missing, when no
    real backend exists (``keyring`` then answers with a "fail" backend) or when ``MDU_NO_KEYRING`` is set."""
    if sys.platform == "win32" or os.environ.get("MDU_NO_KEYRING"):
        return None
    try:
        import keyring  # noqa: PLC0415 - only needed on macOS and Linux
        from keyring.backends import fail

        backend = keyring.get_keyring()
        if isinstance(backend, fail.Keyring) or getattr(backend, "priority", 0) <= 0:
            return None
        return keyring
    except Exception:  # noqa: BLE001 - a broken keychain library must not stop logins working from the file
        suppressed.note()
        return None


def _keyring():
    with _lock:
        if not _keyring_state["checked"]:
            _keyring_state["backend"] = _discover_keyring()
            _keyring_state["checked"] = True
        return _keyring_state["backend"]


def use_keyring_for_tests(backend) -> None:
    """Replace the keychain (an object with get_password, set_password and delete_password) or turn it off with None."""
    with _lock:
        _keyring_state.update(backend=backend, checked=True, migrated=False)


def reset_keyring_detection() -> None:
    with _lock:
        _keyring_state.update(backend=None, checked=False, migrated=False)


def storage_status() -> tuple[str, str]:
    """``(kind, text)``: ``dpapi``, ``keychain`` or ``file``, and a sentence for Settings and Diagnostics."""
    if sys.platform == "win32":
        return "dpapi", "Passwords are encrypted for your Windows account (Windows data protection)."
    backend = _keyring()
    if backend is not None:
        name = type(backend.get_keyring()).__name__ if hasattr(backend, "get_keyring") else type(backend).__name__
        return "keychain", f"Passwords are kept in the system keychain ({name})."
    return "file", "No system keychain was found, so passwords are only protected by the file's permissions."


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


def _use_keychain(path) -> bool:
    """Only the app's own login file uses the keychain; a path given by a caller (a test, a tool) stays a plain file."""
    return path is None and _keyring() is not None


def _seal(host: str, password: str, path) -> str:
    """The value to write in the file for ``password``: the keychain marker (secret stored there), or the old forms."""
    if _use_keychain(path):
        try:
            _keyring().set_password(KEYRING_SERVICE, host, password)
            return KEYRING_MARK
        except Exception:  # noqa: BLE001 - locked, denied or missing keychain: keep working from the file
            suppressed.note()
    return protect_password(password)


def _open(entry: dict) -> str:
    stored = entry["password"]
    if stored == KEYRING_MARK:
        backend = _keyring()
        if backend is None:
            return ""  # the secret lives in a keychain this system no longer offers
        try:
            return backend.get_password(KEYRING_SERVICE, entry["host"]) or ""
        except Exception:  # noqa: BLE001
            suppressed.note()
            return ""
    return reveal_password(stored)


def _forget(host: str, path) -> None:
    if _use_keychain(path):
        try:
            _keyring().delete_password(KEYRING_SERVICE, host)
        except Exception:  # noqa: BLE001 - already gone, or the keychain is locked
            suppressed.note()


def migrate_to_keychain(path=None) -> tuple[int, int]:
    """Move file-kept passwords into the keychain. Returns ``(moved, left)``. Each secret is written, read back and
    compared before the file stops holding it; an entry that fails stays in the file exactly as it was."""
    if not _use_keychain(path):
        return 0, 0
    with _lock:
        entries = _stored(path)
        moved = left = 0
        changed = False
        for entry in entries:
            if entry["password"] == KEYRING_MARK:
                continue
            password = reveal_password(entry["password"])
            try:
                backend = _keyring()
                backend.set_password(KEYRING_SERVICE, entry["host"], password)
                if backend.get_password(KEYRING_SERVICE, entry["host"]) != password:
                    raise LoginError("keychain read-back differs")
            except Exception:  # noqa: BLE001
                suppressed.note()
                left += 1
                continue
            entry["password"] = KEYRING_MARK
            moved += 1
            changed = True
        if changed:
            try:
                _write_stored(entries, path)
            except OSError:
                suppressed.note()
                return 0, len(entries)  # the file still has every password; the extra keychain copies are harmless
        return moved, left


def _migrate_once(path) -> None:
    if path is not None or _keyring_state["migrated"] or not _use_keychain(path):
        return
    _keyring_state["migrated"] = True
    migrate_to_keychain(None)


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
    _migrate_once(path)
    return [{"host": e["host"], "username": e["username"], "password": _open(e)} for e in _stored(path)]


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
    with _lock:
        old_hosts = {e["host"] for e in _stored(path)}
        payload = [
            {"host": l["host"], "username": l["username"], "password": _seal(l["host"], l.get("password") or "", path)}
            for l in logins
            if l.get("host") and l.get("username") is not None
        ]
        _write_stored(payload, path)
        for host in old_hosts - {p["host"] for p in payload}:
            _forget(host, path)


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
        entries.append({"host": key, "username": username, "password": _seal(key, password or "", path)})
        _write_stored(entries, path)


def remove_login(host: str, path=None) -> bool:
    key = _key(host)
    with _lock:
        before = _stored(path)
        after = [e for e in before if e["host"] != key]
        if len(after) == len(before):
            return False
        _write_stored(after, path)
        _forget(key, path)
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
