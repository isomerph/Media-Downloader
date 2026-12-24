"""Site logins dialog and the per-download Properties dialog."""

from __future__ import annotations

from urllib.parse import urlsplit

from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from core.base import tr
from core.net import logins as L


class SiteLoginsDialog(QDialog):
    """Usernames and passwords for sites that need them (plain files via HTTP Basic, and yt-dlp sites)."""

    def __init__(self, parent=None, path=None):
        super().__init__(parent)
        self._path = path
        self.setWindowTitle(tr("Site logins", "SiteLogins"))
        self.resize(640, 440)
        self._logins = L.load_logins(path)
        layout = QVBoxLayout(self)
        note = QLabel(
            tr(
                "A login is sent only to the site it is saved for. Use *.example.com for every subdomain. "
                "Plain files use HTTP Basic sign-in. Passwords are encrypted for your Windows account, or kept in "
                "the system keychain on macOS and Linux; with no keychain they are only protected by the file's "
                "permissions.",
                "SiteLogins",
            )
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.storage_label = QLabel(L.storage_status()[1])
        self.storage_label.setWordWrap(True)
        self.storage_label.setAccessibleName(tr("Where passwords are kept", "SiteLogins"))
        layout.addWidget(self.storage_label)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(
            [tr("Site", "SiteLogins"), tr("Username", "SiteLogins"), tr("Password", "SiteLogins")]
        )
        self.table.setAccessibleName(tr("Saved logins", "SiteLogins"))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self._load_selected)
        layout.addWidget(self.table, 1)
        form = QFormLayout()
        self.host_edit = QLineEdit()
        self.host_edit.setPlaceholderText("downloads.example.com")
        self.host_edit.setAccessibleName(tr("Site", "SiteLogins"))
        self.user_edit = QLineEdit()
        self.user_edit.setAccessibleName(tr("Username", "SiteLogins"))
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.Password)
        self.password_edit.setAccessibleName(tr("Password", "SiteLogins"))
        form.addRow(tr("Site", "SiteLogins"), self.host_edit)
        form.addRow(tr("Username", "SiteLogins"), self.user_edit)
        form.addRow(tr("Password", "SiteLogins"), self.password_edit)
        layout.addLayout(form)
        row = QHBoxLayout()
        self.save_btn = QPushButton(tr("Save login", "SiteLogins"))
        self.save_btn.setProperty("variant", "tonal")
        self.save_btn.clicked.connect(self._save_entry)
        self.remove_btn = QPushButton(tr("Remove", "SiteLogins"))
        self.remove_btn.clicked.connect(self._remove_entry)
        row.addWidget(self.save_btn)
        row.addWidget(self.remove_btn)
        row.addStretch(1)
        layout.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.accept)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)
        self._fill()

    def note_error(self, error: Exception) -> None:
        from PySide6.QtWidgets import QMessageBox

        QMessageBox.warning(
            self,
            tr("Site logins", "SiteLogins"),
            tr("The logins could not be saved: {error}", "SiteLogins").format(error=error),
        )

    def _fill(self) -> None:
        self.table.clearSelection()
        self.table.setRowCount(len(self._logins))
        for row, login in enumerate(self._logins):
            self.table.setItem(row, 0, QTableWidgetItem(login["host"]))
            self.table.setItem(row, 1, QTableWidgetItem(login["username"]))
            self.table.setItem(row, 2, QTableWidgetItem("•" * 8 if login["password"] else ""))
        self.remove_btn.setEnabled(False)

    def _load_selected(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        self.remove_btn.setEnabled(bool(rows))
        if rows:
            login = self._logins[rows[0].row()]
            self.host_edit.setText(login["host"])
            self.user_edit.setText(login["username"])
            self.password_edit.setText(login["password"])

    def _save_entry(self) -> None:
        host, user = self.host_edit.text().strip(), self.user_edit.text()
        if not host or not user:
            return
        try:
            L.set_login(host, user, self.password_edit.text(), self._path)
        except OSError as error:
            self.note_error(error)
            return
        self._logins = L.load_logins(self._path)
        self._fill()
        self.host_edit.clear()
        self.user_edit.clear()
        self.password_edit.clear()

    def _remove_entry(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        try:
            L.remove_login(self._logins[rows[0].row()]["host"], self._path)
        except OSError as error:
            self.note_error(error)
            return
        self._logins = L.load_logins(self._path)
        self._fill()
        self.host_edit.clear()
        self.user_edit.clear()
        self.password_edit.clear()


class DownloadPropertiesDialog(QDialog):
    """Change one download: its address (to refresh an expired link), referer, speed limit, connections and login.

    ``values()`` gives ``{"url", "overrides", "login"}`` for QueueManager.edit_item. The login is never put in the queue;
    it is saved as the login for the site.
    """

    def __init__(self, item: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Download properties", "DownloadProperties"))
        self.resize(560, 0)
        options = dict(item.get("options") or {})
        self._direct = options.get("_job_kind") == "direct"
        self._options = options
        self._item = item
        layout = QVBoxLayout(self)
        intro = QLabel(
            tr(
                "Saving restarts this download. What was already downloaded is kept when the new address serves the same file.",
                "DownloadProperties",
            )
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        self.url_edit = QLineEdit(item.get("url", ""))
        self.url_edit.setAccessibleName(tr("Address", "DownloadProperties"))
        form.addRow(tr("Address", "DownloadProperties"), self.url_edit)
        headers = dict(options.get("direct_headers") or options.get("http_headers") or {})
        self.referer_edit = QLineEdit(headers.get("Referer", ""))
        self.referer_edit.setAccessibleName(tr("Referer", "DownloadProperties"))
        form.addRow(tr("Referer", "DownloadProperties"), self.referer_edit)
        self.agent_edit = QLineEdit(headers.get("User-Agent", ""))
        self.agent_edit.setAccessibleName(tr("User agent", "DownloadProperties"))
        form.addRow(tr("User agent", "DownloadProperties"), self.agent_edit)
        self.limit_spin = QSpinBox()
        self.limit_spin.setRange(0, 10_000_000)
        self.limit_spin.setSuffix(" KB/s")
        self.limit_spin.setSpecialValueText(tr("Unlimited", "DownloadProperties"))
        self.limit_spin.setValue(int(options.get("ratelimit") or 0) // 1024)
        self.limit_spin.setAccessibleName(tr("Speed limit", "DownloadProperties"))
        form.addRow(tr("Speed limit", "DownloadProperties"), self.limit_spin)
        self.connections_spin = QSpinBox()
        self.connections_spin.setRange(1, 32)
        self.connections_spin.setValue(int(options.get("direct_connections") or 8))
        self.connections_spin.setAccessibleName(tr("Connections", "DownloadProperties"))
        self.connections_spin.setEnabled(self._direct)
        if not self._direct:
            self.connections_spin.setToolTip(tr("Only plain files use several connections.", "DownloadProperties"))
        form.addRow(tr("Connections", "DownloadProperties"), self.connections_spin)
        self.user_edit = QLineEdit()
        self.user_edit.setAccessibleName(tr("Username", "DownloadProperties"))
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.Password)
        self.password_edit.setAccessibleName(tr("Password", "DownloadProperties"))
        self.user_edit.setPlaceholderText(tr("Leave empty to keep the saved login", "DownloadProperties"))
        form.addRow(tr("Username", "DownloadProperties"), self.user_edit)
        form.addRow(tr("Password", "DownloadProperties"), self.password_edit)
        layout.addLayout(form)
        self.login_note = QLabel("")
        self.login_note.setProperty("role", "muted")
        self.login_note.setWordWrap(True)
        layout.addWidget(self.login_note)
        self.url_edit.textChanged.connect(self._update_note)
        self._update_note()
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText(tr("Save and restart", "DownloadProperties"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _host(self) -> str:
        try:
            return urlsplit(L.strip_url_credentials(self.url_edit.text().strip())).hostname or ""
        except ValueError:
            return ""

    def _update_note(self) -> None:
        host = self._host()
        saved = L.login_for("https://" + host + "/") if host else None
        if saved:
            self.login_note.setText(
                tr("A login for {host} is saved (user {user}).", "DownloadProperties").format(host=host, user=saved[0])
            )
        else:
            self.login_note.setText(
                tr("The login is saved for {host} and used for every download from it.", "DownloadProperties").format(
                    host=host or "this site"
                )
            )

    def values(self) -> dict:
        headers = dict(self._options.get("direct_headers") or self._options.get("http_headers") or {})
        for key, edit in (("Referer", self.referer_edit), ("User-Agent", self.agent_edit)):
            text = edit.text().strip()
            if text:
                headers[key] = text
            else:
                headers.pop(key, None)
        overrides = {"ratelimit": (self.limit_spin.value() * 1024) or None}
        if self._direct:
            overrides["direct_headers"] = headers
            overrides["direct_connections"] = self.connections_spin.value()
        else:
            overrides["http_headers"] = headers or None
        login: tuple | None = None
        if self.user_edit.text():
            login = (self._host(), self.user_edit.text(), self.password_edit.text())
        return {"url": self.url_edit.text().strip(), "overrides": overrides, "login": login}


class SiteRulesDialog(QDialog):
    """Per-site rules: where files go, which queue, priority, a speed cap, and whether to virus-scan."""

    COLUMNS = ("host", "folder", "queue", "priority", "limit_kbps", "scan")

    def __init__(self, parent=None, path=None):
        super().__init__(parent)
        from core.downloads import siterules

        self._siterules = siterules
        self._path = path
        self.setWindowTitle(tr("Site rules", "SiteRules"))
        self.resize(820, 440)
        layout = QVBoxLayout(self)
        note = QLabel(
            tr(
                "A rule applies to every download from that site: plain files, videos, FTP and torrent links. "
                "Use *.example.com for every subdomain (it does not include example.com itself: add a rule for that too). "
                "Leave a cell empty to change nothing. A folder must be a full path. "
                "Priority: Low, Normal or High. Scan: always or never. Speed limit is in KiB/s. "
                "A folder you pick yourself for a download wins over the rule.",
                "SiteRules",
            )
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(
            [tr(h, "SiteRules") for h in ("Site", "Folder", "Queue", "Priority", "Limit KiB/s", "Scan")]
        )
        self.table.setAccessibleName(tr("Site rules", "SiteRules"))
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        layout.addWidget(self.table, 1)
        for rule in siterules.load_rules(path):
            self._add_row(rule)
        buttons = QHBoxLayout()
        add = QPushButton(tr("Add rule", "SiteRules"))
        add.clicked.connect(lambda: self._add_row({}))
        remove = QPushButton(tr("Remove selected", "SiteRules"))
        remove.clicked.connect(self._remove)
        buttons.addWidget(add)
        buttons.addWidget(remove)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        box.accepted.connect(self._save)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

    def _add_row(self, rule: dict) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        for col, key in enumerate(self.COLUMNS):
            value = rule.get(key, "")
            self.table.setItem(row, col, QTableWidgetItem("" if value in (None, 0) else str(value)))

    def _remove(self) -> None:
        for row in sorted({i.row() for i in self.table.selectedItems()}, reverse=True):
            self.table.removeRow(row)

    def rules(self) -> list:
        out = []
        for row in range(self.table.rowCount()):
            raw = {
                key: (self.table.item(row, col).text().strip() if self.table.item(row, col) else "")
                for col, key in enumerate(self.COLUMNS)
            }
            rule = self._siterules.clean_rule(raw)
            if rule:
                out.append(rule)
        return out

    def _save(self) -> None:
        if self._siterules.save_rules(self.rules(), self._path):
            self.accept()
        else:
            from PySide6.QtWidgets import QMessageBox

            QMessageBox.warning(
                self,
                tr("Site rules", "SiteRules"),
                tr("The rules could not be saved (at most 200 rules).", "SiteRules"),
            )
