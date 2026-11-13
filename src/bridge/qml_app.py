"""Create and run the Qt Quick interface (the new UI, alongside the widget UI)."""

import sys
from pathlib import Path
from typing import List, Optional, Tuple

from PySide6.QtCore import QObject, QUrl
from PySide6.QtQml import QQmlApplicationEngine, qmlRegisterSingletonInstance

from bridge.accessibility_bridge import AccessibilityBridge
from bridge.history_bridge import HistoryBridge
from bridge.queue_bridge import QueueBridge
from bridge.theme_bridge import ThemeBridge

QML_DIR = Path(__file__).resolve().parent.parent / "ui_qml"
MODULE = "MDU.Bridge"


class QmlApp:
    """Holds the engine and bridges so they live as long as the window."""

    def __init__(self, theme: str = "dark", profile: str = "balanced", motion_mode: str = "auto",
                 qml_dir: Optional[Path] = None, poll_accessibility_ms: int = 5000,
                 accessibility: Optional[AccessibilityBridge] = None, queue_service=None,
                 history_service=None):
        self.qml_dir = qml_dir or QML_DIR
        self.theme = ThemeBridge(theme, profile)
        self.accessibility = accessibility or AccessibilityBridge(motion_mode, poll_ms=poll_accessibility_ms)
        self.queue = QueueBridge(queue_service)
        self.history = HistoryBridge(history_service)
        if queue_service is not None and history_service is not None:
            self.history.connect_manager(queue_service.manager)
        self.theme.set_animate_colors(not self.accessibility.reducedMotion)
        self.accessibility.changed.connect(lambda: self.theme.set_animate_colors(not self.accessibility.reducedMotion))
        # Register the bridges BEFORE the engine exists. Registering Python types after an engine has
        # been created leaves QtQuick.Shapes unusable ("Cannot assign QQuickShapePath to list property").
        # One QmlApp per process: Qt keeps the first registration of a type name.
        self._register()
        self.engine = QQmlApplicationEngine()
        self.warnings: List[str] = []
        self.engine.warnings.connect(lambda ws: self.warnings.extend(w.toString() for w in ws))
        self.engine.addImportPath(str(self.qml_dir))

    def _register(self) -> None:
        qmlRegisterSingletonInstance(ThemeBridge, MODULE, 1, 0, "ThemeBridge", self.theme)
        qmlRegisterSingletonInstance(AccessibilityBridge, MODULE, 1, 0, "AccessibilityBridge", self.accessibility)
        qmlRegisterSingletonInstance(QueueBridge, MODULE, 1, 0, "QueueBridge", self.queue)
        qmlRegisterSingletonInstance(HistoryBridge, MODULE, 1, 0, "HistoryBridge", self.history)

    def load(self, main: str = "Main.qml") -> bool:
        self.engine.load(QUrl.fromLocalFile(str(self.qml_dir / main)))
        return bool(self.engine.rootObjects())

    @property
    def window(self) -> Optional[QObject]:
        roots = self.engine.rootObjects()
        return roots[0] if roots else None


def run(argv: Optional[List[str]] = None) -> int:
    """Entry point used by ``src/qml_main.py``."""
    from PySide6.QtWidgets import QApplication
    from PySide6.QtQuickControls2 import QQuickStyle
    argv = list(sys.argv if argv is None else argv)
    QQuickStyle.setStyle("Basic")          # fully custom-styled controls
    app = QApplication.instance() or QApplication(argv)
    app.setApplicationName("Media Downloader Ultra")
    try:
        from ui.fonts import load_bundled_fonts
        load_bundled_fonts()
    except Exception:  # noqa: BLE001 - fonts are optional
        pass
    theme, profile, motion = _saved_preferences()
    service = _make_queue_service(app)
    history = _make_history_service()
    qml = QmlApp(theme, profile, motion, queue_service=service, history_service=history)
    app.aboutToQuit.connect(qml.history.flush)
    if not qml.load():
        for warning in qml.warnings:
            print(warning, file=sys.stderr)
        return 1
    return app.exec()


def _make_history_service():
    try:
        from application.history_service import HistoryService
        from core.persistence import load_history, save_history
        return HistoryService(load_history, save_history)
    except Exception as exc:  # noqa: BLE001
        print(f"History unavailable: {exc}", file=sys.stderr)
        return None


def _make_queue_service(parent):
    """Real download engine for the QML UI. Falls back to None (empty preview queue) if it can't start."""
    try:
        from application.queue_service import QueueService
        from core.persistence import load_settings
        from core.queue_manager import QueueManager
        from ui.qt_bridge import init_scheduler
        manager = QueueManager(scheduler=init_scheduler(parent))
        settings = load_settings() or {}
        options = None
        try:
            from application.download_options import PanelOptions
            options = PanelOptions(settings)
        except Exception as exc:  # noqa: BLE001 - fall back to simple presets
            print(f"Full download options unavailable, using simple presets: {exc}", file=sys.stderr)
        return QueueService(manager, settings.get("folder") or None, options_source=options)
    except Exception as exc:  # noqa: BLE001
        print(f"Download engine unavailable, showing a preview queue: {exc}", file=sys.stderr)
        return None


def _saved_preferences() -> Tuple[str, str, str]:
    """Reuse the existing settings file: theme (dark/light/system) and any saved QML options."""
    theme, profile, motion = "dark", "balanced", "auto"
    try:
        from core.persistence import load_settings
        data = load_settings() or {}
        if data.get("theme") in ("dark", "light"):
            theme = data["theme"]
        profile = data.get("qml_effects", profile)
        motion = data.get("qml_motion", motion)
    except Exception:  # noqa: BLE001
        pass
    return theme, profile, motion
