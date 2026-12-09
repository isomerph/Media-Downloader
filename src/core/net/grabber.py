"""Site grabber: list the files a web page links to, so many can be picked and downloaded at once.

Qt-free. ``grab_page`` fetches one page (depth 1: it does not follow links to other pages), ``extract_links``
reads the HTML, ``filter_links`` narrows the list, and ``probe_sizes`` asks each server for a file size.
Pages built by JavaScript after loading show no links here: the grabber sees what a plain request sees.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import unquote, urldefrag, urljoin, urlparse

from core.net.logins import auth_headers_for, strip_url_credentials
from core.utils import FILE_KIND_LABELS, NetworkPolicy, link_file_kind

MAX_PAGE_BYTES = 5 * 1024 * 1024
MAX_LINKS = 5000

# Tags and attributes that point at a downloadable thing.
_ATTRIBUTES = {
    "a": ("href",),
    "area": ("href",),
    "img": ("src", "data-src", "srcset"),
    "source": ("src", "srcset"),
    "video": ("src", "poster"),
    "audio": ("src",),
    "embed": ("src",),
    "object": ("data",),
    "link": ("href",),
}


@dataclass
class GrabbedLink:
    url: str
    text: str = ""
    kind: str = "other"  # a key of FILE_KIND_LABELS, or "page" for a link to another web page
    extension: str = ""
    same_host: bool = True
    source: str = "a"  # the tag it came from
    size: int | None = None

    @property
    def name(self) -> str:
        return unquote(urlparse(self.url).path.rsplit("/", 1)[-1]) or self.url


class GrabError(Exception):
    pass


class _LinkParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found: list[tuple] = []  # (raw url, label, tag)
        self.base: str | None = None
        self._open_a: list | None = None

    def handle_starttag(self, tag, attrs):
        attrs = {k: (v or "") for k, v in attrs}
        if tag == "base" and attrs.get("href") and self.base is None:
            self.base = attrs["href"]
        for attribute in _ATTRIBUTES.get(tag, ()):
            value = attrs.get(attribute, "").strip()
            if not value:
                continue
            if attribute == "srcset":
                for part in value.split(","):
                    piece = part.strip().split(" ")[0]
                    if piece:
                        self.found.append((piece, attrs.get("alt", "") or attrs.get("title", ""), tag))
                continue
            if tag == "link" and attrs.get("rel", "").lower() not in ("alternate", "enclosure", "download"):
                continue
            label = attrs.get("title", "") or attrs.get("alt", "") or attrs.get("download", "")
            self.found.append((value, label, tag))
            if tag == "a":
                self._open_a = [len(self.found) - 1, []]
        if tag == "a" and "href" not in attrs:
            self._open_a = None

    def handle_data(self, data):
        if self._open_a is not None:
            self._open_a[1].append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._open_a is not None:
            index, parts = self._open_a
            text = " ".join("".join(parts).split())
            if text:
                raw, label, source = self.found[index]
                self.found[index] = (raw, text, source)
            self._open_a = None


def extract_links(html: str, page_url: str) -> list[GrabbedLink]:
    """Every http(s) link on the page, once each, in page order. Mail, javascript: and in-page anchors are dropped."""
    parser = _LinkParser()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:  # noqa: BLE001 - broken HTML: keep whatever was read before the break
        pass
    try:
        base = urljoin(page_url, parser.base) if parser.base else page_url
    except ValueError:
        base = page_url
    page_host = (urlparse(page_url).hostname or "").lower()
    seen = set()
    links: list[GrabbedLink] = []
    for raw, label, source in parser.found:
        raw = raw.strip()
        if not raw or raw.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
            continue
        try:
            absolute, _ = urldefrag(urljoin(base, raw))
            parts = urlparse(absolute)
        except ValueError:  # for example "http://[bad": one hostile link must not lose the page
            continue
        if parts.scheme not in ("http", "https") or not parts.netloc:
            continue
        if absolute in seen or absolute == page_url:
            continue
        seen.add(absolute)
        kind = link_file_kind(absolute)
        extension = ("." + parts.path.rsplit(".", 1)[-1].lower()) if "." in parts.path.rsplit("/", 1)[-1] else ""
        if kind == "other" and source == "a" and extension in ("", ".html", ".htm", ".php", ".asp", ".aspx", ".jsp"):
            kind = "page"
        links.append(
            GrabbedLink(
                url=absolute,
                text=label,
                kind=kind,
                extension=extension,
                same_host=(parts.hostname or "").lower() == page_host,
                source=source,
            )
        )
        if len(links) >= MAX_LINKS:
            break
    return links


def grab_page(
    url: str, options: dict | None = None, timeout: float = 15.0, headers: dict | None = None
) -> list[GrabbedLink]:
    """Fetch ``url`` and return its links. ``options`` are the usual job options (proxy, headers)."""
    import urllib.request

    try:
        parts = urlparse(url.strip())
    except ValueError:
        raise GrabError("Enter a web address that starts with http:// or https://") from None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise GrabError("Enter a web address that starts with http:// or https://")
    policy = NetworkPolicy.from_options(options or {})
    login = auth_headers_for(url.strip())
    request = urllib.request.Request(
        strip_url_credentials(url.strip()),
        headers={"User-Agent": "Mozilla/5.0", **policy.header_dict(), **(headers or {}), **login},
    )
    try:
        with policy.opener().open(request, timeout=timeout) as response:
            content_type = (response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if content_type and not (
                content_type.startswith("text/") or "html" in content_type or "xml" in content_type
            ):
                raise GrabError(f"That address is a file ({content_type}), not a web page. Download it directly.")
            charset = response.headers.get_content_charset() or "utf-8"
            body = response.read(MAX_PAGE_BYTES + 1)
            final_url = response.geturl()
    except GrabError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise GrabError(f"Could not open the page: {exc}") from exc
    if len(body) > MAX_PAGE_BYTES:
        body = body[:MAX_PAGE_BYTES]
    try:
        html = body.decode(charset, "replace")
    except LookupError:
        html = body.decode("utf-8", "replace")
    return extract_links(html, final_url)


def _split(text: str) -> list[str]:
    return [p.strip().lower() for p in re.split(r"[,\s;]+", text or "") if p.strip()]


def filter_links(
    links: Iterable[GrabbedLink],
    kinds: Iterable[str] | None = None,
    extensions: str = "",
    include: str = "",
    exclude: str = "",
    same_host_only: bool = False,
    min_size: int = 0,
    max_size: int = 0,
    files_only: bool = True,
) -> list[GrabbedLink]:
    """Narrow a link list.

    ``kinds`` are FILE_KIND_LABELS keys (empty = any); ``extensions`` is "zip, pdf"; ``include`` and ``exclude``
    are regular expressions tested against the address and the link text. Size limits only apply to links whose
    size is known. ``files_only`` drops links to other web pages.
    """
    wanted_kinds = set(kinds or ())
    wanted_ext = {e if e.startswith(".") else "." + e for e in _split(extensions)}
    try:
        include_re = re.compile(include, re.IGNORECASE) if include.strip() else None
        exclude_re = re.compile(exclude, re.IGNORECASE) if exclude.strip() else None
    except re.error as exc:
        raise GrabError(f"The pattern is not valid: {exc}") from exc
    result = []
    for link in links:
        if files_only and link.kind == "page":
            continue
        if wanted_kinds and link.kind not in wanted_kinds:
            continue
        if wanted_ext and link.extension not in wanted_ext:
            continue
        if same_host_only and not link.same_host:
            continue
        haystack = f"{link.url} {link.text}"
        if include_re and not include_re.search(haystack):
            continue
        if exclude_re and exclude_re.search(haystack):
            continue
        if link.size is not None:
            if min_size and link.size < min_size:
                continue
            if max_size and link.size > max_size:
                continue
        result.append(link)
    return result


def kind_counts(links: Iterable[GrabbedLink]) -> dict[str, int]:
    """How many links of each kind, in a stable display order (for the filter chips)."""
    counts: dict[str, int] = {}
    for link in links:
        counts[link.kind] = counts.get(link.kind, 0) + 1
    order = list(FILE_KIND_LABELS) + ["page"]
    return {k: counts[k] for k in order if k in counts}


def probe_size(url: str, options: dict | None = None, timeout: float = 8.0) -> int | None:
    """The file size the server reports (HEAD, then a one-byte ranged GET), or None."""
    import urllib.request

    policy = NetworkPolicy.from_options(options or {})
    opener = policy.opener()
    login = auth_headers_for(url)
    url = strip_url_credentials(url)
    for method, extra in (("HEAD", {}), ("GET", {"Range": "bytes=0-0"})):
        try:
            request = urllib.request.Request(
                url, method=method, headers={"User-Agent": "Mozilla/5.0", **policy.header_dict(), **login, **extra}
            )
            with opener.open(request, timeout=timeout) as response:
                total = re.search(r"/(\d+)$", response.headers.get("Content-Range") or "")
                length = response.headers.get("Content-Length")
                if method == "GET":
                    response.read(1)
                if total:
                    return int(total.group(1))
                if length and length.isascii() and length.isdigit() and method == "HEAD":
                    return int(length)
        except Exception:  # noqa: BLE001
            continue
    return None


def probe_sizes(
    links: list[GrabbedLink],
    options: dict | None = None,
    workers: int = 6,
    limit: int = 300,
    on_each=None,
    should_stop=None,
) -> None:
    """Fill in ``size`` for up to ``limit`` file links, a few at a time. ``on_each(link)`` fires as each one finishes."""
    targets = [l for l in links if l.kind != "page" and l.size is None][:limit]

    def one(link):
        if should_stop is not None and should_stop():
            return
        link.size = probe_size(link.url, options)
        if on_each is not None:
            on_each(link)

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        list(pool.map(one, targets))
