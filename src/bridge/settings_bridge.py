"""Python <-> QML bridge for everyday saved settings."""
from typing import Optional

from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot

from application.settings_service import SettingsService


class SettingsBridge(QObject):
    changed = Signal()
    message = Signal(str)

    def __init__(self, service: Optional[SettingsService] = None, parent=None):
        super().__init__(parent)
        self._service = service

    @Property("QVariantList", constant=True)
    def specs(self):
        return self._service.specs() if self._service else []

    @Property("QVariantMap", notify=changed)
    def values(self):
        return self._service.values() if self._service else {}

    @Property("QVariantList", constant=True)
    def groups(self):
        return self._service.groups() if self._service else []

    @Property(bool, constant=True)
    def available(self) -> bool:
        return self._service is not None

    @Slot(str, "QVariant")
    def setValue(self, key: str, value) -> None:  # noqa: N802
        if self._service is None:
            self.message.emit("Settings aren't connected in this preview.")
            return
        result = self._service.set(key, value)
        if result["error"]:
            self.message.emit(result["error"])
        self.changed.emit()

    @Slot(str)
    def setFolderUrl(self, url: str) -> None:  # noqa: N802
        path = QUrl(url).toLocalFile() or url
        if path:
            self.setValue("folder", path)

    @Slot(str, str)
    def setPathUrl(self, key: str, url: str) -> None:  # noqa: N802
        """File / folder pickers hand back file:// URLs; store the local path."""
        path = QUrl(url).toLocalFile() or url
        if path:
            self.setValue(key, path)

    @Slot()
    def resetAll(self) -> None:  # noqa: N802
        if self._service is None:
            return
        n = self._service.reset_all()
        self.changed.emit()
        self.message.emit(f"Restored {n} settings to their defaults.")
