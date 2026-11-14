"""Opens the data-driven editor dialogs (see application.editors) for QML."""
from typing import Optional

from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot

from application.editors import EditorRegistry


class EditorBridge(QObject):
    opened = Signal()        # a schema is ready in `schema`
    saved = Signal(str)      # editor name
    message = Signal(str)

    def __init__(self, registry: Optional[EditorRegistry] = None, parent=None):
        super().__init__(parent)
        self._registry = registry or EditorRegistry()
        self._schema = {}

    @Property("QVariantMap", notify=opened)
    def schema(self):
        return self._schema

    @Property("QStringList", constant=True)
    def names(self):
        return self._registry.names()

    @Slot(str, result=bool)
    def open(self, name: str) -> bool:
        editor = self._registry.get(name)
        if editor is None:
            self.message.emit("That editor isn't available.")
            return False
        self._schema = editor.open()
        self.opened.emit()
        return True

    @Slot(str, "QVariantMap", result="QVariantMap")
    def save(self, name: str, data) -> dict:
        editor = self._registry.get(name)
        if editor is None:
            return {"ok": False, "error": "That editor isn't available."}
        result = editor.save(dict(data))
        if result.get("ok"):
            self.saved.emit(name)
        return result

    @Slot(str, result=str)
    def localPath(self, url: str) -> str:  # noqa: N802
        return QUrl(url).toLocalFile() or url
