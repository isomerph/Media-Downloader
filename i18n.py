"""
Minimal translation scaffold.

tr() wraps Qt's QCoreApplication.translate, which is what
pyside6-lupdate scans for and what a loaded QTranslator hooks into -
so once this app ships .ts/.qm files, tr() calls work with no further
code changes. Until then it just returns `text` unchanged.

Usage:
    from i18n import tr
    QLabel(tr("Save location"))

`context` groups strings for translators (by convention, the class or
module name); the default is fine for most standalone labels.

NOTE: only a representative slice of the app's strings has been
migrated to tr() so far (see main.py's menu bar, options_panel.py,
etc.) - some hardcoded literals and most dynamic f-strings still need
the same treatment before translation is usable end-to-end.
"""

from PySide6.QtCore import QCoreApplication


def tr(text: str, context: str = "App") -> str:
    return QCoreApplication.translate(context, text)