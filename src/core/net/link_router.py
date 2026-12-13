"""Decide whether a pasted link is a media page (yt-dlp) or a plain file, and check plain-file links.

Split out of core/utils.py; everything here is still importable from core.utils."""

import re
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from urllib.parse import unquote, urlparse

from core.net.netpolicy import (
    NetworkPolicy,
)
from core.utils import (
    categorize_error,
    check_link_status,
    validate_url,
)

MEDIA = "media"
DIRECT = "direct"

DIRECT_EXTENSIONS = frozenset(
    {
        ".zip",
        ".rar",
        ".7z",
        ".tar",
        ".gz",
        ".tgz",
        ".bz2",
        ".xz",
        ".zst",
        ".iso",
        ".img",
        ".dmg",
        ".exe",
        ".msi",
        ".msix",
        ".appx",
        ".deb",
        ".rpm",
        ".apk",
        ".appimage",
        ".whl",
        ".pdf",
        ".epub",
        ".mobi",
        ".doc",
        ".docx",
        ".xls",
        ".xlsx",
        ".ppt",
        ".pptx",
        ".csv",
        ".txt",
        ".bin",
        ".dat",
        ".torrent",
        ".metalink",
        ".meta4",
        ".vhd",
        ".vhdx",
        ".vmdk",
        ".qcow2",
        ".cab",
        ".jar",
        ".rtf",
        ".odt",
        ".ods",
        ".odp",
    }
)

