"""Python <-> QML bridge for the "paste links -> analyse each -> pick -> queue" flow.

Every link becomes its own *job* (a row of ``jobs``) that analyses itself in the background (three at a time).
A bad link only fails its own row. Per-download defaults (Save as, quality, container, Save to) apply to new
jobs and to the jobs' queueing, without touching the global settings.
"""
import re
import threading
from typing import Any, Dict, List, Optional

from PySide6.QtCore import (Property, QAbstractListModel, QByteArray, QModelIndex, QObject, QTimer, QUrl, Qt, Signal,
                            Slot)

from application import analyze_service as az

ROLE_NAMES = ["jobId", "url", "label", "state", "error", "title", "uploader", "site", "thumbnail", "duration",
              "isPlaylist", "playlistCount", "selectedCount", "qualities", "containers", "hasVideo", "media",
              "quality", "container", "duplicate", "duplicateText", "canOverwrite", "entries", "isSearch"]
URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
MAX_PARALLEL = 3


def split_input(text: str) -> List[Dict[str, str]]:
    """Pull every link out of pasted text (any separators); leftover words on a line become a search."""
    found: List[Dict[str, str]] = []
    seen = set()
    for line in (text or "").splitlines():
        urls = [u.rstrip(".,;)") for u in URL_RE.findall(line)]
        rest = URL_RE.sub(" ", line).strip(" \t,;")
        for u in urls:
            if u not in seen:
                seen.add(u)
                found.append({"kind": "url", "value": u})
        if rest and not urls:
            if rest.lower().startswith(("http", "www.")) or re.fullmatch(r"[\w.-]+\.[a-z]{2,}(/\S*)?", rest, re.I):
                url = rest if rest.lower().startswith("http") else "https://" + rest
                if url not in seen:
                    seen.add(url)
                    found.append({"kind": "url", "value": url})
            elif rest not in seen:
                seen.add(rest)
                found.append({"kind": "search", "value": rest})
    return found


class JobModel(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: List[Dict[str, Any]] = []
        self._roles = {Qt.UserRole + 1 + i: n for i, n in enumerate(ROLE_NAMES)}
        self._index = {n: i for i, n in enumerate(ROLE_NAMES)}

    def roleNames(self):  # noqa: N802
        return {k: QByteArray(v.encode()) for k, v in self._roles.items()}

    def rowCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self.rows)):
            return None
        name = self._roles.get(role)
        return self.rows[index.row()].get(name) if name else None

    def position(self, job_id: str) -> int:
        return next((i for i, r in enumerate(self.rows) if r["jobId"] == job_id), -1)

    def append(self, row: Dict[str, Any]) -> None:
        self.beginInsertRows(QModelIndex(), len(self.rows), len(self.rows))
        self.rows.append(row)
        self.endInsertRows()

    def update(self, job_id: str, **values) -> None:
        i = self.position(job_id)
        if i >= 0:
            self.rows[i].update(values)
            self.dataChanged.emit(self.index(i), self.index(i))

    def remove(self, job_id: str) -> None:
        i = self.position(job_id)
        if i >= 0:
            self.beginRemoveRows(QModelIndex(), i, i)
            del self.rows[i]
            self.endRemoveRows()

    def clear(self) -> None:
        self.beginResetModel()
        self.rows = []
        self.endResetModel()


def _blank(job_id: str, url: str, label: str, media: str, is_search: bool) -> Dict[str, Any]:
    row = {n: "" for n in ROLE_NAMES}
    row.update(jobId=job_id, url=url, label=label, state="analyzing", media=media, quality="Best", container="Auto",
               isPlaylist=False, playlistCount=0, selectedCount=0, qualities=[], containers=[], hasVideo=True,
               duplicate=False, canOverwrite=False, entries=[], isSearch=is_search)
    return row


