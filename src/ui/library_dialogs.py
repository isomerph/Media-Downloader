"""Library dialogs: storage dashboard + clean-up, folder integrity re-check, preview player."""

import os
import threading
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox,
    QProgressBar, QPushButton, QSlider, QSpinBox, QTableWidget, QTableWidgetItem,
    QTabWidget, QVBoxLayout, QWidget,
)

from core import library
from core.i18n import tr
from core.utils import format_size, open_folder
from core.workers import heavy_pool
from ui.qt_bridge import run_in_background


def _table(headers: List[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setStretchLastSection(True)
    return table


def _cell(text: str, align_right: bool = False) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    if align_right:
        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    return item


class StorageDashboardDialog(QDialog):
    """Where the disk space went, plus a clean-up wizard.

    ``files_deleted`` carries the paths removed so the history can mark
    them as gone."""

    files_deleted = Signal(list)

    def __init__(self, entries: List[dict], parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Storage", "Library"))
        self.resize(820, 560)
        self._entries = entries
        self._candidates: List[tuple] = []
        outer = QVBoxLayout(self)
        self.summary_label = QLabel("")
        self.summary_label.setProperty("role", "title")
        outer.addWidget(self.summary_label)
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs, 1)

        self.site_table = _table([tr("Website", "Library"), tr("Files", "Library"), tr("Size", "Library")])
        self.folder_table = _table([tr("Folder", "Library"), tr("Files", "Library"), tr("Size", "Library")])
        self.largest_table = _table([tr("Title", "Library"), tr("Website", "Library"), tr("Size", "Library")])
        self.tabs.addTab(self.site_table, tr("By website", "Library"))
        self.tabs.addTab(self.folder_table, tr("By folder", "Library"))
        self.tabs.addTab(self._build_largest_tab(), tr("Largest files", "Library"))
        self.tabs.addTab(self._build_cleanup_tab(), tr("Clean-up", "Library"))

        close = QPushButton(tr("Close", "Library"))
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        outer.addLayout(row)
        self.reload()

    def _build_largest_tab(self) -> QWidget:
        host = QWidget()
        layout = QVBoxLayout(host)
        layout.addWidget(self.largest_table, 1)
        button = QPushButton(tr("Show in folder", "Library"))
        button.clicked.connect(self._show_largest_in_folder)
        layout.addWidget(button, 0, Qt.AlignLeft)
        return host

    def _build_cleanup_tab(self) -> QWidget:
        host = QWidget()
        layout = QVBoxLayout(host)
        hint = QLabel(tr(
            "Find files you probably don't need. Nothing is deleted until you tick files and confirm. "
            "Favourites and Watch later items are kept unless you untick the box.", "Library"))
        hint.setWordWrap(True)
        hint.setProperty("role", "muted")
        layout.addWidget(hint)
        rules = QHBoxLayout()
        rules.addWidget(QLabel(tr("Older than", "Library")))
        self.age_spin = QSpinBox()
        self.age_spin.setRange(0, 3650)
        self.age_spin.setValue(90)
        self.age_spin.setSuffix(tr(" days", "Library"))
        self.age_spin.setSpecialValueText(tr("any age", "Library"))
        rules.addWidget(self.age_spin)
        rules.addWidget(QLabel(tr("Bigger than", "Library")))
        self.size_spin = QSpinBox()
        self.size_spin.setRange(0, 1_000_000)
        self.size_spin.setSuffix(" MB")
        self.size_spin.setSpecialValueText(tr("any size", "Library"))
        rules.addWidget(self.size_spin)
        self.keep_check = QCheckBox(tr("Keep favourites and Watch later", "Library"))
        self.keep_check.setChecked(True)
        rules.addWidget(self.keep_check)
        self.watched_check = QCheckBox(tr("Only already-watched", "Library"))
        rules.addWidget(self.watched_check)
        find = QPushButton(tr("Find files", "Library"))
        find.clicked.connect(self.find_candidates)
        rules.addWidget(find)
        rules.addStretch(1)
        layout.addLayout(rules)
        self.cleanup_table = _table(["", tr("Title", "Library"), tr("Date", "Library"), tr("Size", "Library")])
        self.cleanup_table.setColumnWidth(0, 30)
        layout.addWidget(self.cleanup_table, 1)
        bottom = QHBoxLayout()
        self.cleanup_label = QLabel("")
        bottom.addWidget(self.cleanup_label, 1)
        self.delete_btn = QPushButton(tr("Delete ticked files", "Library"))
        self.delete_btn.setProperty("variant", "danger")
        self.delete_btn.clicked.connect(self.delete_ticked)
        bottom.addWidget(self.delete_btn)
        layout.addLayout(bottom)
        self.cleanup_table.itemChanged.connect(lambda _i: self._update_cleanup_label())
        self._update_cleanup_label()
        return host

    # ---- data
    def reload(self) -> None:
        info = library.storage_breakdown(self._entries)
        self.info = info
        text = tr("{size} in {files} file(s)", "Library").format(
            size=format_size(info["total_bytes"]) if info["total_bytes"] else "0 B", files=info["files"])
        if info["missing"]:
            text += "  ·  " + tr("{n} missing from disk", "Library").format(n=info["missing"])
        self.summary_label.setText(text)
        for table, rows in ((self.site_table, info["by_site"]), (self.folder_table, info["by_folder"])):
            table.setRowCount(len(rows))
            for r, (name, size, count) in enumerate(rows):
                table.setItem(r, 0, _cell(name))
                table.setItem(r, 1, _cell(str(count), True))
                table.setItem(r, 2, _cell(format_size(size), True))
        self.largest_table.setRowCount(len(info["largest"]))
        for r, (entry, size) in enumerate(info["largest"]):
            self.largest_table.setItem(r, 0, _cell(str(entry.get("title") or "")))
            self.largest_table.setItem(r, 1, _cell(str(entry.get("website") or "")))
            self.largest_table.setItem(r, 2, _cell(format_size(size), True))

    def _show_largest_in_folder(self) -> None:
        row = self.largest_table.currentRow()
        if 0 <= row < len(self.info["largest"]):
            path = self.info["largest"][row][0].get("file_path")
            if path:
                open_folder(str(Path(path).parent))

    # ---- clean-up wizard
    def find_candidates(self) -> None:
        self._candidates = library.cleanup_candidates(
            self._entries, older_than_days=self.age_spin.value(),
            min_bytes=self.size_spin.value() * 1024 * 1024,
            only_watched=self.watched_check.isChecked(), keep_favorites=self.keep_check.isChecked())
        self.cleanup_table.blockSignals(True)
        self.cleanup_table.setRowCount(len(self._candidates))
        for r, (entry, size) in enumerate(self._candidates):
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            check.setCheckState(Qt.Unchecked)
            self.cleanup_table.setItem(r, 0, check)
            self.cleanup_table.setItem(r, 1, _cell(str(entry.get("title") or "")))
            self.cleanup_table.setItem(r, 2, _cell(str(entry.get("date") or "")))
            self.cleanup_table.setItem(r, 3, _cell(format_size(size), True))
        self.cleanup_table.blockSignals(False)
        self._update_cleanup_label()

    def _ticked_rows(self) -> List[int]:
        return [r for r in range(self.cleanup_table.rowCount())
                if self.cleanup_table.item(r, 0) and self.cleanup_table.item(r, 0).checkState() == Qt.Checked]

    def _update_cleanup_label(self) -> None:
        rows = self._ticked_rows()
        total = sum(self._candidates[r][1] for r in rows if r < len(self._candidates))
        self.cleanup_label.setText(
            tr("{n} file(s) ticked · {size} would be freed", "Library").format(n=len(rows), size=format_size(total))
            if rows else tr("{n} candidate(s) found", "Library").format(n=len(self._candidates)))
        self.delete_btn.setEnabled(bool(rows))

    def delete_ticked(self, confirm: bool = True) -> List[str]:
        rows = self._ticked_rows()
        if not rows:
            return []
        if confirm and QMessageBox.question(
                self, tr("Delete files", "Library"),
                tr("Permanently delete {n} file(s) from disk? This cannot be undone.", "Library").format(n=len(rows)),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return []
        removed, failed = [], 0
        for r in rows:
            path = self._candidates[r][0].get("file_path")
            try:
                os.remove(path)
                removed.append(path)
            except OSError:
                failed += 1
        if removed:
            self.files_deleted.emit(removed)
            self.reload()
            self.find_candidates()
        if failed:
            QMessageBox.warning(self, tr("Delete files", "Library"),
                                tr("{n} file(s) could not be deleted.", "Library").format(n=failed))
        return removed


class _ScanBridge(QObject):
    progress = Signal(int, int, str)


class FolderIntegrityDialog(QDialog):
    """Re-run the decode check over every media file in a folder."""

    scan_finished = Signal(dict)

    def __init__(self, folder: str = "", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Check a folder for damaged files", "Library"))
        self.resize(760, 520)
        self._abort = threading.Event()
        self._running = False
        self.scan: Optional[dict] = None
        self._bridge = _ScanBridge(self)
        self._bridge.progress.connect(self._on_progress)
        layout = QVBoxLayout(self)
        intro = QLabel(tr(
            "Decodes every audio and video file in the folder to find corrupt or truncated downloads. "
            "Large folders take a while; you can stop at any time.", "Library"))
        intro.setWordWrap(True)
        intro.setProperty("role", "muted")
        layout.addWidget(intro)
        row = QHBoxLayout()
        self.folder_label = QLabel(folder or tr("No folder chosen", "Library"))
        self.folder_label.setWordWrap(True)
        row.addWidget(self.folder_label, 1)
        self.choose_btn = QPushButton(tr("Choose folder...", "Library"))
        self.choose_btn.clicked.connect(self._choose)
        row.addWidget(self.choose_btn)
        layout.addLayout(row)
        self.recursive_check = QCheckBox(tr("Include subfolders", "Library"))
        self.recursive_check.setChecked(True)
        layout.addWidget(self.recursive_check)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        layout.addWidget(self.progress)
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        self.result_table = _table([tr("Result", "Library"), tr("File", "Library"), tr("Problem", "Library")])
        self.result_table.setColumnWidth(0, 90)
        self.result_table.setColumnWidth(1, 330)
        layout.addWidget(self.result_table, 1)
        buttons = QHBoxLayout()
        self.start_btn = QPushButton(tr("Start", "Library"))
        self.start_btn.setDefault(True)
        self.start_btn.clicked.connect(self.start)
        self.stop_btn = QPushButton(tr("Stop", "Library"))
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._abort.set)
        self.close_btn = QPushButton(tr("Close", "Library"))
        self.close_btn.clicked.connect(self.close)
        buttons.addWidget(self.start_btn)
        buttons.addWidget(self.stop_btn)
        buttons.addStretch(1)
        buttons.addWidget(self.close_btn)
        layout.addLayout(buttons)
        self._folder = folder
        self.start_btn.setEnabled(bool(folder))

    def _choose(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr("Choose folder", "Library"), self._folder)
        if folder:
            self._folder = folder
            self.folder_label.setText(folder)
            self.start_btn.setEnabled(not self._running)

    def start(self) -> None:
        if self._running or not self._folder or not os.path.isdir(self._folder):
            return
        self._running = True
        self._abort.clear()
        self.result_table.setRowCount(0)
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        self.status_label.setText(tr("Looking for files...", "Library"))
        for w in (self.start_btn, self.choose_btn, self.recursive_check):
            w.setEnabled(False)
        self.stop_btn.setEnabled(True)
        bridge = self._bridge
        run_in_background(
            library.scan_folder_integrity, self._folder, self.recursive_check.isChecked(), self._abort,
            lambda i, n, p: bridge.progress.emit(i, n, p),
            on_done=self._on_done,
            on_error=lambda err: self._on_done({"results": [], "partial": [], "checked": 0,
                                                "aborted": False, "error": str(err)}),
            pool=heavy_pool,
        )

    def _on_progress(self, index: int, total: int, path: str) -> None:
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(index)
        self.status_label.setText(tr("Checking {i} of {n}: {name}", "Library").format(
            i=index, n=total, name=os.path.basename(path)))

    def _on_done(self, scan: dict) -> None:
        self._running = False
        self.scan = scan
        self.progress.setVisible(False)
        for w in (self.start_btn, self.choose_btn, self.recursive_check):
            w.setEnabled(True)
        self.stop_btn.setEnabled(False)
        results = scan.get("results", [])
        bad = [r for r in results if r["status"] != "passed"]
        rows = [(r["status"], r["path"], r.get("error") or "") for r in bad]
        rows += [("partial", p, tr("Unfinished download left behind", "Library")) for p in scan.get("partial", [])]
        self.result_table.setRowCount(len(rows))
        labels = {"failed": tr("Damaged", "Library"), "unavailable": tr("Could not check", "Library"),
                  "partial": tr("Unfinished", "Library")}
        for r, (status, path, problem) in enumerate(rows):
            self.result_table.setItem(r, 0, _cell(labels.get(status, status)))
            self.result_table.setItem(r, 1, _cell(path))
            self.result_table.setItem(r, 2, _cell(problem))
        if scan.get("error"):
            summary = tr("The check could not run: {error}", "Library").format(error=scan["error"])
        else:
            summary = tr("Checked {n} file(s): {ok} fine, {bad} with problems.", "Library").format(
                n=len(results), ok=len(results) - len(bad), bad=len(bad))
            if scan.get("aborted"):
                summary += " " + tr("(stopped early)", "Library")
        self.status_label.setText(summary)
        self.scan_finished.emit(scan)

    def closeEvent(self, event) -> None:
        self._abort.set()
        super().closeEvent(event)


def preview_available() -> bool:
    try:
        from PySide6.QtMultimedia import QMediaPlayer  # noqa: F401
        from PySide6.QtMultimediaWidgets import QVideoWidget  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


class PreviewDialog(QDialog):
    """Small built-in player. Only created when QtMultimedia loads."""

    def __init__(self, path: str, title: str = "", parent: Optional[QWidget] = None):
        super().__init__(parent)
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        from PySide6.QtMultimediaWidgets import QVideoWidget
        self.setWindowTitle(title or os.path.basename(path))
        self.resize(720, 460)
        layout = QVBoxLayout(self)
        self.video = QVideoWidget()
        self.video.setMinimumHeight(300)
        layout.addWidget(self.video, 1)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        self.player.setSource(QUrl.fromLocalFile(path))
        controls = QHBoxLayout()
        self.toggle_btn = QPushButton(tr("Play", "Library"))
        self.toggle_btn.clicked.connect(self._toggle)
        controls.addWidget(self.toggle_btn)
        self.position = QSlider(Qt.Horizontal)
        self.position.sliderMoved.connect(self.player.setPosition)
        controls.addWidget(self.position, 1)
        self.time_label = QLabel("0:00")
        controls.addWidget(self.time_label)
        layout.addLayout(controls)
        self.player.durationChanged.connect(lambda d: self.position.setRange(0, d))
        self.player.positionChanged.connect(self._on_position)
        self.player.playbackStateChanged.connect(self._on_state)

    def _toggle(self) -> None:
        from PySide6.QtMultimedia import QMediaPlayer
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def _on_state(self, _state) -> None:
        from PySide6.QtMultimedia import QMediaPlayer
        self.toggle_btn.setText(tr("Pause", "Library") if self.player.playbackState() == QMediaPlayer.PlayingState
                                else tr("Play", "Library"))

    def _on_position(self, ms: int) -> None:
        if not self.position.isSliderDown():
            self.position.setValue(ms)
        seconds = ms // 1000
        self.time_label.setText(f"{seconds // 60}:{seconds % 60:02d}")

    def closeEvent(self, event) -> None:
        self.player.stop()
        super().closeEvent(event)
