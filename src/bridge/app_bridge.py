"""Main-window actions for QML: the File / Tools / Help menus, command palette, shortcuts list."""
import threading
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import QObject, QUrl, Qt, Property, Signal, Slot

from application.app_actions import AppActions


def _path(file_url: str) -> str:
    return QUrl(file_url).toLocalFile() or file_url


class AppBridge(QObject):
    message = Signal(str)
    changed = Signal()
    linksReady = Signal(str)                    # text to add to the link box
    saveDiagnosticsRequested = Signal(str)      # suggested file name (QML opens a save dialog)
    pageRequested = Signal(int)
    commandRequested = Signal(str)              # QML-handled palette commands (focus, theme, ...)
    quitRequested = Signal()
    _main = Signal(object)

    # id, title, hint, page-or-action
    COMMANDS = [
        ("page:0", "Go to Download", "Ctrl+1"), ("page:1", "Go to Queue", "Ctrl+2"), ("page:2", "Go to History", "Ctrl+3"),
        ("page:3", "Go to Tools", "Ctrl+4"), ("page:4", "Go to Settings", "Ctrl+5"),
        ("import", "Import links…", "Ctrl+O"), ("export", "Export links…", "Ctrl+S"),
        ("jobExport", "Export job file…", ""), ("jobImport", "Import job file…", ""),
        ("everythingExport", "Export everything…", ""), ("everythingImport", "Import everything…", ""),
        ("report", "Export queue report…", ""), ("diagnostics", "Export diagnostic bundle…", ""),
        ("partials", "Clean up partial files…", ""), ("deps", "Check dependencies", "F5"),
        ("ytdlp", "Check for yt-dlp update", ""), ("appUpdate", "Check for app update", ""),
        ("shortcuts", "Keyboard shortcuts", "F1"), ("about", "About", ""),
        ("pauseAll", "Pause all downloads", ""), ("resumeAll", "Resume all downloads", ""),
        ("retryFailed", "Retry failed downloads", ""), ("theme", "Toggle light / dark theme", ""),
        ("focusLinks", "Focus the link box", "Ctrl+N"), ("quit", "Quit", "Ctrl+Q"),
    ]

    def __init__(self, actions: Optional[AppActions] = None, dialogs=None, analyze=None, queue=None,
                 settings_service=None, parent=None):
        super().__init__(parent)
        self.actions = actions or AppActions()
        self.dialogs, self.analyze, self.queue, self.settings = dialogs, analyze, queue, settings_service
        self._main.connect(lambda fn: fn(), Qt.ConnectionType.QueuedConnection)

    # ---- helpers -------------------------------------------------------------------------------------
    def _say(self, text: str) -> None:
        self.message.emit(text)

    def _info(self, title: str, text: str) -> None:
        if self.dialogs is not None:
            self.dialogs.info(title, text)
        else:
            self._say(text)

    def _background(self, work: Callable[[], Any], done: Callable[[Any], None]) -> None:
        def run():
            try:
                result = work()
            except Exception as exc:  # noqa: BLE001
                result = exc
            self._main.emit(lambda: done(result))
        threading.Thread(target=run, daemon=True).start()

    # ---- palette / help data ---------------------------------------------------------------------------
    @Property("QVariantList", constant=True)
    def commands(self) -> List[Dict[str, str]]:
        return [{"id": c, "title": t, "hint": h} for c, t, h in self.COMMANDS]

    @Property("QVariantList", constant=True)
    def shortcuts(self):
        return self.actions.shortcuts()

    @Slot(str)
    def run(self, command: str) -> None:
        """Run a palette / menu command by id."""
        if command.startswith("page:"):
            self.pageRequested.emit(int(command.split(":")[1]))
        elif command in ("theme", "focusLinks", "import", "export", "jobExport", "jobImport", "everythingExport",
                         "everythingImport", "report"):
            self.commandRequested.emit(command)          # needs a file dialog, which lives in QML
        elif command == "diagnostics":
            self.exportDiagnostics()
        elif command == "partials":
            self.cleanPartials()
        elif command == "deps":
            self.checkDependencies()
        elif command == "ytdlp":
            self.checkYtdlpUpdate()
        elif command == "appUpdate":
            self.checkAppUpdate()
        elif command == "shortcuts":
            self.showShortcuts()
        elif command == "about":
            self.showAbout()
        elif command == "quit":
            self.quitRequested.emit()
        elif self.queue is not None and command in ("pauseAll", "resumeAll", "retryFailed"):
            getattr(self.queue, command)()

    @Slot()
    def showShortcuts(self) -> None:  # noqa: N802
        rows = self.actions.shortcuts()
        self._info("Keyboard shortcuts", "\n".join(f"{r['keys']}  –  {r['what']}" for r in rows))

    @Slot()
    def showAbout(self) -> None:  # noqa: N802
        self._info("About", self.actions.about_text())

    # ---- links -----------------------------------------------------------------------------------------
    @Slot(str)
    def importLinks(self, file_url: str) -> None:  # noqa: N802
        urls, filtered, error = self.actions.import_urls(_path(file_url))
        if error:
            return self._say(error)
        if urls:
            self.linksReady.emit("\n".join(urls))
        self._say(f"Imported {len(urls)} link(s)" + (f"; {filtered} filtered by your allow/block rules." if filtered else "."))

    @Slot(str, str)
    def exportLinks(self, file_url: str, text: str) -> None:  # noqa: N802
        error = self.actions.export_text(_path(file_url), text)
        self._say(error or "Links exported.")

    @Slot(str, str)
    def exportQueueReport(self, file_url: str, fmt: str) -> None:  # noqa: N802
        error = self.actions.queue_report(_path(file_url), (fmt or "json").lower())
        self._say(error or "Queue report exported.")

    # ---- job files --------------------------------------------------------------------------------------
    @Slot(str, str)
    def exportJobFile(self, file_url: str, text: str) -> None:  # noqa: N802
        from core.url_ops import extract_url_candidates
        urls = extract_url_candidates(text)
        if not urls:
            return self._info("Export job file", "No links to export.")
        panel = {}
        if self.analyze is not None:
            specs = {s["key"] for s in self.analyze.overrideSpecs}
            panel = {k: v for k, v in self.analyze.effective.items() if k in specs}
        ok, message = self.actions.export_job_file(_path(file_url), urls, panel)
        self._say(message) if ok else self._info("Export job file", message)

    @Slot(str)
    def importJobFile(self, file_url: str) -> None:  # noqa: N802
        ok, message, payload = self.actions.import_job_file(_path(file_url))
        if not ok or payload is None:
            return self._info("Import job file", message)
        options = payload.get("options") or {}
        panel = options.get("panel") if isinstance(options, dict) else None
        if isinstance(panel, dict) and self.analyze is not None:
            for key, value in panel.items():
                self.analyze.setOverride(key, value)
        urls = [j["url"] for j in payload["jobs"]]
        if urls:
            self.linksReady.emit("\n".join(urls))
            self.pageRequested.emit(0)
        imported = str(options.get("folder") or "").strip() if isinstance(options, dict) else ""
        current = self.actions.folder().strip()
        if imported and imported != current and self.dialogs is not None:
            self.dialogs.ask(
                "Import job file – folder",
                f"This job file was saved with a download folder:\n\n    {imported}\n\nYour current folder is:\n\n"
                f"    {current}\n\nSwitch to the job file's folder?", ["No", "Yes"],
                lambda b, _v: self._use_folder(imported) if b == "Yes" else None)
        self._say(f"Imported {len(urls)} job(s).")

    def _use_folder(self, folder: str) -> None:
        if self.settings is not None:
            self.settings.set("folder", folder)

    # ---- export / import everything -------------------------------------------------------------------
    @Slot(str)
    def exportEverything(self, file_url: str) -> None:  # noqa: N802
        ok, message = self.actions.export_everything(_path(file_url))
        self._say("Exported settings, profiles, rules and site defaults. Credentials were stripped." if ok else message)

    @Slot(str)
    def importEverything(self, file_url: str) -> None:  # noqa: N802
        ok, message, payload, summary = self.actions.load_everything(_path(file_url))
        if not ok or payload is None:
            return self._info("Import everything", message)
        name = _path(file_url).replace("\\", "/").split("/")[-1]

        def apply():
            failed = self.actions.apply_everything(payload)
            if self.settings is not None:
                self.settings.reload() if hasattr(self.settings, "reload") else None
            self.changed.emit()
            self._say(f"Imported from {name}, but these parts could not be applied: {', '.join(failed)}."
                      if failed else f"Imported everything from {name}.")
        text = (f"The file {name} contains:\n\n{summary}\n\nImporting will overwrite your current settings, profiles, "
                "rules, site defaults and ignored links. Cookie profiles are imported without file paths, so you'll "
                "need to re-point each one.\n\nProceed?")
        if self.dialogs is not None:
            self.dialogs.confirm("Import everything", text, apply, yes="Import", destructive=True)
        else:
            apply()

    # ---- diagnostics ------------------------------------------------------------------------------------
    @Slot()
    def exportDiagnostics(self) -> None:  # noqa: N802
        text = self.actions.diagnostics_preview() + "\n\nWrite the bundle now?"
        go = lambda: self.saveDiagnosticsRequested.emit(self.actions.default_diagnostics_name())  # noqa: E731
        if self.dialogs is not None:
            self.dialogs.confirm("Export diagnostic bundle", text, go, yes="Write bundle")
        else:
            go()

    @Slot(str)
    def writeDiagnostics(self, file_url: str) -> None:  # noqa: N802
        ok, message = self.actions.export_diagnostics(_path(file_url))
        self._say("Diagnostic bundle saved." if ok else message)

    # ---- partial files ---------------------------------------------------------------------------------
    @Slot()
    def cleanPartials(self) -> None:  # noqa: N802
        files, error = self.actions.find_partials()
        if error:
            return self._info("Clean up partial files", error)
        folder = self.actions.folder()
        if not files:
            return self._info("Clean up partial files", f"No orphaned partial files were found in:\n{folder}")
        shown = "\n".join(f"  •  {p}" for p in files[:20]) + (f"\n  … and {len(files) - 20} more" if len(files) > 20 else "")
        text = (f"Found {len(files)} orphaned partial file(s) in:\n{folder}\n\n{shown}\n\nThese files don't belong to any "
                "item currently in the queue. Deleting them frees space but means a future download of the same video "
                "will start from scratch instead of resuming.")

        def delete():
            deleted, errors = self.actions.delete_partials(files)
            self._say(f"Deleted {deleted} of {len(files)} partial file(s)." + (f" {len(errors)} could not be removed." if errors else ""))
        if self.dialogs is not None:
            self.dialogs.confirm("Delete orphaned partial files", text, delete, yes="Delete", destructive=True)

    # ---- dependencies / updates -------------------------------------------------------------------------
    @Slot()
    def checkDependencies(self) -> None:  # noqa: N802
        self._say("Checking dependencies…")

        def done(results):
            if isinstance(results, Exception):
                return self._info("Dependencies", f"The check failed: {results}")
            lines = []
            for r in results:
                status = "OK" if r["ok"] else ("MISSING" if r["required"] else "optional, not installed")
                lines.append(f"{r['name']}: {status}\n    {r['detail']}")
            self._info("Dependencies", "\n\n".join(lines))
        self._background(self.actions.dependency_check, done)

    @Slot()
    def checkYtdlpUpdate(self) -> None:  # noqa: N802
        self._say("Checking for a yt-dlp update…")

        def done(res):
            if isinstance(res, Exception) or res.get("status") == "error":
                return self._info("yt-dlp update", "Couldn't determine the latest version.")
            if res["status"] == "update_available":
                return self._info("yt-dlp update", f"A newer yt-dlp is available: {res['latest']} (you have {res['current']}).\n"
                                                    "Update with:  python -m pip install -U yt-dlp")
            self._info("yt-dlp update", f"yt-dlp is up to date ({res['current']}).")
        self._background(self.actions.ytdlp_update, done)

    @Slot()
    def checkAppUpdate(self) -> None:  # noqa: N802
        self._say("Checking for an app update…")

        def done(res):
            if isinstance(res, Exception):
                return self._info("App update", f"Couldn't check for updates:\n{res}")
            status = res.get("status")
            if status == "not_configured":
                return self._info("App update", "App update checking isn't configured yet (no release repo set).")
            if status == "update_available":
                return self._info("App update", f"Version {res.get('latest', '?')} is available (you have {res['current']}).\n"
                                                f"{res.get('url') or res.get('html_url') or ''}")
            if status == "up_to_date":
                return self._info("App update", f"You're on the latest version ({res['current']}).")
            self._info("App update", "Couldn't check for updates right now.")
        self._background(self.actions.app_update, done)
