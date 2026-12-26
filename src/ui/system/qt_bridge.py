"""Qt adapter, API bridge, job builder and the screenshot tool (split out of tools)."""

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QCoreApplication,
    QObject,
    Qt,
    Signal,
    Slot,
)
from PySide6.QtWidgets import (
    QApplication,
)

from core import base as _core_i18n
from core.base import API_TOKEN_PATH, Scheduler, __version__
from core.downloads import services as core_workers
from core.downloads.queue_manager import QueueManager
from core.net import api_limits
from core.net.gui_call import DeadlineInvoker
from core.system.integration import ApiBackend, ApiServer, ApiService, load_or_create_token


class QtScheduler(QObject, Scheduler):
    """Marshals a callable onto the thread that owns this object
    (always the GUI thread, since the app creates it there)."""

    _post = Signal(object)

    def __init__(self, parent=None) -> None:
        QObject.__init__(self, parent)
        self._post.connect(self._run, Qt.QueuedConnection)

    def post(self, fn: Callable, *args) -> None:
        self._post.emit((fn, args))

    def _run(self, payload) -> None:
        fn, args = payload
        fn(*args)


class QueueManagerAdapter(QObject):
    """Re-exposes core.base.Events as Qt Signals so existing widget
    code needs no changes."""

    item_added = Signal(str)
    item_changed = Signal(str)
    item_removed = Signal(str)
    group_added = Signal(str)
    group_changed = Signal(str)
    group_removed = Signal(str)
    queue_reordered = Signal()
    log = Signal(str)
    summary_changed = Signal()
    overall_progress_changed = Signal()
    queue_paused_changed = Signal(bool)
    notify = Signal(str, str, bool)
    queue_complete = Signal()
    webhook_event = Signal(str, str, bool)
    storage_warning = Signal(str, int)
    history_entry = Signal(dict)
    file_relocated = Signal(str, str)
    duplicate_skipped = Signal(str, str)

    def __init__(self, manager: QueueManager, parent=None) -> None:
        super().__init__(parent)
        self._manager = manager
        for name in (
            "item_added",
            "item_changed",
            "item_removed",
            "group_added",
            "group_changed",
            "group_removed",
            "queue_reordered",
            "log",
            "summary_changed",
            "overall_progress_changed",
            "queue_paused_changed",
            "notify",
            "queue_complete",
            "webhook_event",
            "storage_warning",
            "history_entry",
            "file_relocated",
            "duplicate_skipped",
        ):
            getattr(manager, name).connect(
                getattr(self, name).emit,
            )

    def __getattr__(self, name):
        # Only called for names not found normally. Without this guard a
        # lookup before _manager is set (or during teardown) recurses forever.
        if name.startswith("__") or name == "_manager":
            raise AttributeError(name)
        return getattr(self._manager, name)


_scheduler: QtScheduler | None = None


def init_scheduler(parent=None) -> QtScheduler:
    """Call once from the GUI thread (DownloaderWindow.__init__)."""
    global _scheduler
    if _scheduler is None:
        _scheduler = QtScheduler(parent)
    return _scheduler


def run_in_background(fn, *args, on_done=None, on_error=None, pool=None, **kwargs):
    if _scheduler is None:
        raise RuntimeError("ui.system.tools.init_scheduler() must be called first")
    return core_workers.run_in_background(
        fn,
        *args,
        on_done=on_done,
        on_error=on_error,
        pool=pool,
        scheduler=_scheduler,
        **kwargs,
    )


class GuiInvoker(QObject):
    """Runs a callable on the GUI thread for an API worker, with a deadline (see core.net.gui_call)."""

    _post = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._post.connect(self._exec, Qt.QueuedConnection)
        self._invoker = DeadlineInvoker(self._post.emit)

    @Slot(object)
    def _exec(self, task) -> None:
        task()

    def __call__(self, fn: Callable[[], Any]) -> Any:
        return self._invoker(fn)

    def close(self) -> None:
        self._invoker.close()


