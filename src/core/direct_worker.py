"""
Queue worker for plain-file downloads.

Same shape as ``core.workers.DownloadWorker`` (same constructor, same
``signals``, same ``run``), so ``QueueManager`` can start either kind without
knowing which one it has. It wraps ``core.direct_download.DirectDownloader``.

Options read from the item (all plain JSON types so they survive a restart):
    _job_kind        "direct" (set by the router, checked by the queue)
    direct_folder    destination folder
    direct_connections  connections per file (default 8)
    direct_headers   extra request headers
    direct_sha256    expected SHA-256, or ""
    direct_retries / direct_backoff   engine retry count and base delay (seconds)
    ratelimit        bytes per second (shared key with yt-dlp jobs)
"""

import threading
import time
from typing import Callable

from core.direct_download import Cancelled, DirectDownloader, DownloadError
from core.workers import DownloadSignals

DIRECT_KIND = "direct"
_THROTTLE_SECONDS = 0.2
_WATCH_INTERVAL = 0.1


class DirectWorker:
    def __init__(self, item_id: str, url: str, options: dict,
                 cancel_event: threading.Event,
                 pause_flag_getter: Callable[[], bool]):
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

    # The engine only knows one "stop" event; a watcher folds cancel and pause into it.
    def _watch(self) -> None:
        while not self._finished.is_set():
            if self.cancel_event.is_set() or self.pause_flag_getter():
                self._stop.set()
                return
            self._finished.wait(_WATCH_INTERVAL)

    def _on_progress(self, d: dict) -> None:
        now = time.monotonic()
        if d.get("state") != "done" and now - self._last_emit < _THROTTLE_SECONDS:
            return
        self._last_emit = now
        done, total = d.get("downloaded", 0), d.get("total")
        speed = d.get("speed") or 0.0
        self._peak = max(self._peak, speed)
        elapsed = max(0.0, now - self._started)
        pct = (done / total * 100) if total else 0
        self.signals.metrics.emit(self.item_id, {
            "average_speed": done / elapsed if elapsed > 0 and done else None,
            "peak_speed": self._peak or None,
            "downloaded_time": elapsed,
            "connection_count": d.get("connections"),
        })
        self.signals.progress_detail.emit(self.item_id, done, total, None, None)
        self.signals.progress.emit(self.item_id, pct, None, None, speed or None, d.get("eta"))

    def run(self) -> None:
        self._started = time.monotonic()
        wall = time.time()
        threading.Thread(target=self._watch, daemon=True).start()
        opts = self.options
        try:
            result = DirectDownloader(
                self.url, opts.get("direct_folder") or ".",
                connections=int(opts.get("direct_connections") or 8),
                headers=opts.get("direct_headers") or None,
                speed_limit=int(opts.get("ratelimit") or 0),
                progress=self._on_progress, cancel=self._stop,
                expected_sha256=opts.get("direct_sha256") or "",
                retries=int(opts.get("direct_retries", 5)),
                backoff=float(opts.get("direct_backoff", 1.0)),
            ).run()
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
            checked = bool(opts.get("direct_sha256"))
            self.signals.metrics.emit(self.item_id, {
                "file_sha256": result.sha256,
                # Tells QueueManager the file was already checked by the engine (size always, hash when given).
                "_verification_finished": True,
                "verification_status": "passed" if checked else "skipped",
                "verification_error": "" if checked else "Size checked; no checksum was provided.",
            })
            self.signals.file_ready.emit(self.item_id, str(result.path))
            self.signals.progress.emit(self.item_id, 100, result.path.name, None, None, None)
            self.signals.finished.emit(self.item_id, True, "", False, time.time() - wall)
        finally:
            self._finished.set()
