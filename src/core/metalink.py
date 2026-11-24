"""Metalink (RFC 5854 ``.meta4`` and the older 3.0 ``.metalink``): one file with its mirrors and checksums."""
from __future__ import annotations

import re
import urllib.request
from dataclasses import dataclass, field
from typing import List, Optional
from urllib.parse import urlsplit

MAX_BYTES = 2 * 1024 * 1024
MAX_FILES = 200
MAX_MIRRORS = 20
_SCHEMES = ("http", "https", "ftp", "ftps")
_HASH_NAMES = {"sha-256": "sha256", "sha256": "sha256"}


class MetalinkError(Exception):
    pass


@dataclass
class MetalinkFile:
    name: str
    size: Optional[int] = None
    sha256: str = ""
    other_hash: str = ""                       # e.g. "sha-1" when no SHA-256 is given (not verified)
    urls: List[str] = field(default_factory=list)       # best first


def is_metalink_url(url: str) -> bool:
    try:
        path = urlsplit((url or "").strip()).path.lower()
    except ValueError:
        return False
    return path.endswith((".meta4", ".metalink"))


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _children(node, name: str):
    return [c for c in node if _local(c.tag) == name]


def _find(node, name: str):
    for child in node.iter():
        if _local(child.tag) == name:
            return child
    return None


def parse_metalink(data) -> List[MetalinkFile]:
    """The files in a Metalink document. Raises MetalinkError when it is not one."""
    import xml.etree.ElementTree as ET
    raw = data if isinstance(data, bytes) else str(data).encode("utf-8")
    if len(raw) > MAX_BYTES:
        raise MetalinkError("The Metalink file is too large.")
    try:
        # Only UTF-8: in UTF-16 the byte checks below cannot see "<!ENTITY", but the XML parser still reads it.
        raw = raw.decode("utf-8-sig").encode("utf-8")
    except UnicodeDecodeError:
        raise MetalinkError("The Metalink file must be UTF-8 text.") from None
    if b"<!doctype" in raw[:65536].lower() or b"<!entity" in raw.lower():
        raise MetalinkError("The Metalink file uses features that are not allowed.")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise MetalinkError(f"Not a valid Metalink file: {exc}") from exc
    if _local(root.tag) != "metalink":
        raise MetalinkError("Not a Metalink file.")
    version4 = "ietf" in root.tag
    out: List[MetalinkFile] = []
    for node in root.iter():
        if _local(node.tag) != "file":
            continue
        name = (node.get("name") or "").strip()
        if not name:
            continue
        entry = MetalinkFile(name=name)
        size = _find(node, "size")
        if size is not None and (size.text or "").strip().isdigit():
            entry.size = int(size.text.strip())
        for h in node.iter():
            if _local(h.tag) != "hash":
                continue
            kind = (h.get("type") or "").strip().lower()
            value = (h.text or "").strip().lower()
            if kind in _HASH_NAMES and re.fullmatch(r"[0-9a-f]{64}", value):
                entry.sha256 = value
            elif kind and value and not entry.other_hash:
                entry.other_hash = kind
        ranked = []
        for index, u in enumerate(node.iter()):
            if _local(u.tag) != "url":
                continue
            text = (u.text or "").strip()
            if urlsplit(text).scheme.lower() not in _SCHEMES or not urlsplit(text).netloc:
                continue
            if u.get("type") and u.get("type").lower() in ("bittorrent", "torrent"):
                continue
            try:
                if version4:
                    rank = float(u.get("priority") or 999999)             # lower is better
                else:
                    rank = -float(u.get("preference") or 0)               # higher is better
            except ValueError:
                rank = 999999.0
            ranked.append((rank, index, text))
        seen = set()
        for _, _, text in sorted(ranked):
            if text not in seen:
                seen.add(text)
                entry.urls.append(text)
        entry.urls = entry.urls[:MAX_MIRRORS]
        if entry.urls:
            out.append(entry)
        if len(out) >= MAX_FILES:
            break
    if not out:
        raise MetalinkError("The Metalink file lists no downloadable files.")
    return out


def fetch_metalink(url: str, policy=None, headers: Optional[dict] = None, timeout: float = 20.0) -> List[MetalinkFile]:
    from core.utils import NetworkPolicy
    opener = (policy or NetworkPolicy()).opener()
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 MediaDownloaderUltra", **(headers or {})})
    try:
        with opener.open(request, timeout=timeout) as response:
            data = response.read(MAX_BYTES + 1)
    except Exception as exc:  # noqa: BLE001
        raise MetalinkError(f"Could not read the Metalink file: {exc}") from exc
    return parse_metalink(data)


def apply_to_job(job, entry: MetalinkFile) -> None:
    """Set a direct job's mirrors, checksum and file name from a Metalink entry (the job is already for urls[0])."""
    job.options["direct_mirrors"] = list(entry.urls[1:])
    if entry.sha256:
        job.options["direct_sha256"] = entry.sha256
    job.options["direct_filename"] = entry.name
    job.title = entry.name
