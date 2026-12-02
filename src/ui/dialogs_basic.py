"""Secondary dialogs: dependency checker, download statistics, about box,.

Split out of dialogs.py; everything here is still importable from dialogs."""

import json
import kit as ui_kit
import math
import platform
import sys
import time
import uuid
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from datetime import datetime
from pathlib import Path
from typing import Optional
from tools import run_in_background
from urllib.parse import urlparse
from core.base import (
    COOKIE_PROFILE_FILE_OPTION,
    is_hhmm,
    __version__,
    APP_NAME,
    BROWSER_LOGIN_COOKIES_DIR,
    COMMON_LANGUAGES,
    COOKIE_PROFILE_BROWSER_MAP,
    COOKIE_PROFILE_SOURCE_OPTIONS,
    LANGUAGE_NAMES,
    load_cookie_profiles,
    load_download_profiles,
    load_ignored_urls,
    load_url_rules,
    logger,
    save_cookie_profiles,
    save_download_profiles,
    save_ignored_urls,
    save_url_rules,
    tr,
)
from core.utils import (
    build_channel_tab_url,
    build_format_explorer_rows,
    cookie_profile_expiry_info,
    detect_url_type,
    format_selector_for_row,
    normalize_host_rule,
    normalize_url,
    open_folder,
    parse_language_list,
    preview_url,
    run_diagnostic_checks,
    validate_url,
)


def _guarded(dialog, fn):
    """Wrap a worker callback so it does nothing once the dialog has been closed and freed
    (deleteLater runs when a dialog finishes, but a background task can still be running)."""
    def run(*args):
        try:
            from shiboken6 import isValid
            if not isValid(dialog):
                return None
        except ImportError:
            pass
        return fn(*args)
    return run


def _number_sort_key(text: str) -> float:
    """Sort key for labels like "1080p", "1080.0p" or "60": the number in them, 0 when there is none."""
    import re
    match = re.search(r"\d+(?:\.\d+)?", str(text))
    return float(match.group()) if match else 0.0


def _muted(text: str = "") -> QLabel:
    lbl = QLabel(text)
    lbl.setProperty("role", "muted")
    lbl.setWordWrap(True)
    return lbl


# Phase 6 item 1: actionable repair instructions per dependency.
# Keyed by the name that run_dependency_checks / run_diagnostic_checks
# puts in each result dict. Shown as an extra line under the failure
# detail so the user sees *what to do*, not just *what's wrong*.
_REPAIR_HINTS = {
    "yt-dlp": (
        "Update yt-dlp: in a source install run `pip install -U yt-dlp`; "
        "in a packaged build use Help \u2192 Check for yt-dlp Update. "
        "This app targets yt-dlp 2024.01.01 or newer."
    ),
    "yt-dlp test": (
        "Update yt-dlp: in a source install run `pip install -U yt-dlp`; "
        "in a packaged build use Help \u2192 Check for yt-dlp Update. "
        "This app targets yt-dlp 2024.01.01 or newer."
    ),
    "ffmpeg": (
        "Install FFmpeg 5.0 or newer, then place ffmpeg.exe and "
        "ffprobe.exe in the app's `bin\\` folder (Windows) or install "
        "via your package manager (macOS: `brew install ffmpeg`; "
        "Debian/Ubuntu: `sudo apt install ffmpeg`; Fedora: "
        "`sudo dnf install ffmpeg`). Windows builds: gyan.dev "
        "\u2192 release-essentials zip."
    ),
    "FFmpeg test": (
        "Install FFmpeg 5.0 or newer. Windows: gyan.dev "
        "release-essentials zip, then place ffmpeg.exe and ffprobe.exe "
        "in `bin\\`. macOS: `brew install ffmpeg`. Debian/Ubuntu: "
        "`sudo apt install ffmpeg`."
    ),
    "FFprobe": (
        "FFprobe ships with FFmpeg - installing FFmpeg installs it. "
        "Verify both `ffmpeg.exe` and `ffprobe.exe` are in `bin\\`."
    ),
    "FFprobe test": (
        "FFprobe ships with FFmpeg - installing FFmpeg installs it. "
        "Verify both `ffmpeg.exe` and `ffprobe.exe` are in `bin\\`."
    ),
    "aria2c": (
        "Optional. Improves speed on plain-file downloads. Download "
        "from https://aria2.github.io/ and place `aria2c.exe` in "
        "`bin\\`, or install via `brew install aria2` / "
        "`apt install aria2`. Everything works without it."
    ),
    "aria2c test": (
        "Optional. Download from https://aria2.github.io/ and place "
        "`aria2c.exe` in `bin\\`, or install via your package manager."
    ),
    "Deno": (
        "Optional. Needed only for sites that require a JavaScript "
        "runtime to resolve media URLs. Download from "
        "https://deno.land/ and place `deno.exe` in `bin\\`."
    ),
    "Deno test": (
        "Optional. Download from https://deno.land/ and place "
        "`deno.exe` in `bin\\`."
    ),
    "Download folder": (
        "Choose a folder you have write access to via Settings \u2192 "
        "Downloads \u2192 Default destination."
    ),
    "Internet test": (
        "Check your network connection, VPN, or proxy. If you're "
        "behind a proxy, set it in Advanced options \u2192 Network."
    ),
    "DNS test": (
        "DNS resolution failed. Try a different DNS resolver "
        "(1.1.1.1 or 8.8.8.8), or check whether a VPN or corporate "
        "network is interfering."
    ),
    "Website reachability test": (
        "The test website is unreachable. Check whether the site is "
        "up, or use a different URL in the test field above."
    ),
    "Proxy test": (
        "The proxy didn't respond. Verify the proxy URL in Advanced "
        "options \u2192 Network is correct and that the proxy service "
        "is running."
    ),
    "Cookie test": (
        "The cookies file couldn't be loaded. Re-export it from your "
        "browser (Netscape format) or use Tools \u2192 Log In & Save "
        "Cookies for an in-app login."
    ),
}


def summarize_dependency_results(results: list) -> str:
    """One-line summary for the log, e.g. 'yt-dlp: OK, ffmpeg: OK,
    Deno: optional, not installed, Download folder: OK' - ported from
    _summarize_dependency_results."""
    parts = []
    for r in results:
        if r.get("skipped"):
            status = "NOT RUN"
        elif r["ok"]:
            status = "OK"
        elif r["required"]:
            status = "MISSING"
        else:
            status = "optional, not installed"
        parts.append(f"{r['name']}: {status}")
    return ", ".join(parts)


