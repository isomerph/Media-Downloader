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
    undoChanged = Signal()
    linksRequested = Signal(str)            # urls to put in the link box
    _verified = Signal(list, list, int)     # ids, results, skipped (worker thread -> GUI)
    _verifyFailed = Signal(str)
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
        self._filters: Dict[str, Any] = {}
        self.dialogs = None
        self.queue_service = None
        self._undo: List[dict] = []
        self._undo_text = ""
        self._verifying = False
        self._verified.connect(self._on_verified, Qt.QueuedConnection)
        self._verifyFailed.connect(self._on_verify_failed, Qt.QueuedConnection)
        self._undo_timer = QTimer(self)
        self._undo_timer.setSingleShot(True)
        self._undo_timer.setInterval(15000)
        self._undo_timer.timeout.connect(self.dismissUndo)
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
        rows = [self._row(e) for e in self._service.query(self._query, self._filter, self._filters)] if self._service else []
        self._model.reset(rows)
        self.changed.emit()

    @Slot(str)
    def setQuery(self, text: str) -> None:  # noqa: N802
        self._query = text or ""
        self.refresh()

    @Property("QVariantMap", notify=changed)
    def filters(self):
        return dict(self._filters)

    @Property("QVariantList", notify=changed)
    def siteChoices(self):  # noqa: N802
        return [{"label": "All sites", "value": ""}] + [{"label": x, "value": x} for x in (self._service.sites() if self._service else [])]

    @Property("QVariantList", notify=changed)
    def tagChoices(self):  # noqa: N802
        return [{"label": "Any tag", "value": ""}] + [{"label": x, "value": x} for x in (self._service.tags() if self._service else [])]

    @Property(bool, notify=changed)
    def filtersActive(self):  # noqa: N802
        return bool(self._filters) or bool(self._query) or self._filter != "all"

    @Slot(str, str)
    def setFilterValue(self, name: str, value: str) -> None:  # noqa: N802
        if name not in ("status", "site", "kind", "days", "length", "tag"):
            return
        if value:
            self._filters[name] = value
        else:
            self._filters.pop(name, None)
        self.refresh()

    @Slot()
    def clearFilters(self) -> None:  # noqa: N802
        self._filters, self._query, self._filter = {}, "", "all"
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

    # ---- depth ---------------------------------------------------------------------------------------------
    def _save_soon(self) -> None:
        self._save_timer.start()
        self.refresh()

    @staticmethod
    def _local(path: str) -> str:
        return QUrl(path).toLocalFile() if path.startswith("file:") else path

    def _entry(self, entry_id: str) -> Optional[dict]:
        return self._service.get(entry_id) if self._service else None

    @Slot(str)
    def copyUrl(self, entry_id: str) -> None:  # noqa: N802
        e = self._entry(entry_id)
        if e and e.get("url"):
            from PySide6.QtGui import QGuiApplication
            QGuiApplication.clipboard().setText(e["url"])
            self.message.emit("Link copied")

    @Slot(str, result=str)
    def tagsOf(self, entry_id: str) -> str:  # noqa: N802
        from core import library
        e = self._entry(entry_id)
        return ", ".join(library.entry_tags(e)) if e else ""

    @Slot(str)
    def editTags(self, entry_id: str) -> None:  # noqa: N802
        if self.dialogs is None:
            return
        def done(text):
            self._service.set_tags(entry_id, text)
            self._save_soon()
        self.dialogs.prompt("Edit tags", "Tags, separated by commas", done, value=self.tagsOf(entry_id), ok="Save")

    # undo for clear / bulk removal
    @Property(bool, notify=undoChanged)
    def canUndo(self):  # noqa: N802
        return bool(self._undo)

    @Property(str, notify=undoChanged)
    def undoText(self):  # noqa: N802
        return self._undo_text

    def _offer_undo(self, removed: List[dict], text: str) -> None:
        if not removed:
            return
        self._undo, self._undo_text = list(removed), text
        self._undo_timer.start()
        self.undoChanged.emit()

    @Slot()
    def undo(self) -> None:
        if self._undo and self._service:
            n = self._service.restore(self._undo)
            self.message.emit(f"Restored {n} entries")
            self.dismissUndo()
            self._save_soon()

    @Slot()
    def dismissUndo(self) -> None:  # noqa: N802
        self._undo, self._undo_text = [], ""
        self._undo_timer.stop()
        self.undoChanged.emit()

    @Slot(str)
    def remove(self, entry_id: str) -> None:  # noqa: F811
        if self._service:
            removed = self._service.remove_many([entry_id])
            self._offer_undo(removed, "Removed from history")
            self._save_soon()

    @Slot()
    def clearHistory(self) -> None:  # noqa: N802
        if self.dialogs is None or not self._service or not self._service.entries:
            return
        def go():
            removed = self._service.clear()
            self._offer_undo(removed, f"History cleared ({len(removed)} entries)")
            self._save_soon()
        self.dialogs.confirm("Clear history", "Delete all download history?", go, yes="Clear", destructive=True)

    # export / import
    @Slot(str, str, bool)
    def exportTo(self, path: str, fmt: str, shown_only: bool) -> None:  # noqa: N802
        if not self._service:
            return
        try:
            entries = self._service.query(self._query, self._filter, self._filters) if shown_only else None
            n = self._service.export(self._local(path), fmt, entries)
            self.message.emit(f"Exported {n} entries")
        except Exception as exc:  # noqa: BLE001
            self._error("Export history", str(exc))

    @Slot(str)
    def importFrom(self, path: str) -> None:  # noqa: N802
        if not self._service:
            return
        try:
            r = self._service.import_file(self._local(path))
        except Exception as exc:  # noqa: BLE001
            return self._error("Import history", str(exc))
        self._save_soon()
        self.message.emit(f"Imported {r['added']} entries ({r['skipped']} skipped as duplicates)")

    def _error(self, title: str, text: str) -> None:
        if self.dialogs:
            self.dialogs.info(title, text, "error")
        else:
            self.message.emit(text)

    # verification
    @Slot()
    def verifyFiles(self) -> None:  # noqa: N802
        if not self._service or self.dialogs is None:
            return
        r = self._service.missing()
        if not r["checked"]:
            return self.dialogs.info("Verify files", "No completed downloads with a recorded file path to check.")
        miss = r["missing"]
        if not miss:
            return self.dialogs.info("Verify files", f"All {r['checked']} completed files are still on disk.")
        names = "\n".join("  \u2022 " + str(e.get("title", "Unknown")) for e in miss[:10])
        more = f"\n  \u2026 and {len(miss) - 10} more" if len(miss) > 10 else ""
        ids = [e.get("id") for e in miss]
        def cb(button, _v):
            if button == "Re-download missing":
                urls = [e["url"] for e in miss if e.get("url")]
                self._service.remove_many(ids)
                self._save_soon()
                if urls:
                    self.linksRequested.emit("\n".join(urls))
            elif button == "Remove missing entries":
                self._offer_undo(self._service.remove_many(ids), f"Removed {len(ids)} entries with missing files")
                self._save_soon()
        self.dialogs.ask("Verify files", f"{len(miss)} of {r['checked']} completed files are missing from disk:\n\n{names}{more}",
                         ["OK", "Remove missing entries", "Re-download missing"], cb, kind="warning")

    @Slot("QVariantList")
    def reverify(self, entry_ids) -> None:
        if not self._service or self.dialogs is None:
            return
        title = "Re-verify"
        ids = [str(i) for i in entry_ids]
        entries = [e for e in (self._entry(i) for i in ids) if e and e.get("status") == "Completed"]
        if not entries:
            return self.dialogs.info(title, "Choose completed downloads first.")
        runnable = [e for e in entries if e.get("file_path") and os.path.isfile(e["file_path"])]
        if not runnable:
            return self.dialogs.info(title, "None of the selected files could be found on disk.", "warning")
        if self._verifying:
            return self.dialogs.info(title, "A verification run is already in progress.")
        self._verifying = True
        run_ids, paths, skipped = [e["id"] for e in runnable], [e["file_path"] for e in runnable], len(entries) - len(runnable)
        def work():
            try:
                self._verified.emit(run_ids, self._service.verify_paths(paths), skipped)
            except Exception as exc:  # noqa: BLE001
                self._verifyFailed.emit(str(exc))
        threading.Thread(target=work, daemon=True).start()
        self.message.emit(f"Verifying {len(run_ids)} file(s)…")

    @Slot(list, list, int)
    def _on_verified(self, ids, results, skipped) -> None:
        self._verifying = False
        c = self._service.apply_verification(ids, results)
        self._save_soon()
        lines = [f"{c['passed']} passed, {c['failed']} failed, {c['unavailable']} could not run."]
        if c["changed"]:
            lines.append(f"{c['changed']} file(s) changed since their previous check.")
        if skipped:
            lines.append(f"{skipped} selected file(s) were missing from disk and skipped.")
        self.dialogs.info("Re-verify", "\n".join(lines), "warning" if c["failed"] or c["changed"] else "info")

    @Slot(str)
    def _on_verify_failed(self, message: str) -> None:
        self._verifying = False
        self._error("Re-verify", message)

    @Slot(str, result="QVariantList")
    def verificationRecords(self, entry_id: str):  # noqa: N802
        return self._service.verification_records(entry_id) if self._service else []

    @Slot(str)
    def showVerificationHistory(self, entry_id: str) -> None:  # noqa: N802
        recs = self.verificationRecords(entry_id)
        if not recs:
            return self.dialogs.info("Verification history", "No checks recorded")
        lines = []
        for r in recs:
            note = r["error"] + (" File contents changed since the previous check." if r["changed"] else "")
            lines.append(f"{r['checkedAt']}  {r['status']}  {r['sha']}  {note}".strip())
        e = self._entry(entry_id) or {}
        self.dialogs.info("Verification history", f"{e.get('title', '')}\n\n" + "\n".join(lines))

    @Slot(str, "QVariantList")
    def exportVerificationReport(self, path: str, ids) -> None:  # noqa: N802
        try:
            self._service.verification_report(self._local(path), {str(i) for i in ids} or None)
            self.message.emit("Verification report saved")
        except Exception as exc:  # noqa: BLE001
            self._error("Verification report", str(exc))

    # re-download actions
    @Slot(str, str)
    def entryAction(self, entry_id: str, action: str) -> None:  # noqa: N802
        e = self._entry(entry_id)
        if not e or not e.get("url"):
            return
        url = e["url"]
        if action == "redownload_current":
            self.linksRequested.emit(url)
            return
        settings = e.get("download_settings") or {}
        if action == "use_settings":
            panel = settings.get("panel") or settings
            if not panel:
                return self.dialogs.info("Previous settings", "This history entry does not contain saved settings.")
            self.linksRequested.emit(url)
            self.message.emit("Link added. Your previous settings are not applied automatically here yet.")
            return
        if action in ("clone", "redownload_previous"):
            opts = e.get("download_options")
            if not isinstance(opts, dict) or not opts or self.queue_service is None:
                return self.dialogs.info("Clone previous download", "This history entry does not contain saved download options.")
            opts = dict(opts)
            clip = opts.pop("clip_range", None)
            if clip:
                end = clip.get("end_time")
                span = {"start_time": clip.get("start_time", 0.0), "end_time": end if end is not None else float("inf")}
                opts["download_ranges"] = lambda info, ydl, _s=span: [dict(_s)]
            if action == "redownload_previous":
                opts["overwrites"], opts["continuedl"] = True, False
            mgr = self.queue_service.manager
            if mgr.is_already_queued(url):
                return self.message.emit("This link is already in the queue.")
            folder = e.get("folder") or settings.get("folder") or str(self.queue_service.default_folder)
            mgr.enqueue(url, opts, title=e.get("title"), folder=folder, website=e.get("website"),
                        download_settings=settings or None, video_id=e.get("video_id"))
            self.message.emit("Added to the queue")
