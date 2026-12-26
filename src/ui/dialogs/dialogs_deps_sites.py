"""Dependency checker, supported sites, about and shortcuts dialogs.

Split out of dialogs_basic.py; everything here is still importable from dialogs_basic."""

import platform
import sys
from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.base import (
    APP_NAME,
    __version__,
    tr,
)
from core.utils import (
    run_diagnostic_checks,
)
from ui.dialogs.dialogs_common import _REPAIR_HINTS, _guarded, _muted
from ui.system.tools import run_in_background
from ui.toolkit import kit as ui_kit


class DependencyDialog(QDialog):
    """Runs selected system/network diagnostics in a worker and exports a report."""

    # Emits the raw results list every time a check completes (initial
    # or recheck) - main.py connects this to log a one-line summary,
    # mirroring the old _on_dependency_check_done's self.log(...) call.
    results_ready = Signal(list)

    _CHECK_NAMES = (
        "Internet test",
        "DNS test",
        "Website reachability test",
        "Proxy test",
        "Cookie test",
        "yt-dlp test",
        "FFmpeg test",
        "FFprobe test",
        "aria2c test",
        "Deno test",
        "Download folder",
    )

    def __init__(
        self,
        folder: str,
        proxy: str = "",
        cookie_opts: dict | None = None,
        parent: QWidget | None = None,
        startup: bool = False,
    ):
        super().__init__(parent)
        self.folder = folder
        self.proxy = proxy
        self.cookie_opts = cookie_opts or {}
        self.setWindowTitle(tr("Diagnostics Center", "Dialogs"))
        self.resize(720, 700)
        self.setMinimumSize(560, 500)
        self._last_results = []

        self._layout = QVBoxLayout(self)
        self.status_label = QLabel(tr("Choose tests to run.", "Dialogs"))
        self._layout.addWidget(self.status_label)

        self.website_edit = QLineEdit("https://www.youtube.com/")
        self.website_edit.setPlaceholderText(tr("Website URL to test", "Dialogs"))
        self._layout.addWidget(self.website_edit)

        self.check_list = QListWidget()
        for name in self._CHECK_NAMES:
            item = QListWidgetItem(tr(name, "Dialogs"))
            item.setData(Qt.UserRole, name)
            item.setCheckState(Qt.Checked)
            self.check_list.addItem(item)
        self.check_list.setMaximumHeight(150)
        self._layout.addWidget(self.check_list)

        self._rows_widget = QWidget()
        self._rows_layout = QVBoxLayout(self._rows_widget)
        results_scroll = QScrollArea()
        results_scroll.setWidgetResizable(True)
        results_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        results_scroll.setWidget(self._rows_widget)
        self._layout.addWidget(results_scroll, 1)

        self._layout.addWidget(QLabel(tr("Download engine and hidden errors (this session)", "Dialogs")))
        self.engine_text = QPlainTextEdit()
        self.engine_text.setReadOnly(True)
        self.engine_text.setMaximumHeight(150)
        self.engine_text.setAccessibleName(tr("Download engine numbers per host and hidden errors", "Dialogs"))
        self._layout.addWidget(self.engine_text)
        self.refresh_engine_text()

        btn_row = QHBoxLayout()
        self.recheck_btn = QPushButton(tr("Run Selected", "Dialogs"))
        self.recheck_btn.clicked.connect(lambda: self._run_check(self._selected_tests()))
        btn_row.addWidget(self.recheck_btn)
        self.run_all_btn = QPushButton(tr("Run All", "Dialogs"))
        self.run_all_btn.clicked.connect(lambda: self._run_check(list(self._CHECK_NAMES)))
        btn_row.addWidget(self.run_all_btn)
        export_btn = QPushButton(tr("Export Report...", "Dialogs"))
        export_btn.clicked.connect(self._export_report)
        btn_row.addWidget(export_btn)
        btn_row.addStretch(1)
        continue_btn = QPushButton(tr("Continue", "Dialogs"))
        continue_btn.setProperty("variant", "accent")
        continue_btn.clicked.connect(self.accept)
        btn_row.addWidget(continue_btn)
        self._layout.addLayout(btn_row)

        startup_checks = ["yt-dlp test", "FFmpeg test", "FFprobe test", "aria2c test", "Deno test", "Download folder"]
        self._run_check(startup_checks if startup else list(self._CHECK_NAMES))
        # L10: defer-free ourselves on close so repeated opens don't
        # accumulate dialog children under the main window.
        # deleteLater is deferred one event-loop tick, so callers that
        # read a result immediately after exec() still work.
        self.finished.connect(self.deleteLater)

    def refresh_engine_text(self) -> None:
        """Per-host engine counters (connections, retries, 429/503 answers, cap changes, restarts, failures) and the
        errors the app ignored on purpose. Both are the same text the support bundle carries: host names only, and
        secrets already removed."""
        from core.downloads.engine_metrics import engine_metrics
        from core.system import suppressed

        self.engine_text.setPlainText(engine_metrics.summary_text() + "\n\n" + suppressed.summary_text().rstrip())

    def _selected_tests(self) -> list:
        return [
            self.check_list.item(index).data(Qt.UserRole)
            for index in range(self.check_list.count())
            if self.check_list.item(index).checkState() == Qt.Checked
        ]

    def _run_check(self, selected_tests: list) -> None:
        self.refresh_engine_text()
        self.status_label.setText(tr("Running diagnostics...", "Dialogs"))
        self.recheck_btn.setEnabled(False)
        self.run_all_btn.setEnabled(False)
        run_in_background(
            run_diagnostic_checks,
            self.folder,
            self.proxy,
            self.cookie_opts,
            self.website_edit.text().strip() or "https://www.youtube.com/",
            selected_tests,
            on_done=_guarded(self, self._on_results),
            on_error=_guarded(self, self._on_check_failed),
        )

    def _on_check_failed(self, message: str) -> None:
        self.status_label.setText(tr("The diagnostics could not run: {err}", "Dialogs").format(err=message))
        self.recheck_btn.setEnabled(True)
        self.run_all_btn.setEnabled(True)

    def _on_results(self, results: list) -> None:
        self._last_results = results
        self.recheck_btn.setEnabled(True)
        self.run_all_btn.setEnabled(True)
        self.results_ready.emit(results)
        # Clear old rows.
        while self._rows_layout.count():
            child = self._rows_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()

        # Suppress intermediate paints while replacing the scroll area's
        # contents. Results scroll instead of resizing the native window.
        self._rows_widget.setUpdatesEnabled(False)

        any_required_missing = False
        palette = ui_kit.palette()
        for result in results:
            if result.get("skipped"):
                icon, status_text, color = "\u2014", "Not run", palette["muted"]
            elif result["ok"]:
                icon, status_text, color = "\u2713", "Ready", palette["success"]
            elif not result["required"]:
                icon, status_text, color = "\u26a0", "Optional / Not installed", palette["warning"]
            else:
                icon, status_text, color = "\u2717", "Missing", palette["danger"]
                any_required_missing = True

            row = QWidget()
            row_layout = QVBoxLayout(row)
            row_layout.setContentsMargins(0, 4, 0, 4)
            header = QLabel(f"{icon} <b>{result['name']}</b>: <span style='color:{color}'>{status_text}</span>")
            row_layout.addWidget(header)
            detail = QLabel(result["detail"])
            detail.setTextFormat(Qt.PlainText)  # text can come from a server or a proxy; never render it as HTML
            detail.setProperty("role", "muted")
            detail.setWordWrap(True)
            row_layout.addWidget(detail)
            # Phase 6 item 1: for a failed (non-skipped) dependency,
            # append actionable repair instructions. Optional-and-
            # missing dependencies get the hint too, because "this is
            # optional but here's how to add it" is more useful than a
            # bare "Optional / Not installed".
            if not result.get("skipped") and not result["ok"]:
                hint_text = _REPAIR_HINTS.get(result["name"])
                if hint_text:
                    hint = QLabel(hint_text)
                    hint.setProperty("role", "muted")
                    hint.setWordWrap(True)
                    hint.setIndent(16)
                    row_layout.addWidget(hint)
            self._rows_layout.addWidget(row)

        if any_required_missing:
            warn = QLabel(
                tr(
                    "Something required is missing. The app will still open, but related "
                    "checks/downloads will likely fail until this is fixed.",
                    "Dialogs",
                )
            )
            warn.setProperty("role", "muted")
            warn.setWordWrap(True)
            self._rows_layout.addWidget(warn)

        self._rows_widget.setUpdatesEnabled(True)
        completed = sum(not result.get("skipped") for result in results)
        self.status_label.setText(tr("Diagnostics complete: {count} test(s) run.", "Dialogs").format(count=completed))

    def _export_report(self) -> None:
        if not self._last_results:
            QMessageBox.information(
                self, tr("Diagnostics Report", "Dialogs"), tr("Run diagnostics before exporting a report.", "Dialogs")
            )
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            tr("Save Diagnostics Report", "Dialogs"),
            "diagnostics.txt",
            tr("Text files (*.txt)", "Dialogs"),
        )
        if not path:
            return
        lines = [
            f"{APP_NAME} diagnostics report",
            f"Generated: {datetime.now().isoformat(timespec='seconds')}",
            f"App version: {__version__}",
            f"Python: {sys.version.split()[0]}",
            f"Platform: {platform.platform()}",
            "",
        ]
        for result in self._last_results:
            status = "NOT RUN" if result.get("skipped") else ("PASS" if result["ok"] else "FAIL")
            lines.append(f"[{status}] {result['name']}: {result['detail']}")
        try:
            with open(path, "w", encoding="utf-8") as file:
                file.write("\n".join(lines) + "\n")
        except OSError as error:
            QMessageBox.warning(self, tr("Diagnostics Report", "Dialogs"), str(error))


