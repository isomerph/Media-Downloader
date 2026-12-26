"""What the app and its browser extension can do, in plain words, plus the statistics that never leave this computer."""

from __future__ import annotations

import json
from pathlib import Path

PERMISSION_WORDS: dict[str, str] = {
    "nativeMessaging": "Talk to the Media Downloader Ultra app on this computer. Nothing is sent to a website or a server.",
    "downloads": "See downloads your browser starts, so they can be handed to the app instead.",
    "contextMenus": "Add 'Download with Media Downloader' to the right-click menu.",
    "storage": "Remember your choices (sites to skip, minimum size) in the browser.",
    "alarms": "Clears the small 'sent' badge on the toolbar icon a few seconds after a link is sent.",
    "scripting": "Only when you press 'Choose links on this page': reads the links on the page you are on so you can pick which to send.",
    "activeTab": "Look at the page you are on only when you click the extension, to list the media on it.",
    "cookies": "Optional. Pass your login for one site along with a download, only if you switch it on and the browser asks.",
    "<all_urls>": "Optional. Needed together with cookies, so logged-in downloads work on the sites you use.",
}

PRIVACY_TEXT = (
    "Media Downloader Ultra does not collect, send or sell data about you. It has no account, no tracking and no "
    "analytics. The numbers on the statistics page are counted on this computer from your own download history and "
    "are never uploaded.\n\n"
    "The browser extension talks only to this app on this computer. It reads your downloads and, if you allow it, a "
    "site's cookie for one download; the cookie is kept in memory and is never saved to disk.\n\n"
    "The app contacts the sites you download from, and, when you ask, yt-dlp's update source and the release page "
    "to check for a new version. Torrents also contact their trackers, the DHT network and other peers, so those can "
    "see your IP address; the app may ask your router to open a port (UPnP) for that, and RSS feeds contact the feed "
    "address you add. Nothing else.\n\n"
    "Phones and other computers can reach the app only if you switch on network access. Each one needs a pairing "
    "code you make here, can only add links and pause or resume, and is forgotten when the app closes or when you "
    "choose Forget all devices."
)


def extension_permissions(manifest_path: Path) -> list[dict]:
    """Every permission the extension asks for, with its plain explanation. A permission without words is a bug."""
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("The extension manifest is not valid.")
    rows = []
    for kind, keys in (
        ("required", manifest.get("permissions", [])),
        ("optional", manifest.get("optional_permissions", []) + manifest.get("optional_host_permissions", [])),
    ):
        for key in keys:
            rows.append({"permission": key, "kind": kind, "words": PERMISSION_WORDS.get(key, "")})
    for item in manifest.get("content_scripts", []):
        for match in item.get("matches", []):
            rows.append(
                {
                    "permission": f"content script on {match}",
                    "kind": "required",
                    "words": "Runs on every web page only to find videos and show a small Download button over them. "
                    "Nothing is sent until you click that button.",
                }
            )
    return rows


def _whole(value) -> int:
    """A stored count as a whole number; anything that is not a number (a damaged stats file) counts as 0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return int(value) if value == value and abs(value) != float("inf") else 0


def summarize(stats: dict | None) -> dict[str, object]:
    """Totals for the statistics page, from the local stats file. Pure arithmetic on what is already on disk."""
    stats = stats or {}
    total, ok, failed = (
        _whole(stats.get("total_downloads")),
        _whole(stats.get("successful")),
        _whole(stats.get("failed")),
    )
    raw_sites = stats.get("by_website")
    sites: dict = raw_sites if isinstance(raw_sites, dict) else {}
    top = sorted(
        ((str(k), _whole(v)) for k, v in sites.items() if isinstance(v, (int, float)) and not isinstance(v, bool)),
        key=lambda kv: -kv[1],
    )[:5]
    return {
        "total": total,
        "successful": ok,
        "failed": failed,
        "success_rate": round(100.0 * ok / (ok + failed), 1) if ok + failed else None,
        "bytes": _whole(stats.get("total_bytes")),
        "seconds": _whole(stats.get("total_time")),
        "top_sites": top,
    }


def human_bytes(n: float) -> str:
    n = max(0.0, float(n)) if n == n else 0.0
    units = ("B", "KB", "MB", "GB", "TB")
    for _index, unit in enumerate(units):
        if unit == "B" and n < 1024:
            return f"{n:.0f} B"
        if unit != "B" and (round(n, 1) < 1024 or unit == "TB"):
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"
