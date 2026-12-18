"""Queue worker for plain-file downloads (split out of services.py)."""

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from core.downloads.direct_download import LOG, Cancelled, DirectDownloader, DownloadError
from core.downloads.workers import DownloadSignals, LiveSpeedFollower
from core.net.logins import auth_headers_for, strip_url_credentials
from core.utils import (
    NetworkPolicy,
    cookie_header_for,
    find_sidecar_checksum,
)

# ============================================================================
# direct_worker - Queue worker for plain-file downloads.
# ============================================================================

DIRECT_KIND = "direct"
DEFAULT_PATIENCE = 900.0  # seconds a lost connection is waited out before a direct download gives up
_THROTTLE_SECONDS = 0.2
_WATCH_INTERVAL = 0.1


def page_link_refresher(
    page_url: str, options: dict | None = None, cookie: str = "", download_url: str = ""
) -> Callable[[str], str | None] | None:
    """A function that gets a fresh address for the same file from the page the link came from, or None.

    Signed links often expire while a big file is still downloading. The page that offered the file (the referrer)
    is read again and the link whose file name matches the refused one is returned. Without a referrer there is
    nothing to ask, so the download simply fails as before.
    """
    if not (page_url or "").lower().startswith(("http://", "https://")):
        return None

    def refresh(refused: str) -> str | None:
        from core.net.grabber import grab_page

        wanted = unquote(Path(urlparse(refused).path).name).lower()
        if not wanted:
            return None
        headers = {}
        if cookie and urlparse(page_url).netloc.lower() == urlparse(download_url or refused).netloc.lower():
            headers["Cookie"] = cookie  # only to the site the cookie belongs to
        for link in grab_page(page_url, options, headers=headers):
            if link.url != refused and unquote(Path(urlparse(link.url).path).name).lower() == wanted:
                return link.url
        return None

    return refresh


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower() or "another address"


