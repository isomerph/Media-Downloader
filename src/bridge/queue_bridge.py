"""Python <-> QML bridge for the download queue: a list model plus a controller object."""
import os
from typing import Any, Dict, List, Optional

from PySide6.QtCore import (Property, QAbstractListModel, QByteArray, QModelIndex, QObject,
                            QSortFilterProxyModel, Qt, Signal, Slot)

from application.queue_service import QueueService

ROLE_NAMES = ["itemId", "title", "subtitle", "status", "filter", "progress", "speedText", "etaText", "url", "site", "error", "thumb"]


class QueueModel(QAbstractListModel):
    """One row per queue item. Rows are plain dicts produced by the Qt-free service."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: List[Dict[str, Any]] = []
        self._roles = {Qt.UserRole + 1 + i: name for i, name in enumerate(ROLE_NAMES)}

    def roleNames(self):  # noqa: N802
        return {k: QByteArray(v.encode()) for k, v in self._roles.items()}

    def rowCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return None
        name = self._roles.get(role)
        return self._rows[index.row()].get(name) if name else None

    def index_of(self, item_id: str) -> int:
        for i, r in enumerate(self._rows):
            if r["itemId"] == item_id:
                return i
        return -1

    def upsert(self, row: Dict[str, Any]) -> None:
        i = self.index_of(row["itemId"])
        if i < 0:
            self.beginInsertRows(QModelIndex(), len(self._rows), len(self._rows))
            self._rows.append(row)
            self.endInsertRows()
        elif self._rows[i] != row:
            self._rows[i] = row
            self.dataChanged.emit(self.index(i), self.index(i))

    def remove(self, item_id: str) -> None:
        i = self.index_of(item_id)
        if i >= 0:
            self.beginRemoveRows(QModelIndex(), i, i)
            del self._rows[i]
            self.endRemoveRows()

    def reset(self, rows: List[Dict[str, Any]]) -> None:
        self.beginResetModel()
        self._rows = list(rows)
        self.endResetModel()


class QueueFilterModel(QSortFilterProxyModel):
    """Filters the model by the 'filter' role: all | active | done | failed."""
    filterKeyChanged = Signal()

    def __init__(self, source: QueueModel, parent=None):
        super().__init__(parent)
        self._key = "all"
        self._search = ""
        self.setSourceModel(source)
        self.setFilterRole(Qt.UserRole + 1 + ROLE_NAMES.index("filter"))
        self.countChanged = None

    def _refilter(self) -> None:
        if hasattr(self, "beginFilterChange"):       # Qt 6.10+; invalidateFilter() is deprecated there
            self.beginFilterChange()
            self.endFilterChange()
        else:
            self.invalidateFilter()

    def set_search(self, text: str) -> None:
        self._search = (text or "").strip().lower()
        self._refilter()

    def filterAcceptsRow(self, row, parent):  # noqa: N802
        src = self.sourceModel()
        idx = src.index(row, 0, parent)
        if self._key != "all" and src.data(idx, self.filterRole()) != self._key:
            return False
        if self._search:
            hay = " ".join(str(src.data(idx, Qt.UserRole + 1 + ROLE_NAMES.index(r)) or "")
                           for r in ("title", "site", "url", "subtitle")).lower()
            return self._search in hay
        return True

    @Property(str, notify=filterKeyChanged)
    def filterKey(self) -> str:  # noqa: N802
        return self._key

    @filterKey.setter
    def filterKey(self, key: str) -> None:  # noqa: N802
        key = key if key in ("all", "active", "done", "failed") else "all"
        if key != self._key:
            self._key = key
            self._refilter()
            self.filterKeyChanged.emit()

    @Property(int, notify=filterKeyChanged)
    def count(self) -> int:
        return self.rowCount()


class QueueBridge(QObject):
    """QML-facing controller. Safe to use without a manager (shows an empty queue)."""
    summaryChanged = Signal()
    message = Signal(str)                    # short text for a toast
    undoChanged = Signal()
    _itemChanged = Signal(str)               # internal: marshals manager events onto this thread
    _itemRemoved = Signal(str)
    _summary = Signal()
    _thumbReady = Signal()

    def __init__(self, service: Optional[QueueService] = None, parent=None):
        super().__init__(parent)
        self._service = service
        self.dialogs = None                       # DialogBridge, set by QmlApp
        self._model = QueueModel(self)
        self._proxy = QueueFilterModel(self._model, self)
        self._sum: Dict[str, Any] = {"active": 0, "queued": 0, "paused": 0, "done": 0, "failed": 0, "now": None}
        self._itemChanged.connect(self._on_item_changed, Qt.QueuedConnection)
        self._itemRemoved.connect(self._on_item_removed, Qt.QueuedConnection)
        self._summary.connect(self._refresh_summary, Qt.QueuedConnection)
        self._thumbReady.connect(self._reload_rows, Qt.QueuedConnection)
        if service is not None:
            store = getattr(service, "thumbs", None)
            if store is not None:
                store.on_ready = lambda _key: self._thumbReady.emit()
            m = service.manager
            m.item_added.connect(self._itemChanged.emit)
            m.item_changed.connect(self._itemChanged.emit)
            m.item_removed.connect(self._itemRemoved.emit)
            m.summary_changed.connect(self._summary.emit)
            if hasattr(m, "queue_reordered"):
                m.queue_reordered.connect(self._reorder)
            self._model.reset(service.rows())
            self._refresh_summary()

    # ---- model + status ------------------------------------------------------------------------
    @Property(QObject, constant=True)
    def model(self):
        return self._proxy

    def _now(self) -> Dict[str, Any]:
        return self._sum.get("now") or {}

    @Property(bool, notify=summaryChanged)
    def hasNow(self) -> bool:  # noqa: N802
        return bool(self._now())

    @Property(str, notify=summaryChanged)
    def nowId(self) -> str:  # noqa: N802
        return self._now().get("itemId", "")

    @Property(str, notify=summaryChanged)
    def nowTitle(self) -> str:  # noqa: N802
        return self._now().get("title", "")

    @Property(str, notify=summaryChanged)
    def nowSubtitle(self) -> str:  # noqa: N802
        n = self._now()
        return "  ·  ".join(b for b in (n.get("site", ""), n.get("speedText", ""), n.get("etaText", "")) if b)

    @Property(float, notify=summaryChanged)
    def nowProgress(self) -> float:  # noqa: N802
        return float(self._now().get("progress", 0.0))

    @Property(bool, notify=summaryChanged)
    def nowPaused(self) -> bool:  # noqa: N802
        return self._now().get("status") == "paused"

    @Property(float, notify=summaryChanged)
    def overallProgress(self) -> float:  # noqa: N802
        return float(self._sum.get("overall", 0.0))

    @Property(str, notify=summaryChanged)
    def totalSpeedText(self) -> str:  # noqa: N802
        return str(self._sum.get("speedText", ""))

    @Property(bool, notify=summaryChanged)
    def hasWork(self) -> bool:  # noqa: N802
        s = self._sum
        return bool(s.get("active") or s.get("queued") or s.get("paused") or s.get("failed"))

    @Property(int, notify=summaryChanged)
    def activeCount(self) -> int:  # noqa: N802
        return int(self._sum["active"])

    @Property(int, notify=summaryChanged)
    def queuedCount(self) -> int:  # noqa: N802
        return int(self._sum["queued"]) + int(self._sum["paused"])

    @Property(int, notify=summaryChanged)
    def doneCount(self) -> int:  # noqa: N802
        return int(self._sum["done"])

    @Property(int, notify=summaryChanged)
    def failedCount(self) -> int:  # noqa: N802
        return int(self._sum["failed"])

    # ---- internal event handlers (always on the GUI thread) -------------------------------------------
    @Slot()
    def _reorder(self) -> None:
        """Waiting items follow the manager's pending order (Move up / down / top / bottom)."""
        svc = self._service
        if svc is None:
            return
        pending = {i: n for n, i in enumerate(svc.manager.pending_ids)}
        rows = svc.rows()
        rows.sort(key=lambda r: (1, pending[r["itemId"]]) if r["itemId"] in pending else (0, 0))
        self._model.reset(rows)

    @Slot()
    def _reload_rows(self) -> None:
        if self._service:
            for row in self._service.rows():
                self._model.upsert(row)

    @Slot(str)
    def _on_item_changed(self, item_id: str) -> None:
        row = self._service.row(item_id) if self._service else None
        if row:
            self._model.upsert(row)
        self._refresh_summary()

    @Slot(str)
    def _on_item_removed(self, item_id: str) -> None:
        self._model.remove(item_id)
        self._refresh_summary()

    @Slot()
    def _refresh_summary(self) -> None:
        if self._service is None:
            return
        new = self._service.summary()
        if new != self._sum:
            self._sum = new
            self.summaryChanged.emit()

    # ---- actions from QML -----------------------------------------------------------------------------
    def _report(self, error: str) -> bool:
        if error:
            self.message.emit(error)
        return not error

    @Slot(str, str, result=bool)
    def addUrl(self, url: str, preset: str = "video") -> bool:  # noqa: N802
        if self._service is None:
            self.message.emit("The download engine isn't connected in this preview.")
            return False
        result = self._service.add_url(url, preset)
        self.message.emit("Added to the queue" if result["ok"] else result["error"])
        return bool(result["ok"])

    @Slot(str)
    def pause(self, item_id: str) -> None:
        if self._service: self._report(self._service.pause(item_id))

    @Slot(str)
    def resume(self, item_id: str) -> None:
        if self._service: self._report(self._service.resume(item_id))

    @Slot(str)
    def cancel(self, item_id: str) -> None:
        if self._service: self._report(self._service.cancel(item_id))

    @Slot(str)
    def retry(self, item_id: str) -> None:
        if self._service: self._report(self._service.retry(item_id))

    # ---- undo of removals ------------------------------------------------------------------------------
    _undo_text = ""

    def _offer_undo(self, count: int) -> None:
        if count > 0:
            self._undo_text = f"Removed {count} item{'s' if count != 1 else ''}."
            self.undoChanged.emit()
            if getattr(self, "_undo_timer", None) is None:
                from PySide6.QtCore import QTimer
                self._undo_timer = QTimer(self)
                self._undo_timer.setSingleShot(True)
                self._undo_timer.timeout.connect(self.dismissUndo)
            self._undo_timer.start(15000)

    @Property(str, notify=undoChanged)
    def undoText(self) -> str:  # noqa: N802
        return self._undo_text

    @Slot()
    def undo(self) -> None:
        if not self._service:
            return
        n = self._service.undo()
        self._undo_text = ""
        self.undoChanged.emit()
        self.message.emit(f"Undo: restored {n} item{'s' if n != 1 else ''} to the end of the queue." if n else "Nothing to restore.")

    @Slot()
    def dismissUndo(self) -> None:  # noqa: N802
        if self._undo_text:
            self._undo_text = ""
            self.undoChanged.emit()

    @Slot(str)
    def remove(self, item_id: str) -> None:
        if self._service:
            self._offer_undo(self._service.remove_with_undo([item_id]))

    @Slot()
    def toggleNow(self) -> None:  # noqa: N802
        if self._service and self.nowId:
            self._report(self._service.toggle(self.nowId))

    @Slot()
    def retryFailed(self) -> None:  # noqa: N802
        if self._service: self._report(self._service.retry_failed())

    @Slot()
    def pauseAll(self) -> None:  # noqa: N802
        if self._service: self._report(self._service.pause_all())

    @Slot()
    def resumeAll(self) -> None:  # noqa: N802
        if self._service: self._report(self._service.resume_all())

    @Slot(str)
    def setSearch(self, text: str) -> None:  # noqa: N802
        self._proxy.set_search(text)
        self.summaryChanged.emit()

    @Slot()
    def removeFailed(self) -> None:  # noqa: N802
        if self._service:
            n = self._service.remove_failed()
            self._offer_undo(n)
            if not n:
                self.message.emit("No failed downloads")

    @Slot()
    def clearCompleted(self) -> None:  # noqa: N802
        if self._service:
            n = self._service.clear_completed()
            self._offer_undo(n)
            if not n:
                self.message.emit("Nothing to clear")

    @Slot(str, str)
    def act(self, item_id: str, action: str) -> None:
        """Per-item actions from the card menu (pause/resume/retry/cancel/remove stay on their own slots)."""
        svc = self._service
        if svc is None:
            return
        item = svc.item(item_id) or {}
        if action in ("move_up", "move_down", "move_top", "move_bottom"):
            self._report(svc.move(item_id, action[5:].replace("up", "up")))
        elif action in ("priority_High", "priority_Normal", "priority_Low"):
            self._report(svc.set_priority(item_id, action.split("_", 1)[1]))
        elif action in ("open_file", "open_folder"):
            self._report(svc.open_path(item_id, action[5:]))
        elif action == "copy_path":
            self._copy(item.get("file_path") or "", "Path")
        elif action == "copy_url":
            self._copy(item.get("url") or "", "Link")
        elif action == "restart":
            has_file = item.get("status") == "Done" and item.get("file_path") and os.path.isfile(item["file_path"])
            if has_file and self.dialogs is not None:
                self.dialogs.confirm("Restart download", "Restarting will replace the existing downloaded file. Continue?",
                                     lambda: (svc.delete_file(item_id), self._report(svc.restart(item_id))),
                                     yes="Restart", destructive=True)
            else:
                self._report(svc.restart(item_id))
        elif action == "delete_file":
            if self.dialogs is not None and item.get("file_path"):
                self.dialogs.confirm("Delete downloaded file", f"Permanently delete '{item.get('title', 'this file')}' from disk?",
                                     lambda: self._report(svc.delete_file(item_id)), yes="Delete", destructive=True)
        elif action == "error_details":
            self._error_details(item)

    def _copy(self, text: str, what: str) -> None:
        if not text:
            self.message.emit(f"{what} not available yet")
            return
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.clipboard().setText(text)
        self.message.emit(f"{what} copied")

    def _error_details(self, item: Dict[str, Any]) -> None:
        if self.dialogs is None:
            return
        msg = item.get("error") or "Unknown error"
        title, hint = "Error details", ""
        try:
            from core.utils import categorize_error
            from core.error_display import translated_error_text
            t, hint = translated_error_text(categorize_error(msg))
            title = t or title
        except Exception:  # noqa: BLE001
            pass
        self.dialogs.info(title, (hint + "\n\n" if hint else "") + str(msg), "error")

    @Slot(str)
    def setFilter(self, key: str) -> None:  # noqa: N802
        self._proxy.filterKey = key