# What kind of file a plain download is. The window uses this to leave out video and audio choices that mean
# nothing for a zip, and to draw a matching icon where a video would have a thumbnail.
FILE_KIND_LABELS = {
    "disc": "Disc image",
    "archive": "Archive",
    "installer": "Program or installer",
    "document": "Document",
    "torrent": "Torrent file",
    "video": "Video",
    "audio": "Audio",
    "image": "Image",
    "other": "File",
}
_FILE_KIND_EXTENSIONS = {
    "disc": {".iso", ".img", ".dmg", ".vhd", ".vhdx", ".vmdk", ".qcow2"},
    "archive": {".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".zst", ".cab"},
    "installer": {".exe", ".msi", ".msix", ".appx", ".deb", ".rpm", ".apk", ".appimage", ".whl", ".jar"},
    "document": {
        ".metalink",
        ".meta4",
        ".pdf",
        ".epub",
        ".mobi",
        ".doc",
        ".docx",
        ".xls",
        ".xlsx",
        ".ppt",
        ".pptx",
        ".csv",
        ".txt",
        ".rtf",
        ".odt",
        ".ods",
        ".odp",
    },
    "torrent": {".torrent"},
    "video": {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi", ".flv", ".wmv", ".ts", ".mpg", ".mpeg", ".3gp"},
    "audio": {".mp3", ".m4a", ".aac", ".opus", ".ogg", ".oga", ".flac", ".wav", ".wma"},
    "image": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg", ".tif", ".tiff"},
}


def link_file_kind(name_or_url: str) -> str:
    """One of FILE_KIND_LABELS' keys for a file name or link, judged by its extension ("other" when unknown)."""
    text = str(name_or_url or "")
    ext = (
        file_extension(text)
        if "://" in text
        else (("." + text.rsplit(".", 1)[-1].lower()) if "." in text.rsplit("/", 1)[-1] else "")
    )
    for kind, extensions in _FILE_KIND_EXTENSIONS.items():
        if ext in extensions:
            return kind
    return "other"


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


def classify_url(url: str, is_media_site: Callable[[str], bool] | None = None) -> str:
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return MEDIA
    if parsed.scheme.lower() in ("ftp", "ftps"):
        # yt-dlp has no FTP support: any file address goes to the direct engine (a folder address does not)
        return DIRECT if parsed.hostname and parsed.path and not parsed.path.endswith("/") else MEDIA
    if parsed.scheme not in ("http", "https"):
        return MEDIA
    if file_extension(url) not in DIRECT_EXTENSIONS:
        return MEDIA
    return MEDIA if (is_media_site or _yt_dlp_site)(url) else DIRECT


def normalize_sha256(text) -> str:
    """A SHA-256 as 64 lowercase hex digits (an optional ``sha256:`` prefix is allowed), or "" when it is not one."""
    value = str(text or "").strip().lower()
    if value.startswith("sha256:"):
        value = value[7:].strip()
    return value if re.fullmatch(r"[0-9a-f]{64}", value) else ""


def parse_checksum_text(text: str, filename: str) -> str:
    """The SHA-256 for ``filename`` from the text of a checksum file, or "" when it holds none we can trust.

    Understands ``HASH  name`` and ``HASH *name`` (sha256sum), ``SHA256 (name) = HASH`` (BSD) and a file that is
    just one hash. With several lines it needs an exact name match, so a hash can never be taken for another file.
    """
    entries = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        bsd = re.match(r"(?i)^SHA256 \((.+)\) = ([0-9a-f]{64})$", line)
        if bsd:
            entries.append((bsd.group(1), bsd.group(2).lower()))
            continue
        gnu = re.match(r"^([0-9a-fA-F]{64})(?:\s+\*?(.+))?$", line)
        if gnu:
            entries.append((gnu.group(2) or "", gnu.group(1).lower()))
    for name, digest in entries:
        if name and Path(name.replace("\\", "/")).name == filename:
            return digest
    if len(entries) == 1 and not entries[0][0]:
        return entries[0][1]
    return ""


def find_sidecar_checksum(url: str, policy=None, headers: dict | None = None, timeout: float = 8.0) -> str:
    """Look for ``<url>.sha256`` or ``<url>.sha256sum`` beside a file link; returns its SHA-256 or "".

    Two small requests at most (4 KB read limit each). Any failure just means "no checksum found".
    """
    parts = urlparse(url)
    filename = direct_filename(url)
    opener = (policy or NetworkPolicy()).opener()
    for suffix in (".sha256", ".sha256sum"):
        candidate = parts._replace(path=parts.path + suffix, query="", fragment="").geturl()
        try:
            request = urllib.request.Request(candidate, headers={"User-Agent": "Mozilla/5.0", **(headers or {})})
            with opener.open(request, timeout=timeout) as response:
                if response.status != 200:
                    continue
                found = parse_checksum_text(response.read(4096).decode("utf-8", "replace"), filename)
        except Exception:  # noqa: BLE001 - no sidecar, a 404, a timeout: all mean "nothing to check against"
            continue
        if found:
            return found
    return ""


def _direct_result(url: str, name: str, size, kind: str | None = None) -> dict:
    host = urlparse(url).netloc or "Unknown"
    kind = kind or link_file_kind(name)
    return {
        "valid": True,
        "direct": True,
        "file_kind": kind,
        "is_playlist": False,
        "url_type": "file",
        "playlist_count": None,
        "playlist_id": None,
        "selected_video_id": None,
        "selected_video_entry": None,
        "total_duration": None,
        "first_titles": [],
        "entries": None,
        "website": host,
        "video_id": None,
        "like_count": None,
        "upload_date": None,
        "resolutions": [],
        "formats": [],
        "audio_formats": [],
        "subtitle_langs": [],
        "size_bytes": size,
        "info": {"title": name, "uploader": host, "duration": None, "filesize": size, "file_kind": kind},
    }


def _ftp_size(url: str, timeout: float = 8.0):
    """The size an FTP server reports for a file, or None (the download still works without it)."""
    from core.net.netpolicy import default_proxy

    if default_proxy():  # FTP cannot go through an HTTP/SOCKS proxy: do not reveal the address directly
        return None
    try:
        from core.net.ftp import FtpDownloader

        downloader = FtpDownloader(url, ".", timeout=timeout, retries=0)
        ftp = downloader._connect()
        try:
            return ftp.size(downloader.info["path"])
        finally:
            downloader._close(ftp)
    except Exception:  # noqa: BLE001
        return None


def _checks_opener(cookie_opts):
    """Opener for the file probes: the configured proxy (carried in ``cookie_opts["proxy"]``) and no
    Cookie/Authorization header sent on to another server after a redirect."""
    return NetworkPolicy(proxy=str((cookie_opts or {}).get("proxy") or "").strip()).opener()


def _checks_user_agent(cookie_opts) -> str:
    """The User-Agent the user configured (carried in ``cookie_opts["http_headers"]``), else a browser-like default."""
    headers = (cookie_opts or {}).get("http_headers") or {}
    return str(headers.get("User-Agent") or "Mozilla/5.0")


def check_direct_link(url: str, cookie_opts=None) -> dict:
    """The window's equivalent of ``check_link_status`` for a plain file: no yt-dlp, just a size probe.

    The result has every key the download page reads from a media result, so a file link gets a
    normal card. ``direct`` marks it for the direct engine; the size is None when the server
    won't say (the download still works).
    """
    from core.net.logins import auth_headers_for, strip_url_credentials

    size = None
    if urlparse(url.strip()).scheme.lower() in ("ftp", "ftps"):
        return _direct_result(strip_url_credentials(url), direct_filename(strip_url_credentials(url)), _ftp_size(url))
    try:
        request = urllib.request.Request(
            strip_url_credentials(url),
            method="HEAD",
            headers={"User-Agent": _checks_user_agent(cookie_opts), **auth_headers_for(url)},
        )
        with _checks_opener(cookie_opts).open(request, timeout=10) as response:
            length = response.headers.get("Content-Length")
            size = int(length) if length and length.isascii() and length.isdigit() else None
            if size and "bytes" in (response.headers.get("Accept-Ranges") or "").lower():
                from core.net import info_cache

                # The download that follows would ask the same thing again; hand it the answer (it is used once, for a minute).
                info_cache.put_probe(
                    strip_url_credentials(url),
                    {
                        "url": response.geturl(),
                        "size": size,
                        "disposition": response.headers.get("Content-Disposition", ""),
                        "etag": response.headers.get("ETag", ""),
                        "last_modified": response.headers.get("Last-Modified", ""),
                    },
                )
    except Exception:  # noqa: BLE001 - many servers refuse HEAD; the file may still download fine
        size = None
    return _direct_result(strip_url_credentials(url), direct_filename(strip_url_credentials(url)), size)


# What a server's Content-Type says about a file when the link has no useful extension.
_CONTENT_TYPE_KINDS = {
    "application/zip": "archive",
    "application/x-zip-compressed": "archive",
    "application/x-7z-compressed": "archive",
    "application/vnd.rar": "archive",
    "application/x-rar-compressed": "archive",
    "application/gzip": "archive",
    "application/x-gzip": "archive",
    "application/x-tar": "archive",
    "application/x-bzip2": "archive",
    "application/x-xz": "archive",
    "application/zstd": "archive",
    "application/x-iso9660-image": "disc",
    "application/x-cd-image": "disc",
    "application/x-apple-diskimage": "disc",
    "application/x-msdownload": "installer",
    "application/vnd.microsoft.portable-executable": "installer",
    "application/x-msi": "installer",
    "application/vnd.android.package-archive": "installer",
    "application/x-debian-package": "installer",
    "application/x-rpm": "installer",
    "application/pdf": "document",
    "application/epub+zip": "document",
    "application/msword": "document",
    "application/vnd.ms-excel": "document",
    "application/vnd.ms-powerpoint": "document",
    "application/x-bittorrent": "torrent",
}


def probe_file_link(url: str, cookie_opts=None, timeout: float = 10.0) -> dict | None:
    """A ``check_direct_link``-style result when ``url`` serves a plain file even though its address says nothing
    (``/download?id=3``, a redirect to a CDN), or None when it is a web page or media for yt-dlp.

    One HEAD request (a one-byte GET when the server refuses HEAD). A file is recognised by an attachment
    Content-Disposition or by a binary Content-Type; web pages, text, JSON, audio and video are left to yt-dlp.
    """
    from email.message import Message

    if urlparse(url.strip()).scheme not in ("http", "https"):
        return None
    from core.net.logins import auth_headers_for, strip_url_credentials

    login = auth_headers_for(url)
    url = strip_url_credentials(url)
    headers = None
    for method, extra in (("HEAD", {}), ("GET", {"Range": "bytes=0-0"})):
        try:
            request = urllib.request.Request(
                url, method=method, headers={"User-Agent": _checks_user_agent(cookie_opts), **login, **extra}
            )
            with _checks_opener(cookie_opts).open(request, timeout=timeout) as response:
                headers = response.headers
                final_url = response.geturl()
                if method == "GET":
                    response.read(1)
            break
        except Exception:  # noqa: BLE001 - this server won't tell us: leave the link to yt-dlp
            continue
    if headers is None:
        return None
    content_type = (headers.get("Content-Type") or "").split(";")[0].strip().lower()
    disposition = headers.get("Content-Disposition") or ""
    name = ""
    if disposition:
        msg = Message()
        msg["content-disposition"] = disposition
        name = msg.get_filename() or ""
        match = re.search(r"filename\*\s*=\s*([^']*)'[^']*'([^;]+)", disposition, re.I)
        if match:
            try:
                name = unquote(match.group(2), encoding=match.group(1) or "utf-8")
            except LookupError:
                name = unquote(match.group(2))
    is_attachment = disposition.lower().lstrip().startswith("attachment") or bool(name)
    mediaish = content_type.startswith(("text/", "audio/", "video/", "image/")) or content_type in (
        "application/json",
        "application/xhtml+xml",
        "application/xml",
        "application/vnd.apple.mpegurl",
        "application/x-mpegurl",
        "application/dash+xml",
    )
    known_kind = _CONTENT_TYPE_KINDS.get(content_type)
    binary = content_type == "application/octet-stream" or known_kind is not None
    if not (known_kind or (is_attachment and content_type != "text/html") or (binary and not mediaish)):
        return None
    name = name or direct_filename(final_url or url)
    length = headers.get("Content-Length")
    size = int(length) if length and length.isascii() and length.isdigit() else None
    range_total = re.search(r"/(\d+)$", headers.get("Content-Range") or "")
    if range_total:
        size = int(range_total.group(1))
    kind = link_file_kind(name)
    if kind == "other" and known_kind:
        kind = known_kind
    return _direct_result(url, name, size, kind)


def check_link_auto(url: str, cookie_opts=None) -> dict:
    """Pick the checker for a link and run it. Meant for a worker thread: telling a file link from a media
    page asks every yt-dlp extractor, which is slow the first time."""
    return (check_direct_link if classify_url(url) == DIRECT else check_link_smart)(url, cookie_opts)


def check_link_smart(url: str, cookie_opts=None) -> dict:
    """What the window runs for a link: yt-dlp first; when yt-dlp has no extractor for it, look at what the server
    actually sends, so a file behind an address with no extension still gets file treatment."""
    result = check_link_status(url, cookie_opts)
    if result.get("valid") or categorize_error(result.get("error", "")).get("category") != "unsupported":
        return result
    return probe_file_link(url, cookie_opts) or result


def direct_filename(url: str) -> str:
    try:
        parsed = urlparse(url)
    except ValueError:  # e.g. an unclosed IPv6 bracket
        return "download"
    name = unquote(parsed.path.rsplit("/", 1)[-1])
    return name or parsed.netloc or "download"


def extract_mdu_scheme_url(text: str) -> str | None:
    """If `text` is an mdu:// URL of the form ``mdu://add?url=<url>``
    (or ``mdu://?url=<url>``), return the decoded, validated inner URL.
    Otherwise return None.

    Lets a "Send to Media Downloader" browser bookmarklet, an external
    tool, or a shell script feed a link into the app via a custom URL
    scheme. The scheme itself has to be registered with the OS (a
    packaging concern, not an app concern); this helper handles the
    format once the string has reached the app — whether via argv,
    the clipboard monitor, or a future IPC channel.

    Accepts both ``mdu://add?url=X`` (host=add) and ``mdu://?url=X``
    (host empty) because a bookmarklet can't reliably know which form
    the OS handler will forward.
    """
    if not isinstance(text, str):
        return None
    text = text.strip()
    if not text.lower().startswith("mdu://"):
        return None
    from urllib.parse import parse_qs, urlparse

    try:
        parsed = urlparse(text)
    except ValueError:
        return None
    params = parse_qs(parsed.query)
    url_values = params.get("url") or params.get("u")
    if not url_values:
        return None
    candidate = (url_values[0] or "").strip()
    if not candidate:
        return None
    ok, checked = validate_url(candidate)
    return checked if ok else None
