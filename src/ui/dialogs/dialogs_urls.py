"""URL preview, URL rules and ignored links dialogs.

Split out of dialogs_basic.py; everything here is still importable from dialogs_basic."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.base import (
    load_ignored_urls,
    load_url_rules,
    save_ignored_urls,
    save_url_rules,
    tr,
)
from core.downloads.playlist_selection import preview_url_batch as _preview_url_batch
from core.utils import (
    detect_url_type,
    normalize_host_rule,
    normalize_url,
    validate_url,
)
from ui.dialogs.dialogs_common import _guarded, _muted
from ui.system.tools import run_in_background


class URLPreviewDialog(QDialog):
    def __init__(self, urls: list, parent: QWidget | None = None, proxy: str = ""):
        super().__init__(parent)
        self.setWindowTitle(tr("URL Preview", "Dialogs"))
        self.resize(900, 480)
        self.urls = list(urls)
        self.results = []
        # Stored so the redirect-expansion worker uses the same proxy
        # the download itself would use. Without this, "Preview /
        # Normalize..." exposed the user's real IP to the shortener
        # and every host in the redirect chain, regardless of what the
        # Options panel had configured.
        self._proxy = proxy

        layout = QVBoxLayout(self)
        self.table = QTableWidget(len(self.urls), 4)
        self.table.setHorizontalHeaderLabels(
            [
                tr("Original", "Dialogs"),
                tr("Normalized", "Dialogs"),
                tr("Redirect target", "Dialogs"),
                tr("Type", "Dialogs"),
            ]
        )
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        for row, url in enumerate(self.urls):
            valid, checked = validate_url(url)
            normalized = normalize_url(checked) if valid else url
            for column, value in enumerate(
                (url, normalized, tr("Checking...", "Dialogs"), detect_url_type(normalized))
            ):
                self.table.setItem(row, column, QTableWidgetItem(value))
        layout.addWidget(self.table, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.use_normalized_button = QPushButton(tr("Use Normalized", "Dialogs"))
        self.use_normalized_button.clicked.connect(self._accept_normalized)
        buttons.addWidget(self.use_normalized_button)
        self.use_redirected_button = QPushButton(tr("Use Redirect Targets", "Dialogs"))
        self.use_redirected_button.setEnabled(False)
        self.use_redirected_button.clicked.connect(self._accept_redirected)
        buttons.addWidget(self.use_redirected_button)
        close_button = QPushButton(tr("Close", "Dialogs"))
        close_button.clicked.connect(self.reject)
        buttons.addWidget(close_button)
        layout.addLayout(buttons)

        self._selected_urls = []
        self.finished.connect(self.deleteLater)
        run_in_background(
            _preview_url_batch,
            self.urls,
            self._proxy,
            on_done=_guarded(self, self._show_results),
            on_error=_guarded(self, self._show_error),
        )

    def _show_error(self, message: str) -> None:
        for row in range(self.table.rowCount()):
            self.table.setItem(row, 2, QTableWidgetItem(tr("Check failed: {err}", "Dialogs").format(err=message)))

    def _show_results(self, results: list) -> None:
        self.results = results
        for row, result in enumerate(results):
            values = (
                result["original"],
                result["normalized"],
                result["redirected"],
                result["url_type"],
            )
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(value))
        self.use_redirected_button.setEnabled(bool(results))

    def _accept_normalized(self) -> None:
        self._selected_urls = (
            [result["normalized"] for result in self.results]
            if self.results
            else [normalize_url(validate_url(url)[1]) if validate_url(url)[0] else url for url in self.urls]
        )
        self.accept()

    def _accept_redirected(self) -> None:
        self._selected_urls = [result["redirected"] for result in self.results]
        self.accept()

    def selected_urls(self) -> list:
        return self._selected_urls


class URLRulesDialog(QDialog):
    rules_changed = Signal(dict)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("URL Allowlist and Blocklist", "Dialogs"))
        self.resize(560, 620)
        self.rules = load_url_rules()

        layout = QVBoxLayout(self)
        layout.addWidget(
            _muted(
                tr(
                    "Use one host per line. Subdomains match automatically; the blocklist always takes precedence.",
                    "Dialogs",
                )
            )
        )
        self.allowlist_edit = QPlainTextEdit("\n".join(self.rules["allowlist"]))
        self.allowlist_edit.setPlaceholderText("example.com\nvideo.example.org")
        self.blocklist_edit = QPlainTextEdit("\n".join(self.rules["blocklist"]))
        self.blocklist_edit.setPlaceholderText("spam.example\n*.blocked.test")
        layout.addWidget(QLabel(tr("Allow only these hosts (empty means all hosts)", "Dialogs")))
        layout.addWidget(self.allowlist_edit, 1)
        layout.addWidget(QLabel(tr("Block these hosts", "Dialogs")))
        layout.addWidget(self.blocklist_edit, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel_button = QPushButton(tr("Cancel", "Dialogs"))
        cancel_button.clicked.connect(self.reject)
        buttons.addWidget(cancel_button)
        save_button = QPushButton(tr("Save Rules", "Dialogs"))
        save_button.setProperty("variant", "accent")
        save_button.clicked.connect(self._save)
        buttons.addWidget(save_button)
        layout.addLayout(buttons)
        self.finished.connect(self.deleteLater)

    @staticmethod
    def _read_hosts(edit: QPlainTextEdit) -> list:
        hosts = []
        for line in edit.toPlainText().splitlines():
            host = normalize_host_rule(line)
            if host and host not in hosts:
                hosts.append(host)
        return hosts

    def _save(self) -> None:
        rules = {
            "allowlist": self._read_hosts(self.allowlist_edit),
            "blocklist": self._read_hosts(self.blocklist_edit),
        }
        if not save_url_rules(rules):
            QMessageBox.warning(self, tr("URL Rules", "Dialogs"), tr("Could not save URL rules.", "Dialogs"))
            return
        self.rules = rules
        self.rules_changed.emit(rules)
        self.accept()


class IgnoredLinksDialog(QDialog):
    """Manage the persistent ignore list that keeps clipboard-watch and
    the watch-folder feature from re-adding the same link forever - e.g.
    a URL the user deliberately removed from the box, or a link that
    keeps reappearing in a watched text file. main.py adds to this list
    via the URL box's right-click menu; this dialog is just for
    reviewing/removing entries later."""

    ignored_changed = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Ignored Links", "Dialogs"))
        self.resize(480, 380)
        self.urls = load_ignored_urls()

        layout = QVBoxLayout(self)
        layout.addWidget(
            _muted(
                tr(
                    "Links here are never auto-added by clipboard watching or the watch "
                    "folder. You can still paste them in manually at any time.",
                    "Dialogs",
                )
            )
        )

        self.list_widget = QListWidget()
        self.list_widget.addItems(self.urls)
        layout.addWidget(self.list_widget, 1)

        btn_row = QHBoxLayout()
        remove_btn = QPushButton(tr("Remove Selected", "Dialogs"))
        remove_btn.clicked.connect(self._remove_selected)
        btn_row.addWidget(remove_btn)
        clear_btn = QPushButton(tr("Clear All", "Dialogs"))
        clear_btn.setProperty("variant", "danger")
        clear_btn.clicked.connect(self._clear_all)
        btn_row.addWidget(clear_btn)
        btn_row.addStretch(1)
        close_btn = QPushButton(tr("Close", "Dialogs"))
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)
        self.finished.connect(self.deleteLater)

    def _remove_selected(self) -> None:
        items = self.list_widget.selectedItems()
        if not items:
            QMessageBox.information(self, tr("Remove", "Dialogs"), tr("Select one or more links first.", "Dialogs"))
            return
        for item in items:
            self.urls = [u for u in self.urls if u != item.text()]
        save_ignored_urls(self.urls)
        self.list_widget.clear()
        self.list_widget.addItems(self.urls)
        self.ignored_changed.emit()

    def _clear_all(self) -> None:
        if not self.urls:
            return
        reply = QMessageBox.question(
            self, tr("Clear ignored links", "Dialogs"), tr("Remove all ignored links?", "Dialogs")
        )
        if reply == QMessageBox.Yes:
            self.urls = []
            save_ignored_urls(self.urls)
            self.list_widget.clear()
            self.ignored_changed.emit()
