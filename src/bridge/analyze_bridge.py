"""Python <-> QML bridge for the "analyse a link, pick quality, add" flow."""
import threading
from typing import Any, Dict, List, Optional

from PySide6.QtCore import (Property, QAbstractListModel, QByteArray, QModelIndex, QObject, Qt, Signal, Slot)

from application import analyze_service as az

ROLE_NAMES = ["index", "title", "duration", "downloaded", "failed", "checked"]


class EntryModel(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: List[Dict[str, Any]] = []
        self._roles = {Qt.UserRole + 1 + i: n for i, n in enumerate(ROLE_NAMES)}

    def roleNames(self):  # noqa: N802
        return {k: QByteArray(v.encode()) for k, v in self._roles.items()}

    def rowCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return None
        name = self._roles.get(role)
        return self._rows[index.row()].get(name) if name else None

    def reset(self, rows):
        self.beginResetModel()
        self._rows = [dict(r) for r in rows]
        self.endResetModel()

    def toggle(self, row: int) -> None:
        if 0 <= row < len(self._rows):
            self._rows[row]["checked"] = not self._rows[row]["checked"]
            self.dataChanged.emit(self.index(row), self.index(row))

    def set_all(self, value: bool) -> None:
        for r in self._rows:
            r["checked"] = value and not r["failed"]
        if self._rows:
            self.dataChanged.emit(self.index(0), self.index(len(self._rows) - 1))

    def checked_indexes(self) -> List[int]:
        return [r["index"] for r in self._rows if r["checked"]]


class AnalyzeBridge(QObject):
    changed = Signal()
    message = Signal(str)
    added = Signal(int)                       # number of items queued
    _done = Signal(str, dict)                 # worker thread -> GUI thread

    def __init__(self, analyzer: Optional[az.AnalyzeService] = None, queue_service=None, parent=None):
        super().__init__(parent)
        self._analyzer, self._queue = analyzer, queue_service
        self._entries = EntryModel(self)
        self._raw: Dict[str, Any] = {}
        self._sum: Dict[str, Any] = {}
        self._url = ""
        self._busy = False
        self._media = "video"
        self._quality = "Best"
        self._container = "Auto"
        self._dup: Dict[str, Any] = {"duplicate": False, "reasons": [], "canOverwrite": False}
        self._done.connect(self._on_done, Qt.QueuedConnection)

    # ---- properties ------------------------------------------------------------------------------
    def _g(self, key, default=""):
        return self._sum.get(key, default)

    @Property(bool, notify=changed)
    def busy(self) -> bool: return self._busy

    @Property(bool, notify=changed)
    def ready(self) -> bool: return bool(self._sum.get("valid"))

    @Property(str, notify=changed)
    def error(self) -> str: return "" if self._sum.get("valid", True) else self._g("error")

    @Property(str, notify=changed)
    def title(self) -> str: return self._g("title")

    @Property(str, notify=changed)
    def uploader(self) -> str: return self._g("uploader")

    @Property(str, notify=changed)
    def thumbnail(self) -> str: return self._g("thumbnail")

    @Property(str, notify=changed)
    def duration(self) -> str: return self._g("duration")

    @Property(str, notify=changed)
    def site(self) -> str: return self._g("site")

    @Property(bool, notify=changed)
    def isPlaylist(self) -> bool: return bool(self._g("isPlaylist", False))  # noqa: N802

    @Property(int, notify=changed)
    def playlistCount(self) -> int: return int(self._g("playlistCount", 0))  # noqa: N802

    @Property(int, notify=changed)
    def selectedCount(self) -> int: return len(self._entries.checked_indexes())  # noqa: N802

    @Property("QVariantList", notify=changed)
    def qualities(self): return self._g("qualities", [])

    @Property("QVariantList", notify=changed)
    def containers(self):
        return az.containers_for(self._raw, self._quality) if self._raw.get("valid") else []

    @Property(bool, notify=changed)
    def hasVideo(self) -> bool: return bool(self._g("hasVideo", True))  # noqa: N802

    @Property(str, notify=changed)
    def media(self) -> str: return self._media

    @Property(str, notify=changed)
    def quality(self) -> str: return self._quality

    @Property(str, notify=changed)
    def container(self) -> str: return self._container

    @Property(QObject, constant=True)
    def entries(self): return self._entries

    @Property(bool, notify=changed)
    def duplicate(self) -> bool: return bool(self._dup.get("duplicate"))

    @Property(str, notify=changed)
    def duplicateText(self) -> str: return "\n".join(self._dup.get("reasons", []))  # noqa: N802

    @Property(bool, notify=changed)
    def canOverwrite(self) -> bool: return bool(self._dup.get("canOverwrite"))  # noqa: N802

    # ---- choices -----------------------------------------------------------------------------------
    @Slot(str)
    def setMedia(self, media: str) -> None:  # noqa: N802
        if media in ("video", "audio") and media != self._media:
            self._media = media
            self._refresh_dup()
            self.changed.emit()

    @Slot(str)
    def setQuality(self, quality: str) -> None:  # noqa: N802
        self._quality = quality or "Best"
        avail = {c["value"] for c in az.containers_for(self._raw, self._quality) if c["available"]} if self._raw else set()
        if avail and self._container not in avail:
            self._container = "Auto"
        self.changed.emit()

    @Slot(str)
    def setContainer(self, container: str) -> None:  # noqa: N802
        self._container = container or "Auto"
        self.changed.emit()

    @Slot(int)
    def toggleEntry(self, row: int) -> None:  # noqa: N802
        self._entries.toggle(row)
        self.changed.emit()

    @Slot(bool)
    def selectAll(self, value: bool) -> None:  # noqa: N802
        self._entries.set_all(value)
        self.changed.emit()

    # ---- analyse -------------------------------------------------------------------------------------
    @Slot(str)
    def analyze(self, url: str) -> None:
        url = (url or "").strip()
        if self._analyzer is None:
            self.message.emit("The download engine isn't connected in this preview.")
            return
        from application.queue_service import looks_like_url
        if not looks_like_url(url):
            self.message.emit("That doesn't look like a web link.")
            return
        self._url, self._busy, self._sum, self._raw = url, True, {}, {}
        self._entries.reset([])
        self.changed.emit()
        analyzer = self._analyzer

        def work():
            self._done.emit(url, analyzer.analyze(url))
        threading.Thread(target=work, daemon=True).start()

    @Slot(str, dict)
    def _on_done(self, url: str, raw: dict) -> None:
        if url != self._url:
            return                                      # a newer request replaced this one
        self._busy = False
        ids, urls = self._known_history()
        self._raw = raw
        self._sum = az.summarize(raw, ids, urls)
        self._entries.reset(self._sum.get("entries", []))
        if self._sum.get("valid"):
            self._media = "video" if self._sum.get("hasVideo") else "audio"
            self._quality, self._container = "Best", "Auto"
            self._refresh_dup()
        self.changed.emit()

    def _known_history(self):
        if self._queue is None:
            return (), ()
        from core.utils import normalize_url
        entries = [e for e in self._queue.history_lookup() if e.get("status") == "Completed"]
        return ([e.get("video_id") for e in entries], [normalize_url(e.get("url", "")) for e in entries])

    def _choice(self, duplicate: str = "download") -> Dict[str, Any]:
        return {"url": self._url, "media": self._media, "quality": self._quality if self._media == "video" else None,
                "container": self._container if self._media == "video" else None,
                "duplicate": duplicate, "indexes": self._entries.checked_indexes()}

    def _refresh_dup(self) -> None:
        if self._queue is not None and self._raw.get("valid"):
            self._dup = self._queue.check_duplicate(self._raw, self._choice())
        else:
            self._dup = {"duplicate": False, "reasons": [], "canOverwrite": False}

    @Slot()
    def refreshDuplicate(self) -> None:  # noqa: N802
        self._refresh_dup()
        self.changed.emit()

    @Slot(str, result=bool)
    def confirm(self, duplicate: str = "download") -> bool:
        """Queue the choice. ``duplicate``: download | skip | anyway | overwrite."""
        if self._queue is None or not self._raw.get("valid"):
            return False
        if self.isPlaylist and not self._entries.checked_indexes():
            self.message.emit("Select at least one item.")
            return False
        result = self._queue.add_analyzed(self._raw, self._choice(duplicate))
        if result["added"]:
            n = result["added"]
            self.message.emit("Added 1 item to the queue" if n == 1 else f"Added {n} items to the queue")
            self.added.emit(n)
            self.reset()
        elif result["error"]:
            self.message.emit(result["error"])
        elif duplicate == "skip":
            self.message.emit("Skipped")
            self.reset()
        return bool(result["added"])

    @Slot()
    def reset(self) -> None:
        self._raw, self._sum, self._url, self._busy = {}, {}, "", False
        self._dup = {"duplicate": False, "reasons": [], "canOverwrite": False}
        self._entries.reset([])
        self.changed.emit()