class WindowBackend(ApiBackend):
    version = __version__

    def __init__(self, window):
        self.w = window

    def manager(self):
        return self.w._core_queue_manager

    def show_window(self) -> bool:
        w = self.w
        if w.isMinimized():
            w.showNormal()
        w.show()
        w.raise_()
        w.activateWindow()
        return True

    def default_folder(self) -> str:
        panel = self.w.options_panel
        return str(
            panel.current_settings_dict().get("folder") or self.w.settings.get("folder") or Path.home() / "Downloads"
        )

    def add_urls(
        self,
        urls: list[str],
        folder: str | None,
        sha256: str = "",
        queue: str = "",
        find_checksum: bool = False,
        mirrors: list[str] | None = None,
        allow_duplicates: bool = False,
        headers: dict | None = None,
    ) -> list[str]:
        from core.downloads.queue_manager import apply_api_extras, build_download_job

        panel = self.w.options_panel
        target = Path(
            folder
            or panel.current_settings_dict().get("folder")
            or self.w.settings.get("folder")
            or Path.home() / "Downloads"
        ).expanduser()
        target.mkdir(parents=True, exist_ok=True)
        base, retry = panel.current_outtmpl(), panel.retry_policy()
        ids = []
        # The same allow/block rules as pasting, the clipboard, the drop zone and the watch folder.
        allowed = [url for url in urls if self.w._url_allowed(url)]
        if urls and not allowed:
            from core.system.integration import ApiError

            raise ApiError(403, "Every address is blocked by your URL rules (Settings > Site rules).")
        for url in allowed:
            job = build_download_job(panel, target, base, retry, url, "API")
            apply_api_extras(
                job,
                sha256=sha256,
                queue=queue,
                find_checksum=find_checksum,
                mirrors=mirrors,
                allow_duplicates=allow_duplicates,
                headers=headers,
            )
            item_id = job.enqueue_with(self.manager(), auto_start=True)
            if item_id:
                ids.append(item_id)
        if ids and hasattr(self.w, "_show_notification"):
            # One quiet toast per capture; it never raises the window or takes focus.
            self.w._show_notification("Media Downloader Ultra", f"Added {len(ids)} download(s).", True)
        return ids

    def history(self, query: str, limit: int) -> list[dict]:
        from core.downloads import services as library

        rows = library.filter_entries(list(self.w.history_widget.history), query=query)
        rows = rows[-limit:][::-1]
        return [
            {k: e.get(k) for k in ("id", "title", "url", "website", "status", "date", "file_path", "format")}
            for e in rows
        ]


class ApiController:
    """Owns the server; the window calls ``apply(enabled, port)`` whenever the setting changes."""

    def __init__(self, window):
        self.window = window
        self.invoker = GuiInvoker(window)
        self.server: ApiServer | None = None
        self.token = load_or_create_token(API_TOKEN_PATH)
        from core.net.pairing import PairingBook

        self.pairing = PairingBook()

    def rotate_token(self) -> bool:
        """Replace the API token now. The running server switches at once; the old token stops working, and so do
        scripts, the browser extension and AI-assistant setups that still hold it. Paired phones keep their own tokens."""
        from core.system.integration import rotate_token

        fresh = rotate_token(API_TOKEN_PATH)
        if not fresh:
            return False
        self.token = fresh
        if self.server is not None:
            self.server.service.token = fresh
        return True

    def lan_wanted(self) -> bool:
        return bool(self.window.settings.get("lan_enabled", False))

    def apply(self, enabled: bool, port: int) -> str:
        """Start/stop to match the setting. Returns "" or an error message.

        With ``lan_enabled`` the server listens on the network, but only for the addresses of this computer, and a
        phone still needs a pairing code. Off by default."""
        if not enabled:
            self.stop()
            return ""
        lan = self.lan_wanted()
        host = "0.0.0.0" if lan else "127.0.0.1"  # noqa: S104 (all interfaces only when the user turned LAN access on)
        want_tls = lan and bool(self.window.settings.get("lan_https", False))
        if (
            self.server
            and self.server.running
            and self.server.port == port
            and self.server.host == host
            and bool(self.server.tls) == want_tls
        ):
            return ""  # same address, port and transport; a change of HTTP/HTTPS must restart the listener
        self.stop()
        allowed = []
        if lan:
            import socket

            from core.net.pairing import lan_addresses

            allowed = lan_addresses() + [
                socket.gethostname().lower(),
                "@lan",
            ]  # "@lan": any private IP, so a new address works
        service = ApiService(
            WindowBackend(self.window),
            self.token,
            invoke=self.invoker,
            allowed_hosts=allowed,
            pairing=self.pairing,
            limits=api_limits.clean_limits(self.window.settings.get("api_limits")),
            allow_local_links=lambda: bool(self.window.settings.get("api_allow_local_links", False)),
        )
        tls = None
        if want_tls:
            try:
                tls = self.tls_files()
            except (RuntimeError, OSError) as exc:
                return f"Could not set up the encrypted connection: {exc}"
        server = ApiServer(service, port, host, tls=tls)
        try:
            server.start()
        except OSError as exc:
            return f"Could not start the local API on port {port}: {exc}"
        self.server = server
        return ""

    @staticmethod
    def tls_files() -> tuple[str, str]:
        """The certificate and key for encrypted LAN access, made once in the data folder (needs 'cryptography')."""
        import socket

        from core.base import APP_DATA_DIR
        from core.net import pairing

        cert, key = Path(APP_DATA_DIR) / "lan-cert.pem", Path(APP_DATA_DIR) / "lan-key.pem"
        pairing.ensure_self_signed_certificate(
            cert, key, ["localhost", "127.0.0.1", socket.gethostname().lower(), *pairing.lan_addresses()]
        )
        return str(cert), str(key)

    @property
    def secure(self) -> bool:
        return bool(self.server and self.server.tls)

    def stop(self) -> None:
        if self.server:
            self.server.stop(drain=2.0)
            self.server = None

    def shutdown(self) -> None:
        """App exit: first release every request waiting for the GUI thread (it is going away), then stop."""
        self.invoker.close()
        self.stop()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.port}" if self.server else ""


