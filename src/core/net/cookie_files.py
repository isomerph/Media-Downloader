"""Private download folders and Netscape cookie files (split out of core.utils)."""

import logging
import os
import platform
import re
from pathlib import Path

from core.base import (
    PRIVATE_DOWNLOAD_DIR_NAME,
)
from core.system import suppressed

# ============================================================================
# utils - Pure utility functions - formatting, validation, yt-dlp helpers.
# ============================================================================

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_URL_IN_TEXT_RE = re.compile(r"(?:https?://|ftps?://|www\.)[^\s<>\"{}]+", re.IGNORECASE)


def resolve_private_folder(base_folder: Path) -> Path:
    """Private/incognito downloads go in a dedicated hidden subfolder of
    the normal download folder rather than mixing into it, so a quick
    glance at the regular folder doesn't reveal anything. On Unix a
    leading dot already hides it from default file-manager/`ls` views;
    on Windows the dot alone does nothing, so the folder's Windows
    "hidden" attribute is also set (best-effort - failure to set the
    attribute doesn't block the download, it just leaves the folder
    visible like a normal one)."""
    folder = base_folder / PRIVATE_DOWNLOAD_DIR_NAME
    folder.mkdir(parents=True, exist_ok=True)
    if platform.system() == "Windows":
        _set_windows_hidden_attribute(folder)
    return folder


def _set_windows_hidden_attribute(path: Path) -> None:
    try:
        import ctypes

        FILE_ATTRIBUTE_HIDDEN = 0x02
        ctypes.windll.kernel32.SetFileAttributesW(str(path), FILE_ATTRIBUTE_HIDDEN)
    except Exception:  # noqa: BLE001 - best-effort only, never blocks a download
        suppressed.note()


def write_netscape_cookiefile(cookies: list, path: str) -> None:
    """Writes cookies in the Netscape cookies.txt format yt-dlp's
    --cookies / cookiefile option expects. Each cookie is a plain dict
    (not a Qt type) so this is independently testable and reusable from
    anywhere - browser_login.py converts QNetworkCookie objects to this
    shape before calling in.

    Expected keys per cookie: domain, path, secure (bool), expiry (unix
    timestamp int, 0/None for a session cookie), name, value.

    SECURITY: this file contains live session credentials for whatever
    site the cookies belong to - anyone who can read it can act as the
    logged-in user. It's written with the process' default file
    permissions (typically world/group-readable on POSIX), so we lock
    it down to the owner only right after writing, best-effort: a
    permissions failure here shouldn't block the save, since the file
    still works for its intended purpose without it, just less safely.
    """
    lines = ["# Netscape HTTP Cookie File", ""]
    skipped = 0
    for c in cookies:
        domain = c.get("domain", "")
        http_only = bool(c.get("http_only"))
        path_ = c.get("path") or "/"
        secure = "TRUE" if c.get("secure") else "FALSE"
        try:
            expiry = int(c.get("expiry") or 0)
        except (TypeError, ValueError, OverflowError):  # inf/nan/junk -> session cookie
            expiry = 0
        name = c.get("name", "")
        value = c.get("value", "")

        # M17: reject any field containing a tab, newline, or carriage
        # return. The Netscape format is tab-separated with newline-
        # separated rows, so a tab or newline inside a cookie value
        # would corrupt the file for every cookie after it (and, in
        # the value case, could inject a fake cookie row). Real
        # cookies can't contain these characters per RFC 6265; anything
        # that does is malformed input, and skipping it is strictly
        # better than writing a corrupt file.
        if any("\t" in f or "\n" in f or "\r" in f for f in (domain, path_, name, value)):
            skipped += 1
            continue

        # M17: emit the "#HttpOnly_" prefix that yt-dlp and browsers
        # use for HttpOnly cookies, so a cookie read back from a file
        # we wrote round-trips through read_netscape_cookiefile below.
        domain_line = f"#HttpOnly_{domain}" if http_only else domain

        include_subdomains = "TRUE" if domain.startswith(".") else "FALSE"
        lines.append(
            "\t".join(
                [
                    domain_line,
                    include_subdomains,
                    path_,
                    secure,
                    str(expiry),
                    name,
                    value,
                ]
            )
        )

    if skipped:
        logging.getLogger("MediaDownloader").warning(f"Skipped {skipped} malformed cookie(s) while writing {path}")
    # Create the file with mode 0o600 atomically, rather than opening
    # it with the process umask (typically 0o644 → world-readable) and
    # chmod-ing afterwards. The file already contains live cookie
    # data by the time the first byte is written, so any window where
    # it exists with the default permissions is a window where another
    # user on the same machine could read the session.
    #
    # os.open(O_CREAT, 0o600) is also subject to the umask on POSIX,
    # but umask can only *narrow* the mode, never widen it - so the
    # result is 0o600 or stricter, never 0o644. The chmod below stays
    # as a belt-and-braces no-op for the POSIX case and the only
    # mechanism available on Windows (where the mode argument is
    # largely ignored and ACLs are the real story).
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    except Exception:
        # If os.fdopen itself raised (rare), it never took ownership
        # of the fd; close it here so we don't leak it. If the write
        # inside the with-block raised, fdopen has already closed the
        # fd and this becomes a harmless double-close that we swallow.
        try:
            os.close(fd)
        except OSError:
            pass
        raise
    _restrict_to_owner(path)


