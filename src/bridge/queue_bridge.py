"""Python <-> QML bridge for the download queue: a list model plus a controller object."""
from typing import Any, Dict, List, Optional

from PySide6.QtCore import (Property, QAbstractListModel, QByteArray, QModelIndex, QObject,
                            QSortFilterProxyModel, Qt, Signal, Slot)

from application.queue_service import QueueService

ROLE_NAMES = ["itemId", "title", "subtitle", "status", "filter", "progress", "speedText", "etaText", "url", "site", "error"]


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
        self.setSourceModel(source)
        self.setFilterRole(Qt.UserRole + 1 + ROLE_NAMES.index("filter"))
        self.countChanged = None

    @Property(str, notify=filterKeyChanged)
    def filterKey(self) -> str:  # noqa: N802
        return self._key

    @filterKey.setter
    def filterKey(self, key: str) -> None:  # noqa: N802
        key = key if key in ("all", "active", "done", "failed") else "all"
        if key != self._key:
            self._key = key
            self.setFilterFixedString("" if key == "all" else key)
            self.filterKeyChanged.emit()

    @Property(int, notify=filterKeyChanged)
    def count(self) -> int:
        return self.rowCount()


class QueueBridge(QObject):
    """QML-facing controller. Safe to use without a manager (shows an empty queue)."""
    summaryChanged = Signal()
    message = Signal(str)                    # short text for a toast
    _itemChanged = Signal(str)               # internal: marshals manager events onto this thread
    _itemRemoved = Signal(str)
    _summary = Signal()

    def __init__(self, service: Optional[QueueService] = None, parent=None):
        super().__init__(parent)
        self._service = service
        self._model = QueueModel(self)
        self._proxy = QueueFilterModel(self._model, self)
        self._sum: Dict[str, Any] = {"active": 0, "queued": 0, "paused": 0, "done": 0, "failed": 0, "now": None}
        self._itemChanged.connect(self._on_item_changed, Qt.QueuedConnection)
        self._itemRemoved.connect(self._on_item_removed, Qt.QueuedConnection)
        self._summary.connect(self._refresh_summary, Qt.QueuedConnection)
        if service is not None:
            m = service.manager
            m.item_added.connect(self._itemChanged.emit)
            m.item_changed.connect(self._itemChanged.emit)
            m.item_removed.connect(self._itemRemoved.emit)
            m.summary_changed.connect(self._summary.emit)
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

    @Slot(str)
    def remove(self, item_id: str) -> None:
        if self._service: self._report(self._service.remove(item_id))

    @Slot()
    def toggleNow(self) -> None:  # noqa: N802
        if self._service and self.nowId:
            self._report(self._service.toggle(self.nowId))

    @Slot()
    def pauseAll(self) -> None:  # noqa: N802
        if self._service: self._report(self._service.pause_all())

    @Slot()
    def resumeAll(self) -> None:  # noqa: N802
        if self._service: self._report(self._service.resume_all())

    @Slot(str)
    def setFilter(self, key: str) -> None:  # noqa: N802
        self._proxy.filterKey = key