def install_qt_translator() -> None:
    """Route core's tr() through Qt's translator; call once QApplication exists."""
    _core_i18n.set_translator(lambda text, context="App": QCoreApplication.translate(context, text))


FAKE_CHECK_RESULT = {
    "valid": True,
    "is_playlist": False,
    "info": {
        "title": "Sample video title that is fairly long to test wrapping",
        "uploader": "Channel",
        "view_count": 1200,
        "duration_string": "12:34",
    },
    "resolutions": [2160, 1080, 720],
    "audio_formats": [],
    "like_count": 10,
    "upload_date": "20250101",
    "video_id": "abc",
    "website": "YouTube",
    "formats": [
        {
            "format_id": "v",
            "vcodec": "avc1",
            "acodec": "none",
            "height": 1080,
            "fps": 60,
            "filesize": 1000,
            "tbr": 4500,
        },
        {"format_id": "a", "vcodec": "none", "acodec": "mp4a", "filesize": 100},
    ],
}


def _parse_size(arg: str) -> tuple:
    width, height = arg.split("x")
    return int(width), int(height)


def screenshot_main(argv) -> int:
    from unittest.mock import patch  # developer command only: keep unittest out of normal launches

    # Only this developer command renders without a window; setting it at import time would make the real app headless.
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    out = Path(argv[1])
    out.mkdir(parents=True, exist_ok=True)

    # Phase 2: --size overrides; otherwise render both approved sizes.
    if "--size" in argv:
        sizes = [_parse_size(argv[argv.index("--size") + 1])]
    else:
        sizes = [(1280, 820), (1024, 680)]

    dark = "--dark" in argv
    suffix = "-dark" if dark else ""

    app = QApplication(argv)
    with patch("ui.queue_view.lists.save_history", return_value=True):
        import main as app_main

        # Startup timers open modal dialogs (missing-FFmpeg check, restore-queue prompt)
        # and hit the network (update checks); none of that belongs in a screenshot run.
        quiet = (
            "_startup_dependency_check",
            "_check_saved_queue_state",
            "_maybe_auto_check_ytdlp_update",
            "_maybe_auto_check_app_update",
        )
        patches = [patch.object(app_main.DownloaderWindow, name, lambda self: None) for name in quiet]
        for p in patches:
            p.start()
        window = app_main.DownloaderWindow()
        window.resize(*sizes[0])
        window.show()
        if dark:
            window._apply_theme(True)
        for _ in range(5):
            app.processEvents()

        def run_now(fn, *args, on_done=None, on_error=None, **kwargs):
            on_done(FAKE_CHECK_RESULT)

        with patch("main.run_in_background", side_effect=run_now):
            window.url_text.setPlainText("https://youtube.com/watch?v=abc")
            window._scan_urls()
        for _ in range(5):
            app.processEvents()

        # Phase 2: exercise the queue badge so it appears in the shot.
        window.queue_manager.max_concurrent = 0
        window.queue_manager.enqueue(
            "https://example.test/one",
            {},
            "Sample queued item",
            auto_start=False,
        )
        window.queue_manager.enqueue(
            "https://example.test/two",
            {},
            "Second queued item",
            auto_start=False,
        )
        for _ in range(4):
            app.processEvents()

        for width, height in sizes:
            window.resize(width, height)
            for _ in range(4):
                app.processEvents()
            for name in ("download", "queue", "history", "tools", "settings"):
                window._show_page(name)
                for _ in range(4):
                    app.processEvents()
                window.grab().save(str(out / f"{name}-{width}x{height}{suffix}.png"))
                print("saved", f"{name}-{width}x{height}{suffix}")
    return 0