class DirectWorker:
    def __init__(
        self,
        item_id: str,
        url: str,
        options: dict,
        cancel_event: threading.Event,
        pause_flag_getter: Callable[[], bool],
    ):
        self.item_id = item_id
        self.url = url
        self.options = dict(options)
        self.cancel_event = cancel_event
        self.pause_flag_getter = pause_flag_getter
        self.signals = DownloadSignals()
        self._stop = threading.Event()
        self._finished = threading.Event()
        self._last_emit = 0.0
        self._started = 0.0
        self._peak = 0.0
        # Set by the queue manager: asks for the speed limit that applies right now (see LiveSpeedFollower).
        self.speed_limit_getter: Callable[[], int | None] | None = None
        self._follower: LiveSpeedFollower | None = None
        self._engine: Any = None
        # Set by the queue manager: records a step (kind, text) on the download's activity timeline.
        self.note_hook: Callable[[str, str], None] | None = None

    def _note(self, kind: str, text: str) -> None:
        if self.note_hook is not None:
            try:
                self.note_hook(kind, text)
            except Exception:  # noqa: BLE001 - the timeline must never break a download
                LOG.debug("activity note failed", exc_info=True)

    def _note_redirect(self, candidate: str) -> None:
        final = str(getattr(self._engine, "final_url", "") or "")
        if final and _host(final) != _host(candidate):
            self._note("redirect", f"{_host(candidate)} sent the download to {_host(final)}")

    # The engine only knows one "stop" event; a watcher folds cancel and pause into it.
    def _watch(self) -> None:
        while not self._finished.is_set():
            if self.cancel_event.is_set() or self.pause_flag_getter():
                self._stop.set()
                return
            self._finished.wait(_WATCH_INTERVAL)

    def _follow_speed_limit(self, downloaded: int) -> None:
        if self.speed_limit_getter is None or self._engine is None:
            return
        if self._follower is None:
            self._follower = LiveSpeedFollower(self.speed_limit_getter, self.options.get("ratelimit"))
        if self._follower.check(downloaded):
            limiter = getattr(self._engine, "limiter", None)
            if limiter is not None:
                limiter.set_rate(self._follower.limit)

    def _on_progress(self, d: dict) -> None:
        self._follow_speed_limit(d.get("downloaded", 0) or 0)
        now = time.monotonic()
        if d.get("state") != "done" and now - self._last_emit < _THROTTLE_SECONDS:
            return
        self._last_emit = now
        done, total = d.get("downloaded", 0), d.get("total")
        speed = d.get("speed") or 0.0
        self._peak = max(self._peak, speed)
        elapsed = max(0.0, now - self._started)
        pct = min(100.0, done / total * 100) if total else 0
        self.signals.metrics.emit(
            self.item_id,
            {
                "average_speed": done / elapsed if elapsed > 0 and done else None,
                "peak_speed": self._peak or None,
                "downloaded_time": elapsed,
                "connection_count": d.get("connections"),
                "segments": d.get("segments"),
                "segments_total": total,
            },
        )
        self.signals.progress_detail.emit(self.item_id, done, total, None, None)
        self.signals.progress.emit(self.item_id, pct, None, None, speed or None, d.get("eta"))

    def run(self) -> None:
        self._started = time.monotonic()
        wall = time.time()
        threading.Thread(target=self._watch, daemon=True).start()
        opts = self.options
        policy = NetworkPolicy.from_options(opts)
        headers = policy.header_dict()
        cookie = cookie_header_for(self.url, opts.get("direct_cookies"))
        if opts.get("direct_cookie_header"):  # from the browser that started the download
            cookie = opts["direct_cookie_header"]
        if cookie:
            headers["Cookie"] = cookie
        expected = opts.get("direct_sha256") or ""
        headers.update(auth_headers_for(self.url))  # a saved login (or user:pass@ in the address) for this host
        if not expected and opts.get("direct_find_checksum") and urlparse(self.url).scheme.lower() in ("http", "https"):
            expected = find_sidecar_checksum(
                strip_url_credentials(self.url), policy, {k: v for k, v in headers.items() if k.lower() != "cookie"}
            )
        candidates = [self.url] + [m for m in (opts.get("direct_mirrors") or []) if m and m != self.url]
        try:
            for position, candidate in enumerate(candidates):
                attempt_headers = dict(headers)
                if position:
                    # A mirror is a different server: never send the first host's cookie, look up its own.
                    attempt_headers.pop("Cookie", None)
                    attempt_headers.pop("Authorization", None)
                    attempt_headers.update(auth_headers_for(candidate))
                    mirror_cookie = cookie_header_for(candidate, opts.get("direct_cookies"))
                    if mirror_cookie:
                        attempt_headers["Cookie"] = mirror_cookie
                try:
                    from core.net.ftp import FtpDownloader, is_ftp_url

                    engine = FtpDownloader if is_ftp_url(candidate) else DirectDownloader
                    extra: dict[str, Any] = (
                        {"expected_hash": opts.get("direct_hash") or ""} if engine is FtpDownloader else {}
                    )
                    if engine is DirectDownloader:
                        extra = {
                            "expected_hash": opts.get("direct_hash") or "",
                            "patience": float(opts.get("direct_patience", DEFAULT_PATIENCE)),
                            "refresh_url": page_link_refresher(
                                attempt_headers.get("Referer", ""), opts, attempt_headers.get("Cookie", ""), candidate
                            ),
                        }
                    self._engine = engine(  # type: ignore[arg-type]
                        strip_url_credentials(candidate) if not is_ftp_url(candidate) else candidate,
                        opts.get("direct_folder") or ".",
                        filename=opts.get("direct_filename") or None,
                        connections=int(opts.get("direct_connections") or 8),
                        headers=attempt_headers or None,
                        speed_limit=policy.rate_limit,
                        policy=policy,
                        progress=self._on_progress,
                        cancel=self._stop,
                        expected_sha256=expected,
                        retries=int(opts.get("direct_retries", 5)),
                        backoff=float(opts.get("direct_backoff", 1.0)),
                        **extra,
                    )
                    result = self._engine.run()
                    self._note_redirect(candidate)
                    break
                except Cancelled:
                    raise  # Cancel or Pause is for the whole job, never "try the next mirror"
                except (DownloadError, OSError, ValueError) as failure:
                    if position == len(candidates) - 1:
                        raise  # every address failed: report the last error
                    LOG.info(
                        "Address %d of %d failed (%s); trying the next one", position + 1, len(candidates), failure
                    )
                    self._note("mirror", f"{_host(candidate)} failed; trying {_host(candidates[position + 1])}")
        except Cancelled:
            if self.pause_flag_getter() and not self.cancel_event.is_set():
                self.signals.paused.emit(self.item_id)
            else:
                self.signals.finished.emit(self.item_id, False, "Canceled by user", True, time.time() - wall)
        except (DownloadError, OSError, ValueError) as exc:
            self.signals.finished.emit(self.item_id, False, str(exc), False, time.time() - wall)
        except Exception as exc:  # noqa: BLE001 - never leave the queue slot held
            self.signals.finished.emit(self.item_id, False, f"{type(exc).__name__}: {exc}", False, time.time() - wall)
        else:
            checked = bool(expected) or bool(opts.get("direct_hash"))  # both engines check the hash they are given
            self.signals.metrics.emit(
                self.item_id,
                {
                    "file_sha256": result.sha256,
                    # Tells QueueManager the file was already checked by the engine (size always, hash when given).
                    "_verification_finished": True,
                    "verification_status": "passed" if checked else "skipped",
                    "verification_error": "" if checked else "Size checked; no checksum was provided.",
                },
            )
            self.signals.file_ready.emit(self.item_id, str(result.path))
            self.signals.progress.emit(self.item_id, 100, result.path.name, None, None, None)
            self.signals.finished.emit(self.item_id, True, "", False, time.time() - wall)
        finally:
            self._finished.set()
