"""Saved site logins for plain-file downloads (HTTP Basic) and for yt-dlp sites.

A login is matched by host: ``example.com`` matches that host only, ``*.example.com`` matches every subdomain.
Passwords are kept in ``site_logins.json`` in the app data folder:

* on Windows they are encrypted with the Windows Data Protection API, so only the same Windows user can read them;
* elsewhere they are only obscured, and protected by the file being readable by its owner alone.

Logins are never written into the queue file, history, settings backups or support bundles, and are sent only to
the host they were saved for (the direct engine drops the Authorization header on a redirect to another host).
Only HTTP Basic is sent for plain files; Digest and NTLM servers will answer 401.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import threading
from typing import List, Optional, Tuple
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from core.base import APP_DATA_DIR

LOGINS_PATH = APP_DATA_DIR / "site_logins.json"
_lock = threading.RLock()


# ----- password protection --------------------------------------------------------------------------------

def _dpapi(data: bytes, protect: bool) -> Optional[bytes]:
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class Blob(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        source = Blob(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char)))
        out = Blob()
        func = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
        ok = func(ctypes.byref(source), None, None, None, None, 0, ctypes.byref(out))
        if not ok:
            return None
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(out.pbData)
    except Exception:  # noqa: BLE001
        return None


def protect_password(password: str) -> str:
    raw = password.encode("utf-8")
    sealed = _dpapi(raw, True)
    if sealed is not None:
        return "dpapi:" + base64.b64encode(sealed).decode("ascii")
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
        pass
    return ""


# ----- the store --------------------------------------------------------------------------------------------

def _normalise_host(host: str) -> str:
    host = (host or "").strip().lower()
    if "://" in host:
        host = urlsplit(host).hostname or ""
    return host.split("/")[0].split("@")[-1].rsplit(":", 1)[0] if host.count(":") == 1 else host.split("/")[0]


def host_matches(pattern: str, host: str) -> bool:
    pattern, host = _normalise_host(pattern), _normalise_host(host)
    if not pattern or not host:
        return False
    if pattern.startswith("*."):
        return host.endswith(pattern[1:]) and host != pattern[2:]
    return pattern == host


def load_logins(path=None) -> List[dict]:
    """Saved logins as [{"host", "username", "password"}] with the password revealed."""
    with _lock:
        try:
            data = json.loads((path or LOGINS_PATH).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
    result = []
    for raw in data if isinstance(data, list) else []:
        if isinstance(raw, dict) and raw.get("host") and raw.get("username") is not None:
            result.append({"host": _normalise_host(str(raw["host"])) if not str(raw["host"]).startswith("*.")
                           else str(raw["host"]).lower(),
                           "username": str(raw["username"]), "password": reveal_password(raw.get("password", ""))})
    return result


def save_logins(logins: List[dict], path=None) -> None:
    target = path or LOGINS_PATH
    payload = [{"host": l["host"], "username": l["username"], "password": protect_password(l.get("password", ""))}
               for l in logins if l.get("host") and l.get("username") is not None]
    with _lock:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        try:
            tmp.unlink()                      # a stale file would keep its old, maybe wider, permissions
        except OSError:
            pass
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)      # owner-only from the first byte
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, indent=2))
        os.replace(tmp, target)


def set_login(host: str, username: str, password: str, path=None) -> None:
    """Save (or replace) the login for ``host``."""
    host = host.strip().lower() if host.strip().startswith("*.") else _normalise_host(host)
    logins = [l for l in load_logins(path) if l["host"] != host]
    logins.append({"host": host, "username": username, "password": password})
    save_logins(logins, path)


def remove_login(host: str, path=None) -> bool:
    before = load_logins(path)
    after = [l for l in before if l["host"] != host.strip().lower()]
    if len(after) == len(before):
        return False
    save_logins(after, path)
    return True


def login_for(url: str, path=None) -> Optional[Tuple[str, str]]:
    """(username, password) for ``url``: credentials written in the address win, then the most specific saved login."""
    clean, user, password = split_url_credentials(url)
    if user is not None:
        return user, password or ""
    host = urlsplit(clean).hostname or ""
    best = None
    for login in load_logins(path):
        if host_matches(login["host"], host):
            specificity = 0 if login["host"].startswith("*.") else 1           # an exact host beats a wildcard
            if best is None or specificity > best[0]:
                best = (specificity, login)
    return (best[1]["username"], best[1]["password"]) if best else None


# ----- URLs and headers -------------------------------------------------------------------------------------

def split_url_credentials(url: str) -> Tuple[str, Optional[str], Optional[str]]:
    """``https://user:pw@host/f`` -> (``https://host/f``, "user", "pw"). No credentials: (url, None, None)."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url, None, None
    if "@" not in parts.netloc:
        return url, None, None
    userinfo, _, hostport = parts.netloc.rpartition("@")
    user, colon, password = userinfo.partition(":")
    return urlunsplit((parts.scheme, hostport, parts.path, parts.query, parts.fragment)), unquote(user), (
        unquote(password) if colon else None)


def strip_url_credentials(url: str) -> str:
    return split_url_credentials(url)[0]


def with_url_credentials(url: str, username: str, password: str = "") -> str:
    clean = strip_url_credentials(url)
    parts = urlsplit(clean)
    userinfo = quote(username, safe="") + (":" + quote(password, safe="") if password else "")
    return urlunsplit((parts.scheme, f"{userinfo}@{parts.netloc}", parts.path, parts.query, parts.fragment))


def basic_auth_header(username: str, password: str) -> str:
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    return "Basic " + token


def auth_headers_for(url: str, path=None) -> dict:
    """``{"Authorization": "Basic ..."}`` for ``url`` when a login applies, otherwise {}."""
    found = login_for(url, path)
    return {"Authorization": basic_auth_header(*found)} if found else {}


def adopt_url_credentials(url: str, path=None) -> str:
    """Move ``user:pass@`` out of an address and into the login store, so it never lands in the queue or history."""
    clean, user, password = split_url_credentials(url)
    if user is None:
        return url
    host = urlsplit(clean).hostname or ""
    if host:
        set_login(host, user, password or "", path)
    return clean
