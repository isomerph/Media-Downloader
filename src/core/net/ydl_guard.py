"""Keeps a yt-dlp session from being steered to internal addresses by a public page."""


def guard_ydl(ydl, origin_url: str):
    """Make a yt-dlp session refuse requests to internal addresses when the page the user gave is public.

    An extractor reading a public page can be told (by that page) to fetch http://127.0.0.1/... or the cloud
    metadata address. yt-dlp makes every request through ``ydl.urlopen``, so one wrapper covers extractors and
    downloaders. A URL the user pointed at a LAN host is left alone: that is their choice. The name is checked
    right before each request, so a rebinding window of a few milliseconds remains; direct downloads close it
    with a post-connect check (``_PeerCheckedHTTP``)."""
    from urllib.parse import urlparse

    from core.net.netpolicy import _host_is_internal

    origin_host = urlparse(origin_url or "").hostname or ""
    if not origin_host or _host_is_internal(origin_host):
        return ydl
    original = getattr(ydl, "urlopen", None)
    if original is None:
        return ydl

    def urlopen(request):
        target = getattr(request, "url", request)
        host = urlparse(str(target)).hostname or ""
        if host and _host_is_internal(host):
            raise OSError(f"refused a request to an internal address ({host}) from a public page")
        return original(request)

    ydl.urlopen = urlopen
    return ydl