class DependencyDialog(QDialog):
    """Runs selected system/network diagnostics in a worker and exports a report."""

    # Emits the raw results list every time a check completes (initial
    # or recheck) - main.py connects this to log a one-line summary,
    # mirroring the old _on_dependency_check_done's self.log(...) call.
    results_ready = Signal(list)

    _CHECK_NAMES = (
        "Internet test", "DNS test", "Website reachability test", "Proxy test",
        "Cookie test", "yt-dlp test", "FFmpeg test", "FFprobe test",
        "aria2c test", "Deno test", "Download folder",
    )

    def __init__(self, folder: str, proxy: str = "", cookie_opts: Optional[dict] = None,
                 parent: Optional[QWidget] = None, startup: bool = False):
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

    def _selected_tests(self) -> list:
        return [
            self.check_list.item(index).data(Qt.UserRole)
            for index in range(self.check_list.count())
            if self.check_list.item(index).checkState() == Qt.Checked
        ]

    def _run_check(self, selected_tests: list) -> None:
        self.status_label.setText(tr("Running diagnostics...", "Dialogs"))
        self.recheck_btn.setEnabled(False)
        self.run_all_btn.setEnabled(False)
        run_in_background(
            run_diagnostic_checks, self.folder, self.proxy, self.cookie_opts,
            self.website_edit.text().strip() or "https://www.youtube.com/", selected_tests,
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
            detail.setTextFormat(Qt.PlainText)          # text can come from a server or a proxy; never render it as HTML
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
            warn = QLabel(tr(
                "Something required is missing. The app will still open, but related "
                "checks/downloads will likely fail until this is fixed.", "Dialogs",
            ))
            warn.setProperty("role", "muted")
            warn.setWordWrap(True)
            self._rows_layout.addWidget(warn)

        self._rows_widget.setUpdatesEnabled(True)
        completed = sum(not result.get("skipped") for result in results)
        self.status_label.setText(tr("Diagnostics complete: {count} test(s) run.", "Dialogs").format(count=completed))

    def _export_report(self) -> None:
        if not self._last_results:
            QMessageBox.information(self, tr("Diagnostics Report", "Dialogs"), tr("Run diagnostics before exporting a report.", "Dialogs"))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Save Diagnostics Report", "Dialogs"), "diagnostics.txt",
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

    def __init__(self, parent: Optional[QWidget] = None,
                 initial_filter: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Supported Sites", "Dialogs"))
        self.resize(780, 640)
        self.setMinimumSize(560, 460)
        self._all_rows: list = []
        self._initial_filter = (initial_filter or "").strip()

        layout = QVBoxLayout(self)

        layout.addWidget(_muted(tr(
            "Every site yt-dlp has an extractor for, straight from the "
            "installed yt-dlp package. Filter by name, hostname, or "
            "description.", "Dialogs",
        )))

        self.filter_edit = QLineEdit(self._initial_filter)
        self.filter_edit.setPlaceholderText(tr(
            "Filter by name, hostname, or description…", "Dialogs",
        ))
        self.filter_edit.setAccessibleName(tr(
            "Filter extractors", "Dialogs",
        ))
        self.filter_edit.textChanged.connect(self._apply_filter)
        layout.addWidget(self.filter_edit)

        self.count_label = _muted(tr(
            "Loading extractor list…", "Dialogs",
        ))
        layout.addWidget(self.count_label)

        self.list_widget = QListWidget()
        self.list_widget.setAlternatingRowColors(True)
        self.list_widget.itemSelectionChanged.connect(self._on_selection_changed)
        layout.addWidget(self.list_widget, 1)

        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setMaximumHeight(110)
        self.detail.setPlaceholderText(tr(
            "Select an extractor to see the URL pattern it matches.",
            "Dialogs",
        ))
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
        self.count_label.setText(tr(
            "Couldn't load the extractor list: {err}", "Dialogs",
        ).format(err=message))

    # ------------------------------------------------------------------
    # Filtering + selection
    # ------------------------------------------------------------------

    def _apply_filter(self, *_args) -> None:
        needle = self.filter_edit.text().strip().lower()
        if not needle:
            rows = self._all_rows
        else:
            rows = [
                r for r in self._all_rows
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
            self.count_label.setText(tr(
                "No extractors found.", "Dialogs",
            ))
        else:
            self.count_label.setText(tr(
                "{shown} of {total} extractors", "Dialogs",
            ).format(shown=len(rows), total=total))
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
            parts.append(
                tr("Hostname: {host}", "Dialogs").format(host=row["hostname"])
            )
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


def show_about_dialog(parent: Optional[QWidget] = None) -> None:
    
    QMessageBox.information(
        parent, tr("About {app_name}", "Dialogs").format(app_name=APP_NAME),
        f"{APP_NAME} {__version__}\n\n" + tr(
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

def show_shortcuts_dialog(parent: Optional[QWidget] = None) -> None:
    QMessageBox.information(
        parent, tr("Keyboard Shortcuts", "Dialogs"),
        tr(
            "Global:\n"
            "  Ctrl+1..5 - Switch to Download / Queue / History / Tools / Settings\n"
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

class _SortableTableItem(QTableWidgetItem):
    """A QTableWidgetItem that sorts on a caller-supplied key rather
    than on the display string. Needed because "1080p" < "720p"
    lexically but 1080 > 720 numerically - the user expectation for a
    resolution column is numeric sorting."""

    def __init__(self, text: str, sort_key):
        super().__init__(text)
        self._sort_key = sort_key

    def __lt__(self, other) -> bool:
        if isinstance(other, _SortableTableItem):
            try:
                return self._sort_key < other._sort_key
            except TypeError:
                # Mixed types in a column (shouldn't happen, but be
                # safe): fall back to string comparison.
                return str(self._sort_key) < str(other._sort_key)
        return super().__lt__(other)

class FormatExplorerDialog(QDialog):
    """Full-detail table of every format yt-dlp reported for a video -
    ID/type/resolution/fps/codec/bitrate/size/HDR/container - with
    filter dropdowns, for the rare case Simple mode's friendly filters
    and Advanced mode's labeled list still aren't precise enough (an
    exact format_id, or a codec/resolution/fps/HDR combination that
    doesn't exist as a single format and needs picking video+audio
    separately). Returns a ready-to-use yt-dlp format-selector string
    via chosen_selector() - the same field video_tab.py's custom
    selector box and Quick Presets already populate, so nothing
    downstream needs to know a format was picked through this dialog
    rather than typed or chosen from a preset.
    """

    # Item 7: split the old combined "Codec" column into Video/Audio
    # and add Channels + Sample rate so a user picking a specific
    # stream can see the audio details without opening LinkInfoDialog.
    _COLUMNS = [
        "ID", "Type", "Resolution", "FPS",
        "Video", "Audio", "Bitrate", "Size",
        "Channels", "Sample rate", "HDR", "Container",
    ]

    def __init__(self, formats: list, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Explore Formats", "Dialogs"))
        self.resize(720, 480)
        self._all_rows = build_format_explorer_rows(formats)
        self._chosen_selector: Optional[str] = None

        layout = QVBoxLayout(self)
        layout.addWidget(_muted(tr(
            "Every format this video reports, straight from yt-dlp. Picking a "
            "video-only row automatically pairs it with the best available audio.",
            "Dialogs",
        )))

        filter_row = QHBoxLayout()
        self.type_filter = self._make_filter_combo(
            tr("Type", "Dialogs"),
            [tr("Any", "Dialogs"), tr("Video+Audio", "Dialogs"), tr("Video only", "Dialogs"), tr("Audio only", "Dialogs")],
            filter_row,
        )
        self.res_filter = self._make_filter_combo(
            tr("Resolution", "Dialogs"),
            [tr("Any", "Dialogs")] + sorted({r["resolution"] for r in self._all_rows if r["resolution"] != "—"},
                                             key=_number_sort_key, reverse=True),
            filter_row,
        )
        self.fps_filter = self._make_filter_combo(
            tr("FPS", "Dialogs"),
            [tr("Any", "Dialogs")] + sorted({r["fps_label"] for r in self._all_rows if r["fps_label"] != "—"},
                                             key=_number_sort_key, reverse=True),
            filter_row,
        )
        self.vcodec_filter = self._make_filter_combo(
            tr("Video codec", "Dialogs"),
            [tr("Any", "Dialogs")] + sorted({r["vcodec"] for r in self._all_rows if r["vcodec"] != "—"}),
            filter_row,
        )
        self.acodec_filter = self._make_filter_combo(
            tr("Audio codec", "Dialogs"),
            [tr("Any", "Dialogs")] + sorted({r["acodec"] for r in self._all_rows if r["acodec"] != "—"}),
            filter_row,
        )
        self.hdr_filter = self._make_filter_combo(
            tr("HDR", "Dialogs"), [tr("Any", "Dialogs"), tr("HDR only", "Dialogs"), tr("SDR only", "Dialogs")], filter_row,
        )
        self.container_filter = self._make_filter_combo(
            tr("Container", "Dialogs"),
            [tr("Any", "Dialogs")] + sorted({r["container"] for r in self._all_rows if r["container"] != "—"}),
            filter_row,
        )
        filter_row.addStretch(1)
        layout.addLayout(filter_row)

        self.table = QTableWidget(0, len(self._COLUMNS))
        self.table.setHorizontalHeaderLabels([
            tr("ID", "Dialogs"), tr("Type", "Dialogs"),
            tr("Resolution", "Dialogs"), tr("FPS", "Dialogs"),
            tr("Video", "Dialogs"), tr("Audio", "Dialogs"),
            tr("Bitrate", "Dialogs"), tr("Size", "Dialogs"),
            tr("Channels", "Dialogs"), tr("Sample rate", "Dialogs"),
            tr("HDR", "Dialogs"), tr("Container", "Dialogs"),
        ])
        # Item 7: sortable columns. _SortableTableItem (defined below)
        # compares on a numeric sort key so "1080p" sorts above "720p"
        # numerically, not lexically.
        self.table.setSortingEnabled(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.itemSelectionChanged.connect(self._update_use_button_state)
        self.table.itemDoubleClicked.connect(lambda *_: self._use_selected())
        layout.addWidget(self.table, 1)

        self.count_label = _muted("")
        layout.addWidget(self.count_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel_btn = QPushButton(tr("Cancel", "Dialogs"))
        cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(cancel_btn)
        self.use_btn = QPushButton(tr("Use Selected Format", "Dialogs"))
        self.use_btn.setProperty("variant", "accent")
        self.use_btn.setEnabled(False)
        self.use_btn.clicked.connect(self._use_selected)
        buttons.addWidget(self.use_btn)
        layout.addLayout(buttons)

        self._populate_table(self._all_rows)
        self.finished.connect(self.deleteLater)

    def _make_filter_combo(self, label_text: str, values: list, target_layout: QHBoxLayout) -> QComboBox:
        col = QVBoxLayout()
        lbl = QLabel(label_text)
        lbl.setProperty("role", "muted")
        col.addWidget(lbl)
        combo = QComboBox()
        combo.addItems(values)
        combo.currentIndexChanged.connect(self._apply_filters)
        lbl.setBuddy(combo)
        col.addWidget(combo)
        wrapper = QWidget()
        wrapper.setLayout(col)
        target_layout.addWidget(wrapper)
        return combo

    def _apply_filters(self, *_args) -> None:
        any_label = tr("Any", "Dialogs")

        def selected(combo: QComboBox) -> Optional[str]:
            text = combo.currentText()
            return None if text == any_label else text

        type_map = {tr("Video+Audio", "Dialogs"): "video_audio", tr("Video only", "Dialogs"): "video",
                    tr("Audio only", "Dialogs"): "audio"}
        wanted_type = type_map.get(self.type_filter.currentText())
        wanted_res = selected(self.res_filter)
        wanted_fps = selected(self.fps_filter)
        wanted_vcodec = selected(self.vcodec_filter)
        wanted_acodec = selected(self.acodec_filter)
        wanted_hdr = self.hdr_filter.currentText()
        wanted_container = selected(self.container_filter)

        def matches(row: dict) -> bool:
            if wanted_type and row["type"] != wanted_type:
                return False
            if wanted_res and row["resolution"] != wanted_res:
                return False
            if wanted_fps and row["fps_label"] != wanted_fps:
                return False
            if wanted_vcodec and row["vcodec"] != wanted_vcodec:
                return False
            if wanted_acodec and row["acodec"] != wanted_acodec:
                return False
            if wanted_hdr == tr("HDR only", "Dialogs") and not row["hdr"]:
                return False
            if wanted_hdr == tr("SDR only", "Dialogs") and row["hdr"]:
                return False
            if wanted_container and row["container"] != wanted_container:
                return False
            return True

        self._populate_table([r for r in self._all_rows if matches(r)])

    def _populate_table(self, rows: list) -> None:
        # Disable sorting during population - Qt re-sorts on every
        # setItem when sorting is on, which is O(n² log n) on a large
        # format list and can reorder rows mid-fill.
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            # Sort keys: prefer numeric where applicable so
            # "1080p" doesn't sort between "100p" and "1440p".
            channels = row.get("channels")
            sample_rate = row.get("sample_rate")
            cells = [
                (row["format_id"],          row["format_id"]),
                (self._type_display(row["type"]), row["type"]),
                (row["resolution"],         row.get("height") or 0),
                (row["fps_label"],          row.get("fps") or 0),
                (row["vcodec"],             row["vcodec"]),
                (row["acodec"],             row["acodec"]),
                (row["bitrate"],            row.get("bitrate_kbps", 0)),
                (row["size"],               row.get("size_bytes", 0)),
                (str(channels) if channels else "—",
                 channels or 0),
                (f"{int(sample_rate)} Hz" if sample_rate else "—",
                 sample_rate or 0),
                (tr("Yes", "Dialogs") if row["hdr"] else "",
                 int(bool(row["hdr"]))),
                (row["container"],          row["container"]),
            ]
            for c, (display, sort_key) in enumerate(cells):
                item = _SortableTableItem(display, sort_key)
                item.setData(Qt.UserRole, row)
                self.table.setItem(r, c, item)
        # Re-enable sorting now that the rows are populated. The table
        # will sort by the current sort indicator.
        self.table.setSortingEnabled(True)
        self.count_label.setText(tr("{shown} of {total} formats", "Dialogs").format(
            shown=len(rows), total=len(self._all_rows),
        ))
        self._update_use_button_state()

    @staticmethod
    def _type_display(row_type: str) -> str:
        return {"video_audio": tr("Video+Audio", "Dialogs"), "video": tr("Video", "Dialogs"),
                "audio": tr("Audio", "Dialogs")}[row_type]

    def _update_use_button_state(self) -> None:
        self.use_btn.setEnabled(bool(self.table.selectedItems()))

    def _use_selected(self) -> None:
        selected = self.table.selectedItems()
        if not selected:
            return
        row = selected[0].data(Qt.UserRole)
        self._chosen_selector = format_selector_for_row(row)
        self.accept()

    def chosen_selector(self) -> Optional[str]:
        return self._chosen_selector


def _playlist_entry_date(entry: dict) -> str:
    value = entry.get("upload_date") or entry.get("release_date") or ""
    value = str(value)
    if len(value) == 8 and value.isascii() and value.isdigit():
        return value
    timestamp = entry.get("release_timestamp") or entry.get("timestamp")
    if timestamp is not None:
        try:
            return datetime.fromtimestamp(float(timestamp)).strftime("%Y%m%d")
        except (OSError, OverflowError, TypeError, ValueError):
            return ""
    return ""


def _playlist_entry_duration(entry: dict) -> Optional[float]:
    value = entry.get("duration")
    try:
        duration = float(value)
    except (TypeError, ValueError):
        return None
    return duration if math.isfinite(duration) and duration >= 0 else None


def _playlist_duration_text(seconds: Optional[float]) -> str:
    if seconds is None or not math.isfinite(seconds):
        return tr("Unknown", "Dialogs")
    total = int(seconds)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def _playlist_entry_failed(entry: Optional[dict]) -> bool:
    if not isinstance(entry, dict):
        return True
    failure_states = {
        "error", "failed", "unavailable", "private", "deleted",
        "needs_auth", "premium_only", "subscriber_only", "needs_premium",
        "needs_subscription",
    }
    return (
        any(
            str(entry.get(key) or "").casefold() in failure_states
            for key in ("status", "availability", "availability_status")
        )
        or bool(entry.get("error"))
        or bool(entry.get("is_unavailable"))
    )


def _playlist_entry_key(entry: dict, index: int) -> str:
    for key in ("id", "url", "webpage_url"):
        value = entry.get(key)
        if value:
            return f"{key}:{value}"
    return f"index:{index}"


class PlaylistDownloadDialog(QDialog):
    """Choose the selected video, a custom subset, a range, or the full playlist."""

    def __init__(self, title: str, total_entries: int, selected_title: str = "",
                 entries: Optional[list] = None, parent: Optional[QWidget] = None,
                 is_channel: bool = False, url: str = "",
                 cookie_opts: Optional[dict] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Playlist download", "Dialogs"))
        self.resize(760, 760)
        self.setMinimumSize(620, 600)
        self.total_entries = max(0, total_entries)
        self._entries = list(entries or [])
        self._choice = {"mode": "all", "start": 1, "end": self.total_entries}
        self.playlist_title = title or tr("Playlist", "Dialogs")

        layout = QVBoxLayout(self)
        heading = QLabel(tr("{title} ({count} videos)", "Dialogs").format(
            title=title or tr("Playlist", "Dialogs"), count=total_entries,
        ))
        heading.setProperty("role", "title")
        heading.setTextFormat(Qt.PlainText)      # the title comes from the web
        heading.setWordWrap(True)
        layout.addWidget(heading)

        # Item 4: channel URLs and playlists both come through this
        # dialog (check_link_status reports both as is_playlist=True).
        # Channels are typically huge and date-ordered, so the date
        # filter is the most useful control on this page - call that
        # out explicitly rather than making the user guess.
        # Item 4: state needed for the channel tab feature.
        self._is_channel = is_channel
        self._channel_url = url
        self._cookie_opts = cookie_opts or {}
        self._current_tab = "videos"
        self._previous_tab = "videos"
        self._initial_selected_title = selected_title

        if is_channel:
            channel_hint = QLabel(tr(
                "This is a channel. Use the tabs below to load the "
                "Videos, Shorts, or Live listings, then pick which "
                "items to download.",
                "Dialogs",
            ))
            channel_hint.setWordWrap(True)
            channel_hint.setProperty("role", "muted")
            layout.addWidget(channel_hint)

            # Tab buttons: each triggers a fresh flat extract of the
            # corresponding channel listing.
            tab_row = QHBoxLayout()
            self._tab_group = QButtonGroup(self)
            self._tab_group.setExclusive(True)
            self._tab_buttons = {}
            for tab_id, label in (
                ("videos", tr("Videos", "Dialogs")),
                ("shorts", tr("Shorts", "Dialogs")),
                ("streams", tr("Live", "Dialogs")),
            ):
                btn = QPushButton(label)
                btn.setCheckable(True)
                if tab_id == "videos":
                    btn.setChecked(True)
                self._tab_group.addButton(btn)
                self._tab_buttons[tab_id] = btn
                btn.clicked.connect(
                    lambda _c=False, t=tab_id: self._switch_channel_tab(t)
                )
                tab_row.addWidget(btn)
            tab_row.addStretch(1)
            layout.addLayout(tab_row)

        self.choice_group = QButtonGroup(self)
        self.video_radio = QRadioButton(
            tr("Selected video only: {title}", "Dialogs").format(
                title=selected_title or tr("not identified in playlist", "Dialogs"),
            )
        )
        self.video_radio.setEnabled(bool(selected_title))
        self.video_radio.toggled.connect(self._update_continue_state)
        self.choice_group.addButton(self.video_radio)
        layout.addWidget(self.video_radio)

        self.selected_radio = QRadioButton(tr("Choose specific videos", "Dialogs"))
        self.selected_radio.toggled.connect(self._update_continue_state)
        self.choice_group.addButton(self.selected_radio)
        layout.addWidget(self.selected_radio)

        self._selected_widget = QWidget()
        selected_layout = QVBoxLayout(self._selected_widget)
        selected_layout.setContentsMargins(0, 0, 0, 0)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText(tr("Filter items by title, id, or number...", "Dialogs"))
        self.filter_edit.textChanged.connect(self._apply_filter)
        selected_layout.addWidget(self.filter_edit)
        self.selected_list = QListWidget()
        self.selected_list.setSelectionMode(QAbstractItemView.NoSelection)
        self.selected_list.setAlternatingRowColors(True)
        self.selected_list.setUniformItemSizes(True)
        self.selected_list.itemChanged.connect(self._update_selected_count)
        selected_layout.addWidget(self.selected_list, 1)
        self.selected_count_label = QLabel(tr("0 selected", "Dialogs"))
        selected_layout.addWidget(self.selected_count_label)

        filter_group = QWidget()
        filter_layout = QVBoxLayout(filter_group)
        filter_layout.setContentsMargins(0, 4, 0, 4)
        filter_row = QHBoxLayout()
        self.date_from_edit = QLineEdit()
        self.date_from_edit.setPlaceholderText(tr("From date (YYYYMMDD)", "Dialogs"))
        self.date_to_edit = QLineEdit()
        self.date_to_edit.setPlaceholderText(tr("To date (YYYYMMDD)", "Dialogs"))
        filter_row.addWidget(self.date_from_edit)
        filter_row.addWidget(self.date_to_edit)
        filter_layout.addLayout(filter_row)
        filter_row = QHBoxLayout()
        self.duration_min_edit = QLineEdit()
        self.duration_min_edit.setPlaceholderText(tr("Min duration (seconds)", "Dialogs"))
        self.duration_max_edit = QLineEdit()
        self.duration_max_edit.setPlaceholderText(tr("Max duration (seconds)", "Dialogs"))
        filter_row.addWidget(self.duration_min_edit)
        filter_row.addWidget(self.duration_max_edit)
        filter_layout.addLayout(filter_row)
        filter_row = QHBoxLayout()
        self.index_from_edit = QLineEdit()
        self.index_from_edit.setPlaceholderText(tr("First index", "Dialogs"))
        self.index_to_edit = QLineEdit()
        self.index_to_edit.setPlaceholderText(tr("Last index", "Dialogs"))
        filter_row.addWidget(self.index_from_edit)
        filter_row.addWidget(self.index_to_edit)
        filter_layout.addLayout(filter_row)
        self.select_matching_button = QPushButton(tr("Select matching items", "Dialogs"))
        self.select_matching_button.clicked.connect(self._select_matching_entries)
        filter_layout.addWidget(self.select_matching_button)
        self.select_failed_button = QPushButton(tr("Select failed/unavailable only", "Dialogs"))
        self.select_failed_button.setToolTip(tr(
            "Select entries the extractor marks as failed, unavailable, or containing an error.",
            "Dialogs",
        ))
        self.select_failed_button.clicked.connect(self._select_failed_entries)
        filter_layout.addWidget(self.select_failed_button)
        selected_layout.addWidget(filter_group)

        self.playlist_stats_label = QLabel()
        self.playlist_stats_label.setProperty("role", "muted")
        self.playlist_stats_label.setWordWrap(True)
        selected_layout.addWidget(self.playlist_stats_label)
        layout.addWidget(self._selected_widget)
        self.selected_radio.toggled.connect(self._set_selected_enabled)
        self._set_selected_enabled(False)

        self.range_radio = QRadioButton(tr("Choose a range of playlist items", "Dialogs"))
        self.range_radio.toggled.connect(self._update_continue_state)
        self.choice_group.addButton(self.range_radio)
        layout.addWidget(self.range_radio)

        range_row = QHBoxLayout()
        range_row.addWidget(QLabel(tr("From", "Dialogs")))
        self.start_spin = QSpinBox()
        self.start_spin.setRange(1, max(1, self.total_entries))
        self.start_spin.setValue(1)
        range_row.addWidget(self.start_spin)
        range_row.addWidget(QLabel(tr("to", "Dialogs")))
        self.end_spin = QSpinBox()
        self.end_spin.setRange(1, max(1, self.total_entries))
        self.end_spin.setValue(max(1, self.total_entries))
        range_row.addWidget(self.end_spin)
        range_row.addStretch(1)
        layout.addLayout(range_row)
        self.range_radio.toggled.connect(self._set_range_enabled)
        self._set_range_enabled(False)

        self.all_radio = QRadioButton(tr("Entire playlist", "Dialogs"))
        self.all_radio.toggled.connect(self._update_continue_state)
        self.choice_group.addButton(self.all_radio)
        layout.addWidget(self.all_radio)

        naming_row = QHBoxLayout()
        naming_row.addWidget(QLabel(tr("Playlist filename template:", "Dialogs")))
        self.naming_template_edit = QLineEdit()
        self.naming_template_edit.setPlaceholderText(
            tr("Use default download naming", "Dialogs")
        )
        self.naming_template_edit.setToolTip(tr(
            "Optional yt-dlp filename template for this playlist, e.g. "
            "%(playlist_index)03d - %(title)s.%(ext)s. Keep it to a filename; "
            "folder separators are not allowed.", "Dialogs",
        ))
        naming_row.addWidget(self.naming_template_edit, 1)
        layout.addLayout(naming_row)

        # Item 2: reverse playlist order. Downloads the last entry
        # first, but keeps each entry's original playlist index for
        # the filename template - useful for channels where new videos
        # appear at the end of the list.
        reverse_row = QHBoxLayout()
        self.reverse_order_check = QCheckBox(tr(
            "Reverse order (download the last entry first)",
            "Dialogs",
        ))
        self.reverse_order_check.setToolTip(tr(
            "Useful for channels where the newest videos appear last. "
            "Filenames still use each entry's original playlist index.",
            "Dialogs",
        ))
        reverse_row.addWidget(self.reverse_order_check)
        reverse_row.addStretch(1)
        layout.addLayout(reverse_row)
        config_row = QHBoxLayout()
        self.save_config_button = QPushButton(tr("Save playlist configuration...", "Dialogs"))
        self.save_config_button.clicked.connect(self._save_configuration)
        config_row.addWidget(self.save_config_button)
        self.load_config_button = QPushButton(tr("Load configuration...", "Dialogs"))
        self.load_config_button.clicked.connect(self._load_configuration)
        config_row.addWidget(self.load_config_button)
        config_row.addStretch(1)
        layout.addLayout(config_row)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton(tr("Cancel", "Dialogs"))
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.continue_button = QPushButton(tr("Continue", "Dialogs"))
        self.continue_button.setProperty("variant", "accent")
        self.continue_button.setEnabled(False)
        self.continue_button.clicked.connect(self._accept_choice)
        buttons.addWidget(self.continue_button)
        layout.addLayout(buttons)

        self._populate_selected_entries()
        self.finished.connect(self.deleteLater)

    def _populate_selected_entries(self) -> None:
        self.selected_list.clear()
        for index, entry in enumerate(self._entries, start=1):
            text = entry.get("title") or entry.get("id") or f"Item {index}"
            date_text = _playlist_entry_date(entry) or tr("Date unknown", "Dialogs")
            duration = _playlist_entry_duration(entry)
            duration_text = _playlist_duration_text(duration) if duration is not None else tr("Duration unknown", "Dialogs")
            item = QListWidgetItem(f"{index}. {text}")
            item.setData(Qt.UserRole, entry)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if index == 1 else Qt.Unchecked)
            item.setToolTip(
                f"{tr('Date', 'Dialogs')}: {date_text}\n"
                f"{tr('Duration', 'Dialogs')}: {duration_text}"
            )
            self.selected_list.addItem(item)
        self._update_selected_count()

    def _apply_filter(self, text: str) -> None:
        needle = text.strip().casefold()
        for index in range(self.selected_list.count()):
            item = self.selected_list.item(index)
            entry = item.data(Qt.UserRole) or {}
            haystack = " ".join([
                str(index + 1),
                str(entry.get("title") or ""),
                str(entry.get("id") or ""),
                _playlist_entry_date(entry),
            ]).casefold()
            item.setHidden(bool(needle) and needle not in haystack)

    def _set_selected_enabled(self, enabled: bool) -> None:
        self._selected_widget.setEnabled(enabled)
        self.filter_edit.setEnabled(enabled)
        self.selected_list.setEnabled(enabled)
        if enabled:
            self._update_selected_count()

    def _update_selected_count(self) -> None:
        count = sum(
            1 for index in range(self.selected_list.count())
            if self.selected_list.item(index).checkState() == Qt.Checked
        )
        self.selected_count_label.setText(tr("{count} selected", "Dialogs").format(count=count))
        self._refresh_playlist_stats()
        self.continue_button.setEnabled(
            self.video_radio.isChecked()
            or self.range_radio.isChecked()
            or self.all_radio.isChecked()
            or (self.selected_radio.isChecked() and count > 0)
        )

    def _update_continue_state(self, _checked: bool = False) -> None:
        self._update_selected_count()

    def _set_range_enabled(self, enabled: bool) -> None:
        self.start_spin.setEnabled(enabled)
        self.end_spin.setEnabled(enabled)

    def _refresh_playlist_stats(self) -> None:
        durations = [
            duration for duration in
            (_playlist_entry_duration(entry) for entry in self._entries)
            if duration is not None
        ]
        dates = [
            date for date in (_playlist_entry_date(entry) for entry in self._entries)
            if date
        ]
        total_seconds = sum(durations)
        selected_count = sum(
            self.selected_list.item(index).checkState() == Qt.Checked
            for index in range(self.selected_list.count())
        )
        failed_count = sum(_playlist_entry_failed(entry) for entry in self._entries)
        date_range = (
            f"{min(dates)} – {max(dates)}" if dates
            else tr("dates unavailable", "Dialogs")
        )
        duration_summary = (
            _playlist_duration_text(total_seconds)
            if len(durations) == len(self._entries) and durations
            else tr("total duration partly unknown", "Dialogs")
        )
        self.playlist_stats_label.setText(
            tr(
                "Playlist statistics: {count} items · {duration} · dates {dates} · "
                "{failed} flagged unavailable · {selected} selected",
                "Dialogs",
            ).format(
                count=len(self._entries), duration=duration_summary, dates=date_range,
                failed=failed_count, selected=selected_count,
            )
        )

    def _matching_entry_indexes(self) -> list:
        date_from = self.date_from_edit.text().strip()
        date_to = self.date_to_edit.text().strip()
        title_query = self.filter_edit.text().strip().casefold()
        duration_min = self.duration_min_edit.text().strip()
        duration_max = self.duration_max_edit.text().strip()
        index_from = self.index_from_edit.text().strip()
        index_to = self.index_to_edit.text().strip()

        for value in (date_from, date_to):
            if value:
                try:
                    datetime.strptime(value, "%Y%m%d")
                except ValueError as error:
                    raise ValueError(
                        tr("Dates must use YYYYMMDD format.", "Dialogs")
                    ) from error
        for value in (duration_min, duration_max):
            if value:
                try:
                    number = float(value)
                    if number < 0 or not math.isfinite(number):
                        raise ValueError
                except ValueError as error:
                    raise ValueError(tr("Durations must be non-negative seconds.", "Dialogs")) from error
        for value in (index_from, index_to):
            if value:
                try:
                    number = int(value)
                except ValueError as error:
                    raise ValueError(tr("Playlist indexes must be whole numbers.", "Dialogs")) from error
                if number < 1 or number > len(self._entries):
                    raise ValueError(
                        tr("Playlist indexes must be between 1 and {count}.", "Dialogs")
                        .format(count=len(self._entries))
                    )
        if date_from and date_to and date_from > date_to:
            raise ValueError(tr("The start date must not be after the end date.", "Dialogs"))
        if duration_min and duration_max and float(duration_min) > float(duration_max):
            raise ValueError(tr("The minimum duration must not exceed the maximum.", "Dialogs"))
        if index_from and index_to and int(index_from) > int(index_to):
            raise ValueError(tr("The first index must not exceed the last index.", "Dialogs"))

        matching = []
        for zero_index, entry in enumerate(self._entries):
            index = zero_index + 1
            date = _playlist_entry_date(entry)
            duration = _playlist_entry_duration(entry)
            title = " ".join((
                str(entry.get("title") or ""),
                str(entry.get("id") or ""),
                str(index),
            )).casefold()
            if date_from and (not date or date < date_from):
                continue
            if date_to and (not date or date > date_to):
                continue
            if duration_min and (duration is None or duration < float(duration_min)):
                continue
            if duration_max and (duration is None or duration > float(duration_max)):
                continue
            if title_query and title_query not in title:
                continue
            if index_from and index < int(index_from):
                continue
            if index_to and index > int(index_to):
                continue
            matching.append(zero_index)
        return matching

    def _select_matching_entries(self) -> None:
        try:
            matching = set(self._matching_entry_indexes())
        except ValueError as error:
            QMessageBox.warning(self, tr("Playlist filters", "Dialogs"), str(error))
            return
        self.selected_radio.setChecked(True)
        for index in range(self.selected_list.count()):
            item = self.selected_list.item(index)
            item.setCheckState(Qt.Checked if index in matching else Qt.Unchecked)
        self._update_selected_count()

    def _select_failed_entries(self) -> None:
        failed = [
            index for index, entry in enumerate(self._entries)
            if _playlist_entry_failed(entry)
        ]
        self.selected_radio.setChecked(True)
        for index in range(self.selected_list.count()):
            self.selected_list.item(index).setCheckState(
                Qt.Checked if index in failed else Qt.Unchecked
            )
        self._update_selected_count()
        if not failed:
            self.selected_count_label.setText(
                tr("No failed or unavailable entries were identified.", "Dialogs")
            )

    # ------------------------------------------------------------------
    # Item 4: channel tab switching
    # ------------------------------------------------------------------

    def _switch_channel_tab(self, tab_id: str) -> None:
        """Refetch the channel's tab listing and replace the entries."""
        if tab_id == self._current_tab or not self._channel_url:
            return
        # Adopt the requested tab as current *now*, before the async
        # fetch, and remember the tab we're leaving as _previous_tab.
        #
        # Without this the "_current_tab" field was never updated after
        # a successful load (the old on_done ran `_previous_tab =
        # _current_tab` but nothing ever assigned `_current_tab` to the
        # new tab). Two consequences:
        #   * a second click on the same tab re-triggered an unnecessary
        #     fetch, because `tab_id == self._current_tab` was checked
        #     against the *old* value;
        #   * on a failed load, the revert (uncheck _current_tab, check
        #     _previous_tab) un-checked the button that had never been
        #     pressed and left the newly-selected one checked.
        #
        # Setting both fields here makes the click's *intent* the state,
        # so the failure path restores the correct button, and lets a
        # future caller read the dialog's current tab right after the
        # click rather than after the network round-trip.
        self._previous_tab = self._current_tab
        self._current_tab = tab_id
        self._set_tab_loading(True)
        tab_url = build_channel_tab_url(self._channel_url, tab_id)
        from tools import run_in_background
        from core.utils import check_link_status as _check_link

        def on_done(result):
            self._set_tab_loading(False)
            if not result.get("valid"):
                QMessageBox.warning(
                    self, tr("Channel tab load failed", "Dialogs"),
                    result.get("error") or tr("Unknown error", "Dialogs"),
                )
                # Revert the button/state.
                self._tab_buttons[self._current_tab].setChecked(False)
                self._tab_buttons[self._previous_tab].setChecked(True)
                self._current_tab = self._previous_tab
                return
            new_entries = result.get("entries") or []
            self._apply_new_entries(new_entries)

        def on_error(message):
            self._set_tab_loading(False)
            QMessageBox.warning(
                self, tr("Channel tab load failed", "Dialogs"), message,
            )
            self._tab_buttons[self._current_tab].setChecked(False)
            self._tab_buttons[self._previous_tab].setChecked(True)
            self._current_tab = self._previous_tab

        run_in_background(
            _check_link, tab_url, self._cookie_opts,
            on_done=_guarded(self, on_done), on_error=_guarded(self, on_error),
        )

    def _set_tab_loading(self, loading: bool) -> None:
        for btn in getattr(self, "_tab_buttons", {}).values():
            btn.setEnabled(not loading)
        self.selected_list.setEnabled(not loading and self.selected_radio.isChecked())
        self.continue_button.setEnabled(not loading and self._has_valid_choice())
        if loading:
            self.selected_count_label.setText(tr("Loading...", "Dialogs"))

    def _has_valid_choice(self) -> bool:
        return (
            self.video_radio.isChecked()
            or self.range_radio.isChecked()
            or self.all_radio.isChecked()
            or (
                self.selected_radio.isChecked()
                and any(
                    self.selected_list.item(i).checkState() == Qt.Checked
                    for i in range(self.selected_list.count())
                )
            )
        )

    def _apply_new_entries(self, entries: list) -> None:
        """Replace the entry list after a tab switch.

        Preserves the current filter text (a user typing "2024" to find
        last year's uploads shouldn't have to retype it after flipping
        tabs), rebuilds the checkable list, and disables the
        single-video mode when its target isn't in the new tab."""
        current_filter = self.filter_edit.text()
        self._entries = list(entries)
        # The range boxes and "Entire playlist" must follow the new tab's length, not the first tab's.
        self.total_entries = len(self._entries)
        top = max(1, self.total_entries)
        self.start_spin.setRange(1, top)
        self.end_spin.setRange(1, top)
        self.end_spin.setValue(top)
        self.start_spin.setValue(min(self.start_spin.value(), top))

        # Rebuild the list widget (drops old checkbox states - that's
        # intentional: they belonged to the previous tab's entries).
        self.selected_list.blockSignals(True)
        self._populate_selected_entries()
        self.selected_list.blockSignals(False)

        # Re-apply the filter so the user's query is preserved.
        if current_filter:
            self._apply_filter(current_filter)

        # video_radio targets a specific entry. Disable it if that
        # entry isn't in the current tab, and fall back to "all" so
        # Continue remains usable.
        if self._initial_selected_title and not any(
            (e.get("title") or e.get("id") or "") == self._initial_selected_title
            for e in self._entries
        ):
            self.video_radio.setEnabled(False)
            if self.video_radio.isChecked():
                self.all_radio.setChecked(True)

        self._refresh_playlist_stats()
        self._update_selected_count()

    def _configuration_data(self) -> dict:
        selection_mode = next(
            (
                mode for mode, radio in (
                    ("video", self.video_radio),
                    ("selected", self.selected_radio),
                    ("range", self.range_radio),
                    ("all", self.all_radio),
                )
                if radio.isChecked()
            ),
            "",
        )
        return {
            "schema_version": 1,
            "playlist_title": self.playlist_title,
            "selection_mode": selection_mode,
            "range_start": self.start_spin.value(),
            "range_end": self.end_spin.value(),
            "selected_entries": [
                _playlist_entry_key(
                    self.selected_list.item(index).data(Qt.UserRole), index + 1,
                )
                for index in range(self.selected_list.count())
                if self.selected_list.item(index).checkState() == Qt.Checked
            ],
            "title_filter": self.filter_edit.text(),
            "date_from": self.date_from_edit.text(),
            "date_to": self.date_to_edit.text(),
            "duration_min": self.duration_min_edit.text(),
            "duration_max": self.duration_max_edit.text(),
            "index_from": self.index_from_edit.text(),
            "index_to": self.index_to_edit.text(),
            "naming_template": self.naming_template_edit.text(),
            "reverse_order": self.reverse_order_check.isChecked(),
        }

    def _save_configuration(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Save playlist configuration", "Dialogs"), "",
            tr("Playlist configuration (*.json)", "Dialogs"),
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as config_file:
                json.dump(self._configuration_data(), config_file, indent=2, ensure_ascii=False)
        except OSError as error:
            QMessageBox.critical(
                self, tr("Save playlist configuration", "Dialogs"), str(error),
            )

    def _load_configuration(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Load playlist configuration", "Dialogs"), "",
            tr("Playlist configuration (*.json)", "Dialogs"),
        )
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as config_file:
                config = json.load(config_file)
            if not isinstance(config, dict) or config.get("schema_version") != 1:
                raise ValueError(tr("Unsupported playlist configuration file.", "Dialogs"))
            saved_title = config.get("playlist_title", "")
            if not isinstance(saved_title, str):
                raise ValueError(tr("Playlist configuration contains an invalid playlist title.", "Dialogs"))
            if saved_title and saved_title != self.playlist_title:
                reply = QMessageBox.question(
                    self, tr("Different playlist", "Dialogs"),
                    tr(
                        "This configuration was saved for '{saved}', but the current playlist is "
                        "'{current}'. Apply its filters and filename template anyway?",
                        "Dialogs",
                    ).format(saved=saved_title, current=self.playlist_title),
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                )
                if reply != QMessageBox.Yes:
                    return
            selection_mode = config.get("selection_mode", "")
            if selection_mode not in ("", "video", "selected", "range", "all"):
                raise ValueError(tr("Playlist configuration contains an invalid selection mode.", "Dialogs"))
            range_start = config.get("range_start", 1)
            range_end = config.get("range_end", self.total_entries)
            if (
                not isinstance(range_start, int) or isinstance(range_start, bool)
                or not isinstance(range_end, int) or isinstance(range_end, bool)
                or range_start < 1 or range_end < range_start
                or range_end > max(1, self.total_entries)
            ):
                raise ValueError(tr("Playlist configuration contains an invalid index range.", "Dialogs"))
            for key, edit in (
                ("title_filter", self.filter_edit),
                ("date_from", self.date_from_edit),
                ("date_to", self.date_to_edit),
                ("duration_min", self.duration_min_edit),
                ("duration_max", self.duration_max_edit),
                ("index_from", self.index_from_edit),
                ("index_to", self.index_to_edit),
                ("naming_template", self.naming_template_edit),
            ):
                value = config.get(key, "")
                if not isinstance(value, str):
                    raise ValueError(tr("Playlist configuration contains invalid filters.", "Dialogs"))
                edit.setText(value)
            # Item 2: reverse order is optional in saved configs so
            # files from before the field existed still load.
            self.reverse_order_check.setChecked(bool(config.get("reverse_order", False)))
            selected_keys = config.get("selected_entries", [])
            if not isinstance(selected_keys, list) or not all(isinstance(key, str) for key in selected_keys):
                raise ValueError(tr("Playlist configuration contains an invalid selection.", "Dialogs"))
            selected_keys = set(selected_keys)
            for index in range(self.selected_list.count()):
                item = self.selected_list.item(index)
                key = _playlist_entry_key(item.data(Qt.UserRole), index + 1)
                item.setCheckState(Qt.Checked if key in selected_keys else Qt.Unchecked)
            self.start_spin.setValue(range_start)
            self.end_spin.setValue(range_end)
            radio_by_mode = {
                "video": self.video_radio,
                "selected": self.selected_radio,
                "range": self.range_radio,
                "all": self.all_radio,
            }
            radio = radio_by_mode.get(selection_mode)
            if radio is not None and radio.isEnabled():
                radio.setChecked(True)
            self._apply_filter(self.filter_edit.text())
            self._update_selected_count()
        except (OSError, json.JSONDecodeError, ValueError) as error:
            QMessageBox.critical(
                self, tr("Load playlist configuration", "Dialogs"), str(error),
            )

    def _accept_choice(self) -> None:
        if self.video_radio.isChecked():
            # Item 4: after a tab switch, the previously-selected video
            # may not be in the currently-loaded entries. Refuse rather
            # than queue a "video" mode that has nothing to resolve.
            #
            # The `self._entries and` clause is deliberate: when the
            # caller constructed the dialog with no entry list at all
            # (entries=None or entries=[]), there is nothing to check
            # against - the "not in the current tab" scenario can't
            # apply. Without this clause the guard fired on every
            # video-mode selection made by a caller that only had a
            # selected_title, which blocked the mode entirely. The
            # tab-switch safety itself is enforced separately in
            # _apply_new_entries, which disables video_radio and
            # switches to "all" when the selected title isn't in the
            # new tab's entries.
            if self._initial_selected_title and self._entries and not any(
                (e.get("title") or e.get("id") or "") == self._initial_selected_title
                for e in self._entries
            ):
                QMessageBox.warning(
                    self, tr("Selected video not available", "Dialogs"),
                    tr(
                        "The selected video isn't in the current tab. "
                        "Pick a different mode or switch tabs to find it.",
                        "Dialogs",
                    ),
                )
                return
            self._choice = {"mode": "video"}
        elif self.selected_radio.isChecked():
            selected = [
                self.selected_list.item(index).data(Qt.UserRole)
                for index in range(self.selected_list.count())
                if self.selected_list.item(index).checkState() == Qt.Checked
            ]
            if not selected:
                self._update_selected_count()
                return
            self._choice = {"mode": "selected", "entries": selected}
        elif self.range_radio.isChecked():
            start = self.start_spin.value()
            end = self.end_spin.value()
            if end < start:
                self.end_spin.setValue(start)
                QMessageBox.information(
                    self, tr("Check the range", "Dialogs"),
                    tr("The last item must not come before the first. The end was set to the start; "
                       "adjust it if needed and press Continue again.", "Dialogs"),
                )
                return
            self._choice = {"mode": "range", "start": start, "end": end}
        else:
            self._choice = {"mode": "all", "start": 1, "end": self.total_entries}
        naming_template = self.naming_template_edit.text().strip()
        if naming_template:
            if (
                "/" in naming_template or "\\" in naming_template
                or ".." in naming_template
                or Path(naming_template).is_absolute()
                or (len(naming_template) >= 2 and naming_template[1] == ":")
            ):
                QMessageBox.warning(
                    self, tr("Invalid filename template", "Dialogs"),
                    tr("The playlist template must be a filename and cannot contain folder paths or '..'.", "Dialogs"),
                )
                return
            self._choice["naming_template"] = naming_template
        # Item 2: reverse_order only affects the range and "all" modes -
        # "video" mode is one entry, and "selected" mode preserves the
        # user's picked order.
        if self._choice.get("mode") in ("all", "range"):
            self._choice["reverse_order"] = self.reverse_order_check.isChecked()
        self.accept()

    def choice(self) -> dict:
        return dict(self._choice)


class SearchSitesDialog(QDialog):
    """Phase 5 item 11: build a yt-dlp search expression.

    yt-dlp accepts "ytsearchN:query" as a pseudo-URL and expands it to
    a playlist of N search results. The rest of the app treats that
    playlist the same way as any other - the user clicks Download and
    gets PlaylistDownloadDialog, which becomes the result picker.

    Only YouTube search is exposed today because ytsearch is
    YouTube-specific in yt-dlp; other sites have site-specific search
    extractors but none is universal enough to offer a single "search
    everywhere" entry.
    """

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Search sites", "Dialogs"))
        self.resize(480, 220)

        layout = QVBoxLayout(self)
        layout.addWidget(_muted(tr(
            "Search YouTube for videos and pick which results to queue. "
            "The results appear as a playlist when you click Download.",
            "Dialogs",
        )))

        query_row = QHBoxLayout()
        query_row.addWidget(QLabel(tr("Search:", "Dialogs")))
        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText(
            tr("e.g. nature documentary", "Dialogs"),
        )
        query_row.addWidget(self.query_edit, 1)
        layout.addLayout(query_row)

        count_row = QHBoxLayout()
        count_row.addWidget(QLabel(tr("Results:", "Dialogs")))
        self.count_spin = QSpinBox()
        self.count_spin.setRange(1, 50)
        self.count_spin.setValue(10)
        count_row.addWidget(self.count_spin)
        count_row.addStretch(1)
        layout.addLayout(count_row)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel_btn = QPushButton(tr("Cancel", "Dialogs"))
        cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(cancel_btn)
        self.ok_btn = QPushButton(tr("Search", "Dialogs"))
        self.ok_btn.setProperty("variant", "accent")
        self.ok_btn.setEnabled(False)
        self.ok_btn.clicked.connect(self._accept)
        buttons.addWidget(self.ok_btn)
        layout.addLayout(buttons)
        self.query_edit.textChanged.connect(
            lambda text: self.ok_btn.setEnabled(bool(text.strip()))
        )
        self.query_edit.returnPressed.connect(self._accept)
        self.finished.connect(self.deleteLater)

    def _accept(self) -> None:
        query = self.query_edit.text().strip()
        if not query:
            return
        count = int(self.count_spin.value())
        # ytsearch accepts the query directly including spaces; no
        # encoding needed because the whole pseudo-URL is passed to
        # yt-dlp as a single string, not parsed as a real URL.
        self._result = f"ytsearch{count}:{query}"
        self.accept()

    def result_url(self) -> str:
        return getattr(self, "_result", "")


class BandwidthScheduleDialog(QDialog):
    """Phase 5 items 1-2 + S2: edit time-of-day speed schedules and
    per-site speed overrides.

    Two tabs:
      * **Time-based** — Start / End / Limit rows. The first matching
        range wins; a range whose end is before its start wraps midnight
        (22:00 to 06:00 covers 10pm-6am). Empty schedule = manual limit.
      * **Per-site** — Hostname / Limit rows. A blank Limit inherits
        the schedule / manual limit; `0` means "unlimited for this
        host". More specific hostnames win (music.youtube.com beats
        youtube.com).

    A schedule or per-site change takes effect on the NEXT download
    that starts; a running download keeps the limit it began with.
    Documented here rather than silently surprising users who change a
    limit at 21:59 and expect a running 10-hour download to throttle.
    """

    def __init__(self, schedules: list, per_site_limits: Optional[dict] = None,
                 parent: Optional[QWidget] = None,
                 per_site_request_delays: Optional[dict] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Bandwidth schedule", "Dialogs"))
        self.resize(820, 540)

        self._schedules = [
            dict(s) for s in (schedules or []) if isinstance(s, dict)
        ]
        self._per_site_limits = dict(per_site_limits or {})
        # #17: per-site request delay. Same table rows as the speed
        # limits but a different column; the two dicts may not have
        # the same key set (a host may have only one of the two).
        self._per_site_request_delays = dict(per_site_request_delays or {})

        layout = QVBoxLayout(self)
        self._tabs = QTabWidget()
        self._tabs.addTab(
            self._build_schedule_tab(), tr("Time-based", "Dialogs"),
        )
        self._tabs.addTab(
            self._build_per_site_tab(), tr("Per-site", "Dialogs"),
        )
        layout.addWidget(self._tabs, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton(tr("Cancel", "Dialogs"))
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        save = QPushButton(tr("Save", "Dialogs"))
        save.setProperty("variant", "accent")
        save.clicked.connect(self._save)
        buttons.addWidget(save)
        layout.addLayout(buttons)
        self.finished.connect(self.deleteLater)

    # ------------------------------------------------------------------
    # Time-based tab
    # ------------------------------------------------------------------

    def _build_schedule_tab(self) -> QWidget:
        tab = QWidget()
        tab_layout = QVBoxLayout(tab)
        tab_layout.addWidget(_muted(tr(
            "Throttle downloads to a different speed limit during specific "
            "time ranges. The first matching range wins. A range whose end "
            "time is earlier than its start wraps midnight (e.g. 22:00 to "
            "06:00 covers 10pm through 6am). A schedule change takes effect "
            "on the next download that starts. Leave the list empty to "
            "always use the manual speed limit.",
            "Dialogs",
        )))
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([
            tr("Start (HH:MM)", "Dialogs"),
            tr("End (HH:MM)", "Dialogs"),
            tr("Limit (KB/s, 0 = unlimited)", "Dialogs"),
        ])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        tab_layout.addWidget(self.table, 1)
        btn_row = QHBoxLayout()
        add_btn = QPushButton(tr("Add rule", "Dialogs"))
        add_btn.clicked.connect(self._add_rule)
        btn_row.addWidget(add_btn)
        remove_btn = QPushButton(tr("Remove selected", "Dialogs"))
        remove_btn.clicked.connect(self._remove_selected)
        btn_row.addWidget(remove_btn)
        btn_row.addStretch(1)
        tab_layout.addLayout(btn_row)
        self._refresh_table()
        return tab

    def _refresh_table(self) -> None:
        self.table.setRowCount(len(self._schedules))
        for row, sched in enumerate(self._schedules):
            self.table.setItem(row, 0, QTableWidgetItem(sched.get("start", "")))
            self.table.setItem(row, 1, QTableWidgetItem(sched.get("end", "")))
            self.table.setItem(row, 2, QTableWidgetItem(str(sched.get("limit_kbps", 0))))

    def _harvest_schedule_table(self) -> None:
        """Copy what is typed in the table back into the list, so adding or removing a row never throws edits away."""
        rows = []
        for row in range(self.table.rowCount()):
            cells = [(self.table.item(row, c).text() if self.table.item(row, c) else "").strip() for c in range(3)]
            rows.append({"start": cells[0], "end": cells[1], "limit_kbps": cells[2]})
        self._schedules = rows

    def _harvest_site_table(self) -> None:
        limits, delays = {}, {}
        for row in range(self.site_table.rowCount()):
            cells = [(self.site_table.item(row, c).text() if self.site_table.item(row, c) else "").strip() for c in range(3)]
            host = normalize_host_rule(cells[0]) if cells[0] else None
            if not host:
                continue
            limits[host] = cells[1] or None
            delays[host] = cells[2] or None
        self._per_site_limits, self._per_site_request_delays = limits, delays

    def _add_rule(self) -> None:
        self._harvest_schedule_table()
        self._schedules.append({"start": "22:00", "end": "06:00", "limit_kbps": 500})
        self._refresh_table()

    def _remove_selected(self) -> None:
        self._harvest_schedule_table()
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            if 0 <= row < len(self._schedules):
                del self._schedules[row]
        self._refresh_table()

    # ------------------------------------------------------------------
    # Per-site tab
    # ------------------------------------------------------------------

    def _build_per_site_tab(self) -> QWidget:
        tab = QWidget()
        tab_layout = QVBoxLayout(tab)
        tab_layout.addWidget(_muted(tr(
            "Override the speed limit and/or per-request delay for specific "
            "hosts. More specific hostnames win (music.youtube.com beats "
            "youtube.com). Speed limit: blank = use the schedule or manual "
            "limit, 0 = unlimited for this host. Request delay (#17): blank "
            "= use the global request pacing, a number = sleep that many ms "
            "between individual HTTP requests to this host (0 = explicitly "
            "no delay for this host). Changes apply to downloads that start "
            "after saving - running downloads keep their current limits.",
            "Dialogs",
        )))
        self.site_table = QTableWidget(0, 3)
        self.site_table.setHorizontalHeaderLabels([
            tr("Hostname", "Dialogs"),
            tr("Speed limit (KB/s)", "Dialogs"),
            tr("Request delay (ms)", "Dialogs"),
        ])
        for col in range(3):
            self.site_table.horizontalHeader().setSectionResizeMode(
                col, QHeaderView.Stretch)
        self.site_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.site_table.setAlternatingRowColors(True)
        tab_layout.addWidget(self.site_table, 1)
        btn_row = QHBoxLayout()
        add_btn = QPushButton(tr("Add host", "Dialogs"))
        add_btn.clicked.connect(self._add_site)
        btn_row.addWidget(add_btn)
        remove_btn = QPushButton(tr("Remove selected", "Dialogs"))
        remove_btn.clicked.connect(self._remove_site)
        btn_row.addWidget(remove_btn)
        btn_row.addStretch(1)
        tab_layout.addLayout(btn_row)
        self._refresh_site_table()
        return tab

    def _refresh_site_table(self) -> None:
        # #17: the union of the two dicts, so a host with only a
        # request delay (no speed limit) still appears, and a host
        # with only a speed limit still appears.
        hosts = sorted(
            set(self._per_site_limits) | set(self._per_site_request_delays)
        )
        self.site_table.setRowCount(len(hosts))
        for row, host in enumerate(hosts):
            self.site_table.setItem(row, 0, QTableWidgetItem(host))
            limit = self._per_site_limits.get(host)
            self.site_table.setItem(
                row, 1,
                QTableWidgetItem("" if limit is None else str(limit)),
            )
            delay = self._per_site_request_delays.get(host)
            self.site_table.setItem(
                row, 2,
                QTableWidgetItem("" if delay is None else str(delay)),
            )

    def _add_site(self) -> None:
        host, ok = QInputDialog.getText(
            self, tr("Add host", "Dialogs"),
            tr("Hostname (e.g. youtube.com):", "Dialogs"),
        )
        host = normalize_host_rule(host or "")        # also accepts a pasted link; leaves just the host
        if not ok or not host:
            return
        self._harvest_site_table()
        # #17: add the host with both fields "not set" - the user
        # fills whichever cell they want in the table. A None here
        # means the same thing the stored value does: "no override
        # for this dimension, use the schedule / global default".
        if host not in self._per_site_limits:
            self._per_site_limits[host] = None
        if host not in self._per_site_request_delays:
            self._per_site_request_delays[host] = None
        self._refresh_site_table()

    def _remove_site(self) -> None:
        self._harvest_site_table()
        rows = sorted(
            {index.row() for index in self.site_table.selectedIndexes()},
            reverse=True,
        )
        for row in rows:
            if 0 <= row < self.site_table.rowCount():
                item = self.site_table.item(row, 0)
                if item is not None:
                    # #17: remove the host from BOTH dicts so a row
                    # can't leave orphan data in the request-delay
                    # dict while its speed-limit entry is gone.
                    host = normalize_host_rule(item.text()) or item.text()
                    self._per_site_limits.pop(host, None)
                    self._per_site_request_delays.pop(host, None)
        self._refresh_site_table()
    # ------------------------------------------------------------------
    # Save
    # ------------------------------------------------------------------

    def _save(self) -> None:

        # -- Validate time-based tab -------------------------------------
        result_schedules = []
        for row in range(self.table.rowCount()):
            start_item = self.table.item(row, 0)
            end_item = self.table.item(row, 1)
            limit_item = self.table.item(row, 2)
            start = (start_item.text() if start_item else "").strip()
            end = (end_item.text() if end_item else "").strip()
            limit_text = (limit_item.text() if limit_item else "0").strip()
            if not is_hhmm(start) or not is_hhmm(end):
                QMessageBox.warning(
                    self, tr("Bandwidth schedule", "Dialogs"),
                    tr("Time-based row {row}: times must be HH:MM (24-hour).",
                       "Dialogs").format(row=row + 1),
                )
                return
            try:
                kbps = int(limit_text or "0")
            except ValueError:
                QMessageBox.warning(
                    self, tr("Bandwidth schedule", "Dialogs"),
                    tr("Time-based row {row}: limit must be a whole number.",
                       "Dialogs").format(row=row + 1),
                )
                return
            if kbps < 0:
                QMessageBox.warning(
                    self, tr("Bandwidth schedule", "Dialogs"),
                    tr("Time-based row {row}: limit must be zero or greater.",
                       "Dialogs").format(row=row + 1),
                )
                return
            result_schedules.append({"start": start, "end": end, "limit_kbps": kbps})

        # -- Validate per-site tab ---------------------------------------
        result_limits = {}
        result_delays = {}
        for row in range(self.site_table.rowCount()):
            host_item = self.site_table.item(row, 0)
            limit_item = self.site_table.item(row, 1)
            delay_item = self.site_table.item(row, 2)
            host = (host_item.text() if host_item else "").strip().lower()
            if not host:
                continue
            host = host.removeprefix("www.").rstrip(".")
            if not host:
                continue
            limit_text = (limit_item.text() if limit_item else "").strip()
            if limit_text:
                try:
                    kbps = int(limit_text)
                except ValueError:
                    QMessageBox.warning(
                        self, tr("Bandwidth schedule", "Dialogs"),
                        tr("Per-site row {row}: speed limit must be a "
                           "whole number (or blank to inherit).",
                           "Dialogs").format(row=row + 1),
                    )
                    return
                if kbps < 0:
                    QMessageBox.warning(
                        self, tr("Bandwidth schedule", "Dialogs"),
                        tr("Per-site row {row}: speed limit must be zero "
                           "or greater.", "Dialogs").format(row=row + 1),
                    )
                    return
                result_limits[host] = kbps
            delay_text = (delay_item.text() if delay_item else "").strip()
            if delay_text:
                try:
                    delay_ms = int(delay_text)
                except ValueError:
                    QMessageBox.warning(
                        self, tr("Bandwidth schedule", "Dialogs"),
                        tr("Per-site row {row}: request delay must be a "
                           "whole number of milliseconds (or blank to "
                           "use the global pacing).",
                           "Dialogs").format(row=row + 1),
                    )
                    return
                if delay_ms < 0:
                    QMessageBox.warning(
                        self, tr("Bandwidth schedule", "Dialogs"),
                        tr("Per-site row {row}: request delay must be "
                           "zero or greater.", "Dialogs").format(row=row + 1),
                    )
                    return
                result_delays[host] = delay_ms

        self._schedules = result_schedules
        self._per_site_limits = result_limits
        self._per_site_request_delays = result_delays
        self.accept()

    def result_schedules(self) -> list:
        return list(self._schedules)

    def result_per_site_limits(self) -> dict:
        return dict(self._per_site_limits)

    def result_per_site_request_delay(self) -> dict:
        return dict(self._per_site_request_delays)


class SiteProfilesDialog(QDialog):
    """Item 50: manage hostname -> download profile mappings.

    A site profile is applied automatically when a URL from its host
    is queued, so a user can, e.g., set "archive MKV + subtitles" as
    the default for youtube.com and "phone MP4" for tiktok.com without
    changing the panel every time.

    The dialog is deliberately simple: it edits the raw mapping. The
    "Default for site..." button on the Download page saves the
    currently-selected profile for the currently-selected link's host
    without opening this dialog - this one is for reviewing or
    cleaning up entries later.
    """

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Site Profiles", "Dialogs"))
        self.resize(560, 420)

        # Item 50 lives in site_profiles.py; imported here so
        # constants.SITE_PROFILES_PATH is only read when the dialog
        # actually opens (matches the pattern used by CookieProfilesDialog).
        from core.base import load_site_profiles, save_site_profiles
        self._load = load_site_profiles
        self._save = save_site_profiles
        self.profiles = self._load()

        layout = QVBoxLayout(self)
        layout.addWidget(_muted(tr(
            "When a link from one of these hosts is queued, its profile's "
            "settings are applied to that download. Hostnames match "
            "subdomains automatically (a \"youtube.com\" entry also "
            "matches \"www.youtube.com\" and \"music.youtube.com\").",
            "Dialogs",
        )))

        self.list_widget = QListWidget()
        layout.addWidget(self.list_widget, 1)

        btn_row = QHBoxLayout()
        add_btn = QPushButton(tr("Add...", "Dialogs"))
        add_btn.clicked.connect(self._add)
        btn_row.addWidget(add_btn)
        remove_btn = QPushButton(tr("Remove", "Dialogs"))
        remove_btn.setProperty("variant", "danger")
        remove_btn.clicked.connect(self._remove_selected)
        btn_row.addWidget(remove_btn)
        btn_row.addStretch(1)
        close_btn = QPushButton(tr("Close", "Dialogs"))
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

        self._refresh_list()
        self.finished.connect(self.deleteLater)

    def _refresh_list(self) -> None:
        from core.base import load_download_profiles
        from core.base import BUILTIN_DOWNLOAD_PROFILES
        self.list_widget.clear()
        user_profiles = {p["id"]: p["name"] for p in load_download_profiles()}
        for host in sorted(self.profiles.keys()):
            profile_id = self.profiles[host]
            if profile_id.startswith("builtin:"):
                builtin = BUILTIN_DOWNLOAD_PROFILES.get(profile_id.split(":", 1)[1])
                profile_name = builtin["name"] if builtin else f"(missing built-in {profile_id})"
            else:
                profile_name = user_profiles.get(profile_id, f"(missing profile {profile_id})")
            item = QListWidgetItem(f"{host}  \u2192  {profile_name}")
            item.setData(Qt.UserRole, host)
            self.list_widget.addItem(item)

    def _add(self) -> None:
        from core.base import load_download_profiles
        from core.base import BUILTIN_DOWNLOAD_PROFILES
        host, ok = QInputDialog.getText(
            self, tr("Add Site Profile", "Dialogs"),
            tr("Hostname (e.g. youtube.com):", "Dialogs"),
        )
        host = normalize_host_rule(host or "")        # also accepts a pasted link; leaves just the host
        if not ok or not host:
            return
        choices = []
        for pid, profile in BUILTIN_DOWNLOAD_PROFILES.items():
            choices.append((f"{profile['name']} (built-in)", f"builtin:{pid}"))
        for profile in load_download_profiles():
            choices.append((profile["name"], profile["id"]))
        if not choices:
            QMessageBox.information(
                self, tr("Add Site Profile", "Dialogs"),
                tr("No download profiles exist yet. Save one from the "
                   "Download page's \"Save profile...\" button first.",
                   "Dialogs"),
            )
            return
        labels = [c[0] for c in choices]
        label, ok = QInputDialog.getItem(
            self, tr("Add Site Profile", "Dialogs"),
            tr("Profile for {host}:", "Dialogs").format(host=host),
            labels, 0, False,
        )
        if not ok:
            return
        idx = labels.index(label)
        self.profiles[host] = choices[idx][1]
        self._save(self.profiles)
        self._refresh_list()

    def _remove_selected(self) -> None:
        item = self.list_widget.currentItem()
        if item is None:
            return
        host = item.data(Qt.UserRole)
        if host in self.profiles:
            del self.profiles[host]
            self._save(self.profiles)
            self._refresh_list()


class SubtitleLanguagesDialog(QDialog):
    """Checklist picker for subtitle languages, so picking several doesn't
    mean typing "en,es,fr" by hand. Anything already in the current
    selection that isn't in COMMON_LANGUAGES (a rarer code, or one of
    yt-dlp's patterns like "en.*") is kept in the free-text box below the
    list rather than silently dropped, and whatever is typed there is
    merged back into the result."""

    def __init__(self, selected: list, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Subtitle languages", "Dialogs"))
        self.resize(380, 540)

        layout = QVBoxLayout(self)
        layout.addWidget(_muted(tr(
            "Tick every language you want subtitles for. Whether auto-generated "
            "captions are included is a separate option in Options.", "Dialogs",
        )))

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText(tr("Filter languages...", "Dialogs"))
        self.filter_edit.setAccessibleName(tr("Filter languages", "Dialogs"))
        self.filter_edit.textChanged.connect(self._apply_filter)
        layout.addWidget(self.filter_edit)

        self.list = QListWidget()
        for code in COMMON_LANGUAGES:
            item = QListWidgetItem(f"{LANGUAGE_NAMES.get(code, code)}  ({code})")
            item.setData(Qt.UserRole, code)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if code in selected else Qt.Unchecked)
            self.list.addItem(item)
        layout.addWidget(self.list, 1)

        layout.addWidget(QLabel(tr("Other codes or patterns:", "Dialogs")))
        self.custom_edit = QLineEdit()
        self.custom_edit.setPlaceholderText(tr("e.g. zh-TW, en.*", "Dialogs"))
        self.custom_edit.setText(",".join(c for c in selected if c not in COMMON_LANGUAGES))
        layout.addWidget(self.custom_edit)

        buttons = QHBoxLayout()
        clear_btn = QPushButton(tr("Select none", "Dialogs"))
        clear_btn.setProperty("variant", "text")
        clear_btn.clicked.connect(self._select_none)
        buttons.addWidget(clear_btn)
        buttons.addStretch(1)
        cancel_btn = QPushButton(tr("Cancel", "Dialogs"))
        cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(cancel_btn)
        ok_btn = QPushButton(tr("OK", "Dialogs"))
        ok_btn.setProperty("variant", "accent")
        ok_btn.clicked.connect(self.accept)
        buttons.addWidget(ok_btn)
        layout.addLayout(buttons)
        self.finished.connect(self.deleteLater)

    def _apply_filter(self, text: str) -> None:
        needle = text.strip().lower()
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setHidden(bool(needle) and needle not in item.text().lower())

    def _select_none(self) -> None:
        for i in range(self.list.count()):
            self.list.item(i).setCheckState(Qt.Unchecked)
        self.custom_edit.clear()

    def selected_languages(self) -> list:
        """Ticked languages (in list order) followed by any extra codes
        typed in the free-text box; hidden-by-filter rows still count."""
        chosen = [
            self.list.item(i).data(Qt.UserRole)
            for i in range(self.list.count())
            if self.list.item(i).checkState() == Qt.Checked
        ]
        for code in parse_language_list(self.custom_edit.text()):
            if code not in chosen:
                chosen.append(code)
        return chosen


def _preview_url_batch(urls: list, proxy: str = "") -> list:
    if len(urls) <= 1:
        return [preview_url(url, proxy=proxy) for url in urls]
    # L23: parallelize — each URL's expansion is I/O-bound; running
    # them sequentially made a 20-URL paste take ~20 s. Four workers
    # is a compromise between throughput and hammering the same host.
    from concurrent.futures import ThreadPoolExecutor
    import threading
    per_host: dict = {}
    guard = threading.Lock()

    def one(url: str):
        host = urlparse(url).netloc.lower()
        with guard:
            gate = per_host.setdefault(host, threading.Semaphore(2))      # at most 2 requests to one host
        with gate:
            return preview_url(url, proxy=proxy)

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(one, url) for url in urls]
        return [f.result() for f in futures]


class URLPreviewDialog(QDialog):
    def __init__(self, urls: list, parent: Optional[QWidget] = None, proxy: str = ""):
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
        self.table.setHorizontalHeaderLabels([
            tr("Original", "Dialogs"), tr("Normalized", "Dialogs"),
            tr("Redirect target", "Dialogs"), tr("Type", "Dialogs"),
        ])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        for row, url in enumerate(self.urls):
            valid, checked = validate_url(url)
            normalized = normalize_url(checked) if valid else url
            for column, value in enumerate((url, normalized, tr("Checking...", "Dialogs"), detect_url_type(normalized))):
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
            _preview_url_batch, self.urls, self._proxy,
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
                result["original"], result["normalized"], result["redirected"], result["url_type"],
            )
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(value))
        self.use_redirected_button.setEnabled(bool(results))

    def _accept_normalized(self) -> None:
        self._selected_urls = [result["normalized"] for result in self.results] if self.results else [
            normalize_url(validate_url(url)[1]) if validate_url(url)[0] else url for url in self.urls
        ]
        self.accept()

    def _accept_redirected(self) -> None:
        self._selected_urls = [result["redirected"] for result in self.results]
        self.accept()

    def selected_urls(self) -> list:
        return self._selected_urls


class URLRulesDialog(QDialog):
    rules_changed = Signal(dict)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("URL Allowlist and Blocklist", "Dialogs"))
        self.resize(560, 620)
        self.rules = load_url_rules()

        layout = QVBoxLayout(self)
        layout.addWidget(_muted(tr(
            "Use one host per line. Subdomains match automatically; the blocklist always takes precedence.",
            "Dialogs",
        )))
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

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Ignored Links", "Dialogs"))
        self.resize(480, 380)
        self.urls = load_ignored_urls()

        layout = QVBoxLayout(self)
        layout.addWidget(_muted(tr(
            "Links here are never auto-added by clipboard watching or the watch "
            "folder. You can still paste them in manually at any time.", "Dialogs",
        )))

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
        reply = QMessageBox.question(self, tr("Clear ignored links", "Dialogs"), tr("Remove all ignored links?", "Dialogs"))
        if reply == QMessageBox.Yes:
            self.urls = []
            save_ignored_urls(self.urls)
            self.list_widget.clear()
            self.ignored_changed.emit()

class StorageCleanupDialog(QDialog):
    """Item 44: three non-destructive ways to free space at the
    download folder, offered from the low-disk toast.

      * Open the folder in the OS file manager.
      * Delete orphaned partial files (only those not owned by a
        current queue item, so active downloads keep their .part).
      * Delete the oldest completed downloads and their history
        file references. History entries are kept; only the files on
        disk are removed, and the affected entries are marked
        verification_status="unavailable" so their "Verified" chip
        stops claiming a file that no longer exists.
    """

    def __init__(self, folder: str, queue_manager,
                 history: Optional[list] = None,
                 on_changed=None,
                 parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.folder = folder
        self.queue_manager = queue_manager
        # Item 44: this list is the caller's history_widget.history
        # by reference. Mutating entries in place updates the widget,
        # and `on_changed` (bound to HistoryWidget.save_now) persists
        # the change without waiting for the 500 ms debounce.
        self.history = history if history is not None else []
        self._on_changed = on_changed
        self._partial_count = 0
        self._oldest_entries: list = []

        from core.utils import free_disk_bytes, format_size  # local import
        self._format_size = format_size
        self._free_disk_bytes = free_disk_bytes

        self.setWindowTitle(tr("Storage cleanup", "Dialogs"))
        self.resize(540, 460)

        layout = QVBoxLayout(self)
        layout.addWidget(_muted(tr(
            "Free space at: {folder}", "Dialogs",
        ).format(folder=folder)))

        free = free_disk_bytes(folder)
        self.free_label = QLabel(
            tr("Currently free: {size}", "Dialogs").format(
                size=format_size(free) if free is not None
                else tr("unknown", "Dialogs"),
            )
        )
        self.free_label.setProperty("role", "header")
        layout.addWidget(self.free_label)

        layout.addSpacing(10)

        # ---- 1. Open folder ---------------------------------------
        open_btn = QPushButton(tr("Open folder", "Dialogs"))
        open_btn.clicked.connect(lambda: open_folder(folder))
        layout.addWidget(open_btn)
        layout.addWidget(_muted(tr(
            "Inspect the folder manually in your file manager.", "Dialogs",
        )))

        layout.addSpacing(8)

        # ---- 2. Delete orphaned partial files ---------------------
        self.partial_label = _muted("")
        self._refresh_partial_label()
        partial_btn = QPushButton(tr("Remove orphaned partial files...", "Dialogs"))
        partial_btn.setToolTip(tr(
            "Deletes .part / .ytdl / .aria2 files that don't belong to any "
            "item currently in the queue. Partial files that ARE owned by a "
            "queued or active download are kept so it can still resume.",
            "Dialogs",
        ))
        partial_btn.clicked.connect(self._remove_partials)
        layout.addWidget(partial_btn)
        layout.addWidget(self.partial_label)

        layout.addSpacing(8)

        # ---- 3. Delete oldest completed downloads -----------------
        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Delete oldest completed downloads:", "Dialogs")))
        self.count_spin = QSpinBox()
        self.count_spin.setRange(1, 20)
        self.count_spin.setValue(3)
        row.addWidget(self.count_spin)
        delete_btn = QPushButton(tr("Delete", "Dialogs"))
        delete_btn.setProperty("variant", "danger")
        delete_btn.clicked.connect(self._delete_oldest)
        row.addWidget(delete_btn)
        row.addStretch(1)
        layout.addLayout(row)

        self.oldest_label = _muted("")
        self._refresh_oldest_label()
        layout.addWidget(self.oldest_label)

        layout.addStretch(1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        close_btn = QPushButton(tr("Close", "Dialogs"))
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)
        self.finished.connect(self.deleteLater)

    # ------------------------------------------------------------------
    # Partial files
    # ------------------------------------------------------------------

    def _partial_files(self) -> list:
        folder_path = Path(self.folder)
        found = []
        for suffix in ("*.part", "*.ytdl", "*.aria2", "*.part-Frag*"):
            try:
                found.extend(folder_path.glob(suffix))
            except (OSError, ValueError):
                continue
        return [p for p in found if p.is_file()]

    def _refresh_partial_label(self) -> None:
        partials = self._partial_files()
        self._partial_count = len(partials)
        try:
            total = sum(p.stat().st_size for p in partials)
        except OSError:
            total = 0
        self.partial_label.setText(tr(
            "{count} partial file(s) on disk, {size} total.",
            "Dialogs",
        ).format(count=self._partial_count, size=self._format_size(total)))

    def _remove_partials(self) -> None:
        # Only orphaned partials are removed. `find_orphaned_partials`
        # applies the same ownership rules as `_clear_partial_download_files`
        # (recorded file_path + title-anchored outtmpl) and refuses to
        # claim a file it can't safely attribute - which means any
        # partial that MIGHT belong to a live download shows up as
        # orphaned and is left for the confirmation dialog below,
        # where the user sees exactly what will be deleted.
        orphans = self.queue_manager.find_orphaned_partials(self.folder)
        if not orphans:
            QMessageBox.information(
                self, tr("Remove partial files", "Dialogs"),
                tr(
                    "No orphaned partial files were found. Partial files "
                    "belonging to active queue items are kept so their "
                    "downloads can resume.",
                    "Dialogs",
                ),
            )
            return
        try:
            total = sum(p.stat().st_size for p in orphans)
        except OSError:
            total = 0
        preview = "\n".join(f"  \u2022 {p.name}" for p in orphans[:10])
        if len(orphans) > 10:
            preview += tr(
                "\n  \u2026 and {n} more", "Dialogs",
            ).format(n=len(orphans) - 10)
        reply = QMessageBox.question(
            self, tr("Remove partial files", "Dialogs"),
            tr(
                "Delete {count} orphaned partial file(s) ({size})?\n\n"
                "{preview}",
                "Dialogs",
            ).format(count=len(orphans), size=self._format_size(total), preview=preview),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        deleted, errors = self.queue_manager.delete_orphaned_partials(orphans)
        if errors:
            QMessageBox.warning(
                self, tr("Remove partial files", "Dialogs"),
                tr(
                    "Deleted {deleted} of {total} file(s). The rest could "
                    "not be removed (first error: {err}).",
                    "Dialogs",
                ).format(
                    deleted=deleted, total=len(orphans), err=errors[0],
                ),
            )
        else:
            QMessageBox.information(
                self, tr("Remove partial files", "Dialogs"),
                tr(
                    "Deleted {count} orphaned partial file(s).",
                    "Dialogs",
                ).format(count=deleted),
            )
        self._refresh_partial_label()
        self._refresh_oldest_label()

    # ------------------------------------------------------------------
    # Oldest completed downloads
    # ------------------------------------------------------------------

    def _completed_in_folder(self) -> list:
        """Return [(mtime, path, entry), ...] oldest-first for every
        Completed history entry whose file is still on disk inside
        `self.folder`."""
        folder_path = Path(self.folder).resolve()
        rows = []
        for entry in self.history:
            if entry.get("status") != "Completed":
                continue
            file_path = entry.get("file_path")
            if not file_path:
                continue
            try:
                path = Path(file_path)
                if not path.is_file():
                    continue
                resolved = path.resolve()
                if folder_path not in resolved.parents and resolved != folder_path:
                    continue
                rows.append((resolved.stat().st_mtime, resolved, entry))
            except OSError:
                continue
        rows.sort(key=lambda row: row[0])
        return rows

    def _refresh_oldest_label(self) -> None:
        rows = self._completed_in_folder()
        self._oldest_entries = rows
        if not rows:
            self.oldest_label.setText(tr(
                "No completed downloads with files in this folder.",
                "Dialogs",
            ))
            return
        try:
            total = sum(p.stat().st_size for _, p, _ in rows)
        except OSError:
            total = 0
        self.oldest_label.setText(tr(
            "{count} completed download(s), {size} total. Oldest: {name}.",
            "Dialogs",
        ).format(count=len(rows), size=self._format_size(total), name=rows[0][1].name))

    def _delete_oldest(self) -> None:
        if not self._oldest_entries:
            return
        n = min(self.count_spin.value(), len(self._oldest_entries))
        targets = self._oldest_entries[:n]
        try:
            total = sum(p.stat().st_size for _, p, _ in targets)
        except OSError:
            total = 0
        preview = "\n".join(f"  \u2022 {p.name}" for _, p, _ in targets[:5])
        if len(targets) > 5:
            preview += tr(
                "\n  \u2026 and {n} more", "Dialogs",
            ).format(n=len(targets) - 5)
        reply = QMessageBox.question(
            self, tr("Delete oldest completed downloads", "Dialogs"),
            tr(
                "Permanently delete {count} file(s) ({size})?\n\n"
                "{preview}\n\n"
                "The corresponding history entries are kept, but the files "
                "on disk will be removed and the entries will no longer show "
                "as verified.",
                "Dialogs",
            ).format(count=n, size=self._format_size(total), preview=preview),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        deleted = 0
        errors: list = []
        for _, path, entry in targets:
            try:
                path.unlink()
                deleted += 1
                # Keep the entry in history, but stop it claiming a
                # verified file that no longer exists. Downstream reads
                # (verification chip, history tree, stats) treat an
                # empty file_path / "unavailable" as "file gone", which
                # is exactly the state we've created.
                entry["file_path"] = ""
                entry["verification_status"] = "unavailable"
                entry["verification_error"] = tr(
                    "File deleted to free space.", "Dialogs",
                )
                entry["file_sha256"] = None
            except OSError as error:
                errors.append(f"{path.name}: {error}")
        if self._on_changed is not None:
            try:
                self._on_changed()
            except Exception:  # noqa: BLE001 - a save failure must not crash the dialog
                pass
        if errors:
            QMessageBox.warning(
                self, tr("Delete oldest completed downloads", "Dialogs"),
                tr(
                    "Deleted {deleted} of {total} file(s). The rest could "
                    "not be removed (first error: {err}).",
                    "Dialogs",
                ).format(deleted=deleted, total=n, err=errors[0]),
            )
        else:
            QMessageBox.information(
                self, tr("Delete oldest completed downloads", "Dialogs"),
                tr(
                    "Deleted {count} file(s), freeing roughly {size}.",
                    "Dialogs",
                ).format(count=deleted, size=self._format_size(total)),
            )
        self._refresh_partial_label()
        self._refresh_oldest_label()

class CookieProfileEditDialog(QDialog):
    """Add or edit a single saved cookie profile. Mirrors the fields the
    old quick-pick cookie controls in options_panel.py already collect
    (source + file path, or source + browser), just under a name so it
    can be saved and reused across sessions/sites instead of re-entered
    every time."""

    def __init__(self, profile: Optional[dict] = None, parent: Optional[QWidget] = None):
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
            QMessageBox.warning(self, tr("File required", "Dialogs"), tr("Pick a cookies file for this profile.", "Dialogs"))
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

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Cookie Profiles", "Dialogs"))
        self.resize(420, 380)
        self.profiles = load_cookie_profiles()

        layout = QVBoxLayout(self)
        layout.addWidget(_muted(
            "Save cookies for different sites/accounts so you can switch "
            "between them instead of re-picking a file or browser each time."
        ))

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
                date_str = time.strftime("%Y-%m-%d", time.localtime(expiry["earliest_expiry"]))
                if expiry["expired"]:
                    label += f"  \u2014 \u26a0 expired {date_str}"
                    item.setForeground(QColor("#B3261E"))
                else:
                    label += f"  \u2014 expires {date_str}"
            item.setText(label)
            item.setData(Qt.UserRole, profile.get("id"))
            self.list_widget.addItem(item)

    def _selected_profile(self) -> Optional[dict]:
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
        reply = QMessageBox.question(self, tr("Delete profile", "Dialogs"), tr("Delete '{name}'?", "Dialogs").format(name=profile.get('name', 'Unnamed')))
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
                    )         # a duplicated profile points at the same file; keep it while another profile uses it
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

    def __init__(self, parent: Optional[QWidget] = None):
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
        if any(p["id"] != profile_id and p.get("name", "").strip().casefold() == name.casefold()
               for p in self.profiles):
            QMessageBox.warning(self, tr("Name in use", "Dialogs"),
                                tr("Another profile already has that name.", "Dialogs"))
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
