"""Python <-> QML bridge for the Tools page: storage, export/import, folder check, subscriptions."""
import threading
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import Property, QObject, QTimer, QUrl, Qt, Signal, Slot

from application import tools_service as ts
from core import subscriptions as subs_core


def status_text(sub: dict, now=None) -> str:
    """One line: when it last ran, what is waiting, or what went wrong."""
    import time
    now = time.time() if now is None else now
    parts, last = [], float(sub.get("last_checked") or 0)
    if last <= 0:
        parts.append("Not checked yet")
    else:
        m = max(0, int((now - last) // 60))
        ago = "just now" if m < 1 else f"{m} min ago" if m < 60 else f"{m // 60} h ago" if m < 48 * 60 else f"{m // 1440} days ago"
        parts.append(f"Checked {ago}")
    if sub.get("pending"):
        parts.append(f"{len(sub['pending'])} new waiting")
    if sub.get("last_error"):
        parts.append(f"Last check failed: {sub['last_error']}")
    return " · ".join(parts)


class ToolsBridge(QObject):
    changed = Signal()
    message = Signal(str)
    _scanProgress = Signal(int, int, str)
    _scanDone = Signal(dict)
    _subDone = Signal(str, dict, list)
    linksRequested = Signal(str)

    def __init__(self, history_service=None, history_bridge=None, queue_service=None,
                 load_subs: Callable[[], list] = subs_core.load_subscriptions,
                 save_subs: Callable[[list], bool] = subs_core.save_subscriptions,
                 fetch=None, cookie_opts: Optional[Callable[[], dict]] = None, parent=None):
        super().__init__(parent)
        self._history, self._hbridge, self._queue = history_service, history_bridge, queue_service
        self._load_subs, self._save_subs, self._fetch = load_subs, save_subs, fetch
        self._cookie_opts = cookie_opts or (lambda: {})
        self._subs: List[dict] = list(load_subs() or [])
        self._storage: Dict[str, Any] = {"total": "", "files": 0, "missing": 0, "sites": [], "folders": [], "largest": []}
        self._scan = {"running": False, "checked": 0, "total": 0, "current": "", "failed": 0, "partial": 0,
                      "done": False, "files": []}
        self._abort = threading.Event()
        self._checking: set = set()
        self.dialogs = None
        self._sub_timer = QTimer(self)
        self._sub_timer.setInterval(10 * 60 * 1000)
        self._sub_timer.timeout.connect(self.checkDue)
        self._scanProgress.connect(self._on_progress, Qt.QueuedConnection)
        self._scanDone.connect(self._on_scan_done, Qt.QueuedConnection)
        self._subDone.connect(self._on_sub_done, Qt.QueuedConnection)

    def _entries(self) -> list:
        return self._history.entries if self._history else []

    # ---- storage ------------------------------------------------------------------------------------
    @Slot()
    def refreshStorage(self) -> None:  # noqa: N802
        self._storage = ts.storage_summary(self._entries())
        self.changed.emit()

    @Property("QVariantMap", notify=changed)
    def storage(self): return self._storage

    # ---- export / import --------------------------------------------------------------------------------
    @Slot(str)
    def exportHistory(self, url: str) -> None:  # noqa: N802
        path = QUrl(url).toLocalFile() or url
        if not path:
            return
        try:
            n = ts.export_history(self._entries(), path)
            self.message.emit(f"Exported {n} entries")
        except OSError as exc:
            self.message.emit(f"Export failed: {exc}")

    @Slot(str)
    def importHistory(self, url: str) -> None:  # noqa: N802
        path = QUrl(url).toLocalFile() or url
        if not path or self._history is None:
            return
        try:
            fresh, skipped = ts.import_history(path, self._entries())
        except (OSError, ValueError) as exc:
            self.message.emit(f"Import failed: {exc}")
            return
        for entry in fresh:
            self._history.entries.append(entry)
        if fresh:
            self._history.dirty = True
            if self._hbridge:
                self._hbridge._save_timer.start()
                self._hbridge.refresh()
        self.message.emit(f"Imported {len(fresh)} entries" + (f", skipped {skipped}" if skipped else ""))

    # ---- integrity check -------------------------------------------------------------------------------------
    @Property("QVariantMap", notify=changed)
    def scan(self): return self._scan

    @Slot(str)
    def startIntegrity(self, folder_url: str) -> None:  # noqa: N802
        folder = QUrl(folder_url).toLocalFile() or folder_url
        if not folder or self._scan["running"]:
            return
        self._abort.clear()
        self._scan = {"running": True, "checked": 0, "total": 0, "current": "", "failed": 0, "partial": 0,
                      "done": False, "files": []}
        self.changed.emit()

        def work():
            result = ts.run_integrity(folder, self._abort, lambda i, n, name: self._scanProgress.emit(i, n, name))
            self._scanDone.emit(result)
        threading.Thread(target=work, daemon=True).start()

    @Slot()
    def cancelIntegrity(self) -> None:  # noqa: N802
        self._abort.set()

    @Slot(int, int, str)
    def _on_progress(self, i: int, n: int, name: str) -> None:
        self._scan = {**self._scan, "checked": i, "total": n, "current": name}
        self.changed.emit()

    @Slot(dict)
    def _on_scan_done(self, result: dict) -> None:
        from core import library
        marked = library.apply_scan_to_history(self._entries(), result["scan"]) if self._history else 0
        if marked and self._history:
            self._history.dirty = True
            if self._hbridge:
                self._hbridge._save_timer.start()
        self._scan = {"running": False, "checked": result["checked"], "total": result["checked"], "current": "",
                      "failed": result["failed"], "partial": result["partial"], "done": True,
                      "files": result["failedFiles"]}
        self.message.emit("Check cancelled" if result["aborted"] else
                          (f"Check finished: {result['failed']} problem file(s)" if result["failed"] else "Check finished: no problems found"))
        self.changed.emit()

    # ---- subscriptions -------------------------------------------------------------------------------------------
    @Property("QVariantList", notify=changed)
    def subscriptions(self): return [{**ts.sub_row(s), "status": status_text(s)} for s in self._subs]

    def _persist(self) -> None:
        if not self._save_subs(self._subs):
            self.message.emit("Could not save subscriptions.")
        self.changed.emit()

    def _find(self, sub_id: str) -> Optional[int]:
        return next((i for i, s in enumerate(self._subs) if s["id"] == sub_id), None)

    @Slot(str, result=bool)
    def addSubscription(self, url: str) -> bool:  # noqa: N802
        from application.queue_service import looks_like_url
        url = (url or "").strip()
        if not looks_like_url(url):
            self.message.emit("That doesn't look like a channel or playlist link.")
            return False
        if any(s["url"] == url for s in self._subs):
            self.message.emit("You already follow this.")
            return False
        self._subs.append(subs_core.new_subscription(url))
        self._persist()
        self.message.emit("Subscription added")
        return True

    @Slot(str)
    def removeSubscription(self, sub_id: str) -> None:  # noqa: N802
        self._subs = [s for s in self._subs if s["id"] != sub_id]
        self._persist()

    @Slot(str)
    def toggleSubscription(self, sub_id: str) -> None:  # noqa: N802
        i = self._find(sub_id)
        if i is not None:
            self._subs[i] = {**self._subs[i], "enabled": not self._subs[i].get("enabled")}
            self._persist()

    @Slot(str)
    def checkSubscription(self, sub_id: str) -> None:  # noqa: N802
        i = self._find(sub_id)
        if i is None or sub_id in self._checking:
            return
        self._checking.add(sub_id)
        self._snap = getattr(self, "_snap", {})
        self._snap[sub_id] = dict(self._subs[i])
        sub, cookies, fetch = dict(self._subs[i]), self._cookie_opts(), self._fetch

        def work():
            updated, added = subs_core.check_subscription(sub, cookies, fetch)
            self._subDone.emit(sub_id, updated, added)
        threading.Thread(target=work, daemon=True).start()
        self.message.emit("Checking...")

    @Slot(str, dict, list)
    def _on_sub_done(self, sub_id: str, updated: dict, added: list) -> None:
        self._checking.discard(sub_id)
        i = self._find(sub_id)
        if i is None:
            return
        before = getattr(self, "_snap", {}).pop(sub_id, None) or {}
        now = self._subs[i]
        edited = any(now.get(k) != before.get(k) for k in ("enabled", "url", "mode", "interval_hours", "include", "exclude"))
        # keep what the user changed while the check was running, otherwise take the check's result as is
        self._subs[i] = (subs_core.merge_user_edits([updated], [now]) or [updated])[0] if edited else updated
        self._persist()
        if added and self._subs[i].get("mode") == "queue" and self._queue is not None:
            self.queuePending(sub_id)
            return
        if updated.get("last_error"):
            self.message.emit(f"Check failed: {updated['last_error']}")
        else:
            self.message.emit(f"{len(added)} new item(s)" if added else "Nothing new")

    # ---- timer + editing ---------------------------------------------------------------------------
    def startTimer(self) -> None:  # noqa: N802
        """Check due subscriptions every 10 minutes, and once shortly after startup."""
        self._sub_timer.start()
        QTimer.singleShot(45_000, self.checkDue)

    @Slot()
    def checkDue(self) -> None:  # noqa: N802
        import time
        if self._checking:
            return
        for sub in self._subs:
            if subs_core.is_due(sub, time.time()):
                self.checkSubscription(sub["id"])
                return

    @Slot(str, str, "QVariant")
    def updateSubscription(self, sub_id: str, field: str, value) -> None:  # noqa: N802
        i = self._find(sub_id)
        if i is None or field not in ("name", "interval_hours", "mode", "include", "exclude", "min_minutes",
                                      "max_minutes", "backfill", "enabled", "url"):
            return
        if hasattr(value, "toVariant"):
            value = value.toVariant()
        merged = subs_core.normalize_subscription({**self._subs[i], field: value})
        if merged:
            self._subs[i] = merged
            self._persist()

    @Slot(str, result="QVariantMap")
    def subscriptionDetail(self, sub_id: str):  # noqa: N802
        i = self._find(sub_id)
        if i is None:
            return {}
        from application.tools_service import sub_row
        s = self._subs[i]
        return {**sub_row(s), "status": status_text(s), "interval": s.get("interval_hours", 6), "include": s.get("include", ""),
                "exclude": s.get("exclude", ""), "minMinutes": s.get("min_minutes", 0), "maxMinutes": s.get("max_minutes", 0),
                "backfill": s.get("backfill", 0), "pendingItems": list(s.get("pending") or [])}

    @Slot(str)
    def reviewPending(self, sub_id: str) -> None:  # noqa: N802
        """Put the waiting links in the Download page's link box to look over."""
        i = self._find(sub_id)
        if i is None or not self._subs[i].get("pending"):
            return
        urls = [p["url"] for p in self._subs[i]["pending"]]
        self._subs[i] = {**self._subs[i], "pending": []}
        self._persist()
        self.linksRequested.emit("\n".join(urls))

    @Slot(str)
    def queuePending(self, sub_id: str) -> None:  # noqa: N802
        i = self._find(sub_id)
        if i is None or self._queue is None:
            return
        sub = dict(self._subs[i])
        queued = 0
        keep = []
        for item in sub.get("pending") or []:
            if self._queue.add_url(item.get("url", ""), "video")["ok"]:
                queued += 1
            else:
                keep.append(item)
        sub["pending"] = keep
        self._subs[i] = sub
        self._persist()
        self.message.emit(f"Queued {queued} new item(s)" if queued else "Nothing could be queued")
