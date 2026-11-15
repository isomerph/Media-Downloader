"""Python <-> QML bridge: statistics, supported sites, storage cleanup, duplicate finder, first run, what's new."""
import threading
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Property, QObject, Qt, QUrl, Signal, Slot

from application import insights_service as ins


class InsightsBridge(QObject):
    changed = Signal()
    message = Signal(str)
    _sitesIn = Signal(list)
    _dupIn = Signal(dict)

    def __init__(self, history_service=None, queue_service=None, settings_service=None, dialogs=None,
                 load_stats=None, extractors=None, parent=None):
        super().__init__(parent)
        self._history, self._queue, self._settings, self.dialogs = history_service, queue_service, settings_service, dialogs
        self._load_stats = load_stats
        self._extractors = extractors
        self._range = "30"
        self._stats: Dict[str, Any] = {}
        self._all_sites: List[dict] = []
        self._sites_loading = False
        self._site_query = ""
        self._sites: Dict[str, Any] = {"total": 0, "matches": 0, "rows": []}
        self._cleanup: Dict[str, Any] = {}
        self._dups: Dict[str, Any] = {"running": False, "done": False, "groups": [], "unreadable": 0}
        self._abort = threading.Event()
        self._sitesIn.connect(self._on_sites, Qt.QueuedConnection)
        self._dupIn.connect(self._on_dups, Qt.QueuedConnection)

    # ---- statistics ------------------------------------------------------------------------------------
    def _stat_entries(self) -> list:
        if self._load_stats is not None:
            return list(self._load_stats() or [])
        from core.persistence import load_stats
        return list(load_stats().get("history") or [])

    @Slot()
    def refreshStats(self) -> None:  # noqa: N802
        self._stats = ins.stats_report(self._stat_entries(), self._range)
        self.changed.emit()

    @Slot(str)
    def setRange(self, key: str) -> None:  # noqa: N802
        if key in ("7", "30", "90", "all"):
            self._range = key
            self.refreshStats()

    @Property(str, notify=changed)
    def range(self) -> str:
        return self._range

    @Property("QVariantMap", notify=changed)
    def stats(self):
        return self._stats

    # ---- supported sites -----------------------------------------------------------------------------------
    @Slot()
    def loadSites(self) -> None:  # noqa: N802
        if self._all_sites or self._sites_loading:
            return
        self._sites_loading = True
        self.changed.emit()

        def work():
            try:
                rows = self._extractors() if self._extractors else __import__("core.utils", fromlist=["x"]).list_yt_dlp_extractors()
            except Exception:  # noqa: BLE001
                rows = []
            self._sitesIn.emit(list(rows))
        threading.Thread(target=work, daemon=True).start()

    @Slot(list)
    def _on_sites(self, rows) -> None:
        self._all_sites, self._sites_loading = rows, False
        self.searchSites(self._site_query)

    @Slot(str)
    def searchSites(self, text: str) -> None:  # noqa: N802
        self._site_query = text or ""
        self._sites = ins.filter_extractors(self._all_sites, self._site_query)
        self.changed.emit()

    @Property("QVariantMap", notify=changed)
    def sites(self):
        return self._sites

    @Property(bool, notify=changed)
    def sitesLoading(self) -> bool:  # noqa: N802
        return self._sites_loading

    @Slot(str)
    def copyText(self, text: str) -> None:  # noqa: N802
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.clipboard().setText(text)
        self.message.emit("Copied")

    # ---- storage cleanup ---------------------------------------------------------------------------------------
    def _folder(self) -> str:
        return str((self._settings.values().get("folder") if self._settings else "") or "")

    @Slot()
    def refreshCleanup(self) -> None:  # noqa: N802
        from core.utils import format_size, free_disk_bytes
        entries = self._history.entries if self._history else []
        self._cleanup = ins.cleanup_summary(entries, self._folder(), format_size, free_disk_bytes)
        self.changed.emit()

    @Property("QVariantMap", notify=changed)
    def cleanup(self):
        return self._cleanup

    @Slot()
    def openFolder(self) -> None:  # noqa: N802
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(self._folder()))

    @Slot()
    def removePartials(self) -> None:  # noqa: N802
        mgr = self._queue.manager if self._queue else None
        if mgr is None or self.dialogs is None:
            return
        orphans = mgr.find_orphaned_partials(self._folder())
        if not orphans:
            return self.dialogs.info("Remove partial files", "No orphaned partial files were found. Partial files "
                                     "belonging to active queue items are kept so their downloads can resume.")
        names = "\n".join(f"  • {p.name}" for p in orphans[:10]) + (f"\n  … and {len(orphans) - 10} more" if len(orphans) > 10 else "")

        def go():
            deleted, errors = mgr.delete_orphaned_partials(orphans)
            self.message.emit(f"Deleted {deleted} orphaned partial file(s)" + (f" ({len(errors)} failed)" if errors else ""))
            self.refreshCleanup()
        self.dialogs.confirm("Remove partial files", f"Delete {len(orphans)} orphaned partial file(s)?\n\n{names}", go,
                             yes="Delete", destructive=True)

    @Slot(int)
    def deleteOldest(self, count: int) -> None:  # noqa: N802
        if self.dialogs is None or not self._history:
            return
        rows = ins.completed_in_folder(self._history.entries, self._folder())[:max(1, count)]
        if not rows:
            return self.dialogs.info("Delete oldest", "No completed downloads with files in this folder.")
        names = "\n".join(f"  • {p.name}" for _m, p, _e in rows[:5])

        def go():
            r = ins.delete_oldest(self._history.entries, self._folder(), len(rows))
            self._history.dirty = True
            self.message.emit(f"Deleted {r['deleted']} file(s)" + (f", {len(r['errors'])} failed" if r["errors"] else ""))
            self.refreshCleanup()
        self.dialogs.confirm("Delete oldest completed downloads",
                             f"Permanently delete {len(rows)} file(s)?\n\n{names}\n\nHistory entries are kept, but the files "
                             "on disk are removed and the entries no longer show as verified.", go, yes="Delete", destructive=True)

    # ---- duplicate finder ----------------------------------------------------------------------------------------
    @Property("QVariantMap", notify=changed)
    def duplicates(self):
        return self._dups

    @Slot(str)
    def findDuplicates(self, folder_url: str) -> None:  # noqa: N802
        folder = QUrl(folder_url).toLocalFile() if folder_url.startswith("file:") else folder_url
        if self._dups["running"]:
            return
        self._abort.clear()
        self._dups = {"running": True, "done": False, "groups": [], "unreadable": 0}
        self.changed.emit()

        def work():
            from core.media_duplicates import find_duplicate_files
            try:
                result = find_duplicate_files(folder, True, self._abort)
            except Exception as exc:  # noqa: BLE001
                result = {"groups": [], "unreadable": [], "error": str(exc)}
            self._dupIn.emit(result)
        threading.Thread(target=work, daemon=True).start()

    @Slot()
    def cancelDuplicates(self) -> None:  # noqa: N802
        self._abort.set()

    @Slot(dict)
    def _on_dups(self, result: dict) -> None:
        self._dups = {"running": False, "done": True, "groups": ins.duplicate_rows(result),
                      "unreadable": len(result.get("unreadable") or []), "error": result.get("error", ""),
                      "aborted": bool(result.get("aborted"))}
        self.changed.emit()
        if result.get("error"):
            self.message.emit(result["error"])

    @Slot(str)
    def deleteDuplicate(self, path: str) -> None:  # noqa: N802
        import os
        if self.dialogs is None:
            return

        def go():
            try:
                os.remove(path)
            except OSError as exc:
                return self.dialogs.info("Delete file", str(exc), "error")
            self._dups = {**self._dups, "groups": [g for g in
                          ({**g, "files": [f for f in g["files"] if f != path]} for g in self._dups["groups"])
                          if len(g["files"]) > 1]}
            self.changed.emit()
            self.message.emit("File deleted")
        self.dialogs.confirm("Delete file", f"Permanently delete this file?\n\n{path}", go, yes="Delete", destructive=True)

    # ---- first run + what's new --------------------------------------------------------------------------------------
    @Slot()
    def checkFirstRun(self) -> None:  # noqa: N802
        """Welcome steps on the very first launch, then release notes after an update."""
        from core.constants import __version__
        if not self._settings or self.dialogs is None:
            return
        last = str(self._settings.raw("last_seen_version", "") or "")
        if not last:                    # same marker the widget app stamps once its wizard is done
            self._welcome()
            return
        if last != __version__:
            notes = ins.whats_new_notes(__version__)
            self._settings.set_raw("last_seen_version", __version__)
            if notes:
                self.dialogs.info(f"What's new in {__version__}", notes)

    def _welcome(self) -> None:
        from core.constants import __version__
        d = self.dialogs

        def finish(button, _v):
            if button != "Get started":
                return
            self._settings.set_raw("last_seen_version", __version__)
            self.changed.emit()

        def check(_b, value):
            folder = value or self._folder()
            if value:
                self._settings.set_raw("folder", value)
            try:
                from ui.onboarding import setup_check_lines
                rows = setup_check_lines(folder, __import__("shutil").which("ffmpeg"))
                text = "\n".join(("✓ " if lvl == "ok" else "! ") + msg for lvl, msg in rows)
            except Exception:  # noqa: BLE001
                text = f"Downloads will be saved to {folder}"
            d.ask("Setup check", text, ["Get started"], finish)

        def terms(button, _v):
            if button != "I agree":
                return
            d.ask("Download folder", "Where should downloads be saved?", ["Next"], check,
                  input_label="Folder", value=self._folder())
        d.ask("Welcome to Media Downloader Ultra",
              "Download video and audio from any yt-dlp-supported site. Only download content you have the right to save, "
              "and follow each site's terms.", ["Later", "I agree"], terms)
