"""Metalink (RFC 5854 ``.meta4`` and the older 3.0 ``.metalink``): one file with its mirrors and checksums."""
from __future__ import annotations

import re
import time
import urllib.request
from dataclasses import dataclass, field
from urllib.parse import urlsplit

MAX_BYTES = 2 * 1024 * 1024
MAX_FILES = 1000
MAX_MIRRORS = 20
FETCH_SECONDS = 60.0                         # the whole download of the Metalink file, not one read
_SCHEMES = ("http", "https", "ftp", "ftps")
_HASH_NAMES = {"sha-256": "sha256", "sha256": "sha256"}
# Other checksums that are verified when no SHA-256 is given: name -> (hashlib name, hex length), strongest first.
_OTHER_HASHES = {"sha-512": ("sha512", 128), "sha512": ("sha512", 128), "sha-384": ("sha384", 96), "sha384": ("sha384", 96),
                 "sha-1": ("sha1", 40), "sha1": ("sha1", 40), "md5": ("md5", 32)}
_OTHER_ORDER = ("sha512", "sha384", "sha1", "md5")


class MetalinkError(Exception):
    pass


@dataclass
class MetalinkFile:
    name: str
    size: int | None = None
    sha256: str = ""
    other_hash: str = ""                       # "sha1:<hex>" (or sha512, sha384, md5) when no SHA-256 is given
    urls: list[str] = field(default_factory=list)       # best first


def is_metalink_url(url: str) -> bool:
    try:
        path = urlsplit((url or "").strip()).path.lower()
    except ValueError:
        return False
    return path.endswith((".meta4", ".metalink"))


def _flat_name(name: str, taken: set) -> str:
    """A file name without folders (the downloader keeps one folder): "docs/readme.txt" becomes "docs_readme.txt",
    and a name that is already used gets " (2)", " (3)" ..."""
    parts = [p for p in re.split(r"[\\/]+", name) if p and p not in (".", "..")]
    flat = "_".join(parts).strip() or "download"
    candidate, count = flat, 1
    while candidate.lower() in taken:
        count += 1
        stem, dot, ext = flat.rpartition(".")
        candidate = f"{stem} ({count}).{ext}" if dot and stem else f"{flat} ({count})"
    taken.add(candidate.lower())
    return candidate


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _children(node, name: str):
    return [c for c in node if _local(c.tag) == name]


def _find(node, name: str):
    for child in node.iter():
        if _local(child.tag) == name:
            return child
    return None


def parse_metalink(data) -> list[MetalinkFile]:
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
    from xml.parsers import expat

    def refuse(*_args):
        raise MetalinkError("The Metalink file uses features that are not allowed.")
    # The parser itself reports DOCTYPE and entity declarations, so no spelling can hide them from a text search.
    scan = expat.ParserCreate()
    scan.EntityDeclHandler = refuse
    scan.StartDoctypeDeclHandler = refuse
    try:
        scan.Parse(raw, True)
        root = ET.fromstring(raw)  # noqa: S314 (the expat pass above refused entities and doctypes)
    except (ET.ParseError, expat.ExpatError) as exc:
        raise MetalinkError(f"Not a valid Metalink file: {exc}") from exc
    if _local(root.tag) != "metalink":
        raise MetalinkError("Not a Metalink file.")
    # Version 3 says so in its "version" attribute or its namespace; anything else is read as version 4.
    version4 = "metalinker" not in root.tag and not str(root.get("version") or "").strip().startswith("3")
    out: list[MetalinkFile] = []
    taken: set = set()
    for node in root.iter():
        if _local(node.tag) != "file":
            continue
        name = (node.get("name") or "").strip()
        if not name:
            continue
        if len(out) >= MAX_FILES:
            raise MetalinkError(f"The Metalink file lists more than {MAX_FILES} files.")
        entry = MetalinkFile(name=_flat_name(name, taken))
        size = _find(node, "size")
        if size is not None and re.fullmatch(r"[0-9]{1,18}", (size.text or "").strip()):
            entry.size = int(size.text.strip())
        for h in node.iter():
            if _local(h.tag) != "hash":
                continue
            kind = (h.get("type") or "").strip().lower()
            value = (h.text or "").strip().lower()
            if kind in _HASH_NAMES and re.fullmatch(r"[0-9a-f]{64}", value):
                entry.sha256 = value
            elif kind in _OTHER_HASHES and re.fullmatch(r"[0-9a-f]+", value):
                algo, length = _OTHER_HASHES[kind]
                better = not entry.other_hash or _OTHER_ORDER.index(algo) < _OTHER_ORDER.index(entry.other_hash.split(":")[0])
                if len(value) == length and better:
                    entry.other_hash = f"{algo}:{value}"
        ranked = []
        for index, u in enumerate(node.iter()):
            if _local(u.tag) != "url":
                continue
            text = (u.text or "").strip()
            try:
                parts = urlsplit(text)
            except ValueError:                                   # for example "http://[bad": a hostile file, not a crash
                continue
            if parts.scheme.lower() not in _SCHEMES or not parts.netloc:
                continue
            if str(u.get("type") or "").lower() in ("bittorrent", "torrent"):
                continue
            try:
                if version4:
                    rank = float(u.get("priority") or 999999)             # lower is better
                else:
                    rank = -float(u.get("preference") or 0)               # higher is better
            except ValueError:
                rank = 999999.0
            if rank != rank:                                          # "nan" would make the sort order undefined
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
    if not out:
        raise MetalinkError("The Metalink file lists no downloadable files.")
    return out


def fetch_metalink(url: str, policy=None, headers: dict | None = None, timeout: float = 20.0) -> list[MetalinkFile]:
    from core.utils import NetworkPolicy
    opener = (policy or NetworkPolicy()).opener()
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 MediaDownloaderUltra", **(headers or {})})
    deadline = time.monotonic() + FETCH_SECONDS
    try:
        with opener.open(request, timeout=timeout) as response:
            chunks, total = [], 0
            while total <= MAX_BYTES:
                block = response.read(64 * 1024)
                if not block:
                    break
                chunks.append(block)
                total += len(block)
                if time.monotonic() > deadline:
                    raise MetalinkError("The Metalink file took too long to download.")
            data = b"".join(chunks)
    except MetalinkError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise MetalinkError(f"Could not read the Metalink file: {exc}") from exc
    return parse_metalink(data)


def apply_to_job(job, entry: MetalinkFile) -> None:
    """Set a direct job's mirrors, checksum and file name from a Metalink entry (the job is already for urls[0])."""
    job.options["direct_mirrors"] = list(entry.urls[1:])
    if entry.sha256:
        job.options["direct_sha256"] = entry.sha256
    elif entry.other_hash:
        job.options["direct_hash"] = entry.other_hash          # checked by the direct engine ("sha1:<hex>")
    job.options["direct_filename"] = entry.name
    job.title = entry.name