class SupportedSitesDialog(QDialog):
    """Searchable list of every site yt-dlp can download from.

    Populated from yt-dlp's own extractor registry
    (utils.list_yt_dlp_extractors, cached process-wide after the first
    walk), so the list stays in sync with whichever yt-dlp version is
    installed — no hand-maintained table to drift out of date.

    Opening the dialog from the Download page's "unsupported URL"
    banner passes an `initial_filter` set to the failing link's
    hostname, so the user lands on the answer to their actual
    question ("does yt-dlp support this site?") rather than on a
    blank search box.

    `initial_filter` is used as both the visible text in the filter
    field and as a pre-applied filter — the dialog opens with the
    filtered results already visible, which is what the banner
    promises when it labels its action "View supported sites".
    """

    def __init__(self, parent: QWidget | None = None, initial_filter: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Supported Sites", "Dialogs"))
        self.resize(780, 640)
        self.setMinimumSize(560, 460)
        self._all_rows: list = []
        self._initial_filter = (initial_filter or "").strip()

        layout = QVBoxLayout(self)

        layout.addWidget(
            _muted(
                tr(
                    "Every site yt-dlp has an extractor for, straight from the "
                    "installed yt-dlp package. Filter by name, hostname, or "
                    "description.",
                    "Dialogs",
                )
            )
        )

        self.filter_edit = QLineEdit(self._initial_filter)
        self.filter_edit.setPlaceholderText(
            tr(
                "Filter by name, hostname, or description…",
                "Dialogs",
            )
        )
        self.filter_edit.setAccessibleName(
            tr(
                "Filter extractors",
                "Dialogs",
            )
        )
        self.filter_edit.textChanged.connect(self._apply_filter)
        layout.addWidget(self.filter_edit)

        self.count_label = _muted(
            tr(
                "Loading extractor list…",
                "Dialogs",
            )
        )
        layout.addWidget(self.count_label)

        self.list_widget = QListWidget()
        self.list_widget.setAlternatingRowColors(True)
        self.list_widget.itemSelectionChanged.connect(self._on_selection_changed)
        layout.addWidget(self.list_widget, 1)

        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setMaximumHeight(110)
        self.detail.setPlaceholderText(
            tr(
                "Select an extractor to see the URL pattern it matches.",
                "Dialogs",
            )
        )
        layout.addWidget(self.detail)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.copy_btn = QPushButton(tr("Copy URL Pattern", "Dialogs"))
        self.copy_btn.setEnabled(False)
        self.copy_btn.clicked.connect(self._copy_pattern)
        buttons.addWidget(self.copy_btn)
        close_btn = QPushButton(tr("Close", "Dialogs"))
        close_btn.setProperty("variant", "accent")
        close_btn.clicked.connect(self.accept)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)
        self.finished.connect(self.deleteLater)

        self._load_extractors_async()

    # ------------------------------------------------------------------
    # Loading (background — first yt-dlp import is ~500ms–2s)
    # ------------------------------------------------------------------

    def _load_extractors_async(self) -> None:
        from core.utils import list_yt_dlp_extractors

        run_in_background(
            list_yt_dlp_extractors,
            on_done=_guarded(self, self._on_extractors_loaded),
            on_error=_guarded(self, self._on_extractors_failed),
        )

    def _on_extractors_loaded(self, rows: list) -> None:
        self._all_rows = rows
        self._apply_filter()

    def _on_extractors_failed(self, message: str) -> None:
        self.count_label.setText(
            tr(
                "Couldn't load the extractor list: {err}",
                "Dialogs",
            ).format(err=message)
        )

    # ------------------------------------------------------------------
    # Filtering + selection
    # ------------------------------------------------------------------

    def _apply_filter(self, *_args) -> None:
        needle = self.filter_edit.text().strip().lower()
        if not needle:
            rows = self._all_rows
        else:
            rows = [
                r
                for r in self._all_rows
                if needle in r["name"].lower()
                or needle in r["description"].lower()
                or needle in r["hostname"].lower()
                or needle in r["url_pattern"].lower()
            ]
        # Signal-blocked rebuild: without blockSignals the per-item
        # clear+add would fire itemSelectionChanged for each removal,
        # and each fire would clear the detail pane mid-rebuild.
        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        for row in rows:
            label = row["name"]
            if row["description"]:
                label = f"{label} \u2014 {row['description']}"
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, row)
            self.list_widget.addItem(item)
        self.list_widget.blockSignals(False)

        total = len(self._all_rows)
        if total == 0:
            self.count_label.setText(
                tr(
                    "No extractors found.",
                    "Dialogs",
                )
            )
        else:
            self.count_label.setText(
                tr(
                    "{shown} of {total} extractors",
                    "Dialogs",
                ).format(shown=len(rows), total=total)
            )
        self.detail.clear()
        self.copy_btn.setEnabled(False)

        # If the caller passed an initial filter (typically a
        # hostname from the "unsupported URL" banner), select the
        # first result so the answer is visible without a second
        # click. Harmless when the filter is empty — that branch
        # has nothing to select.
        if needle and self.list_widget.count() > 0:
            self.list_widget.setCurrentRow(0)

    def _on_selection_changed(self) -> None:
        item = self.list_widget.currentItem()
        if item is None:
            self.detail.clear()
            self.copy_btn.setEnabled(False)
            return
        row = item.data(Qt.UserRole) or {}
        parts = []
        if row.get("hostname"):
            parts.append(tr("Hostname: {host}", "Dialogs").format(host=row["hostname"]))
        parts.append(
            tr("URL pattern: {pattern}", "Dialogs").format(
                pattern=row.get("url_pattern") or "(none)",
            )
        )
        self.detail.setPlainText("\n".join(parts))
        self.copy_btn.setEnabled(bool(row.get("url_pattern")))

    def _copy_pattern(self) -> None:
        item = self.list_widget.currentItem()
        if item is None:
            return
        row = item.data(Qt.UserRole) or {}
        if row.get("url_pattern"):
            QApplication.clipboard().setText(row["url_pattern"])