class AnalyzeBridge(QObject):
    changed = Signal()
    message = Signal(str)
    added = Signal(int)                       # number of items queued
    _done = Signal(str, dict)                 # worker thread -> GUI thread (job id, raw result)

    def __init__(self, analyzer: Optional[az.AnalyzeService] = None, queue_service=None, parent=None):
        super().__init__(parent)
        self._analyzer, self._queue = analyzer, queue_service
        self._jobs = JobModel(self)
        self._raw: Dict[str, Dict[str, Any]] = {}
        self._seq = 0
        self._gate = threading.Semaphore(MAX_PARALLEL)
        # per-download defaults for the links on this page (never written to the global settings)
        self._media, self._quality, self._container, self._folder = "video", "Best", "Auto", ""
        self._done.connect(self._on_done, Qt.QueuedConnection)

    # ---- model + counters -----------------------------------------------------------------------------
    @Property(QObject, constant=True)
    def jobs(self): return self._jobs

    def _count(self, state: str) -> int:
        return sum(1 for r in self._jobs.rows if r["state"] == state)

    @Property(int, notify=changed)
    def count(self) -> int: return len(self._jobs.rows)

    @Property(int, notify=changed)
    def analyzingCount(self) -> int: return self._count("analyzing")  # noqa: N802

    @Property(int, notify=changed)
    def readyCount(self) -> int: return self._count("ready")  # noqa: N802

    @Property(bool, notify=changed)
    def busy(self) -> bool: return self._count("analyzing") > 0

    # ---- per-download defaults ------------------------------------------------------------------------
    @Property(str, notify=changed)
    def defaultMedia(self) -> str: return self._media  # noqa: N802

    @Property(str, notify=changed)
    def defaultQuality(self) -> str: return self._quality  # noqa: N802

    @Property(str, notify=changed)
    def defaultContainer(self) -> str: return self._container  # noqa: N802

    @Property(str, notify=changed)
    def saveFolder(self) -> str: return self._folder  # noqa: N802

    @Slot(str)
    def setDefaultMedia(self, media: str) -> None:  # noqa: N802
        if media in ("video", "audio"):
            self._media = media
            self.changed.emit()

    @Slot(str)
    def setDefaultQuality(self, quality: str) -> None:  # noqa: N802
        self._quality = quality or "Best"
        self.changed.emit()

    @Slot(str)
    def setDefaultContainer(self, container: str) -> None:  # noqa: N802
        self._container = container or "Auto"
        self.changed.emit()

    @Slot(str)
    def setSaveFolderUrl(self, url: str) -> None:  # noqa: N802
        """Native folder dialog result (file:// URL or plain path); "" resets to the global default folder."""
        path = QUrl(url).toLocalFile() if url.startswith("file:") else url
        self._folder = path or ""
        self.changed.emit()

    @Property(str, notify=changed)
    def saveFolderLabel(self) -> str:  # noqa: N802
        if self._folder:
            return self._folder
        src = getattr(self._queue, "options_source", None)
        base = getattr(src, "base_folder", None)
        return str(base) if base else "Default download folder"

    # ---- adding links ---------------------------------------------------------------------------------
    @Slot(str, result=int)
    def addLinks(self, text: str) -> int:  # noqa: N802
        """Start analysing every link in ``text``. Returns how many new links were started."""
        if self._analyzer is None:
            self.message.emit("The download engine isn't connected in this preview.")
            return 0
        items = split_input(text)
        if not items:
            return 0
        known = {r["url"] for r in self._jobs.rows}
        started = dupes = 0
        for item in items:
            value = item["value"]
            is_search = item["kind"] == "search"
            target = f"ytsearch10:{value}" if is_search else value
            if target in known:
                dupes += 1
                continue
            known.add(target)
            self._start(target, f"Search: {value}" if is_search else value, is_search)
            started += 1
        if dupes and not started:
            self.message.emit("Already in the list.")
        elif dupes:
            self.message.emit(f"{dupes} link{'s' if dupes != 1 else ''} already in the list.")
        return started

    @Slot(str)
    def analyze(self, url: str) -> None:
        self.addLinks(url)

    def _start(self, target: str, label: str, is_search: bool) -> None:
        self._seq += 1
        job_id = f"j{self._seq}"
        self._jobs.append(_blank(job_id, target, label, self._media, is_search))
        self.changed.emit()
        analyzer = self._analyzer

        def work():
            with self._gate:
                try:
                    raw = analyzer.analyze(target)
                except Exception as exc:  # noqa: BLE001
                    raw = {"valid": False, "error": str(exc) or exc.__class__.__name__}
            self._done.emit(job_id, raw)
        threading.Thread(target=work, daemon=True).start()

    @Slot(str, dict)
    def _on_done(self, job_id: str, raw: dict) -> None:
        if self._jobs.position(job_id) < 0:
            return                                          # dismissed while analysing
        ids, urls = self._known_history()
        summary = az.summarize(raw, ids, urls)
        if not summary.get("valid"):
            self._jobs.update(job_id, state="error", error=summary.get("error") or "This link could not be analysed.")
            self.changed.emit()
            return
        self._raw[job_id] = raw
        has_video = bool(summary.get("hasVideo"))
        media = self._media if (self._media == "audio" or has_video) else "audio"
        avail = {q["value"] for q in summary["qualities"]}
        quality = self._quality if self._quality in avail else "Best"
        self._jobs.update(
            job_id, state="ready", error="", title=summary["title"], uploader=summary["uploader"],
            site=summary["site"], thumbnail=summary["thumbnail"], duration=summary["duration"],
            isPlaylist=summary["isPlaylist"], playlistCount=summary["playlistCount"],
            qualities=summary["qualities"], hasVideo=has_video, media=media, quality=quality,
            entries=summary["entries"], selectedCount=sum(1 for e in summary["entries"] if e["checked"]))
        self._apply_container(job_id, self._container)
        self._refresh_dup(job_id)
        if summary["thumbnail"] and getattr(self._queue, "thumbs", None) is not None:
            self._queue.thumbs.register(raw.get("url") or self._row(job_id)["url"], summary.get("videoId") or None,
                                        summary["thumbnail"])
        self.changed.emit()

    def _known_history(self):
        if self._queue is None:
            return (), ()
        from core.utils import normalize_url
        entries = [e for e in self._queue.history_lookup() if e.get("status") == "Completed"]
        return ([e.get("video_id") for e in entries], [normalize_url(e.get("url", "")) for e in entries])

    # ---- per-job choices ------------------------------------------------------------------------------
    def _row(self, job_id: str) -> Dict[str, Any]:
        i = self._jobs.position(job_id)
        return self._jobs.rows[i] if i >= 0 else {}

    def _apply_container(self, job_id: str, wanted: str) -> None:
        row, raw = self._row(job_id), self._raw.get(job_id)
        if not row or not raw:
            return
        options = az.containers_for(raw, row["quality"])
        avail = {c["value"] for c in options if c["available"]}
        self._jobs.update(job_id, containers=options, container=wanted if wanted in avail else "Auto")

    @Slot(str, str)
    def setMedia(self, job_id: str, media: str) -> None:  # noqa: N802
        if media in ("video", "audio") and self._row(job_id):
            self._jobs.update(job_id, media=media)
            self._refresh_dup(job_id)
            self.changed.emit()

    @Slot(str, str)
    def setQuality(self, job_id: str, quality: str) -> None:  # noqa: N802
        if self._row(job_id):
            self._jobs.update(job_id, quality=quality or "Best")
            self._apply_container(job_id, self._row(job_id)["container"])
            self.changed.emit()

    @Slot(str, str)
    def setContainer(self, job_id: str, container: str) -> None:  # noqa: N802
        if self._row(job_id):
            self._jobs.update(job_id, container=container or "Auto")
            self.changed.emit()

    def _set_entries(self, job_id: str, entries: List[Dict[str, Any]]) -> None:
        self._jobs.update(job_id, entries=entries, selectedCount=sum(1 for e in entries if e["checked"]))
        self.changed.emit()

    @Slot(str, int)
    def toggleEntry(self, job_id: str, pos: int) -> None:  # noqa: N802
        row = self._row(job_id)
        if row and 0 <= pos < len(row["entries"]):
            entries = [dict(e) for e in row["entries"]]
            entries[pos]["checked"] = not entries[pos]["checked"] and not entries[pos]["failed"]
            self._set_entries(job_id, entries)

    @Slot(str, bool)
    def selectAll(self, job_id: str, value: bool) -> None:  # noqa: N802
        row = self._row(job_id)
        if row:
            self._set_entries(job_id, [dict(e, checked=bool(value) and not e["failed"]) for e in row["entries"]])

    @Slot(str, str, int, int)
    def selectRange(self, job_id: str, mode: str, start: int, end: int) -> None:  # noqa: N802
        """mode: range (1-based inclusive start..end) | invert | new (not yet downloaded)."""
        row = self._row(job_id)
        if not row:
            return
        out = []
        for e in row["entries"]:
            n = e["index"] + 1
            if mode == "range":
                checked = start <= n <= end
            elif mode == "invert":
                checked = not e["checked"]
            else:
                checked = not e["downloaded"]
            out.append(dict(e, checked=checked and not e["failed"]))
        self._set_entries(job_id, out)

    # ---- duplicate check + queueing -------------------------------------------------------------------
    def _choice(self, job_id: str, duplicate: str = "download") -> Dict[str, Any]:
        row = self._row(job_id)
        video = row["media"] == "video"
        return {"url": row["url"], "media": row["media"], "quality": row["quality"] if video else None,
                "container": row["container"] if video else None, "duplicate": duplicate,
                "indexes": [e["index"] for e in row["entries"] if e["checked"]], "folder": self._folder}

    def _refresh_dup(self, job_id: str) -> None:
        raw = self._raw.get(job_id)
        if self._queue is not None and raw and raw.get("valid") and not raw.get("is_playlist"):
            dup = self._queue.check_duplicate(raw, self._choice(job_id))
        else:
            dup = {"duplicate": False, "reasons": [], "canOverwrite": False}
        self._jobs.update(job_id, duplicate=bool(dup.get("duplicate")), canOverwrite=bool(dup.get("canOverwrite")),
                          duplicateText="\n".join(dup.get("reasons", [])))

    @Slot(str)
    def refreshDuplicate(self, job_id: str) -> None:  # noqa: N802
        self._refresh_dup(job_id)
        self.changed.emit()

    @Slot(str, str, result=bool)
    def confirm(self, job_id: str, duplicate: str = "download") -> bool:
        """Queue one link's choice. ``duplicate``: download | skip | anyway | overwrite."""
        row, raw = self._row(job_id), self._raw.get(job_id)
        if self._queue is None or not row or not raw:
            return False
        if row["isPlaylist"] and not any(e["checked"] for e in row["entries"]):
            self.message.emit("Select at least one item.")
            return False
        result = self._queue.add_analyzed(raw, self._choice(job_id, duplicate))
        if result["added"]:
            n = result["added"]
            self.message.emit("Added 1 item to the queue" if n == 1 else f"Added {n} items to the queue")
            self.added.emit(n)
            self.dismiss(job_id)
        elif result["error"]:
            self.message.emit(result["error"])
        elif duplicate == "skip":
            self.message.emit("Skipped")
            self.dismiss(job_id)
        return bool(result["added"])

    @Slot(result=int)
    def addAll(self) -> int:  # noqa: N802
        """Queue every ready link that isn't a duplicate (duplicates and empty playlists stay for a decision)."""
        total = kept = 0
        for row in [dict(r) for r in self._jobs.rows if r["state"] == "ready"]:
            if row["duplicate"] or (row["isPlaylist"] and not any(e["checked"] for e in row["entries"])):
                kept += 1
                continue
            result = self._queue.add_analyzed(self._raw[row["jobId"]], self._choice(row["jobId"])) if self._queue else {"added": 0}
            if result.get("added"):
                total += result["added"]
                self.dismiss(row["jobId"])
            else:
                kept += 1
        if total:
            self.added.emit(total)
        self.message.emit((f"Added {total} item{'s' if total != 1 else ''} to the queue" if total else "Nothing to add")
                          + (f"; {kept} need your attention" if kept and total else ""))
        return total

    @Slot(str)
    def dismiss(self, job_id: str) -> None:
        self._raw.pop(job_id, None)
        self._jobs.remove(job_id)
        self.changed.emit()

    @Slot(str)
    def retry(self, job_id: str) -> None:
        row = self._row(job_id)
        if row and row["state"] == "error":
            url, label, is_search = row["url"], row["label"], row["isSearch"]
            self.dismiss(job_id)
            self._start(url, label, is_search)

    @Slot()
    def clearAll(self) -> None:  # noqa: N802
        self._raw.clear()
        self._jobs.clear()
        self.changed.emit()

    @Slot()
    def reset(self) -> None:
        self.clearAll()
