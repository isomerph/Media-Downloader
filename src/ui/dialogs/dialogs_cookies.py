"""Cookie and download profile dialogs.

Split out of dialogs_basic.py; everything here is still importable from dialogs_basic."""

import uuid
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.base import (
    BROWSER_LOGIN_COOKIES_DIR,
    COOKIE_PROFILE_BROWSER_MAP,
    COOKIE_PROFILE_FILE_OPTION,
    COOKIE_PROFILE_SOURCE_OPTIONS,
    load_cookie_profiles,
    load_download_profiles,
    logger,
    save_cookie_profiles,
    save_download_profiles,
    tr,
)
from core.formatting import format_timestamp_localized
from core.utils import (
    cookie_profile_expiry_info,
)
from ui.dialogs.dialogs_common import _muted


class CookieProfileEditDialog(QDialog):
    """Add or edit a single saved cookie profile. Mirrors the fields the
    old quick-pick cookie controls in options_panel.py already collect
    (source + file path, or source + browser), just under a name so it
    can be saved and reused across sessions/sites instead of re-entered
    every time."""

    def __init__(self, profile: dict | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Edit Cookie Profile", "Dialogs") if profile else tr("New Cookie Profile", "Dialogs"))
        self.setMinimumWidth(380)
        self._profile = dict(profile) if profile else {}

        form = QFormLayout(self)

        self.name_edit = QLineEdit(self._profile.get("name", ""))
        form.addRow("Name:", self.name_edit)

        self.source_combo = QComboBox()
        self.source_combo.addItems(COOKIE_PROFILE_SOURCE_OPTIONS)
        if self._profile.get("source") in COOKIE_PROFILE_SOURCE_OPTIONS:
            self.source_combo.setCurrentText(self._profile["source"])
        self.source_combo.currentTextChanged.connect(self._on_source_changed)
        form.addRow("Source:", self.source_combo)

        file_row = QHBoxLayout()
        self.file_edit = QLineEdit(self._profile.get("file_path", ""))
        file_row.addWidget(self.file_edit, 1)
        browse_btn = QPushButton(tr("Browse...", "Dialogs"))
        browse_btn.clicked.connect(self._browse_file)
        file_row.addWidget(browse_btn)
        self.file_row_widget = QWidget()
        self.file_row_widget.setLayout(file_row)
        form.addRow("Cookies file:", self.file_row_widget)

        self.browser_profile_edit = QLineEdit(self._profile.get("browser_profile", ""))
        self.browser_profile_edit.setPlaceholderText(tr("Default profile (leave blank)", "Dialogs"))
        form.addRow("Browser profile:", self.browser_profile_edit)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton(tr("Cancel", "Dialogs"))
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)
        save_btn = QPushButton(tr("Save", "Dialogs"))
        save_btn.setProperty("variant", "accent")
        save_btn.clicked.connect(self._save)
        btn_row.addWidget(save_btn)
        form.addRow(btn_row)

        self._on_source_changed(self.source_combo.currentText())
        self.finished.connect(self.deleteLater)

    def _on_source_changed(self, source: str) -> None:
        is_file = source == COOKIE_PROFILE_FILE_OPTION
        self.file_row_widget.setEnabled(is_file)
        self.browser_profile_edit.setEnabled(not is_file)

    def _browse_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Select cookies file")
        if path:
            self.file_edit.setText(path)

    def _save(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, tr("Name required", "Dialogs"), tr("Give this cookie profile a name.", "Dialogs"))
            return
        source = self.source_combo.currentText()
        if source == COOKIE_PROFILE_FILE_OPTION and not self.file_edit.text().strip():
            QMessageBox.warning(
                self, tr("File required", "Dialogs"), tr("Pick a cookies file for this profile.", "Dialogs")
            )
            return

        self._profile["id"] = self._profile.get("id") or uuid.uuid4().hex[:12]
        self._profile["name"] = name
        self._profile["source"] = source
        if source == COOKIE_PROFILE_FILE_OPTION:
            self._profile["file_path"] = self.file_edit.text().strip()
            self._profile.pop("browser", None)
            self._profile.pop("browser_profile", None)
        else:
            self._profile["browser"] = COOKIE_PROFILE_BROWSER_MAP.get(source)
            self._profile["browser_profile"] = self.browser_profile_edit.text().strip()
            self._profile.pop("file_path", None)
        self.accept()

    def result_profile(self) -> dict:
        return self._profile


