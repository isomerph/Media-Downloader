"""
Decide whether a pasted link is a media page (yt-dlp) or a plain file.

Rule, in order:
1. A site that a specific yt-dlp extractor handles is media, always.
2. Otherwise, a path ending in a known file extension (archive, installer,
   document, disk image, ...) is a direct file.
3. Anything else goes to yt-dlp, which is the safer default: its generic
   extractor can still find a video on an unknown page.

Qt-free. ``is_media_site`` is injectable so tests don't load 1,000 extractors.
"""

from typing import Callable, Optional
from urllib.parse import unquote, urlparse

MEDIA = "media"
DIRECT = "direct"

DIRECT_EXTENSIONS = frozenset({
    ".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".zst",
    ".iso", ".img", ".dmg", ".exe", ".msi", ".msix", ".appx", ".deb", ".rpm", ".apk", ".appimage", ".whl",
    ".pdf", ".epub", ".mobi", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".csv", ".txt",
    ".bin", ".dat", ".torrent",
})


def _yt_dlp_site(url: str) -> bool:
    """True when a non-generic yt-dlp extractor claims this URL."""
    try:
        from yt_dlp.extractor import gen_extractor_classes
    except Exception:  # noqa: BLE001 - yt-dlp missing or reorganised: treat as unknown
        return False
    for ie in gen_extractor_classes():
        if ie.IE_NAME == "generic" or ie.ie_key() == "Generic":
            continue
        try:
            if ie.suitable(url):
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def file_extension(url: str) -> str:
    path = unquote(urlparse(url).path or "")
    name = path.rsplit("/", 1)[-1]
    return ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""


def classify_url(url: str, is_media_site: Optional[Callable[[str], bool]] = None) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        return MEDIA
    if file_extension(url) not in DIRECT_EXTENSIONS:
        return MEDIA
    return MEDIA if (is_media_site or _yt_dlp_site)(url) else DIRECT


def direct_filename(url: str) -> str:
    name = unquote(urlparse(url).path.rsplit("/", 1)[-1])
    return name or urlparse(url).netloc or "download"
