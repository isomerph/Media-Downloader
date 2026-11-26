"""What the app and its browser extension can do, in plain words, plus the statistics that never leave this computer."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional

PERMISSION_WORDS: Dict[str, str] = {
    "nativeMessaging": "Talk to the Media Downloader Ultra app on this computer. Nothing is sent to a website or a server.",
    "downloads": "See downloads your browser starts, so they can be handed to the app instead.",
    "contextMenus": "Add 'Download with Media Downloader' to the right-click menu.",
    "storage": "Remember your choices (sites to skip, minimum size) in the browser.",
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
    "to check for a new version. Nothing else.\n\n"
    "Phones and other computers can reach the app only if you switch on network access. Each one needs a pairing "
    "code you make here, can only add links and pause or resume, and is forgotten when the app closes or when you "
    "choose Forget all devices."
)


def extension_permissions(manifest_path: Path) -> List[dict]:
    """Every permission the extension asks for, with its plain explanation. A permission without words is a bug."""
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    rows = []
    for kind, keys in (("required", manifest.get("permissions", [])),
                       ("optional", manifest.get("optional_permissions", []) + manifest.get("optional_host_permissions", []))):
        for key in keys:
            rows.append({"permission": key, "kind": kind, "words": PERMISSION_WORDS.get(key, "")})
    for item in manifest.get("content_scripts", []):
        for match in item.get("matches", []):
            rows.append({"permission": f"content script on {match}", "kind": "required",
                         "words": "Finds videos and links on the page so the right-click menu and popup can offer them."})
    return rows


def summarize(stats: Optional[dict]) -> Dict[str, object]:
    """Totals for the statistics page, from the local stats file. Pure arithmetic on what is already on disk."""
    stats = stats or {}
    total = int(stats.get("total_downloads", 0) or 0)
    ok = int(stats.get("successful", 0) or 0)
    failed = int(stats.get("failed", 0) or 0)
    sites = stats.get("by_website") if isinstance(stats.get("by_website"), dict) else {}
    top = sorted(((str(k), int(v)) for k, v in sites.items() if isinstance(v, (int, float))), key=lambda kv: -kv[1])[:5]
    return {
        "total": total, "successful": ok, "failed": failed,
        "success_rate": round(100.0 * ok / (ok + failed), 1) if ok + failed else None,
        "bytes": int(stats.get("total_bytes", 0) or 0),
        "seconds": int(stats.get("total_time", 0) or 0),
        "top_sites": top,
    }


def human_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"