def _restrict_to_owner(path: str) -> None:
    """Best-effort lock-down of a sensitive file (cookies, saved
    credentials) to owner-read/write only. No-op on failure - Windows'
    permission model doesn't map onto POSIX chmod bits the same way,
    and NTFS ACL surgery isn't worth the complexity for this; POSIX
    (Linux/macOS, the common case for this app) gets real protection."""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def read_netscape_cookiefile(path: str) -> list:
    """Inverse of write_netscape_cookiefile(). Originally test/tooling-only
    (yt-dlp reads the file directly, not this app), but cookie_profile_expiry_info()
    now also uses it to read back a saved profile's cookies for the
    "this profile's cookies expired on X" check in CookieProfilesDialog -
    so unlike a pure test helper, a malformed line here can no longer be
    allowed to blow up with an uncaught exception; it's just skipped
    (and logged) like any other unreadable row, the same as a truncated
    or hand-edited cookies.txt someone might have pointed a profile at."""
    cookies = []
    with open(path, encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            line = line.rstrip("\n").rstrip("\r")
            if not line:
                continue

            # M17: handle the "#HttpOnly_" prefix yt-dlp and browsers
            # write for HttpOnly cookies. Treating these as comments
            # (the previous behaviour) dropped every HttpOnly cookie
            # from the parsed set - including the session cookies the
            # profile most likely exists to preserve.
            http_only = False
            if line.startswith("#HttpOnly_"):
                http_only = True
                line = line[len("#HttpOnly_") :]
            elif line.startswith("#"):
                continue

            parts = line.split("\t")
            if len(parts) != 7:
                continue
            domain, include_subdomains, path_, secure, expiry, name, value = parts
            try:
                expiry_int = int(expiry)
            except ValueError:
                logging.getLogger("MediaDownloader").warning(
                    f"Skipping malformed cookie line {line_no} in {path}: bad expiry {expiry!r}"
                )
                continue
            cookies.append(
                {
                    "domain": domain,
                    "path": path_,
                    "secure": secure == "TRUE",
                    "expiry": expiry_int,
                    "name": name,
                    "value": value,
                    "http_only": http_only,
                }
            )
    return cookies


def cookie_profile_expiry_info(profile: dict) -> dict | None:
    """Best-effort expiry summary for a saved cookie profile, used by
    CookieProfilesDialog to warn "this profile's cookies expired on X"
    instead of the user only finding out when downloads mysteriously
    start failing with a login-required error.

    Only "Cookies file..." profiles carry an inspectable expiry - a
    cookiesfrombrowser profile reads live from the browser's own cookie
    store at download time, so there's nothing fixed to report here.

    Returns None when there's nothing to say (browser-sourced profile,
    unreadable/missing file, or a file with no persistent cookies -
    session-only cookies are expiry=0 and are excluded, since a 0 isn't
    "expired", it's "not time-limited"). Otherwise returns:
        {"expired": bool, "earliest_expiry": int (unix ts)}
    where earliest_expiry is the soonest expiration among any of the
    profile's persistent cookies (the whole session typically breaks
    once its *first* required cookie expires, not its last).
    """
    if not profile or profile.get("source") != "Cookies file...":
        return None
    path = profile.get("file_path")
    if not path or not os.path.isfile(path):
        return None
    try:
        cookies = read_netscape_cookiefile(path)
    except (OSError, UnicodeDecodeError):
        return None

    expiries = [c["expiry"] for c in cookies if c.get("expiry")]
    if not expiries:
        return None

    import time as _time

    earliest = min(expiries)
    return {"expired": earliest <= _time.time(), "earliest_expiry": earliest}