class CookieProfilesDialog(QDialog):
    """Manage the saved cookie-profile list: add, edit, duplicate,
    delete. options_panel.py reloads its profile combo after this
    dialog closes, same pattern as reloading command templates."""

    profiles_changed = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Cookie Profiles", "Dialogs"))
        self.resize(420, 380)
        self.profiles = load_cookie_profiles()

        layout = QVBoxLayout(self)
        layout.addWidget(
            _muted(
                "Save cookies for different sites/accounts so you can switch "
                "between them instead of re-picking a file or browser each time."
            )
        )

        self.list_widget = QListWidget()
        self.list_widget.itemDoubleClicked.connect(lambda _i: self._edit_selected())
        layout.addWidget(self.list_widget, 1)

        btn_row = QHBoxLayout()
        add_btn = QPushButton(tr("Add...", "Dialogs"))
        add_btn.clicked.connect(self._add)
        btn_row.addWidget(add_btn)
        edit_btn = QPushButton(tr("Edit...", "Dialogs"))
        edit_btn.clicked.connect(self._edit_selected)
        btn_row.addWidget(edit_btn)
        dup_btn = QPushButton(tr("Duplicate", "Dialogs"))
        dup_btn.clicked.connect(self._duplicate_selected)
        btn_row.addWidget(dup_btn)
        del_btn = QPushButton(tr("Delete", "Dialogs"))
        del_btn.setProperty("variant", "danger")
        del_btn.clicked.connect(self._delete_selected)
        btn_row.addWidget(del_btn)
        btn_row.addStretch(1)
        close_btn = QPushButton(tr("Close", "Dialogs"))
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

        self._refresh_list()
        self.finished.connect(self.deleteLater)

    def _refresh_list(self) -> None:
        self.list_widget.clear()
        for profile in self.profiles:
            detail = profile.get("file_path") or profile.get("browser") or ""
            label = f"{profile.get('name', 'Unnamed')}  ({profile.get('source', '?')}: {detail})"

            expiry = cookie_profile_expiry_info(profile)
            item = QListWidgetItem()
            if expiry:
                date_str = format_timestamp_localized(expiry["earliest_expiry"])
                if expiry["expired"]:
                    label += "  \u2014 \u26a0 " + tr("expired {date}", "CookieProfiles").format(date=date_str)
                    item.setForeground(QColor("#B3261E"))
                else:
                    label += "  \u2014 " + tr("expires {date}", "CookieProfiles").format(date=date_str)
            item.setText(label)
            item.setData(Qt.UserRole, profile.get("id"))
            self.list_widget.addItem(item)

    def _selected_profile(self) -> dict | None:
        item = self.list_widget.currentItem()
        if not item:
            return None
        profile_id = item.data(Qt.UserRole)
        return next((p for p in self.profiles if p.get("id") == profile_id), None)

    def _add(self) -> None:
        dlg = CookieProfileEditDialog(parent=self)
        if dlg.exec() == QDialog.Accepted:
            self.profiles.append(dlg.result_profile())
            save_cookie_profiles(self.profiles)
            self._refresh_list()
            self.profiles_changed.emit()

    def _edit_selected(self) -> None:
        profile = self._selected_profile()
        if not profile:
            QMessageBox.information(self, tr("Edit profile", "Dialogs"), tr("Select a profile first.", "Dialogs"))
            return
        dlg = CookieProfileEditDialog(profile, parent=self)
        if dlg.exec() == QDialog.Accepted:
            updated = dlg.result_profile()
            self.profiles = [updated if p.get("id") == updated.get("id") else p for p in self.profiles]
            save_cookie_profiles(self.profiles)
            self._refresh_list()
            self.profiles_changed.emit()

    def _duplicate_selected(self) -> None:
        profile = self._selected_profile()
        if not profile:
            QMessageBox.information(self, tr("Duplicate profile", "Dialogs"), tr("Select a profile first.", "Dialogs"))
            return
        copy = dict(profile)
        copy["id"] = uuid.uuid4().hex[:12]
        copy["name"] = f"{profile.get('name', 'Unnamed')} (copy)"
        self.profiles.append(copy)
        save_cookie_profiles(self.profiles)
        self._refresh_list()
        self.profiles_changed.emit()

    def _delete_selected(self) -> None:
        profile = self._selected_profile()
        if not profile:
            QMessageBox.information(self, tr("Delete profile", "Dialogs"), tr("Select a profile first.", "Dialogs"))
            return
        reply = QMessageBox.question(
            self,
            tr("Delete profile", "Dialogs"),
            tr("Delete '{name}'?", "Dialogs").format(name=profile.get("name", "Unnamed")),
        )
        if reply != QMessageBox.Yes:
            return

        # If this profile references a cookies file we created - i.e.
        # one written by the in-app login browser, under
        # BROWSER_LOGIN_COOKIES_DIR - remove that file too. Leaving it
        # behind orphans a live-credential file on disk that nothing
        # in the UI points at any more, which is exactly the kind of
        # silent credential leak this dialog exists to prevent.
        #
        # Files outside our managed directory are deliberately NOT
        # deleted: a user who pointed a profile at their own
        # ~/secrets/cookies.txt (or wherever) may still want that file
        # for other tools, and it wasn't ours to remove.
        if profile.get("source") == COOKIE_PROFILE_FILE_OPTION:
            file_path = profile.get("file_path") or ""
            if file_path:
                try:
                    resolved = Path(file_path).resolve()
                    managed_root = BROWSER_LOGIN_COOKIES_DIR.resolve()
                    shared = any(
                        p is not profile and p.get("file_path") and Path(p["file_path"]).resolve() == resolved
                        for p in self.profiles
                    )  # a duplicated profile points at the same file; keep it while another profile uses it
                    if managed_root in resolved.parents and resolved.is_file() and not shared:
                        resolved.unlink()
                except OSError as error:
                    # Best-effort: the profile is gone either way, but
                    # log the leftover so a user grepping the log after
                    # a disk-full or permissions issue has a pointer.
                    logger.warning(
                        f"Deleted cookie profile {profile.get('name')!r} but could not "
                        f"remove its cookie file {file_path!r}: {error}"
                    )

        self.profiles = [p for p in self.profiles if p.get("id") != profile.get("id")]
        save_cookie_profiles(self.profiles)
        self._refresh_list()
        self.profiles_changed.emit()


