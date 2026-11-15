"""Connects the Qt-free local API (core.api_server) to the running window."""
import threading
from pathlib import Path
from typing import Any, Callable, List, Optional

from PySide6.QtCore import QObject, Qt, Signal, Slot

from core.api_server import ApiBackend, ApiServer, ApiService, load_or_create_token
from core.constants import API_TOKEN_PATH, __version__


class GuiInvoker(QObject):
    """Runs a callable on the GUI thread and hands back its result (blocking the calling worker)."""
    _run = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._run.connect(self._exec, Qt.BlockingQueuedConnection)

    @Slot(object)
    def _exec(self, box: dict) -> None:
        try:
            box["result"] = box["fn"]()
        except BaseException as exc:  # noqa: BLE001 - re-raised on the calling thread
            box["error"] = exc

    def __call__(self, fn: Callable[[], Any]) -> Any:
        if threading.current_thread() is threading.main_thread():
            return fn()
        box = {"fn": fn}
        self._run.emit(box)
        if "error" in box:
            raise box["error"]
        return box.get("result")


class WindowBackend(ApiBackend):
    version = __version__

    def __init__(self, window):
        self.w = window

    def manager(self):
        return self.w._core_queue_manager

    def add_urls(self, urls: List[str], folder: Optional[str]) -> List[str]:
        from job_builder import build_download_job
        panel = self.w.options_panel
        target = Path(folder or panel.current_settings_dict().get("folder") or self.w.settings.get("folder")
                      or Path.home() / "Downloads").expanduser()
        target.mkdir(parents=True, exist_ok=True)
        base, retry = panel.current_outtmpl(), panel.retry_policy()
        ids = []
        for url in urls:
            job = build_download_job(panel, target, base, retry, url, "API")
            item_id = job.enqueue_with(self.manager(), auto_start=True)
            if item_id:
                ids.append(item_id)
        return ids

    def history(self, query: str, limit: int) -> List[dict]:
        from core import library
        rows = library.filter_entries(list(self.w.history_widget.history), query=query)
        rows = rows[-limit:][::-1]
        return [{k: e.get(k) for k in ("id", "title", "url", "website", "status", "date", "file_path", "format")} for e in rows]


class ApiController:
    """Owns the server; the window calls ``apply(enabled, port)`` whenever the setting changes."""

    def __init__(self, window):
        self.window = window
        self.invoker = GuiInvoker(window)
        self.server: Optional[ApiServer] = None
        self.token = load_or_create_token(API_TOKEN_PATH)

    def apply(self, enabled: bool, port: int) -> str:
        """Start/stop to match the setting. Returns "" or an error message."""
        if not enabled:
            self.stop()
            return ""
        if self.server and self.server.running and self.server.port == port:
            return ""
        self.stop()
        service = ApiService(WindowBackend(self.window), self.token, invoke=self.invoker)
        server = ApiServer(service, port)
        try:
            server.start()
        except OSError as exc:
            return f"Could not start the local API on port {port}: {exc}"
        self.server = server
        return ""

    def stop(self) -> None:
        if self.server:
            self.server.stop()
            self.server = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.port}" if self.server else ""
