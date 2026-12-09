"""The "Make this my default download manager" window: a checklist of what is set up, with one button that fixes it."""

from __future__ import annotations

import time
from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core.base import APP_DATA_DIR, tr
from core.system import associations, defaults, integration


class DefaultSetupDialog(QDialog):
    """``settings`` is the live settings dict; ``save`` persists it; ``on_changed`` lets the app apply the new values."""

    def __init__(
        self,
        settings: dict,
        save: Callable[[dict], object],
        parent: QWidget | None = None,
        on_changed: Callable[[], None] | None = None,
        reg=None,
        host_installer=None,
    ):
        super().__init__(parent)
        self.settings, self._save, self._on_changed = settings, save, on_changed
        self._reg, self._host_installer = reg, host_installer
        self.setWindowTitle(tr("Make this my default download manager", "MainWindow"))
        self.setMinimumWidth(520)
        col = QVBoxLayout(self)
        intro = QLabel(
            tr(
                "One click sets up everything this app is allowed to set up. Windows and your browser keep the final say on a few items, and they are marked below.",
                "MainWindow",
            )
        )
        intro.setWordWrap(True)
        col.addWidget(intro)
        self.rows_box = QVBoxLayout()
        col.addLayout(self.rows_box)
        self.summary_label = QLabel()
        self.summary_label.setProperty("role", "caption")
        self.summary_label.setWordWrap(True)
        col.addWidget(self.summary_label)
        buttons = QHBoxLayout()
        self.make_default_btn = QPushButton(tr("Make this my default", "MainWindow"))
        self.make_default_btn.clicked.connect(self.make_default)
        self.default_apps_btn = QPushButton(tr("Open Default apps", "MainWindow"))
        self.default_apps_btn.clicked.connect(associations.open_default_apps)
        self.extension_btn = QPushButton(tr("Show extension folder", "MainWindow"))
        self.extension_btn.clicked.connect(self._show_extension)
        close = QPushButton(tr("Close", "MainWindow"))
        close.clicked.connect(self.accept)
        for b in (self.make_default_btn, self.default_apps_btn, self.extension_btn):
            buttons.addWidget(b)
        buttons.addStretch(1)
        buttons.addWidget(close)
        col.addLayout(buttons)
        supported = associations.supported() or reg is not None
        self.make_default_btn.setEnabled(supported)
        self.default_apps_btn.setEnabled(associations.supported())
        self.refresh()

    def checks(self):
        return defaults.collect(self.settings, self._reg)

    def refresh(self) -> None:
        while self.rows_box.count():
            item = self.rows_box.takeAt(0)
            widget = item.widget()
            if widget:
                widget.setParent(None)  # leave at once, so old and new rows never show together
                widget.deleteLater()
        rows = self.checks()
        self.rows = rows
        for check in rows:
            label = QLabel(
                ("✓  " if check.ok else "✗  ")
                + tr(check.label, "MainWindow")
                + (("  -  " + tr(check.detail, "MainWindow")) if check.detail else "")
            )
            label.setWordWrap(True)
            label.setProperty("setupKey", check.key)
            label.setProperty("ok", check.ok)
            self.rows_box.addWidget(label)
        self.summary_label.setText(tr(defaults.summary(rows), "MainWindow"))

    def make_default(self) -> dict:
        if getattr(self, "_busy", False):
            return {}  # a second click while the first is still working
        self._busy = True
        self.make_default_btn.setEnabled(False)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            errors = defaults.apply_fixes(self.settings, APP_DATA_DIR, self._reg, self._host_installer)
            saved = self._save(self.settings)
            if self._on_changed:
                self._on_changed()
        finally:
            QApplication.restoreOverrideCursor()
            self._busy = False
            self.make_default_btn.setEnabled(associations.supported() or self._reg is not None)
        self.refresh()
        notes = [f"{k}: {v}" for k, v in errors.items()]
        if saved is False:
            notes.append(tr("The settings could not be saved.", "MainWindow"))
        if notes:
            self.summary_label.setText(self.summary_label.text() + "\n" + "\n".join(notes))
        return errors

    def _show_extension(self) -> None:
        from core.utils import open_folder

        folder = integration.extension_dir()
        if folder.is_dir():
            open_folder(str(folder))
        else:
            self.summary_label.setText(tr("Extension folder: ", "MainWindow") + str(folder))


def maybe_nag(window, settings: dict, save: Callable[[dict], object]) -> bool:
    """Once a day at most, offer to fix what stopped working. Returns True if a toast was shown."""
    rows = defaults.collect(settings)
    if not defaults.should_nag(settings, rows):
        return False
    settings["defaults_last_nag"] = int(time.time())
    save(settings)
    window._toast(
        tr(
            "Some default download manager settings stopped working. Open File > Make this my default download manager.",
            "MainWindow",
        ),
        "warning",
    )
    return True
