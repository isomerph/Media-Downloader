"""Preflight for a batch that spans several sites: which hosts have a saved login and which do not.

Offline and read-only: it never contacts a site and never returns a password.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from core.net.logins import login_for, split_url_credentials


def check_batch(urls: list[str], path=None) -> list[dict]:
    """One entry per host, in first-seen order: ``{"host", "count", "login"}``.

    ``login`` is ``"saved"`` (a stored login matches), ``"in-url"`` (credentials are written in the address)
    or ``"none"``.
    """
    hosts: dict[str, dict] = {}
    for url in urls:
        _clean, user, _password = split_url_credentials(url)
        host = (urlsplit(_clean).hostname or "").lower()
        if not host:
            continue
        entry = hosts.setdefault(host, {"host": host, "count": 0, "login": "none"})
        entry["count"] += 1
        if user is not None:
            entry["login"] = "in-url"
        elif entry["login"] == "none" and login_for(url, path) is not None:
            entry["login"] = "saved"
    return list(hosts.values())


def hosts_without_login(urls: list[str], path=None) -> list[str]:
    return [e["host"] for e in check_batch(urls, path) if e["login"] == "none"]
