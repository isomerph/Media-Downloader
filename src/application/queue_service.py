"""Qt-free facade over ``core.queue_manager.QueueManager`` for user interfaces.

The QML bridge (and, later, the widget UI) talk to this instead of reaching into
``queue_items`` dictionaries, so the status vocabulary, the row shape and the
"simple download" option building live in one tested place.
"""
import os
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
        "thumb": "",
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
    def __init__(self, manager, default_folder: Optional[Path] = None, options_source=None,
                 history_lookup=None):
        self.manager = manager
        #: callable returning the history entries (for duplicate checks)
        self.history_lookup = history_lookup or (lambda: [])
        #: optional object with build(url, preset) -> dict (see application.download_options.PanelOptions)
        self.options_source = options_source
        try:                                   # Python 3.15 lazy-import placeholders break yt-dlp's HLS/DASH downloads
            from core.pyenv import repair_lazy_imports
            repair_lazy_imports()
        except Exception:  # noqa: BLE001
            pass
        self.default_folder = Path(default_folder) if default_folder else Path.home() / "Downloads"
        #: optional application.thumbnails.ThumbnailStore
        self.thumbs = None

    # ---- reads -------------------------------------------------------------------------------
    def row(self, item_id: str) -> Optional[Dict[str, Any]]:
        item = self.manager.get_item(item_id)
        return self._with_thumb(row_for(item_id, item), item) if item is not None else None

    def rows(self) -> List[Dict[str, Any]]:
        return [self._with_thumb(row_for(i, it), it) for i, it in list(self.manager.queue_items.items())]

    def _with_thumb(self, row: Dict[str, Any], item: Dict[str, Any]) -> Dict[str, Any]:
        if self.thumbs is not None:
            path = self.thumbs.local(item.get("url") or "", item.get("video_id"))
            if path:
                from PySide6.QtCore import QUrl  # local import keeps this module Qt-free at import time
                row["thumb"] = QUrl.fromLocalFile(path).toString()
        return row

    def _remember_thumb(self, url: str, video_id, remote: str) -> None:
        if self.thumbs is not None and remote:
            self.thumbs.register(url, video_id, remote)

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
        rows = self.rows()
        live = [r for r in rows if r["status"] in ("downloading", "queued", "paused", "done")]
        overall = sum(r["progress"] if r["status"] != "done" else 1.0 for r in live) / len(live) if live else 0.0
        speed = 0.0
        for it in list(self.manager.queue_items.values()):
            try:
                if (it.get("status") or "").lower().startswith("download"):
                    speed += float(it.get("speed") or 0)
            except (TypeError, ValueError):
                pass
        return {**counts, "now": now, "overall": overall, "speedText": format_speed(speed) if speed else ""}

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
    def remove(self, item_id: str) -> str:
        self.remove_with_undo([item_id])
        return ""
    def pause_all(self) -> str: return self._do(self.manager.pause_all)
    def resume_all(self) -> str: return self._do(self.manager.resume_all)
    def retry_failed(self) -> str: return self._do(self.manager.retry_all_failed)
    def move(self, item_id: str, direction: str) -> str: return self._do(self.manager.move_item, item_id, direction)
    def set_priority(self, item_id: str, level: str) -> str: return self._do(self.manager.set_item_priority, item_id, level)
    def restart(self, item_id: str) -> str: return self._do(self.manager.restart_item, item_id)
    def delete_file(self, item_id: str) -> str: return self._do(self.manager.delete_downloaded_file, item_id)

    def item(self, item_id: str) -> Optional[Dict[str, Any]]:
        return self.manager.get_item(item_id)

    def remove_many(self, *statuses: str) -> int:
        ids = list(self.manager.ids_with_status(*statuses))
        return self.remove_with_undo(ids)

    # ---- undo for removals (one batch, like the widget queue) ------------------------------------------
    undo_batch: Optional[Dict[str, Any]] = None

    def remove_with_undo(self, item_ids, label: str = "Removed") -> int:
        """Remove items that aren't running and remember them so ``undo`` can put them back. Returns the count."""
        import copy
        records, removable = [], []
        for item_id in item_ids:
            item = self.manager.get_item(item_id)
            if not item or item["status"] in ("Downloading", "Verifying"):
                continue                      # a running download is never cancelled by Remove
            removable.append(item_id)
            records.append({
                "url": item["url"], "options": copy.deepcopy(item["options"]), "title": item["title"],
                "folder": item.get("folder"), "group_id": item.get("group_id"),
                "group_title": item.get("group_title") or "", "website": item.get("website"),
                "reserved_folder": item.get("reserved_folder"), "reserved_title": item.get("reserved_title"),
                "priority": item.get("priority", "Normal"), "retry_count": item.get("retry_count", 0),
                "video_id": item.get("video_id"), "download_settings": copy.deepcopy(item.get("download_settings") or {}),
                "retry_policy": copy.deepcopy(item.get("retry_policy") or {}), "private": bool(item.get("private", False)),
            })
        for item_id in removable:
            self._do(self.manager.remove_item, item_id)
        if records:
            self.undo_batch = {"label": label, "items": records}
        return len(records)

    def undo(self) -> int:
        """Put the last removed batch back at the end of the queue; returns how many came back."""
        batch, self.undo_batch = self.undo_batch, None
        if not batch:
            return 0
        restored = 0
        for rec in batch["items"]:
            if self.manager.is_already_queued(rec["url"]):
                continue
            if rec.get("reserved_folder") and rec.get("reserved_title"):
                self.manager.add_reservation(rec["reserved_folder"], rec["reserved_title"])
            self.manager.enqueue(
                rec["url"], rec["options"], rec["title"], rec.get("folder"), group_id=rec.get("group_id"),
                website=rec.get("website"), reserved_folder=rec.get("reserved_folder"),
                reserved_title=rec.get("reserved_title"), priority=rec.get("priority"),
                retry_count=rec.get("retry_count", 0), group_title=rec.get("group_title") or None,
                private=rec.get("private", False), video_id=rec.get("video_id"),
                download_settings=rec.get("download_settings"), retry_policy=rec.get("retry_policy"))
            restored += 1
        return restored

    def remove_failed(self) -> int: return self.remove_many("Failed", "Canceled")
    def clear_completed(self) -> int: return self.remove_many("Done", "Failed", "Canceled")

    def open_path(self, item_id: str, what: str) -> str:
        """what: file | folder. Returns an error text ('' when fine)."""
        item = self.manager.get_item(item_id) or {}
        try:
            from core.utils import open_file, open_folder
            if what == "file" and item.get("file_path") and os.path.isfile(item["file_path"]):
                open_file(item["file_path"])
            elif item.get("folder"):
                open_folder(item["folder"])
            else:
                return "Nothing to open yet."
        except Exception as exc:  # noqa: BLE001
            return str(exc) or exc.__class__.__name__
        return ""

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

    # ---- analysed downloads (single video or playlist selection) ---------------------------------------
    def check_duplicate(self, raw: Dict[str, Any], choice: Dict[str, Any]) -> Dict[str, Any]:
        """Duplicate report for the single video in ``raw`` (playlists are checked per entry on add)."""
        from application.analyze_service import duplicate_report
        src = self.options_source
        if src is None or raw.get("is_playlist"):
            return {"duplicate": False, "reasons": [], "canOverwrite": False}
        url = choice.get("url") or ""
        media = choice.get("media", "video")
        title = (raw.get("info") or {}).get("title") or ""
        folder = src.folder_for(url, media, raw.get("website"))
        return duplicate_report(self.manager, self.history_lookup(), url, raw.get("video_id"), title,
                                folder, src.outtmpl())

    @staticmethod
    def _override_folder(choice: Dict[str, Any], playlist_title: str = "") -> Optional[Path]:
        """Per-download "Save to" folder chosen on the Download page (never changes the global default)."""
        base = (choice.get("folder") or "").strip()
        if not base:
            return None
        folder = Path(base)
        if playlist_title:
            safe = "".join(c for c in playlist_title if c not in '<>:"/\\|?*').strip(" .") or "Playlist"
            folder = folder / safe
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            return None
        return folder

    def add_analyzed(self, raw: Dict[str, Any], choice: Dict[str, Any]) -> Dict[str, Any]:
        """Queue what the user picked; ``choice["overrides"]`` are per-download settings (not saved)."""
        src = self.options_source
        if src is None or not hasattr(src, "overriding"):
            return self._add_analyzed(raw, choice)
        with src.overriding(choice.get("overrides")):
            return self._add_analyzed(raw, choice)

    def _add_analyzed(self, raw: Dict[str, Any], choice: Dict[str, Any]) -> Dict[str, Any]:
        """Queue what the user picked after analysing. ``choice``: url, media, quality, container,
        duplicate ("download" | "skip" | "anyway" | "overwrite"), indexes (playlist positions).
        Returns {"ok", "added", "skipped", "error"}."""
        from core.utils import resolve_entry_url, resolve_outtmpl_for_entry
        src = self.options_source
        if src is None:
            return {"ok": False, "added": 0, "skipped": 0, "error": "Download options are not available."}
        url = choice.get("url") or ""
        media = choice.get("media", "video")
        quality = choice.get("quality") or None
        container = choice.get("container") or None
        action = choice.get("duplicate", "download")
        audio_formats = raw.get("audio_formats") if media == "audio" else None
        added = skipped = 0
        try:
            if raw.get("is_playlist"):
                entries = raw.get("entries") or []
                info = raw.get("info") or {}
                playlist_title = info.get("title") or "Playlist"
                folder = self._override_folder(choice, playlist_title) or src.folder_for(
                    url, media, raw.get("website"), playlist_title=playlist_title)
                group_id = self.manager.new_group_id()
                for pos in sorted(set(int(i) for i in choice.get("indexes") or [])):
                    if not (0 <= pos < len(entries)):
                        continue
                    entry = entries[pos]
                    entry_url = resolve_entry_url(entry)
                    if not entry_url:
                        skipped += 1
                        continue
                    if action != "anyway" and (self.manager.is_already_queued(entry_url)):
                        skipped += 1
                        continue
                    outtmpl = resolve_outtmpl_for_entry(src.outtmpl(), pos + 1)
                    built = src.build(entry_url, media=media, quality=quality, container=container,
                                      folder=folder, outtmpl=outtmpl, website=raw.get("website"),
                                      audio_formats=audio_formats, noplaylist=True)
                    self.manager.set_retry_policy(built["retry_policy"])
                    self.manager.enqueue(
                        entry_url, built["options"], title=entry.get("title"), folder=built["folder"],
                        group_id=group_id, group_title=playlist_title, website=built["website"],
                        retry_policy=built["retry_policy"], download_settings=built["download_settings"],
                        video_id=entry.get("id"))
                    from application.analyze_service import best_thumbnail
                    self._remember_thumb(entry_url, entry.get("id"), best_thumbnail(entry) or best_thumbnail(info))
                    added += 1
                return {"ok": added > 0, "added": added, "skipped": skipped,
                        "error": "" if added else "Nothing new to add."}
            # single video
            if action == "skip":
                return {"ok": False, "added": 0, "skipped": 1, "error": ""}
            title = (raw.get("info") or {}).get("title") or ""
            folder = self._override_folder(choice) or src.folder_for(url, media, raw.get("website"))
            base = src.outtmpl()
            if action == "overwrite":
                outtmpl, reserved = base, self.manager.reserve_exact_title(folder, title)
            elif action == "anyway" and "%(title)s" not in base:
                outtmpl, reserved = self.manager.reserve_unique_output_template(folder, base)
            else:
                outtmpl, reserved = self.manager.reserve_unique_title(
                    folder, base, title, src.avoid_overwrite() or action == "anyway")
            built = src.build(url, media=media, quality=quality, container=container, folder=folder,
                              outtmpl=outtmpl, website=raw.get("website"), audio_formats=audio_formats,
                              selector=choice.get("selector"))
            if action == "overwrite":
                built["options"]["overwrites"] = True
                built["options"]["continuedl"] = False
            self.manager.set_retry_policy(built["retry_policy"])
            self.manager.enqueue(
                url, built["options"], title=title or None, folder=built["folder"], website=built["website"],
                reserved_folder=built["folder"], reserved_title=reserved, retry_policy=built["retry_policy"],
                download_settings=built["download_settings"], video_id=raw.get("video_id") or None)
            from application.analyze_service import best_thumbnail
            self._remember_thumb(url, raw.get("video_id") or None, best_thumbnail(raw.get("info") or {}))
            return {"ok": True, "added": 1, "skipped": 0, "error": ""}
        except Exception as exc:  # noqa: BLE001
            return {"ok": added > 0, "added": added, "skipped": skipped, "error": str(exc) or exc.__class__.__name__}
