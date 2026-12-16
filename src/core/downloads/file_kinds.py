"""Sort plain file downloads into folders by kind (Archives, Documents, Installers, ...).

Media from yt-dlp already has its own organisation (by type, by site, by content category). Plain files fetched by
the direct engine had none, so a zip, a PDF and an installer all landed together. With the setting on, each goes to a
subfolder named for what it is. Files of an unknown kind stay where they are.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

_KINDS: dict[str, tuple[str, ...]] = {
    "Archives": ("zip", "7z", "rar", "tar", "gz", "tgz", "bz2", "xz", "zst", "iso", "img", "cab"),
    "Documents": (
        "pdf",
        "doc",
        "docx",
        "xls",
        "xlsx",
        "ppt",
        "pptx",
        "odt",
        "ods",
        "txt",
        "rtf",
        "epub",
        "mobi",
        "csv",
    ),
    "Installers": ("exe", "msi", "msix", "dmg", "pkg", "deb", "rpm", "appimage", "apk"),
    "Images": ("jpg", "jpeg", "png", "gif", "webp", "bmp", "tif", "tiff", "svg", "heic", "avif"),
    "Video": ("mp4", "mkv", "webm", "mov", "avi", "m4v", "flv", "ts", "wmv"),
    "Audio": ("mp3", "m4a", "flac", "wav", "ogg", "opus", "aac", "wma"),
}
_BY_EXT = {ext: kind for kind, exts in _KINDS.items() for ext in exts}
_SAFE_NAME = re.compile(r"[^\w .()+-]")


def extension_of(name_or_url: str) -> str:
    """Lower-case extension without the dot, from a file name or a URL (query and fragment ignored)."""
    path = unquote(urlsplit(name_or_url).path) if "://" in name_or_url else name_or_url
    return PurePosixPath(path.replace("\\", "/")).suffix.lstrip(".").lower()


def kind_of(name_or_url: str) -> str:
    """The kind folder name for a file, or "" when the kind is unknown."""
    return _BY_EXT.get(extension_of(name_or_url), "")


def kind_folder(name_or_url: str, names: dict[str, str] | None = None) -> str:
    """The subfolder for this file: the default kind name, or the user's own name for that kind. Always a single safe
    path segment (no separators, no dots-only name), or "" when the kind is unknown."""
    kind = kind_of(name_or_url)
    if not kind:
        return ""
    custom = (names or {}).get(kind, "")
    text = _SAFE_NAME.sub("_", str(custom or kind)).strip(" .")
    return text[:60] or kind
