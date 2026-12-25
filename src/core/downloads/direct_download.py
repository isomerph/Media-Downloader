"""Direct-file download engine (Qt-free, standard library only) (split out of services.py)."""

import hashlib
import http.client
import json
import logging
import os
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from email.message import Message
from pathlib import Path
from urllib.parse import unquote, urlparse

from core.downloads.engine_metrics import engine_metrics
from core.processing.post_rules import unique_path  # noqa: F401  (the one implementation; re-exported for callers)
from core.utils import (
    HOST_LIMITER,
    HostLimiter,
    NetworkPolicy,
)

# ============================================================================
# direct_download - Direct-file download engine (Qt-free, standard library only).
# ============================================================================

LOG = logging.getLogger("MediaDownloader")
CHUNK = 64 * 1024
MIN_SEGMENT = 1024 * 1024
TAIL_PIECE = 256 * 1024  # smallest piece a slow last part is split into
TAIL_SLOW_SECONDS = 1.5  # a running part that needs longer than this to finish may be split with an idle connection
MAX_CONNECTIONS = 16
STATE_SUFFIX, PART_SUFFIX = ".mdu", ".part"
STATE_VERSION = 2  # version 1 (no "v" key) is still read
MAX_STATE_BYTES = 1024 * 1024  # a resume file is untrusted input: refuse an absurd one before parsing it
MAX_STATE_SEGMENTS = 4096
TAIL_CHECK = 64 * 1024  # bytes compared again before resuming a file the server gave no validator for
SAVE_INTERVAL = 3.0  # seconds between resume checkpoints; each one flushes the partial file to the disk
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


class DownloadError(Exception):
    pass


class Cancelled(DownloadError):
    pass


class NoRangeSupport(DownloadError):
    pass


class _Changed(DownloadError):
    """The server's file is not the one the saved bytes came from (validator, size or range disagree)."""


def _fsync_path(path: Path) -> None:
    """Flush everything written to ``path`` (by any handle) to the disk. Opened for writing because Windows needs that."""
    with open(path, "r+b", buffering=0) as fh:
        os.fsync(fh.fileno())


