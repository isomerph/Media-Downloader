"""The "Send finished files to the cloud" group on the Automation page (uses rclone; see core/system/rclone.py)."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.base import tr
from core.system import dependency_install, rclone
from ui.system.tools import run_in_background


class CloudUploadSettings(QWidget):
    """Switch, destination, copy-or-move, a test button and an install button. Writes into ``window.settings``."""

    def __init__(self, window, parent=None):
        super().__init__(parent)
        self._w = window
        settings = window.settings
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.enable_check = QCheckBox(tr("Send finished files to the cloud (needs rclone)", "MainWindow"))
        self.enable_check.setChecked(bool(settings.get("cloud_upload_enabled")))
        self.enable_check.toggled.connect(self._on_enabled)
        layout.addWidget(self.enable_check)

        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Destination:", "MainWindow")))
        self.dest_combo = QComboBox()
        self.dest_combo.setEditable(True)
        self.dest_combo.setAccessibleName(tr("Cloud destination", "MainWindow"))
        self.dest_combo.setCurrentText(settings.get("cloud_remote", "") or "")
        self.dest_combo.lineEdit().setPlaceholderText(tr("e.g. mydrive:Downloads", "MainWindow"))
        self.dest_combo.lineEdit().editingFinished.connect(self._on_destination)
        self.dest_combo.activated.connect(lambda _i: self._on_destination())
        row.addWidget(self.dest_combo, 1)
        self.mode_combo = QComboBox()
        self.mode_combo.setAccessibleName(tr("Copy or move to the cloud", "MainWindow"))
        self.mode_combo.addItem(tr("Keep my copy", "MainWindow"), "copy")
        self.mode_combo.addItem(tr("Move (delete my copy after upload)", "MainWindow"), "move")
        idx = self.mode_combo.findData(settings.get("cloud_upload_mode", "copy"))
        self.mode_combo.setCurrentIndex(max(0, idx))
        self.mode_combo.currentIndexChanged.connect(self._on_mode)
        row.addWidget(self.mode_combo)
        self.test_btn = QPushButton(tr("Test", "MainWindow"))
        self.test_btn.clicked.connect(self.test)
        row.addWidget(self.test_btn)
        self.install_btn = QPushButton(tr("Install rclone...", "MainWindow"))
        self.install_btn.clicked.connect(self._install)
        row.addWidget(self.install_btn)
        layout.addLayout(row)

        self.sites_edit = QPlainTextEdit()
        self.sites_edit.setAccessibleName(tr("Cloud folder for each site", "MainWindow"))
        self.sites_edit.setPlaceholderText(
            tr("One site per line, e.g.  example.com = Videos  (added to the destination folder)", "MainWindow")
        )
        self.sites_edit.setPlainText(settings.get("cloud_site_folders", "") or "")
        self.sites_edit.setMaximumHeight(72)
        self.sites_edit.textChanged.connect(self._on_sites)
        layout.addWidget(self.sites_edit)

        self.status = QLabel(
            tr(
                "Uses the accounts you set up with rclone config; this app never sees a password. "
                "Runs after the post-download command. Private downloads are never uploaded.",
                "MainWindow",
            )
        )
        self.status.setWordWrap(True)
        self.status.setProperty("role", "muted")
        layout.addWidget(self.status)
        self.refresh()

    # -- state ------------------------------------------------------------------------------------------------

    def refresh(self) -> None:
        """Show the install button only when rclone is missing, and fill the destination list."""
        found = bool(rclone.find_rclone())
        self.install_btn.setVisible(not found)
        self.test_btn.setEnabled(found)
        if found:
            run_in_background(rclone.list_remotes, on_done=self._fill_remotes, on_error=lambda _m: None)

    def _fill_remotes(self, names: list) -> None:
        current = self.dest_combo.currentText()
        self.dest_combo.blockSignals(True)
        self.dest_combo.clear()
        self.dest_combo.addItems([f"{n}:" for n in names])
        self.dest_combo.setCurrentText(current)
        self.dest_combo.blockSignals(False)

    def _save(self) -> None:
        self._w._save_settings_now()

    def _on_enabled(self, checked: bool) -> None:
        self._w.settings["cloud_upload_enabled"] = bool(checked)
        self._save()

    def _on_destination(self) -> None:
        text = self.dest_combo.currentText().strip()
        if text != (self._w.settings.get("cloud_remote") or ""):
            self._w.settings["cloud_remote"] = text
            self._save()

    def _on_sites(self) -> None:
        self._w.settings["cloud_site_folders"] = self.sites_edit.toPlainText()[:4000]
        self._save()

    def _on_mode(self) -> None:
        new_mode = self.mode_combo.currentData() or "copy"
        if new_mode == "move":
            # Confirmation dialog for move mode (R13)
            reply = QMessageBox.question(
                self,
                tr("Confirm Move Mode", "MainWindow"),
                tr(
                    "Move mode will DELETE your local file after a successful upload.\n\n"
                    "If the upload fails, your file is NOT deleted. Only on success.\n\n"
                    "Are you sure you want to enable Move mode?",
                    "MainWindow",
                ),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                # Revert to copy mode
                self.mode_combo.blockSignals(True)
                self.mode_combo.setCurrentIndex(self.mode_combo.findData("copy"))
                self.mode_combo.blockSignals(False)
                return
        self._w.settings["cloud_upload_mode"] = new_mode
        self._save()

    def set_from_settings(self, settings: dict) -> None:
        """Move the widgets to match ``settings`` (after a reset or restore) without writing anything back."""
        for widget in (self.enable_check, self.dest_combo, self.mode_combo):
            widget.blockSignals(True)
        self.enable_check.setChecked(bool(settings.get("cloud_upload_enabled")))
        self.dest_combo.setCurrentText(settings.get("cloud_remote", "") or "")
        self.mode_combo.setCurrentIndex(max(0, self.mode_combo.findData(settings.get("cloud_upload_mode", "copy"))))
        for widget in (self.enable_check, self.dest_combo, self.mode_combo):
            widget.blockSignals(False)

    # -- actions ----------------------------------------------------------------------------------------------

    def test(self) -> None:
        destination = self.dest_combo.currentText().strip()
        self.test_btn.setEnabled(False)
        self.status.setText(tr("Testing connection...", "MainWindow"))

        def finish(text: str) -> None:
            try:  # the settings page may be closed while rclone is still answering
                self.status.setText(text)
                self.test_btn.setEnabled(True)
            except RuntimeError:
                pass  # the widgets are already deleted; nothing to update

        def done(result: tuple[bool, str]) -> None:
            ok, message = result
            finish(tr("Connection OK: {message}", "MainWindow").format(message=message) if ok else message)

        run_in_background(lambda: rclone.check_remote(destination), on_done=done, on_error=finish)

    def _install(self) -> None:
        from ui.dialogs.dependency_wizard import DependencyWizard

        DependencyWizard([dependency_install.TOOLS["rclone"]], self._w.folder_edit.text(), self).exec()
        self.refresh()
