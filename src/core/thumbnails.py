"""Download a thumbnail image (no Qt). Runs on a worker thread."""
from typing import Optional


def fetch_thumbnail_bytes(thumb_url: str, proxy: str = "", max_bytes: int = 2_000_000) -> Optional[bytes]:
    """Downloads a thumbnail image on a worker thread. Returns None
    on any failure (the card's placeholder then just stays in place
    - a missing thumbnail is never worth surfacing as an error).

    `proxy` is the string captured on the GUI thread by
    `_maybe_fetch_thumbnail`. This method must not read any Qt
    widget itself - it runs on a worker thread.

    Two defensive measures that used to be missing:

      * The URL must have an http/https scheme. Thumbnail URLs come
        from extractor metadata, which is attacker-influenced - a
        malicious playlist can supply any string in a "thumbnail"
        field. Passing a file:// URL to urlopen reads a local file
        and hands the bytes back to the caller, which then tries
        to decode them as a QPixmap. That's a file-disclosure
        primitive for whatever an extractor wanted to read, so the
        scheme is checked before the request goes out.

      * The request goes through the user's configured proxy when
        one is set. Before this, the thumbnail fetch silently
        bypassed the proxy entirely - the panel proxy was passed to
        yt-dlp for the download itself, but the thumbnail preview
        that fires before the download connected directly, telling
        every CDN the extractor named the user's real IP. The same
        is true of the redirect-preview path; see utils.
        expand_url_redirect."""
    from core.utils import _is_http_url, build_proxy_opener

    if not _is_http_url(thumb_url):
        return None
    import urllib.request
    try:
        request = urllib.request.Request(
            thumb_url, headers={"User-Agent": "Mozilla/5.0"},
        )
        opener = build_proxy_opener(proxy)
        with opener.open(request, timeout=8) as response:
            data = response.read(max_bytes)
            return data or None
    except Exception:  # noqa: BLE001
        return None