def _fsync_dir(folder: Path) -> None:
    """Make a rename in ``folder`` durable where the system allows it (not on Windows). Never raises."""
    if os.name == "nt":
        return
    try:
        fd = os.open(str(folder), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _write_all(fh, data: bytes) -> None:
    """``fh`` is unbuffered, so one write can be short; keep going until every byte is written."""
    view = memoryview(data)
    while view:
        n = fh.write(view)
        if not n:
            raise OSError("The disk accepted no data")
        view = view[n:]


def _validator(probe: "Probe") -> str:
    """The value for ``If-Range``: a strong ETag, else Last-Modified, else nothing. A weak ETag proves nothing byte-wise."""
    etag = (probe.etag or "").strip()
    if etag and not etag.upper().startswith("W/"):
        return etag
    return (probe.last_modified or "").strip()


def _state_url(url: str) -> str:
    """The link without sign-in details or query string (signed links carry secrets there)."""
    p = urlparse(url)
    host = p.hostname or ""
    if p.port:
        host += f":{p.port}"
    return f"{p.scheme}://{host}{p.path}"


@dataclass
class Probe:
    url: str  # final URL after redirects
    size: int | None
    ranges: bool
    filename: str
    etag: str = ""
    last_modified: str = ""


@dataclass
class Result:
    path: Path
    size: int
    sha256: str
    resumed: bool
    connections_used: int


_INVISIBLE_RE = re.compile("[\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")


def safe_filename(name: str, default: str = "download") -> str:
    name = unquote(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = _INVISIBLE_RE.sub("", name)  # direction overrides and zero-width marks can fake an extension
    name = re.sub(r'[\x00-\x1f<>:"|?*]', "_", name).strip(" .")
    if not name or name.split(".")[0].lower() in _RESERVED:
        return default if not name else "_" + name
    if len(name) > 200:  # shorten the stem, never the extension
        stem, dot, ext = name.rpartition(".")
        if dot and 0 < len(ext) <= 20:
            name = stem[: 200 - len(ext) - 1].rstrip(" .") + "." + ext
        else:
            name = name[:200]
    return name


def filename_from_headers(content_disposition: str, url: str) -> str:
    if content_disposition:
        msg = Message()
        msg["content-disposition"] = content_disposition
        fname = msg.get_filename()
        m = re.search(r"filename\*\s*=\s*([^']*)'[^']*'([^;]+)", content_disposition, re.I)
        if m:
            try:
                fname = unquote(m.group(2), encoding=m.group(1) or "utf-8")
            except LookupError:
                fname = unquote(m.group(2))
        if fname:
            return safe_filename(fname.replace("%", "%25"))  # already decoded: keep a literal %41
    return safe_filename(urlparse(url).path)


def claim_free_file(path: Path) -> Path:
    """A free numbered name for ``path`` that nobody else can take before the caller uses it: the name is created as
    an empty file with ``O_EXCL`` (the caller then ``os.replace``s the finished file over it), and names held by a
    running download are skipped. ``release_free_file`` gives it back when the caller gives up."""
    for i in range(1, 10000):
        cand = path.with_name(f"{path.stem} ({i}){path.suffix}")
        if is_claimed(cand) or os.path.lexists(cand):
            continue
        try:
            os.close(os.open(str(cand), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
        except FileExistsError:
            continue
        return cand
    raise DownloadError("Could not find a free file name")


def release_free_file(path: Path) -> None:
    try:
        if path.is_file() and path.stat().st_size == 0:
            path.unlink()
    except OSError:
        pass


# Output names held by downloads that are running right now. Two downloads of ``video.zip`` that start together
# would otherwise both pick ``video.zip`` and share one ``.part`` and one resume file; the second gets ``video (1).zip``.
_CLAIMED: set[str] = set()
_CLAIM_LOCK = threading.Lock()


def _claim_key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def is_claimed(path: Path) -> bool:
    with _CLAIM_LOCK:
        return _claim_key(path) in _CLAIMED


def claim_output(path: Path, overwrite: bool = False) -> Path:
    """Reserve a final file name for one running download and return it: ``path`` itself, or the first numbered
    name that is neither on the disk (unless overwriting) nor held by another running download."""
    with _CLAIM_LOCK:
        cand = path
        for i in range(0, 10000):
            if i:
                cand = path.with_name(f"{path.stem} ({i}){path.suffix}")
            if _claim_key(cand) in _CLAIMED:
                continue
            if os.path.lexists(cand) and not (overwrite and i == 0):
                continue
            _CLAIMED.add(_claim_key(cand))
            return cand
    raise DownloadError("Could not find a free file name")


def release_output(path: Path | None) -> None:
    if path is not None:
        with _CLAIM_LOCK:
            _CLAIMED.discard(_claim_key(path))


class _Segment:
    __slots__ = ("start", "end", "pos", "active", "t0", "p0")

    def __init__(self, start: int, end: int, pos: int | None = None):
        self.start, self.end, self.pos, self.active = start, end, start if pos is None else pos, False
        self.t0, self.p0 = 0.0, self.pos  # when this part was last handed to a connection, and where it stood

    def rate(self, now: float) -> float:
        """Bytes per second since a connection took this part (0 while it is too early to tell)."""
        return (self.pos - self.p0) / (now - self.t0) if self.t0 and now - self.t0 >= 0.5 else 0.0

    @property
    def remaining(self) -> int:
        return max(0, self.end - self.pos)


class _RateLimiter:
    def __init__(self, bytes_per_sec: int):
        self.rate, self._next, self._lock = max(0, int(bytes_per_sec)), 0.0, threading.Lock()

    def set_rate(self, bytes_per_sec: int | None) -> None:
        with self._lock:
            self.rate = max(0, int(bytes_per_sec or 0))
            self._next = 0.0

    def wait(self, nbytes: int, cancel: threading.Event) -> None:
        if not self.rate:
            return
        with self._lock:
            now = time.monotonic()
            self._next = max(self._next, now) + nbytes / self.rate
            delay = self._next - now - 1.0  # allow a one-second burst
        while delay > 0 and not cancel.is_set():
            time.sleep(min(delay, 0.1))
            delay -= 0.1


class DirectDownloader:
    def __init__(
        self,
        url: str,
        folder,
        filename: str | None = None,
        connections: int = 8,
        headers: dict[str, str] | None = None,
        timeout: float = 20.0,
        retries: int = 5,
        speed_limit: int = 0,
        progress: Callable[[dict], None] | None = None,
        cancel: threading.Event | None = None,
        expected_sha256: str = "",
        min_segment: int = MIN_SEGMENT,
        overwrite: bool = False,
        backoff: float = 1.0,
        policy: NetworkPolicy | None = None,
        host_limiter: HostLimiter | None = None,
        patience: float = 0.0,
        refresh_url: Callable[[str], str | None] | None = None,
        expected_hash: str = "",
    ):
        if urlparse(url).scheme not in ("http", "https"):
            raise DownloadError("Only http(s) links are supported")
        self.url, self.folder = url, Path(folder)
        self._origin = urlparse(url).netloc.lower()  # where the user's cookies are allowed to go
        self._origin_scheme = urlparse(url).scheme.lower()
        self.policy = policy or NetworkPolicy()
        self.host_limiter = host_limiter or HOST_LIMITER
        self.host = (urlparse(url).hostname or "").lower()
        self._opener = self.policy.opener()
        self.filename = safe_filename(filename) if filename else None
        self.connections = max(1, min(MAX_CONNECTIONS, int(connections)))
        self.headers = {k: v for k, v in (headers or {}).items() if k.lower() not in ("range", "host")}
        self.headers.setdefault("User-Agent", "Mozilla/5.0 MediaDownloaderUltra")
        self.timeout, self.retries, self.backoff = timeout, retries, backoff
        self.limiter = _RateLimiter(speed_limit)
        self.progress, self.cancel = progress, cancel or threading.Event()
        self.expected_sha256 = expected_sha256.lower().strip()
        self.expected_hash = (expected_hash or "").lower().strip()  # "sha1:<hex>", "sha512:<hex>" or "md5:<hex>"
        self.min_segment, self.overwrite = max(1, int(min_segment)), overwrite
        self._lock = threading.Lock()
        self._segments: list[_Segment] = []
        self._downloaded = 0
        self._cap = self.connections  # lowered when the server pushes back, probed upward again after a quiet spell
        self._flowing = 0  # connections that have an answer open and are delivering data right now
        self._flow_peak = 0  # most connections delivering at once since the first refusal of a burst
        self._refused_at = 0.0
        self._last_response_end = 0.0  # when a connection last finished delivering an answer
        self._burst_after_close = False  # the current refusal burst began right after a connection of ours closed
        self._refusals = 0
        self._ok_floor = 0  # most connections the server is known to have accepted at once
        self._contradictions = 0
        self._small: list[float] = []  # times of recent small refusal episodes
        self._settling = False  # refusals seen; the cap is set from what the server accepted once the burst ends
        self._last_lower = 0.0  # time of the last refusal that lowered the cap
        self._regrow_at = 0.0  # when the cap may next be raised by one
        self._regrow_wait = 10.0  # seconds to wait before probing; doubles after each refused probe (up to 120)
        self._active = 0
        self._spawn_backoff = 0.0  # seconds to wait before asking for more connections after a refusal
        self._next_spawn = 0.0
        self._peak = 0
        self._error: Exception | None = None
        self._no_range = False
        self._if_range = ""  # validator sent with every ranged request; set once the file is probed
        self._size: int | None = None
        self._restarts = 0  # times the file changed on the server and the download began again
        self._speed_marks: list = []
        # How long a lost connection (sleep, Wi-Fi switch, router restart) is waited out before giving up.
        # 0 keeps the old behaviour: only the retry count matters.
        self.patience = max(0.0, float(patience))
        # Called with the address that was refused (HTTP 401/403/404/410 in the middle of a download) to get a fresh
        # one for the same file, e.g. when a signed link expires.
        self.refresh_url = refresh_url
        self._refreshes = 0
        self._digest_auth: tuple | None = None  # (challenge, (user, password)) once a server asked for Digest
        self._digest_nc = 0
        self._digest_tried = False
        self._refresh_lock = threading.Lock()
        self._metrics_host = self.host  # hostname for engine metrics

    # ---- probing -------------------------------------------------------------------------------------------
    def _open(self, extra: dict[str, str] | None = None, method: str = "GET"):
        headers = {**self.headers, **(extra or {})}
        now = urlparse(self.url)
        if now.netloc.lower() != self._origin or (self._origin_scheme == "https" and now.scheme.lower() != "https"):
            # after a redirect to another server, or from https down to http: no cookies, no login
            headers = {k: v for k, v in headers.items() if k.lower() not in ("cookie", "authorization")}
        if (
            self._digest_auth is not None
            and now.netloc.lower() == self._origin
            and not any(k.lower() == "authorization" for k in headers)
        ):
            header = self._digest_header(method)
            if header:
                headers["Authorization"] = header
        req = urllib.request.Request(self.url, headers=headers, method=method)
        try:
            return self._opener.open(req, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            retry = self._answer_digest(exc, headers, method)
            if retry is None:
                raise
            exc.close()
            return self._opener.open(retry, timeout=self.timeout)

    def _digest_header(self, method: str) -> str | None:
        from core.net import logins

        challenge, login = self._digest_auth or (None, None)
        if not challenge or not login:
            return None
        with self._lock:
            self._digest_nc += 1
            count = self._digest_nc
        return logins.digest_authorization(challenge, method, self.url, login[0], login[1], nc=count)

    def _answer_digest(self, exc, headers: dict, method: str):
        """A request that answers a 401 ``Digest`` challenge with the saved login of this host, or None."""
        if exc.code != 401 or any(k.lower() == "authorization" for k in headers) or self._digest_tried:
            return None
        if urlparse(self.url).netloc.lower() != self._origin:
            return None
        from core.net import logins

        challenge = logins.parse_digest_challenge(exc.headers.get("WWW-Authenticate", ""))
        login = logins.login_for(self.url) if challenge else None
        if not challenge or not login:
            return None
        self._digest_tried = True
        self._digest_auth = (challenge, login)
        self._digest_nc = 0
        header = self._digest_header(method)
        if not header:
            return None
        return urllib.request.Request(self.url, headers={**headers, "Authorization": header}, method=method)

    def probe(self) -> Probe:
        """Size, Range support and file name. Tries HEAD, then a 1-byte ranged GET."""
        info: Probe | None = None
        from core.net import info_cache

        kept = info_cache.take_probe(self.url)
        if kept and kept.get("size"):
            return Probe(
                kept["url"],
                kept["size"],
                True,
                filename_from_headers(kept.get("disposition", ""), kept["url"]),
                kept.get("etag", ""),
                kept.get("last_modified", ""),
            )
        try:
            with self._open(method="HEAD") as r:
                length = r.headers.get("Content-Length")
                info = Probe(
                    r.geturl(),
                    int(length) if length and length.isascii() and length.isdigit() else None,
                    "bytes" in (r.headers.get("Accept-Ranges") or "").lower(),
                    filename_from_headers(r.headers.get("Content-Disposition", ""), r.geturl()),
                    r.headers.get("ETag", ""),
                    r.headers.get("Last-Modified", ""),
                )
        except (urllib.error.URLError, OSError, ValueError) as exc:
            if isinstance(exc, urllib.error.HTTPError):
                exc.close()
        if info is None or info.size is None or not info.ranges:
            try:
                with self._open({"Range": "bytes=0-0"}) as r:
                    total = None
                    cr = r.headers.get("Content-Range", "")
                    m = re.match(r"bytes\s+\d+-\d+/(\d+)", cr)
                    if r.status == 206 and m:
                        total, ranges = int(m.group(1)), True
                    else:
                        length = r.headers.get("Content-Length")
                        total = int(length) if length and length.isascii() and length.isdigit() else None
                        ranges = False
                    info = Probe(
                        r.geturl(),
                        total,
                        ranges,
                        filename_from_headers(r.headers.get("Content-Disposition", ""), r.geturl()),
                        r.headers.get("ETag", ""),
                        r.headers.get("Last-Modified", ""),
                    )
            except urllib.error.HTTPError as exc:
                exc.close()
                raise DownloadError(f"The server answered HTTP {exc.code}") from exc
            except (urllib.error.URLError, OSError) as exc:
                raise DownloadError(f"Could not reach the server: {exc}") from exc
        return info

    # ---- state file ----------------------------------------------------------------------------------------
    def _save_state(self, state_path: Path, probe: Probe) -> None:
        with self._lock:
            segs = [[s.start, s.end, s.pos] for s in self._segments]
        tmp = state_path.with_suffix(STATE_SUFFIX + ".tmp")
        try:
            # The snapshot above only counts bytes already handed to the system. Make them durable first, so the saved
            # state never claims data that a crash or power cut could still lose.
            _fsync_path(state_path.with_suffix(PART_SUFFIX))
            payload = json.dumps(
                {
                    "v": STATE_VERSION,
                    "url": _state_url(self.url),
                    "size": probe.size,
                    "etag": probe.etag,
                    "last_modified": probe.last_modified,
                    "segments": segs,
                }
            ).encode("utf-8")
            with open(tmp, "wb") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, state_path)
            _fsync_dir(state_path.parent)
        except OSError as exc:
            LOG.debug("Could not save resume state: %s", exc)

    @staticmethod
    def _load_state(state_path: Path, part: Path, probe: Probe) -> list[_Segment] | None:
        try:
            if state_path.stat().st_size > MAX_STATE_BYTES:
                return None
            st = json.loads(state_path.read_text(encoding="utf-8"))
            if not isinstance(st, dict) or st.get("v", 1) not in range(1, STATE_VERSION + 1):
                return None
            raw = st["segments"]
            if not isinstance(raw, list) or len(raw) > MAX_STATE_SEGMENTS:
                return None
            for row in raw:  # whole numbers only: no strings, floats or booleans from a hand-edited file
                if not isinstance(row, list) or len(row) != 3 or any(type(x) is not int for x in row):
                    return None
            if (
                st["size"] != probe.size
                or (st.get("etag") or "") != probe.etag
                or (st.get("last_modified") or "") != probe.last_modified
                or not part.is_file()
                or part.stat().st_size != probe.size
            ):
                return None
            segs = [_Segment(a, b, c) for a, b, c in raw]
            ok = all(0 <= s.start <= s.pos <= s.end <= probe.size for s in segs)
            ok = ok and sum(s.end - s.start for s in segs) == probe.size
            # The ranges must tile the file exactly: an overlap plus a gap has the right total but leaves bytes missing.
            edge = 0
            for s in sorted(segs, key=lambda seg: seg.start):
                ok = ok and s.start == edge
                edge = s.end
            ok = ok and edge == probe.size
            return segs if ok else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _tail_matches(self, part: Path, segs: list[_Segment]) -> bool:
        """For a file the server gave no validator for: fetch again the last bytes saved of the furthest-along part and
        compare. False (start over) on any difference or any trouble reading them."""
        seg = max(segs, key=lambda s: s.pos - s.start)
        if seg.pos <= seg.start:
            return True  # nothing saved yet, nothing to trust
        first = max(seg.start, seg.pos - TAIL_CHECK)
        try:
            with self._open({"Range": f"bytes={first}-{seg.pos - 1}"}) as resp:
                m = re.match(r"bytes\s+(\d+)-", resp.headers.get("Content-Range", ""))
                if resp.status != 206 or not m or int(m.group(1)) != first:
                    return False
                fresh = resp.read(seg.pos - first)
            with open(part, "rb") as fh:
                fh.seek(first)
                return fresh == fh.read(seg.pos - first) and len(fresh) == seg.pos - first
        except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError):
            return False

    # ---- segment bookkeeping -------------------------------------------------------------------------------
    def _plan(self, size: int) -> list[_Segment]:
        n = max(1, min(self.connections, size // self.min_segment or 1))
        step = -(-size // n)
        return [_Segment(i * step, min(size, (i + 1) * step)) for i in range(n) if i * step < size]

    def _claim(self) -> _Segment | None:
        """An idle segment, else half of the biggest running one (work stealing)."""
        with self._lock:
            now = time.monotonic()
            for s in self._segments:
                if not s.active and s.remaining > 0:
                    s.active, s.t0, s.p0 = True, now, s.pos
                    return s
            busiest = max((s for s in self._segments if s.active), key=lambda s: s.remaining, default=None)
            if busiest is None:
                return None
            big = busiest.remaining >= 2 * self.min_segment
            # The slow tail: a part that is small but would still take a long time at the speed it has shown is split
            # with the idle connection, so the finish does not wait for one slow connection. No byte is fetched twice.
            rate = busiest.rate(now)
            slow = bool(rate) and busiest.remaining >= 2 * TAIL_PIECE and busiest.remaining / rate > TAIL_SLOW_SECONDS
            if big or slow:
                mid = busiest.pos + busiest.remaining // 2
                new = _Segment(mid, busiest.end)
                busiest.end = mid
                new.active, new.t0, new.p0 = True, now, new.pos
                self._segments.append(new)
                engine_metrics.record(self._metrics_host, "tail_splits")
                return new
        return None

    def _tail_in_progress(self) -> bool:
        """Parts are still being fetched, so an idle connection may yet get a share of a slow one."""
        with self._lock:
            return any(s.active and s.remaining > 2 * TAIL_PIECE for s in self._segments)

    # ---- workers ---------------------------------------------------------------------------------------------
    @staticmethod
    def _is_network_trouble(exc: BaseException) -> bool:
        """A lost or reset connection, as opposed to the server answering with an error."""
        if isinstance(exc, urllib.error.HTTPError):
            return False
        return isinstance(
            exc,
            (
                urllib.error.URLError,
                ConnectionError,
                TimeoutError,
                socket.timeout,
                socket.gaierror,
                http.client.HTTPException,
            ),
        )

    def _worker(self, part: Path) -> None:
        failures = 0
        down_since: float | None = None
        trouble = 0
        try:
            fh = open(part, "r+b", buffering=0)  # unbuffered: a saved position must mean the bytes reached the system
        except OSError as exc:
            self._fail(DownloadError(f"Could not open the file: {exc}"))
            return
        with fh:
            while not self.cancel.is_set() and self._error is None:
                with self._lock:
                    if self._active > self._cap:  # server asked us to slow down: retire this connection
                        return
                seg = self._claim()
                if seg is None:
                    if self._tail_in_progress() and self._error is None:
                        time.sleep(0.1)  # wait: a running part may turn out to be slow enough to share
                        continue
                    return
                started_at = seg.pos
                try:
                    self._fetch(seg, fh)
                    failures = 0
                    down_since, trouble = None, 0
                except NoRangeSupport:
                    self._no_range = True
                    self._fail(NoRangeSupport("Server ignored the Range header"))
                    return
                except (
                    urllib.error.URLError,
                    OSError,
                    ConnectionError,
                    TimeoutError,
                    DownloadError,
                    http.client.HTTPException,
                ) as exc:
                    with self._lock:
                        seg.active = False
                    if isinstance(exc, DownloadError) and not isinstance(exc, _Retry):
                        self._fail(exc)
                        return
                    if isinstance(exc, ssl.SSLCertVerificationError) or isinstance(
                        getattr(exc, "reason", None), ssl.SSLCertVerificationError
                    ):
                        self._fail(DownloadError(f"The site's security certificate was refused: {exc}"))
                        return
                    if self.patience > 0 and self._is_network_trouble(exc):
                        # Offline is not a failed attempt: keep trying with a growing pause until the patience runs out.
                        now = time.monotonic()
                        down_since = down_since if down_since is not None else now
                        if now - down_since > self.patience:
                            self._fail(DownloadError(f"No connection for {int(self.patience)} seconds: {exc}"))
                            return
                        trouble += 1
                        self._sleep(min(15.0, max(self.backoff, 0.01) * 2 ** min(trouble, 5)))
                        continue
                    made_progress = seg.pos > started_at and getattr(exc, "delay", None) is None
                    if made_progress and not (isinstance(exc, _Retry) and exc.lower_cap):
                        # The connection delivered data before it dropped: that is a dropped connection, not a failing
                        # server. Count it as a fresh start and open the next one at once.
                        failures = 0
                        continue
                    failures += 1
                    engine_metrics.record(self._metrics_host, "retries")
                    if isinstance(exc, _Retry) and exc.lower_cap:
                        self._lower_cap()
                    if failures > self.retries:
                        self._fail(DownloadError(f"Too many failed attempts: {exc}"))
                        return
                    self._sleep(getattr(exc, "delay", None) or min(30.0, self.backoff * 2 ** (failures - 1)))
                else:
                    with self._lock:
                        seg.active = False

    def _lower_cap(self) -> None:
        """A refusal (429/503) was seen. The cap is settled a moment later, in ``_settle_cap``, once the whole burst of
        refusals is in: a download that opened 16 connections against a server that allows 4 gets 12 refusals at once,
        and the right answer is 4 (what the server accepted), not 15 and not 1."""
        with self._lock:
            if not self._settling:
                self._flow_peak = self._flowing  # connections the server had accepted when the burst began
                self._refusals = 0
                self._burst_after_close = time.monotonic() - self._last_response_end < 1.0
            self._refusals += 1
            self._refused_at = time.monotonic()
            self._settling = True
        engine_metrics.record(self._metrics_host, "cap_lowered")

    def _settle_cap(self) -> None:
        now = time.monotonic()
        with self._lock:
            if not self._settling or now - self._refused_at < 0.5:
                return
            self._settling = False
            if self._refusals >= 3:  # a real burst: the server accepted this many, so that is the limit
                peak = self._flow_peak
                if peak < self._ok_floor and self._burst_after_close:
                    # Parts that end together reopen together while the server still counts the old connections: the
                    # refusals say nothing about the limit. Never let them lower what the server is known to accept.
                    peak = self._ok_floor
                if peak < self._ok_floor:
                    # Fewer than the server once accepted, and not just after our own connections closed: believe it
                    # only when it happens again and again.
                    self._contradictions += 1
                    if self._contradictions >= 3:
                        self._ok_floor, self._contradictions = max(1, peak), 0
                else:
                    self._ok_floor, self._contradictions = peak, 0
                self._cap = max(1, min(self._cap, max(peak, self._ok_floor)))
            else:
                # One or two refusals can be a connection that was opened while another was still closing. Ignore them
                # unless they keep coming, then take one connection off.
                self._small = [t for t in self._small if now - t < 10.0] + [now]
                if len(self._small) >= 3:
                    self._cap, self._small = max(1, self._cap - 1), []
            if now - self._last_lower > 2.0 and self._last_lower:  # a new episode: wait longer before the next probe
                self._regrow_wait = min(120.0, self._regrow_wait * 2)
            self._last_lower = now
            self._regrow_at = now + self._regrow_wait

    def _maybe_regrow_cap(self) -> None:
        """After a quiet spell, allow one more connection and see whether the server still accepts it."""
        now = time.monotonic()
        with self._lock:
            if self._cap < self.connections and self._last_lower and now >= self._regrow_at:
                self._cap += 1
                self._regrow_at = now + self._regrow_wait
        engine_metrics.record(self._metrics_host, "cap_regrown")

    def _sleep(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end and not self.cancel.is_set():
            time.sleep(0.05)

    def _fail(self, exc: Exception) -> None:
        with self._lock:
            if self._error is None:
                self._error = exc

    def _refresh(self, refused: str) -> bool:
        """Ask for a fresh address after the server refused ``refused``. One caller at a time; True when it changed."""
        if self.refresh_url is None:
            return False
        with self._refresh_lock:
            if self.url != refused:
                return True  # another connection already got a new address
            if self._refreshes >= 3:
                return False
            self._refreshes += 1
            try:
                fresh = self.refresh_url(refused)
            except Exception:  # noqa: BLE001 - a broken resolver just means "no new link"
                LOG.debug("link refresh failed", exc_info=True)
                return False
            if not fresh or fresh == refused or urlparse(fresh).scheme not in ("http", "https"):
                return False
            old = self.url
            self.url = fresh
            try:
                size = self.probe().size
            except DownloadError:
                size = None
            expected = sum(x.end - x.start for x in self._segments)
            if size is not None and expected and size != expected:
                self.url = old  # a different file: do not mix its bytes into this one
                return False
            return True

    def _fetch(self, seg: _Segment, fh) -> None:
        if seg.remaining <= 0:
            return
        used = self.url
        try:
            want_start, want_end = seg.pos, seg.end - 1  # the tail can be handed to another connection meanwhile
            extra = {"Range": f"bytes={want_start}-{want_end}"}
            if self._if_range:
                extra["If-Range"] = self._if_range
            resp = self._open(extra)
        except urllib.error.HTTPError as exc:
            code, retry_after = exc.code, exc.headers.get("Retry-After", "")
            exc.close()
            if code in (401, 403, 404, 410) and self._refresh(used):
                raise _Retry("The link expired; using a fresh one") from exc
            if code in (429, 503):
                self.host_limiter.penalize(self.host, burst_window=2.0)
                try:
                    delay = min(60.0, float(retry_after))
                except ValueError:
                    delay = None
                engine_metrics.record(self._metrics_host, "rate_limited")
                raise _Retry(f"HTTP {code}", lower_cap=True, delay=delay) from exc
            if code == 416 and seg.remaining <= 0:
                return
            if code >= 500:
                raise _Retry(f"HTTP {code}") from exc
            raise DownloadError(f"The server answered HTTP {code}") from exc
        with resp:
            if resp.status != 206:
                if self._if_range and resp.status == 200:
                    # A server that honours Range answers 200 to a failed If-Range: the file is not the one the saved
                    # bytes came from. Never mix them; the download starts again.
                    raise _Changed("The file changed on the server")
                raise NoRangeSupport()
            m = re.match(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", resp.headers.get("Content-Range", ""))
            if not m or int(m.group(1)) != want_start:
                raise _Retry("Server returned a different range")
            if m.group(3) != "*" and self._size is not None and int(m.group(3)) != self._size:
                raise _Changed("The file's size changed on the server")
            if int(m.group(2)) != want_end:
                raise _Retry("Server returned a different range")
            with self._lock:
                self._flowing += 1
                self._flow_peak = max(self._flow_peak, self._flowing)
            try:
                self._read_segment(resp, seg, fh)
            finally:
                with self._lock:
                    self._flowing -= 1
                    self._last_response_end = time.monotonic()

    def _read_segment(self, resp, seg: _Segment, fh) -> None:
        while not self.cancel.is_set():
            with self._lock:
                want = seg.end - seg.pos
            if want <= 0:
                return  # another connection took over the tail
            data = resp.read(min(CHUNK, want))
            if not data:
                if seg.remaining > 0:
                    raise _Retry("Connection closed early")
                return
            self.limiter.wait(len(data), self.cancel)
            with self._lock:
                n = min(len(data), seg.end - seg.pos)
                pos = seg.pos
            if n <= 0:
                return
            try:
                fh.seek(pos)
                _write_all(fh, data[:n])
            except OSError as exc:
                raise DownloadError(
                    f"Could not write to the disk: {exc}. Check the free space and the folder."
                ) from exc
            with self._lock:
                n = min(n, max(0, seg.end - seg.pos))  # the tail may have been handed to another connection
                seg.pos += n
                self._downloaded += n

    # ---- single-stream fallback ---------------------------------------------------------------------------------
    def _single_stream(self, part: Path, probe: Probe) -> None:
        self._segments = [_Segment(0, probe.size or 0)]
        with self._open() as resp, open(part, "wb") as fh:
            while not self.cancel.is_set():
                data = resp.read(CHUNK)
                if not data:
                    break
                self.limiter.wait(len(data), self.cancel)
                fh.write(data)
                with self._lock:
                    self._downloaded += len(data)
                    self._segments[0].pos = self._downloaded
        if probe.size is None:
            self._segments[0].end = self._downloaded

    # ---- run -------------------------------------------------------------------------------------------------------
    def run(self) -> Result:
        self._claimed: Path | None = None
        try:
            while True:
                try:
                    return self._run()
                except _Changed:
                    # The saved bytes belong to another version of the file and were removed. Begin again with the new
                    # validator; if the server still disagrees with itself (mirrors with different ETags), once more
                    # without the If-Range check (size and Content-Range are still checked); then give up.
                    release_output(self._claimed)
                    self._claimed = None
                    if self._restarts >= 2:
                        raise DownloadError("The file keeps changing on the server") from None
                    self._restarts += 1
                    engine_metrics.record(self._metrics_host, "restarts_changed")
                    self._error, self._no_range, self._downloaded = None, False, 0
                    self._segments, self._cap = [], self.connections
        finally:
            release_output(self._claimed)

    def _run(self) -> Result:
        self.folder.mkdir(parents=True, exist_ok=True)
        probe = self.probe()
        self.final_url = probe.url  # where the link really led, for the activity timeline
        name = self.filename or probe.filename
        final = self._claimed = claim_output(self.folder / name, self.overwrite)
        part = final.with_name(final.name + PART_SUFFIX)
        state_path = final.with_name(final.name + STATE_SUFFIX)
        # A previous run may have used the un-numbered name; look for its state under the plain name first.
        plain = self.folder / name
        for cand_final in (plain, final):
            if cand_final != final and is_claimed(cand_final):
                continue  # another running download owns that name and its state file
            if cand_final.exists() and not self.overwrite:
                continue  # never resume onto (and later replace) a finished file we must keep
            cp, cs = (
                cand_final.with_name(cand_final.name + PART_SUFFIX),
                cand_final.with_name(cand_final.name + STATE_SUFFIX),
            )
            if cs.exists() and probe.size and self._load_state(cs, cp, probe):
                final, part, state_path = cand_final, cp, cs
                break
        resumed = False
        started = time.monotonic()
        self._size = probe.size
        self._if_range = "" if self._restarts >= 2 else _validator(probe)
        if probe.size and probe.ranges:
            segs = self._load_state(state_path, part, probe)
            if segs is not None and not _validator(probe) and not self._tail_matches(part, segs):
                segs = None  # no validator to trust and the bytes already saved no longer match the server's
            resumed = segs is not None
            if segs is None:
                with open(part, "wb") as fh:
                    fh.truncate(probe.size)
                segs = self._plan(probe.size)
            self._segments = segs
            self._downloaded = sum(s.pos - s.start for s in segs)
            self.url = probe.url
            self._run_segments(part, state_path, probe)
            if self._no_range:
                self._error, self._downloaded = None, 0
                self._single_stream(part, probe)
        else:
            self.url = probe.url
            self._single_stream(part, probe)
        if self.cancel.is_set():
            if probe.size and probe.ranges:
                self._save_state(state_path, probe)
            raise Cancelled("Download cancelled")
        if isinstance(self._error, _Changed):
            part.unlink(missing_ok=True)
            state_path.unlink(missing_ok=True)
            raise self._error
        if self._error is not None:
            if probe.size and probe.ranges:
                self._save_state(state_path, probe)
            engine_metrics.record(self._metrics_host, "failures")
            raise self._error
        size = part.stat().st_size
        if probe.size is not None and size != probe.size:
            part.unlink(missing_ok=True)  # otherwise the saved state says "complete" and every retry fails the same way
            state_path.unlink(missing_ok=True)
            raise DownloadError(f"Size mismatch: got {size} bytes, expected {probe.size}")
        digest = self._sha256(part)
        if self.expected_sha256 and digest != self.expected_sha256.strip().lower():
            part.unlink(missing_ok=True)
            state_path.unlink(missing_ok=True)
            raise DownloadError("Checksum mismatch: the file is damaged or was changed")
        algo, _, wanted = self.expected_hash.strip().lower().partition(":")
        wanted = wanted.strip()
        if wanted and algo in ("sha1", "sha384", "sha512", "md5") and self._digest(part, algo) != wanted:
            part.unlink(missing_ok=True)
            state_path.unlink(missing_ok=True)
            raise DownloadError("Checksum mismatch: the file is damaged or was changed")
        claimed = None
        if final.exists() and not self.overwrite:  # another download took this name while this one was running
            final = claimed = claim_free_file(final)  # reserved on the disk now, so nobody can pick it before the move
        try:
            _fsync_path(part)
            os.replace(part, final)
        except OSError:
            if claimed is not None:
                release_free_file(claimed)
            raise
        _fsync_dir(final.parent)
        state_path.unlink(missing_ok=True)
        engine_metrics.record(self._metrics_host, "downloads")
        engine_metrics.record(self._metrics_host, "bytes", size)
        self._report("done", started, probe.size or size)
        return Result(final, size, digest, resumed, self._peak or 1)

    def _run_segments(self, part: Path, state_path: Path, probe: Probe) -> None:
        threads: list[threading.Thread] = []
        restarts = 0
        started, last_save = time.monotonic(), time.monotonic()

        def spawn():
            t = threading.Thread(target=self._counted_worker, args=(part,), daemon=True)
            threads.append(t)
            t.start()

        for _ in range(min(self.connections, max(1, len([s for s in self._segments if s.remaining > 0])))):
            spawn()
        while True:
            alive = [t for t in threads if t.is_alive()]
            if not alive:
                # Every connection retired at once (a busy server lowered the cap) while parts were still missing:
                # start one more, which is always allowed, instead of giving up. Bounded so a real fault still ends.
                with self._lock:
                    missing = any(s.remaining > 0 for s in self._segments)
                if missing and self._error is None and not self.cancel.is_set() and restarts < 200:
                    restarts += 1
                    spawn()
                    time.sleep(0.05)
                    continue
                break
            # keep the connection count at the cap while there is still something to steal
            with self._lock:
                need = self._cap - self._active
                work_left = any(s.remaining > 0 and not s.active for s in self._segments) or any(
                    s.active and s.remaining >= 2 * self.min_segment for s in self._segments
                )
            if (
                need > 0
                and work_left
                and self._error is None
                and not self.cancel.is_set()
                and time.monotonic() >= self._next_spawn
            ):
                for _ in range(max(0, min(need, self._cap - len(alive)))):
                    spawn()
            time.sleep(0.1)
            self._settle_cap()
            self._maybe_regrow_cap()
            now = time.monotonic()
            if now - last_save >= SAVE_INTERVAL:
                self._save_state(state_path, probe)
                last_save = now
            self._report("downloading", started, probe.size)
        # a worker that failed leaves bytes undone with no one to do them
        with self._lock:
            unfinished = any(s.remaining > 0 for s in self._segments)
        if unfinished and self._error is None and not self.cancel.is_set():
            self._fail(DownloadError("The download stopped before every part arrived"))

    def _counted_worker(self, part: Path) -> None:
        # The first connection of a file is always allowed; extra ones must fit under the server's shared cap.
        with self._lock:  # reserve the slot in the same step as the "am I first" test
            first = self._active == 0
            self._active += 1
        if not self.host_limiter.try_acquire(self.host, force=first):
            with self._lock:
                self._active -= 1
                # The shared per-server cap is used up (other downloads hold the slots): do not keep creating threads
                # that exit at once. Wait, doubling up to two seconds, before trying for another connection.
                self._spawn_backoff = min(2.0, max(0.25, self._spawn_backoff * 2))
                self._next_spawn = time.monotonic() + self._spawn_backoff
            return
        with self._lock:
            self._spawn_backoff = 0.0
            self._peak = max(self._peak, self._active)
        engine_metrics.note_connections(self._metrics_host, self._peak)
        try:
            self._worker(part)
        finally:
            with self._lock:
                self._active -= 1
            self.host_limiter.release(self.host)

    # ---- reporting / checksum ----------------------------------------------------------------------------------
    def _report(self, state: str, started: float, total: int | None) -> None:
        if not self.progress:
            return
        now = time.monotonic()
        with self._lock:
            done, active = self._downloaded, self._active
            segments = [[s.start, s.pos, s.end] for s in self._segments[:256]]
        self._speed_marks = [(t, b) for t, b in self._speed_marks if now - t <= 3.0] + [(now, done)]
        t0, b0 = self._speed_marks[0]
        speed = (done - b0) / (now - t0) if now > t0 else 0.0
        eta = int((total - done) / speed) if total and speed > 1 else None
        try:
            self.progress(
                {
                    "state": state,
                    "downloaded": done,
                    "total": total,
                    "speed": speed,
                    "eta": eta,
                    "connections": active,
                    "segments": segments,
                }
            )
        except Exception:  # noqa: BLE001 - a broken callback must not kill the download
            LOG.debug("progress callback failed", exc_info=True)

    @staticmethod
    def _digest(path: Path, algo: str) -> str:
        h = hashlib.new(algo)
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(block)
        return h.hexdigest()

    @staticmethod
    def _sha256(path: Path) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(block)
        return h.hexdigest()


class _Retry(DownloadError):
    def __init__(self, text: str, lower_cap: bool = False, delay: float | None = None):
        super().__init__(text)
        self.lower_cap, self.delay = lower_cap, delay
