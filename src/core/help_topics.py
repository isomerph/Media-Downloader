"""One-line explanations for settings people rarely understand, and where the longer text lives (U17)."""

from __future__ import annotations

GUIDE_URL = "https://github.com/isomerph/Media-Downloader/blob/main/docs/USAGE.md"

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
    "proxy_rotation": (
        "With several proxies listed, each download uses the next one, and a failing proxy is skipped.",
        "Proxy rotation",
    ),
}


def slug(heading: str) -> str:
    """GitHub's anchor for a heading: lower case, spaces to dashes, punctuation dropped."""
    return "".join(c for c in heading.lower().replace(" ", "-") if c.isalnum() or c == "-")


def url(topic: str) -> str:
    return f"{GUIDE_URL}#{slug(TOPICS[topic][1])}"


def explanation(topic: str) -> str:
    return TOPICS[topic][0]