class DownloadProfilesDialog(QDialog):
    """Rename or remove saved download profiles."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Download Profiles", "Dialogs"))
        self.resize(420, 360)
        self.profiles = load_download_profiles()

        layout = QVBoxLayout(self)
        layout.addWidget(_muted(tr("Double-click a profile name to rename it.", "Dialogs")))
        self.list_widget = QListWidget()
        self.list_widget.itemChanged.connect(self._rename_profile)
        layout.addWidget(self.list_widget, 1)

        buttons = QHBoxLayout()
        delete_btn = QPushButton(tr("Delete", "Dialogs"))
        delete_btn.setProperty("variant", "danger")
        delete_btn.clicked.connect(self._delete_selected)
        buttons.addWidget(delete_btn)
        buttons.addStretch(1)
        close_btn = QPushButton(tr("Close", "Dialogs"))
        close_btn.clicked.connect(self.accept)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)
        self._refresh_list()
        self.finished.connect(self.deleteLater)

    def _refresh_list(self) -> None:
        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        for profile in self.profiles:
            item = QListWidgetItem(profile["name"])
            item.setData(Qt.UserRole, profile["id"])
            item.setFlags(item.flags() | Qt.ItemIsEditable)
            self.list_widget.addItem(item)
        self.list_widget.blockSignals(False)

    def _rename_profile(self, item: QListWidgetItem) -> None:
        profile_id = item.data(Qt.UserRole)
        name = item.text().strip()
        if not name:
            self._refresh_list()
            return
        if any(
            p["id"] != profile_id and p.get("name", "").strip().casefold() == name.casefold() for p in self.profiles
        ):
            QMessageBox.warning(
                self, tr("Name in use", "Dialogs"), tr("Another profile already has that name.", "Dialogs")
            )
            self._refresh_list()
            return
        for profile in self.profiles:
            if profile["id"] == profile_id:
                profile["name"] = name
                break
        save_download_profiles(self.profiles)

    def _delete_selected(self) -> None:
        item = self.list_widget.currentItem()
        if item is None:
            return
        profile_id = item.data(Qt.UserRole)
        self.profiles = [profile for profile in self.profiles if profile["id"] != profile_id]
        save_download_profiles(self.profiles)
        self._refresh_list()
