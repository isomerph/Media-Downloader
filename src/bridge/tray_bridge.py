"""System tray for the QML window: status, pause / resume all, restore, exit, close-to-tray, notifications."""
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QMetaObject, QObject, QRect, Qt, QTimer, Property, Signal, Slot


class TrayBridge(QObject):
    changed = Signal()
    message = Signal(str)

    def __init__(self, queue_service=None, settings_service=None, parent=None):
        super().__init__(parent)
        self.service, self.settings = queue_service, settings_service
        self.window: Optional[QObject] = None
        self.tray = None
        self._status_action = self._pause_action = self._resume_action = None
        self._base_icon = None
        self._force_exit = False
        self._status = ""
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(200)
        self._refresh_timer.timeout.connect(self._refresh_now)

    def _manager(self):
        return self.service.manager if self.service is not None else None

    def _s(self, key, default=None):
        return self.settings.settings.get(key, default) if self.settings is not None else default

    # ---- set-up -------------------------------------------------------------------------------------------
    def install(self, window: Optional[QObject] = None) -> bool:
        from PySide6.QtGui import QIcon
        from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon
        self.window = window
        if self.tray is not None or not QSystemTrayIcon.isSystemTrayAvailable():
            return self.tray is not None
        self._base_icon = self._load_icon()
        self.tray = QSystemTrayIcon(self)
        self.tray.setIcon(self._base_icon)
        self.tray.setToolTip("Media Downloader Ultra")
        menu = QMenu()
        self._menu = menu
        menu.addAction("Restore window").triggered.connect(self.restore)
        self._status_action = menu.addAction("No downloads")
        self._status_action.setEnabled(False)
        menu.addSeparator()
        m = self._manager()
        self._pause_action = menu.addAction("Pause all")
        self._resume_action = menu.addAction("Resume all")
        if m is not None:
            self._pause_action.triggered.connect(m.pause_all)
            self._resume_action.triggered.connect(m.resume_all)
        menu.addSeparator()
        menu.addAction("Exit").triggered.connect(self.requestQuit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda reason: self.restore() if reason in (
            QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick) else None)
        self.tray.show()
        QApplication.instance().setQuitOnLastWindowClosed(False)
        if m is not None:
            for sig in (m.summary_changed, m.item_changed, m.item_added, m.queue_paused_changed):
                sig.connect(lambda *_a: self._refresh_timer.start())
        self._refresh_now()
        return True

    def _load_icon(self):
        from PySide6.QtGui import QIcon
        try:
            from core.constants import APP_ICON_PATH
            candidates = [Path(APP_ICON_PATH)]
        except Exception:  # noqa: BLE001
            candidates = []
        candidates.append(Path(__file__).resolve().parents[2] / "assets" / "ICON.ico")
        for path in candidates:
            if path.is_file():
                return QIcon(str(path))
        from PySide6.QtWidgets import QApplication, QStyle
        return QApplication.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay)

    # ---- state ----------------------------------------------------------------------------------------------
    def _refresh_now(self) -> None:
        m = self._manager()
        if self.tray is None or m is None:
            return
        from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
        items = list(m.queue_items.values())
        downloading = [i for i in items if i.get("status") == "Downloading"]
        queued = sum(i.get("status") == "Queued" for i in items)
        paused = sum(i.get("status") == "Paused" for i in items)
        verifying = sum(i.get("status") == "Verifying" for i in items)
        active = len(downloading) + verifying
        tracked = active + queued + paused
        progress = int(sum(i.get("percentage", 0) for i in downloading) / len(downloading)) if downloading else 0
        status = f"{active} active, {queued} queued, {paused} paused"
        if getattr(m, "queue_paused", False):
            status = f"⏸ {status} • queue held"
        elif getattr(m, "metered_hold", False):
            status = f"⏳ {status} • metered"
        self._status = status
        tip = f"Media Downloader Ultra\n{status}" + (f"\nProgress: {progress}%" if active else "")
        self.tray.setToolTip(tip[:127])
        self._status_action.setText(status)
        self._pause_action.setEnabled(active > 0)
        self._resume_action.setEnabled(paused > 0 or getattr(m, "queue_paused", False) or getattr(m, "metered_hold", False))
        pix = self._base_icon.pixmap(64, 64)
        if pix.isNull():
            pix = QPixmap(64, 64)
            pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#202124"))
        badge = QRect(38, 0, 26, 22)
        p.drawRoundedRect(badge, 10, 10)
        p.setPen(QColor("white"))
        p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        p.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(min(tracked, 99)))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#737373"))
        p.drawRoundedRect(QRect(2, 58, 60, 5), 2, 2)
        if active:
            p.setBrush(QColor("#2E8B57"))
            p.drawRoundedRect(QRect(2, 58, max(3, int(60 * progress / 100)), 5), 2, 2)
        p.end()
        self.tray.setIcon(QIcon(pix))
        self.changed.emit()

    @Property(str, notify=changed)
    def status(self) -> str:
        return self._status

    @Property(bool, constant=True)
    def available(self) -> bool:
        return self.tray is not None

    # ---- window ----------------------------------------------------------------------------------------------
    @Slot()
    def restore(self) -> None:
        if self.window is None:
            return
        for method in ("showNormal", "raise", "requestActivate"):
            QMetaObject.invokeMethod(self.window, method)

    def window_visible(self) -> bool:
        return bool(self.window is not None and self.window.property("visible"))

    @Slot(str, str, bool)
    def notify(self, title: str, text: str, success: bool) -> None:
        """Balloon only when the window can't be seen (an in-window toast is used otherwise)."""
        if self.tray is None or self.window_visible():
            return
        from PySide6.QtWidgets import QSystemTrayIcon
        icon = QSystemTrayIcon.MessageIcon.Information if success else QSystemTrayIcon.MessageIcon.Warning
        self.tray.showMessage(title, text, icon, 6000)

    # ---- closing -----------------------------------------------------------------------------------------------
    def _should_hide(self) -> bool:
        if self.tray is None or self._force_exit:
            return False
        behavior = self._s("close_behavior", "tray_always")
        if behavior == "quit":
            return False
        if behavior == "tray_if_active":
            m = self._manager()
            return bool(m is not None and m.has_unfinished_work())
        return True

    @Slot(result=str)
    def closeDecision(self) -> str:  # noqa: N802
        """What the window's X button / Ctrl+Q should do: "hide", "confirm" (downloads running) or "quit"."""
        if self._should_hide():
            return "hide"
        m = self._manager()
        if m is not None and m.active_count > 0:
            return "confirm"
        return "quit"

    @Slot()
    def requestQuit(self) -> None:  # noqa: N802
        """Exit / Ctrl+Q / tray Exit: never hides to the tray."""
        self._force_exit = True
        if self.window is not None:
            QMetaObject.invokeMethod(self.window, "close")

    @Slot()
    def cancelQuit(self) -> None:  # noqa: N802
        self._force_exit = False

    @Slot()
    def quitNow(self) -> None:  # noqa: N802
        """Stop downloads (progress is kept on disk), flush history, then end the app."""
        from PySide6.QtWidgets import QApplication
        m = self._manager()
        if m is not None:
            try:
                m.shutdown(graceful_timeout_ms=5000)
            except Exception:  # noqa: BLE001
                pass
        if self.tray is not None:
            self.tray.hide()
        QApplication.instance().quit()
