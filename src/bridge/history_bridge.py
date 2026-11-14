"""Python <-> QML bridge for the download history / library."""
import os
import threading
from typing import Any, Dict, List, Optional

from PySide6.QtCore import (Property, QAbstractListModel, QByteArray, QModelIndex, QObject, QTimer,
                            QUrl, Qt, Signal, Slot)

from application.history_service import HistoryService, row_for

ROLE_NAMES = ["entryId", "title", "subtitle", "kind", "failed", "favorite", "watchLater", "tags",
              "filePath", "fileMissing", "thumb", "url"]


class HistoryModel(QAbstractListModel):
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

    def reset(self, rows: List[Dict[str, Any]]) -> None:
        # Update in place when only values changed (keeps the grid from flickering), else reset.
        if len(rows) == len(self._rows) and all(a["entryId"] == b["entryId"] for a, b in zip(rows, self._rows)):
            for i, (new, old) in enumerate(zip(rows, self._rows)):
                if new != old:
                    self._rows[i] = new
                    self.dataChanged.emit(self.index(i), self.index(i))
            return
        self.beginResetModel()
        self._rows = list(rows)
        self.endResetModel()


class HistoryBridge(QObject):
    changed = Signal()
    message = Signal(str)
    _thumbDone = Signal(str, str)           # entry id, path (worker thread -> GUI thread)
    _entryIn = Signal(dict)                 # manager event -> GUI thread

    _storeReady = Signal()

    def __init__(self, service: Optional[HistoryService] = None, thumb_dir=None, parent=None, thumbs=None):
        super().__init__(parent)
        self._service = service
        self._store = thumbs
        if thumbs is not None:
            self._storeReady.connect(self.refresh, Qt.QueuedConnection)
            prev = thumbs.on_ready
            thumbs.on_ready = lambda key: (prev(key) if prev else None, self._storeReady.emit())[0]
        self._thumb_dir = thumb_dir
        self._model = HistoryModel(self)
        self._query = ""
        self._filter = "all"
        self._thumbs: Dict[str, str] = {}
        self._thumb_pending = set()
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(500)
        self._save_timer.timeout.connect(self.flush)
        self._thumbDone.connect(self._on_thumb, Qt.QueuedConnection)
        self._entryIn.connect(self.add_entry, Qt.QueuedConnection)
        self.refresh()

    # ---- data -------------------------------------------------------------------------------------
    @Property(QObject, constant=True)
    def model(self):
        return self._model

    @Property(str, notify=changed)
    def filterKey(self) -> str:  # noqa: N802
        return self._filter

    @Property(int, notify=changed)
    def totalCount(self) -> int:  # noqa: N802
        return self._service.counts()["all"] if self._service else 0

    @Property(int, notify=changed)
    def favoriteCount(self) -> int:  # noqa: N802
        return self._service.counts()["favorites"] if self._service else 0

    @Property(int, notify=changed)
    def watchLaterCount(self) -> int:  # noqa: N802
        return self._service.counts()["watch_later"] if self._service else 0

    @Property(int, notify=changed)
    def shownCount(self) -> int:  # noqa: N802
        return self._model.rowCount()

    def _row(self, entry: dict) -> Dict[str, Any]:
        eid = str(entry.get("id") or "")
        thumb = self._thumbs.get(eid, "")
        if not thumb and self._store is not None:
            cached = self._store.local(entry.get("url") or "", entry.get("video_id"))
            if cached:
                thumb = QUrl.fromLocalFile(cached).toString()
        row = row_for(entry, thumb)
        if not thumb and row["filePath"] and not row["fileMissing"] and row["kind"] == "video":
            self._request_thumb(eid, row["filePath"])
        return row

    @Slot()
    def refresh(self) -> None:
        rows = [self._row(e) for e in self._service.query(self._query, self._filter)] if self._service else []
        self._model.reset(rows)
        self.changed.emit()

    @Slot(str)
    def setQuery(self, text: str) -> None:  # noqa: N802
        self._query = text or ""
        self.refresh()

    @Slot(str)
    def setFilter(self, key: str) -> None:  # noqa: N802
        self._filter = key if key in ("all", "video", "audio", "favorites", "watch_later", "failed") else "all"
        self.refresh()

    # ---- thumbnails (background, optional ffmpeg) -------------------------------------------------------
    def _request_thumb(self, entry_id: str, path: str) -> None:
        if entry_id in self._thumb_pending:
            return
        self._thumb_pending.add(entry_id)
        directory = self._thumb_dir

        def work():
            try:
                from core.library_thumbs import ensure_thumbnail
                result = ensure_thumbnail(path, directory)
                self._thumbDone.emit(entry_id, result.get("path") or "")
            except Exception:  # noqa: BLE001 - thumbnails are a nicety
                self._thumbDone.emit(entry_id, "")
        threading.Thread(target=work, daemon=True).start()

    @Slot(str, str)
    def _on_thumb(self, entry_id: str, path: str) -> None:
        if path:
            self._thumbs[entry_id] = QUrl.fromLocalFile(path).toString()
            self.refresh()

    def connect_manager(self, manager) -> None:
        """Record every finished / failed download the queue reports."""
        manager.history_entry.connect(self._entryIn.emit)

    # ---- new entries from the download queue ---------------------------------------------------------------
    @Slot(dict)
    def add_entry(self, partial: dict) -> None:
        if self._service is None:
            return
        self._service.add_entry(partial)
        self._save_timer.start()
        self.refresh()

    @Slot()
    def flush(self) -> None:
        if self._service is not None and self._service.dirty:
            if not self._service.save():
                self.message.emit("Could not save the download history.")

    # ---- actions -------------------------------------------------------------------------------------------
    def _mutate(self, fn, entry_id: str) -> None:
        if self._service is None:
            return
        fn(entry_id)
        self._save_timer.start()
        self.refresh()

    @Slot(str)
    def toggleFavorite(self, entry_id: str) -> None:  # noqa: N802
        self._mutate(self._service.toggle_favorite if self._service else None, entry_id)

    @Slot(str)
    def toggleWatchLater(self, entry_id: str) -> None:  # noqa: N802
        self._mutate(self._service.toggle_watch_later if self._service else None, entry_id)

    @Slot(str)
    def remove(self, entry_id: str) -> None:
        self._mutate(self._service.remove if self._service else None, entry_id)

    def _path_of(self, entry_id: str) -> str:
        e = self._service.get(entry_id) if self._service else None
        path = (e or {}).get("file_path") or ""
        if not path or not os.path.isfile(path):
            self.message.emit("The file is no longer at its saved location.")
            return ""
        return path

    @Slot(str)
    def play(self, entry_id: str) -> None:
        path = self._path_of(entry_id)
        if path:
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    @Slot(str)
    def showInFolder(self, entry_id: str) -> None:  # noqa: N802
        path = self._path_of(entry_id)
        if path:
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))

    @Slot(str)
    def copyPath(self, entry_id: str) -> None:  # noqa: N802
        e = self._service.get(entry_id) if self._service else None
        path = (e or {}).get("file_path") or ""
        if path:
            from PySide6.QtGui import QGuiApplication
            QGuiApplication.clipboard().setText(path)
            self.message.emit("Path copied")
