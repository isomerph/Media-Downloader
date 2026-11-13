"""Qt-free facade over ``core.queue_manager.QueueManager`` for user interfaces.

The QML bridge (and, later, the widget UI) talk to this instead of reaching into
``queue_items`` dictionaries, so the status vocabulary, the row shape and the
"simple download" option building live in one tested place.
"""
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

# Manager status strings -> stable UI keys.
_STATUS_KEYS = {
    "Queued": "queued", "Downloading": "downloading", "Verifying": "downloading",
    "Paused": "paused", "Completed": "done", "Done": "done",
    "Failed": "failed", "Canceled": "canceled", "Cancelled": "canceled",
}
#: Which filter chip an item belongs to.
FILTER_OF = {"queued": "active", "downloading": "active", "paused": "active",
             "done": "done", "failed": "failed", "canceled": "failed"}

PRESETS = ("video", "audio", "video_only", "best_video", "music", "quick720")


def status_key(status: Optional[str]) -> str:
    return _STATUS_KEYS.get(status or "", "queued")


def format_speed(speed: Any) -> str:
    try:
        value = float(speed)
    except (TypeError, ValueError):
        return ""
    if value <= 0:
        return ""
    for unit in ("B/s", "KB/s", "MB/s", "GB/s"):
        if value < 1024 or unit == "GB/s":
            return f"{value:.1f} {unit}" if unit != "B/s" else f"{value:.0f} B/s"
        value /= 1024
    return ""


def format_eta(eta: Any) -> str:
    try:
        seconds = int(float(eta))
    except (TypeError, ValueError):
        return ""
    if seconds < 0:
        return ""
    if seconds < 60:
        return f"{seconds}s left"
    if seconds < 3600:
        return f"{seconds // 60}m {seconds % 60:02d}s left"
    return f"{seconds // 3600}h {seconds % 3600 // 60:02d}m left"


def row_for(item_id: str, item: Dict[str, Any]) -> Dict[str, Any]:
    """Plain, UI-ready description of one queue item."""
    key = status_key(item.get("status"))
    site = item.get("website") or ""
    if not site or site == "Unknown":
        site = (urlparse(item.get("url") or "").hostname or "").removeprefix("www.")
    fmt = item.get("format_info") or ""
    subtitle_bits = [b for b in (site, fmt if fmt != "Unknown" else "") if b]
    if key == "failed" and item.get("error"):
        subtitle_bits = [str(item["error"]).splitlines()[0][:120]]
    return {
        "itemId": item_id,
        "title": item.get("title") or item.get("url") or item_id,
        "subtitle": "  ·  ".join(subtitle_bits),
        "status": key,
        "filter": FILTER_OF.get(key, "active"),
        "progress": max(0.0, min(1.0, float(item.get("percentage") or 0) / 100.0)),
        "speedText": format_speed(item.get("speed")) if key == "downloading" else "",
        "etaText": format_eta(item.get("eta")) if key == "downloading" else "",
        "url": item.get("url") or "",
        "site": site,
        "error": str(item.get("error") or ""),
    }


def build_options(preset: str, folder: Path) -> Dict[str, Any]:
    """Minimal yt-dlp options for the simple presets used by the new Download page.

    The full option set (SponsorBlock, subtitles, clip...) still comes from the widget options panel;
    extracting that is the next part of this phase.
    """
    opts: Dict[str, Any] = {
        "outtmpl": str(Path(folder) / "%(title)s.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
    }
    if preset in ("audio", "music"):
        opts.update(format="bestaudio/best", postprocessors=[
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "320"}])
    elif preset == "video_only":
        opts.update(format="bestvideo/best")
    elif preset == "quick720":
        opts.update(format="bestvideo[height<=720]+bestaudio/best[height<=720]/best", merge_output_format="mp4")
    else:
        opts.update(format="bestvideo*+bestaudio/best", merge_output_format="mp4")
    return opts


def looks_like_url(text: str) -> bool:
    parsed = urlparse((text or "").strip())
    return parsed.scheme in ("http", "https") and bool(parsed.netloc) and " " not in text.strip()


class QueueService:
    def __init__(self, manager, default_folder: Optional[Path] = None, options_source=None):
        self.manager = manager
        #: optional object with build(url, preset) -> dict (see application.download_options.PanelOptions)
        self.options_source = options_source
        self.default_folder = Path(default_folder) if default_folder else Path.home() / "Downloads"

    # ---- reads -------------------------------------------------------------------------------
    def row(self, item_id: str) -> Optional[Dict[str, Any]]:
        item = self.manager.get_item(item_id)
        return row_for(item_id, item) if item is not None else None

    def rows(self) -> List[Dict[str, Any]]:
        return [row_for(i, it) for i, it in list(self.manager.queue_items.items())]

    def summary(self) -> Dict[str, Any]:
        counts = {"active": 0, "queued": 0, "paused": 0, "done": 0, "failed": 0}
        now: Optional[Dict[str, Any]] = None
        for row in self.rows():
            s = row["status"]
            if s == "downloading":
                counts["active"] += 1
                if now is None:
                    now = row
            elif s in counts:
                counts[s] += 1
            elif s == "canceled":
                counts["failed"] += 1
        if now is None:                       # nothing running: show the first paused / queued one
            for row in self.rows():
                if row["status"] in ("paused", "queued"):
                    now = row
                    break
        return {**counts, "now": now}

    # ---- actions (all swallow manager errors and report them as text) --------------------------
    def _do(self, fn, *args) -> str:
        try:
            fn(*args)
            return ""
        except Exception as exc:  # noqa: BLE001 - UI must never crash from a worker-state race
            return str(exc) or exc.__class__.__name__

    def pause(self, item_id: str) -> str: return self._do(self.manager.pause_item, item_id)
    def resume(self, item_id: str) -> str: return self._do(self.manager.resume_item, item_id)
    def cancel(self, item_id: str) -> str: return self._do(self.manager.cancel_item, item_id)
    def retry(self, item_id: str) -> str: return self._do(self.manager.retry_item, item_id)
    def remove(self, item_id: str) -> str: return self._do(self.manager.remove_item, item_id)
    def pause_all(self) -> str: return self._do(self.manager.pause_all)
    def resume_all(self) -> str: return self._do(self.manager.resume_all)

    def toggle(self, item_id: str) -> str:
        row = self.row(item_id)
        if row is None:
            return ""
        return self.pause(item_id) if row["status"] == "downloading" else self.resume(item_id)

    def add_url(self, url: str, preset: str = "video", folder: Optional[str] = None) -> Dict[str, Any]:
        """Queue one link. Returns {"ok": bool, "itemId": str, "error": str}."""
        url = (url or "").strip()
        if not looks_like_url(url):
            return {"ok": False, "itemId": "", "error": "That doesn't look like a web link."}
        if self.manager.is_already_queued(url):
            return {"ok": False, "itemId": "", "error": "This link is already in the queue."}
        preset = preset if preset in PRESETS else "video"
        try:
            if self.options_source is not None and folder is None:
                built = self.options_source.build(url, preset)
                self.manager.set_retry_policy(built["retry_policy"])
                item_id = self.manager.enqueue(
                    url, built["options"], folder=built["folder"], website=built["website"],
                    retry_policy=built["retry_policy"], download_settings=built["download_settings"])
            else:
                target = Path(folder) if folder else self.default_folder
                target.mkdir(parents=True, exist_ok=True)
                item_id = self.manager.enqueue(url, build_options(preset, target), folder=str(target))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "itemId": "", "error": str(exc) or exc.__class__.__name__}
        return {"ok": True, "itemId": item_id, "error": ""}
