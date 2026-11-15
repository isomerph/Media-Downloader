"""Create and run the Qt Quick interface (the new UI, alongside the widget UI)."""

import sys
from pathlib import Path
from typing import List, Optional, Tuple

from PySide6.QtCore import QObject, QUrl
from PySide6.QtQml import QQmlApplicationEngine, qmlRegisterSingletonInstance

from bridge.accessibility_bridge import AccessibilityBridge
from bridge.analyze_bridge import AnalyzeBridge
from bridge.app_bridge import AppBridge
from bridge.engine_bridge import EngineBridge
from bridge.tray_bridge import TrayBridge
from application.app_actions import AppActions
from bridge.history_bridge import HistoryBridge
from bridge.queue_bridge import QueueBridge
from bridge.settings_bridge import SettingsBridge
from bridge.editor_bridge import EditorBridge
from bridge.dialog_bridge import DialogBridge
from bridge.tools_bridge import ToolsBridge
from bridge.insights_bridge import InsightsBridge
from bridge.theme_bridge import ThemeBridge

QML_DIR = Path(__file__).resolve().parent.parent / "ui_qml"
MODULE = "MDU.Bridge"


class QmlApp:
    """Holds the engine and bridges so they live as long as the window."""

    def __init__(self, theme: str = "dark", profile: str = "balanced", motion_mode: str = "auto",
                 qml_dir: Optional[Path] = None, poll_accessibility_ms: int = 5000,
                 accessibility: Optional[AccessibilityBridge] = None, queue_service=None,
                 history_service=None, analyze_service=None, settings_service=None, editor_registry=None,
                 tools=None, thumbs=None):
        self.qml_dir = qml_dir or QML_DIR
        self.theme = ThemeBridge(theme, profile)
        self.accessibility = accessibility or AccessibilityBridge(motion_mode, poll_ms=poll_accessibility_ms)
        self.queue = QueueBridge(queue_service)
        self.history = HistoryBridge(history_service, thumbs=thumbs)
        self.analyze = AnalyzeBridge(analyze_service, queue_service, settings_service)
        self.settings = SettingsBridge(settings_service)
        self.editors = EditorBridge(editor_registry)
        self.dialogs = DialogBridge()
        self.queue.dialogs = self.dialogs
        self.history.dialogs = self.dialogs
        self.history.queue_service = queue_service
        self.analyze.dialogs = self.dialogs
        self.app = AppBridge(AppActions(queue_service, settings_service), self.dialogs, self.analyze, self.queue, settings_service)
        self.app.changed.connect(self.settings.changed)
        self.history.linksRequested.connect(self.app.linksReady)
        self.history.linksRequested.connect(lambda _t: self.app.pageRequested.emit(0))
        self.engine_bridge = EngineBridge(queue_service, settings_service, self.dialogs)
        self.settings.changed.connect(self.engine_bridge.refresh)
        self.tray = TrayBridge(queue_service, settings_service)
        self.engine_bridge.notificationRequested.connect(self.tray.notify)
        self.tools = tools if tools is not None else ToolsBridge(
            history_service, self.history, queue_service, load_subs=lambda: [], save_subs=lambda s: True)
        self.tools.dialogs = self.dialogs
        self.tools.linksRequested.connect(self.app.linksReady)
        self.tools.linksRequested.connect(lambda _t: self.app.pageRequested.emit(0))
        self.insights = InsightsBridge(history_service, queue_service, settings_service, self.dialogs)
        self.insights.message.connect(self.app.message)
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
        qmlRegisterSingletonInstance(AnalyzeBridge, MODULE, 1, 0, "AnalyzeBridge", self.analyze)
        qmlRegisterSingletonInstance(SettingsBridge, MODULE, 1, 0, "SettingsBridge", self.settings)
        qmlRegisterSingletonInstance(EditorBridge, MODULE, 1, 0, "EditorBridge", self.editors)
        qmlRegisterSingletonInstance(DialogBridge, MODULE, 1, 0, "DialogBridge", self.dialogs)
        qmlRegisterSingletonInstance(ToolsBridge, MODULE, 1, 0, "ToolsBridge", self.tools)
        qmlRegisterSingletonInstance(InsightsBridge, MODULE, 1, 0, "InsightsBridge", self.insights)
        qmlRegisterSingletonInstance(AppBridge, MODULE, 1, 0, "AppBridge", self.app)
        qmlRegisterSingletonInstance(EngineBridge, MODULE, 1, 0, "EngineBridge", self.engine_bridge)
        qmlRegisterSingletonInstance(TrayBridge, MODULE, 1, 0, "TrayBridge", self.tray)

    def load(self, main: str = "Main.qml") -> bool:
        self.engine.load(QUrl.fromLocalFile(str(self.qml_dir / main)))
        return bool(self.engine.rootObjects())

    @property
    def window(self) -> Optional[QObject]:
        if getattr(self, "_window_ref", None) is None:
            roots = self.engine.rootObjects()
            # Keep one Python wrapper alive: PySide can free the C++ window when a temporary wrapper is dropped.
            self._window_ref = roots[0] if roots else None
        return self._window_ref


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
    analyzer = None
    if service is not None:
        if history is not None:
            service.history_lookup = lambda: history.entries
        try:
            from application.analyze_service import AnalyzeService
            src = service.options_source
            analyzer = AnalyzeService(cookie_opts=(lambda: src.panel.cookie_ydl_options()) if src else None)
        except Exception as exc:  # noqa: BLE001
            print(f"Analyse step unavailable: {exc}", file=sys.stderr)
    settings_service = _make_settings_service(service)
    thumbs = None
    try:
        from application.thumbnails import ThumbnailStore
        thumbs = ThumbnailStore()
        if service is not None:
            service.thumbs = thumbs
    except Exception as exc:  # noqa: BLE001
        print(f"Thumbnail cache unavailable: {exc}", file=sys.stderr)
    tools = None
    try:
        from bridge.tools_bridge import ToolsBridge
        tools = ToolsBridge(history, None, service,
                            cookie_opts=(lambda: service.options_source.panel.cookie_ydl_options())
                            if service is not None and service.options_source else None)
    except Exception as exc:  # noqa: BLE001
        print(f"Tools unavailable: {exc}", file=sys.stderr)
    qml = QmlApp(theme, profile, motion, queue_service=service, history_service=history,
                 analyze_service=analyzer, settings_service=settings_service, tools=tools, thumbs=thumbs,
                 editor_registry=_make_editor_registry(settings_service))
    _THEME_BRIDGE[0] = qml.theme
    if settings_service is not None:
        def _remember_theme(name: str) -> None:
            settings_service.set("theme_mode", "manual")
            settings_service.set("dark_mode", name == "dark")
            qml.settings.changed.emit()
        qml.theme.userThemeChanged.connect(_remember_theme)
    if settings_service is not None:
        _apply_appearance(settings_service.settings)
    if qml.tools is tools and tools is not None:
        tools._hbridge = qml.history
    app.aboutToQuit.connect(qml.history.flush)
    qml.engine_bridge.install()
    qml.tray.install(qml.window)
    app.aboutToQuit.connect(qml.history.flush)
    try:
        from core.persistence import mark_session_active
        mark_session_active()
    except Exception:  # noqa: BLE001
        pass
    app.aboutToQuit.connect(qml.engine_bridge.shutdown)
    from PySide6.QtCore import QTimer
    QTimer.singleShot(800, qml.engine_bridge.checkSavedState)
    qml.tools.startTimer()
    QTimer.singleShot(1500, qml.insights.checkFirstRun)
    if not qml.load():
        for warning in qml.warnings:
            print(warning, file=sys.stderr)
        return 1
    return app.exec()