def show_about_dialog(parent: QWidget | None = None) -> None:

    QMessageBox.information(
        parent,
        tr("About {app_name}", "Dialogs").format(app_name=APP_NAME),
        f"{APP_NAME} {__version__}\n\n"
        + tr(
            "A comprehensive yt-dlp GUI with:\n"
            "- Advanced format selection\n"
            "- Playlist handling\n"
            "- Download history\n"
            "- Crash recovery\n"
            "- Speed limiting\n"
            "- Error categorization\n\n"
            "Built with Python and PySide6/Qt.\n\n"
            "Distributed under the MIT license.\n"
            "Powered by yt-dlp (https://github.com/yt-dlp/yt-dlp).",
            "Dialogs",
        ),
    )


def show_shortcuts_dialog(parent: QWidget | None = None) -> None:
    QMessageBox.information(
        parent,
        tr("Keyboard Shortcuts", "Dialogs"),
        tr(
            "Global:\n"
            "  Ctrl+1..6 - Switch to Download / Queue / Torrents / History / Tools / Settings\n"
            "  Ctrl+N - Focus the URL box\n"
            "  Ctrl+O - Import URLs\n"
            "  Ctrl+S - Export URLs\n"
            "  Ctrl+D - Focus the Download button\n"
            "  Ctrl+F - Focus the current page's filter / search box\n"
            "  Ctrl+K - Command palette\n"
            "  Ctrl+Q - Quit\n"
            "  F1 - Show this dialog\n"
            "  F5 - Check Dependencies\n"
            "  Escape - Clear the current page's filter, then its selection\n"
            "\nQueue tab (focus a row):\n"
            "  Delete - Remove selected from queue (undo-able)\n"
            "  Ctrl+Up / Ctrl+Down - Move selected up / down\n"
            "  Space - Pause / resume selected",
            "Dialogs",
        ),
    )
