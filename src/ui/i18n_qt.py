"""Installs a Qt-backed translator into core.i18n. Call from ui.main
once QApplication exists."""
from PySide6.QtCore import QCoreApplication

from core import i18n as _core_i18n


def install() -> None:
    _core_i18n.set_translator(
        lambda text, context="App": QCoreApplication.translate(context, text)
    )