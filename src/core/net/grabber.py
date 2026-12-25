"""Site grabber: list the files a web page links to, so many can be picked and downloaded at once.

Qt-free. ``grab_page`` fetches one page (depth 1: it does not follow links to other pages), ``extract_links``
reads the HTML, ``filter_links`` narrows the list, and ``probe_sizes`` asks each server for a file size.
Pages built by JavaScript after loading show no links with a plain request; ``render=True`` reads them through an
installed browser (see ``rendered_page``).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import unquote, urldefrag, urljoin, urlparse

from core.net.logins import auth_headers_for, strip_url_credentials
from core.system import suppressed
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


class GrabAuthRequired(GrabError):
    """The server answered 401: the page needs a sign-in for ``host`` (saved with ``core.net.logins.set_login``)."""

    def __init__(self, host: str, message: str):
        super().__init__(message)
        self.host = host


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
        suppressed.note()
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
    url: str,
    options: dict | None = None,
    timeout: float = 15.0,
    headers: dict | None = None,
    render: bool = False,
    redirect_allowed=None,
) -> list[GrabbedLink]:
    """Fetch ``url`` and return its links. ``options`` are the usual job options (proxy, headers).

    With ``render`` the page is opened in an installed browser first, so links built by JavaScript are found.
    """
    import urllib.error
    import urllib.request

    if render:
        from core.net.rendered_page import RenderError, render_html

        try:
            return extract_links(render_html(strip_url_credentials(url.strip()), options), url.strip())
        except RenderError as exc:
            raise GrabError(str(exc)) from exc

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
        with policy.opener(redirect_allowed).open(request, timeout=timeout) as response:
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
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise GrabAuthRequired(urlparse(url.strip()).hostname or "", "The site asks for a sign-in (401).") from exc
        raise GrabError(f"Could not open the page: {exc}") from exc
    except Exception as exc:  # noqa: BLE001
        raise GrabError(f"Could not open the page: {exc}") from exc
    if len(body) > MAX_PAGE_BYTES:
        body = body[:MAX_PAGE_BYTES]
    try:
        html = body.decode(charset, "replace")
    except LookupError:
        html = body.decode("utf-8", "replace")
    return extract_links(html, final_url)


MAX_CRAWL_PAGES = 200
MAX_CRAWL_DEPTH = 4
MAX_CRAWL_WORKERS = 4


def _site_key(hostname: str | None) -> str:
    """A host name for comparing sites: lower case, and ``www.example.com`` is the same site as ``example.com``."""
    host = (hostname or "").lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def _attempt(read, page: str):
    """``(links, None)`` or ``(None, GrabError)``; anything else is a bug and propagates."""
    try:
        return read(page), None
    except GrabError as exc:
        return None, exc


@dataclass
class CrawlReport:
    """What a crawl did, so the dialog can say it plainly."""

    pages_read: int = 0
    pages_failed: int = 0
    blocked_by_robots: int = 0
    stopped_at_limit: bool = False


def _robots_for(url: str, options: dict | None, timeout: float):
    """The site's robots.txt rules, or None when there is none or it can't be read (then everything is allowed)."""
    import urllib.request
    from urllib.robotparser import RobotFileParser

    parts = urlparse(url)
    robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
    policy = NetworkPolicy.from_options(options or {})
    request = urllib.request.Request(robots_url, headers={"User-Agent": "Mozilla/5.0", **policy.header_dict()})
    try:
        with policy.opener().open(request, timeout=timeout) as response:
            text = response.read(512 * 1024).decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - no robots.txt (or unreachable) means no rules
        return None
    parser = RobotFileParser()
    parser.parse(text.splitlines())
    return parser


def crawl_site(
    start_url: str,
    options: dict | None = None,
    depth: int = 1,
    max_pages: int = 50,
    same_host_only: bool = True,
    stay_under_path: bool = False,
    respect_robots: bool = True,
    delay: float = 0.5,
    timeout: float = 15.0,
    should_stop=None,
    on_progress=None,
    fetch=None,
    render: bool = False,
    workers: int = 1,
) -> tuple[list[GrabbedLink], CrawlReport]:
    """Read ``start_url`` and, for ``depth`` > 1, the pages it links to, collecting every link found.

    Depth 1 is the single-page scan. Deeper crawls are breadth-first, never leave the start site when
    ``same_host_only`` is set (the default), skip pages disallowed by robots.txt when ``respect_robots`` is set,
    wait ``delay`` seconds between requests, and stop at ``max_pages``. Links to other pages are kept in the result
    (kind "page") so the filter can show or hide them. ``render`` reads each page in an installed browser (slow; for pages built by JavaScript). ``fetch`` replaces
    ``grab_page`` (for tests). Up to ``workers`` pages (at most MAX_CRAWL_WORKERS) are read at once; request starts
    are still spaced ``delay`` seconds apart. With ``same_host_only`` or ``stay_under_path`` a redirect that leaves
    that scope is refused, not followed (the page counts as failed).
    """
    import threading
    import time

    workers = max(1, min(int(workers), MAX_CRAWL_WORKERS))
    start0 = urldefrag(start_url.strip())[0]
    scope_host = _site_key(urlparse(start0).hostname)
    scope_path = urlparse(start0).path.rsplit("/", 1)[0] + "/" if "/" in urlparse(start0).path else "/"

    def in_scope(url: str) -> bool:
        parts = urlparse(url)
        if parts.scheme not in ("http", "https"):
            return False
        if same_host_only and _site_key(parts.hostname) != scope_host:
            return False
        return not (stay_under_path and not parts.path.startswith(scope_path))

    scoped = same_host_only or stay_under_path
    fetch = fetch or (
        lambda url: grab_page(url, options, timeout, render=render, redirect_allowed=in_scope if scoped else None)
    )
    depth = max(1, min(int(depth), MAX_CRAWL_DEPTH))
    max_pages = max(1, min(int(max_pages), MAX_CRAWL_PAGES))
    start = urldefrag(start_url.strip())[0]
    start_parts = urlparse(start)
    host = _site_key(start_parts.hostname)
    base_path = start_parts.path.rsplit("/", 1)[0] + "/" if "/" in start_parts.path else "/"
    robots = _robots_for(start, options, timeout) if respect_robots and depth > 1 else None
    report = CrawlReport()
    found: dict[str, GrabbedLink] = {}
    seen_pages = {start}
    level = [start]
    gate = threading.Lock()
    last_start = [0.0]

    def read(page: str):
        with gate:  # spaces the request starts, whatever the number of workers
            wait = last_start[0] + max(0.0, delay) - time.monotonic()
            if last_start[0] and wait > 0:
                time.sleep(wait)
            last_start[0] = time.monotonic()
        return fetch(page)

    for level_number in range(depth):
        next_level: list[str] = []
        pending = list(level)
        while pending:
            if should_stop is not None and should_stop():
                return list(found.values()), report
            room = max_pages - (report.pages_read + report.pages_failed)
            if room <= 0:
                report.stopped_at_limit = True
                return list(found.values()), report
            batch: list[str] = []
            while pending and len(batch) < min(workers, room):
                page = pending.pop(0)
                if robots is not None and not robots.can_fetch("*", page):
                    report.blocked_by_robots += 1
                    continue
                batch.append(page)
            if not batch:
                continue
            if len(batch) == 1:
                outcomes = [(batch[0], _attempt(read, batch[0]))]
            else:
                with ThreadPoolExecutor(max_workers=len(batch)) as pool:
                    outcomes = list(zip(batch, pool.map(lambda p: _attempt(read, p), batch), strict=False))
            for page, (links, error) in outcomes:
                if error is not None:
                    if page == start:
                        raise error
                    report.pages_failed += 1
                    continue
                report.pages_read += 1
                if on_progress is not None:
                    on_progress(report.pages_read, page)
                for link in links or []:
                    found.setdefault(link.url, link)
                    if link.kind != "page" or level_number + 1 >= depth or link.url in seen_pages:
                        continue
                    parts = urlparse(link.url)
                    if same_host_only and _site_key(parts.hostname) != host:
                        continue
                    if stay_under_path and not parts.path.startswith(base_path):
                        continue
                    seen_pages.add(link.url)
                    next_level.append(link.url)
        level = next_level
        if not level:
            break
    found.pop(start, None)
    return list(found.values()), report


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
