"""One-line explanations for settings people rarely understand, and where the longer text lives (U17)."""

from __future__ import annotations

import sys

_REPO = "https://github.com/isomerph/Media-Downloader/blob"


def guide_url() -> str:
    """The guide that matches the running program: the tag of its version for a packaged release, the main branch
    when running from source (a development build is closer to ``main`` than to any tag)."""
    from core.constants import __version__

    ref = f"v{__version__}" if getattr(sys, "frozen", False) else "main"
    return f"{_REPO}/{ref}/docs/USAGE.md"


GUIDE_URL = guide_url()  # kept for older callers; use guide_url() when the answer must follow a change at run time

# topic id -> (one-line explanation, heading in docs/USAGE.md)
TOPICS: dict[str, tuple[str, str]] = {
    "parallel": (
        "How many downloads run at the same time. More is faster until your connection or the sites push back.",
        "Parallel downloads",
    ),
    "site_limit": (
        "The most downloads from one website at once. Lower it if a site blocks you or slows down.",
        "Site limit",
    ),
    "speed_limit": ("Caps the total download speed so other things on your network keep working.", "Speed limit"),
    "request_pacing": (
        "A pause between requests to the same site. Use it when a site says you are asking too often.",
        "Request pacing",
    ),
    "file_connections": (
        "How many connections the downloader opens to fetch one file in pieces. More is not always faster.",
        "Connections per file",
    ),
    "sponsorblock": (
        "Skips parts of a video that the community has marked, such as sponsor reads and intros.",
        "SponsorBlock",
    ),
    "cookie_profile": (
        "Lets the downloader use a site you are signed in to, for videos that need an account.",
        "Cookies and sign-in",
    ),
    "filename_format": (
        "How downloaded files are named. Custom takes yt-dlp output templates such as %(title)s.%(ext)s.",
        "File names",
    ),
    "proxy_rotation": (
        "With several proxies listed, each download uses the next one, and a failing proxy is skipped.",
        "Proxy rotation",
    ),
    "retries": (
        "How many times a failed download is tried again before it is marked failed.",
        "Retries and timeouts",
    ),
    "stall_timeout": (
        "How long a download may make no progress before it counts as stalled and is retried.",
        "Retries and timeouts",
    ),
    "virus_scan": (
        "Runs a scanner on each finished file. Choose what happens when the scanner is missing or flags a file.",
        "Virus scan",
    ),
    "free_space": (
        "Downloads wait or stop when the drive has less free space than this.",
        "Free space and duplicates",
    ),
    "duplicates": (
        "What to do when a file with the same name already exists: skip it, rename the new one or replace it.",
        "Free space and duplicates",
    ),
    "fragments": (
        "How many pieces of a streamed video (HLS or DASH) are fetched at once. Higher is faster on a good connection.",
        "Connections per file",
    ),
    "force_ip": (
        "Make downloads use only IPv4 or only IPv6. Leave on automatic unless a site or network needs one.",
        "Network options",
    ),
    "user_agent": (
        "The browser name the downloader sends to sites. Change it only if a site refuses the default.",
        "Network options",
    ),
}


def slug(heading: str) -> str:
    """GitHub's anchor for a heading: lower case, spaces to dashes, punctuation dropped."""
    return "".join(c for c in heading.lower().replace(" ", "-") if c.isalnum() or c == "-")


def url(topic: str) -> str:
    return f"{guide_url()}#{slug(TOPICS[topic][1])}"


def explanation(topic: str) -> str:
    return TOPICS[topic][0]