_THEME_BRIDGE = [None]


def _apply_appearance(settings: dict) -> None:
    """Push the saved appearance settings into the live ThemeBridge (no-op until it exists)."""
    theme = _THEME_BRIDGE[0]
    if theme is None:
        return
    system_dark = system_accent = wallpaper_accent = None
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication
        scheme = QGuiApplication.styleHints().colorScheme()
        if scheme != Qt.ColorScheme.Unknown:
            system_dark = scheme == Qt.ColorScheme.Dark
    except Exception:  # noqa: BLE001
        pass
    try:
        from core import dynamic_color
        if settings.get("accent_source") == "system":
            system_accent = dynamic_color.windows_accent()
        elif settings.get("accent_source") == "wallpaper":
            path = dynamic_color.wallpaper_path()
            if path:
                from bridge import palette
                wallpaper_accent = palette.extract_accent(path)
    except Exception:  # noqa: BLE001
        pass
    theme.apply_settings(settings, system_dark, system_accent, wallpaper_accent)


def _make_editor_registry(settings_service):
    """Every list/table editor the classic window opens as a dialog."""
    from application import editors
    reg = editors.EditorRegistry()
    if settings_service is not None:
        raw = settings_service.raw
        reg.add(editors.BandwidthEditor(raw, settings_service.set_raw))
        reg.add(editors.SubtitleLanguagesEditor(lambda: raw("sub_lang", ""), lambda v: settings_service.set("sub_lang", v)))
        reg.add(editors.PostRulesEditor(lambda: raw("post_download_rules", []), lambda v: settings_service.set_raw("post_download_rules", v)))
    for cls in (editors.UrlRulesEditor, editors.IgnoredLinksEditor, editors.SiteProfilesEditor,
                editors.CookieProfilesEditor, editors.DownloadProfilesEditor):
        reg.add(cls())
    return reg


def _make_settings_service(queue_service):
    try:
        from application.settings_service import SettingsService
        from core.persistence import load_settings, save_settings

        def apply(settings: dict) -> None:
            _apply_appearance(settings)
            if queue_service is None:
                return
            queue_service.manager.set_max_concurrent(int(settings.get("max_concurrent_downloads") or 2))
            if settings.get("folder"):
                from pathlib import Path
                queue_service.default_folder = Path(settings["folder"])
            if queue_service.options_source is not None:
                queue_service.options_source.reload(settings)
        service = SettingsService(load_settings, save_settings, apply)
        apply(service.settings)
        return service
    except Exception as exc:  # noqa: BLE001
        print(f"Settings unavailable: {exc}", file=sys.stderr)
        return None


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
