"""Media inspector, metadata editor, duplicate finder and ffprobe dialogs (split out of tools)."""

import json
import os
import threading
from pathlib import Path

from PySide6.QtCore import (
    Qt,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid as _alive

from core.base import tr
from core.downloads.services import (
    heavy_pool,
)
from core.processing.media import (
    METADATA_FIELDS,
    _suggest_keeper,
    build_media_inspector_sections,
    export_media_report,
    export_probe_json,
    extract_standard_metadata,
    ffprobe_version,
    find_duplicate_files,
    probe_media_file,
    render_metadata_template,
    summarize_probe,
    write_metadata_copies,
    write_metadata_copy,
)
from ui.system.qt_bridge import run_in_background


class _MediaFileDialog(QDialog):
    def __init__(self, title: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(700, 520)
        self.setMinimumSize(580, 400)

        layout = QVBoxLayout(self)
        file_row = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText(tr("Choose a media file...", "MediaTools"))
        file_row.addWidget(self.path_edit, 1)
        browse = QPushButton(tr("Browse...", "MediaTools"))
        browse.clicked.connect(self._browse_input)
        file_row.addWidget(browse)
        layout.addLayout(file_row)

        self.run_button = QPushButton(tr("Inspect", "MediaTools"))
        self.run_button.setProperty("variant", "accent")
        self.run_button.clicked.connect(self._run)
        layout.addWidget(self.run_button, 0)

        self.output = QTextEdit()
        self.output.setReadOnly(True)
        layout.addWidget(self.output, 1)
        # L10: defer-free on close. Subclasses (MediaInspectorDialog,
        # FFprobeDialog) and this base are all exec()'d from the Tools
        # page repeatedly; without this they accumulate as children of
        # the main window for the rest of the session. deleteLater is
        # deferred one event-loop tick, so callers that read state
        # immediately after exec() still work.
        self.finished.connect(self.deleteLater)
        # Every probe gets a number; editing the path invalidates the one in
        # flight so a late answer for the OLD file can never fill the dialog
        # (and the Export buttons) while a different path is showing.
        self._request_id = 0
        self.path_edit.textChanged.connect(self._path_changed)

    def _path_changed(self, _text: str) -> None:
        self._request_id += 1
        self.run_button.setEnabled(True)

    def _current(self, request_id: int, handler):
        """Wrap `handler` so it only runs if `request_id` is still the latest."""

        def call(value):
            if _alive(self) and request_id == self._request_id:
                handler(value)

        return call

    def _browse_input(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr("Select media file", "MediaTools"))
        if path:
            self.path_edit.setText(path)

    def _run(self) -> bool:
        """Dispatches a background probe. Returns True if a probe was
        actually started, False on validation failure.

        L12: the return value lets MediaInspectorDialog add its
        loading tab only after validation succeeds, instead of
        leaving a permanent fake loading tab on a bad path. Before
        this, the inspector added the tab unconditionally, then
        super()._run() showed the warning and returned without
        touching self.tabs - so the tab survived and there was no
        visible way to recover except typing a valid path."""
        path = self.path_edit.text().strip()
        if not path or not Path(path).is_file():
            QMessageBox.warning(
                self, tr("Media file required", "MediaTools"), tr("Choose an existing media file.", "MediaTools")
            )
            return False
        self.run_button.setEnabled(False)
        self.output.setPlainText(tr("Reading media streams...", "MediaTools"))
        self._request_id += 1
        run_in_background(
            probe_media_file,
            path,
            on_done=self._current(self._request_id, self._show_result),
            on_error=self._current(self._request_id, self._show_error),
            pool=heavy_pool,
        )
        return True

    def _show_result(self, data: dict) -> None:
        self.run_button.setEnabled(True)
        self.output.setPlainText(self._format_result(data))

    def _show_error(self, message: str) -> None:
        self.run_button.setEnabled(True)
        self.output.setPlainText(tr("Inspection failed:\n{error}", "MediaTools").format(error=message))

    def _format_result(self, data: dict) -> str:
        raise NotImplementedError


class MediaInspectorDialog(_MediaFileDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(tr("Media Inspector", "MediaTools"), parent)
        self.inspector_sections = {}
        layout = self.layout()
        layout.removeWidget(self.output)
        self.output.hide()

        self.tabs = QTabWidget()
        layout.insertWidget(2, self.tabs, 1)
        self.copy_button = QPushButton(tr("Copy technical information", "MediaTools"))
        self.copy_button.setEnabled(False)
        self.copy_button.clicked.connect(self._copy_technical_information)
        self.export_button = QPushButton(tr("Export media report...", "MediaTools"))
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self._export_media_report)
        action_row = QHBoxLayout()
        action_row.addWidget(self.copy_button)
        action_row.addWidget(self.export_button)
        action_row.addStretch(1)
        layout.insertLayout(3, action_row)
        self.path_edit.textChanged.connect(self._invalidate_report)

    def _invalidate_report(self, _text: str) -> None:
        self.inspector_sections = {}
        self.copy_button.setEnabled(False)
        self.export_button.setEnabled(False)

    def _clear_inspector_tabs(self) -> None:
        while self.tabs.count():
            page = self.tabs.widget(0)
            self.tabs.removeTab(0)
            page.deleteLater()

    def _run(self) -> None:
        self._invalidate_report(self.path_edit.text())
        self._clear_inspector_tabs()
        # L12: only add the "Reading..." tab if validation actually
        # passed. super()._run() is where the file path is checked;
        # adding the tab before that check left a permanent fake
        # loading state on a missing file - the warning was shown,
        # super()._run() returned early without touching self.tabs,
        # and copy/export stayed disabled with no visible way to
        # recover except typing a valid path.
        if not super()._run():
            return
        loading = QTextEdit()
        loading.setReadOnly(True)
        loading.setPlainText(tr("Reading media streams...", "MediaTools"))
        self.tabs.addTab(loading, tr("Technical Summary", "MediaTools"))

    def _show_result(self, data: dict) -> None:
        self.run_button.setEnabled(True)
        self.inspector_sections = build_media_inspector_sections(data)
        self._clear_inspector_tabs()
        for title, content in self.inspector_sections.items():
            view = QTextEdit()
            view.setReadOnly(True)
            view.setLineWrapMode(QTextEdit.NoWrap)
            view.setPlainText(content)
            self.tabs.addTab(view, tr(title, "MediaTools"))
        self.copy_button.setEnabled(True)
        self.export_button.setEnabled(True)

    def _show_error(self, message: str) -> None:
        self.inspector_sections = {}
        self.copy_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self.run_button.setEnabled(True)
        self._clear_inspector_tabs()
        error_view = QTextEdit()
        error_view.setReadOnly(True)
        error_view.setPlainText(tr("Inspection failed:\n{error}", "MediaTools").format(error=message))
        self.tabs.addTab(error_view, tr("Technical Summary", "MediaTools"))

    def _copy_technical_information(self) -> None:
        summary = self.inspector_sections.get("Technical Summary")
        if summary:
            QApplication.clipboard().setText(summary)

    def _export_media_report(self) -> None:
        if not self.inspector_sections:
            return
        source = Path(self.path_edit.text().strip())
        default_path = str(source.with_suffix(".media-report.txt"))
        destination, _ = QFileDialog.getSaveFileName(
            self,
            tr("Export media report", "MediaTools"),
            default_path,
            tr("Text files (*.txt);;All files (*)", "MediaTools"),
        )
        if not destination:
            return
        try:
            export_media_report(self.inspector_sections, destination)
        except OSError as error:
            QMessageBox.critical(self, tr("Export media report", "MediaTools"), str(error))
            return
        QMessageBox.information(
            self,
            tr("Export media report", "MediaTools"),
            tr("Media report exported to:\n{path}", "MediaTools").format(path=destination),
        )

    def _format_result(self, data: dict) -> str:
        return summarize_probe(data)


class FFprobeDialog(_MediaFileDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(tr("FFprobe", "MediaTools"), parent)
        self.run_button.setText(tr("Read probe data", "MediaTools"))
        self.probe_data = None

        self.version_label = QLabel()
        self.version_label.setProperty("role", "muted")
        self.version_label.setWordWrap(True)
        self.version_label.setText(ffprobe_version())
        self.layout().insertWidget(1, self.version_label)

        self.export_button = QPushButton(tr("Export JSON...", "MediaTools"))
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self._export_json)
        self.layout().insertWidget(3, self.export_button)
        self.path_edit.textChanged.connect(self._invalidate_probe_data)

    def _invalidate_probe_data(self, _text: str) -> None:
        self.probe_data = None
        self.export_button.setEnabled(False)

    def _run(self) -> None:
        self._invalidate_probe_data(self.path_edit.text())
        super()._run()

    def _show_result(self, data: dict) -> None:
        self.probe_data = data
        self.export_button.setEnabled(True)
        super()._show_result(data)

    def _show_error(self, message: str) -> None:
        self._invalidate_probe_data(self.path_edit.text())
        super()._show_error(message)

    def _export_json(self) -> None:
        if self.probe_data is None:
            return
        source = Path(self.path_edit.text().strip())
        default_path = str(source.with_suffix(".ffprobe.json"))
        destination, _ = QFileDialog.getSaveFileName(
            self,
            tr("Export FFprobe JSON", "MediaTools"),
            default_path,
            tr("JSON files (*.json)", "MediaTools"),
        )
        if not destination:
            return
        try:
            export_probe_json(self.probe_data, destination)
        except OSError as error:
            QMessageBox.critical(
                self,
                tr("Export FFprobe JSON", "MediaTools"),
                str(error),
            )
            return
        self.output.setPlainText(
            tr("FFprobe JSON exported to:\n{path}", "MediaTools").format(path=destination)
            + "\n\n"
            + self._format_result(self.probe_data)
        )

    def _format_result(self, data: dict) -> str:
        return json.dumps(data, indent=2, ensure_ascii=False)


class DuplicateFilesDialog(QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Duplicate File Finder", "MediaTools"))
        self.resize(700, 480)

        layout = QVBoxLayout(self)
        folder_row = QHBoxLayout()
        self.folder_edit = QLineEdit()
        self.folder_edit.setPlaceholderText(tr("Choose a folder to scan...", "MediaTools"))
        folder_row.addWidget(self.folder_edit, 1)
        browse = QPushButton(tr("Browse...", "MediaTools"))
        browse.clicked.connect(self._browse_folder)
        folder_row.addWidget(browse)
        layout.addLayout(folder_row)

        self.recursive_check = QCheckBox(tr("Include subfolders", "MediaTools"))
        self.recursive_check.setChecked(True)
        layout.addWidget(self.recursive_check)
        self.scan_button = QPushButton(tr("Find duplicates", "MediaTools"))
        self.scan_button.setProperty("variant", "accent")
        self.scan_button.clicked.connect(self._scan)
        layout.addWidget(self.scan_button)
        self.output = QTextEdit()
        self.output.setReadOnly(True)
        self.output.setPlaceholderText(tr("Duplicate groups will appear here. Nothing is deleted.", "MediaTools"))
        layout.addWidget(self.output, 1)
        self.finished.connect(self.deleteLater)
        # Changing the folder drops the scan in flight (its answer would
        # describe the old folder) and lets the user scan again.
        self._scan_id = 0
        self.folder_edit.textChanged.connect(self._folder_changed)

    def _folder_changed(self, _text: str) -> None:
        self._scan_id += 1
        self.scan_button.setEnabled(True)

    def _browse_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr("Select folder to scan", "MediaTools"))
        if folder:
            self.folder_edit.setText(folder)

    def _scan(self) -> None:
        folder = self.folder_edit.text().strip()
        if not folder or not Path(folder).is_dir():
            QMessageBox.warning(
                self, tr("Folder required", "MediaTools"), tr("Choose an existing folder to scan.", "MediaTools")
            )
            return
        self.scan_button.setEnabled(False)
        self.output.setPlainText(tr("Scanning filenames and file contents...", "MediaTools"))
        self._scan_id += 1
        scan_id = self._scan_id

        def only_latest(handler):
            return lambda value: handler(value) if _alive(self) and scan_id == self._scan_id else None

        # M40: a new scan (or closing the dialog) cancels the one still running.
        previous = getattr(self, "_scan_abort", None)
        if previous is not None:
            previous.set()
        self._scan_abort = threading.Event()
        self.finished.connect(self._scan_abort.set)
        run_in_background(
            find_duplicate_files,
            folder,
            self.recursive_check.isChecked(),
            abort_event=self._scan_abort,
            on_done=only_latest(self._show_results),
            on_error=only_latest(self._scan_failed),
            pool=heavy_pool,
        )

    def _show_results(self, result: dict) -> None:
        self.scan_button.setEnabled(True)
        lines = []
        for group in result["groups"]:
            label = (
                tr("Same filename (not necessarily same content)", "MediaTools")
                if group["kind"] == "filename"
                else tr("Byte-identical content (SHA-256)", "MediaTools")
            )
            lines.append(f"{label}:")
            if group.get("sha256"):
                lines.append(f"  SHA-256: {group['sha256']}")
            lines.extend(f"  {path}" for path in group["files"])
            # 2.2: a "keep best quality" suggestion per group. Advisory
            # only - the dialog never deletes anything, so the label
            # makes clear this is a starting point, not an action.
            suggestion = _suggest_keeper(group)
            if suggestion:
                lines.append(tr("  Suggested keeper: {path}", "MediaTools").format(path=suggestion))
            lines.append("")
        if result["unreadable"]:
            lines.append(tr("Could not read {count} file(s):", "MediaTools").format(count=len(result["unreadable"])))
            lines.extend(f"  {item['path']}: {item['error']}" for item in result["unreadable"])
        if not lines:
            lines.append(tr("No duplicates found.", "MediaTools"))
        self.output.setPlainText("\n".join(lines))

    def _scan_failed(self, message: str) -> None:
        self.scan_button.setEnabled(True)
        self.output.setPlainText(tr("Duplicate scan failed: {error}", "MediaTools").format(error=message))


class MetadataEditorDialog(QDialog):
    """Metadata tag editor.

    _FIELDS is built on demand rather than as a class attribute: the
    tr() calls inside it run at class-definition time otherwise, and
    this module can be imported before a QTranslator has been
    installed. The list is short and this is called at most once per
    dialog construction, so the recompute is free."""

    @classmethod
    def _fields(cls) -> tuple:
        return tuple((field, tr(label, "MediaTools"), tag) for field, tag, label in METADATA_FIELDS)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Metadata Editor", "MediaTools"))
        self.resize(720, 790)
        self.setMinimumSize(600, 560)

        layout = QVBoxLayout(self)
        source_row = QHBoxLayout()
        self.source_edit = QLineEdit()
        self.source_edit.setPlaceholderText(tr("Original media file", "MediaTools"))
        self.source_edit.textEdited.connect(self._clear_batch_selection)
        source_row.addWidget(self.source_edit, 1)
        source_browse = QPushButton(tr("Browse...", "MediaTools"))
        source_browse.clicked.connect(self._browse_source)
        source_row.addWidget(source_browse)
        batch_browse = QPushButton(tr("Add batch files...", "MediaTools"))
        batch_browse.clicked.connect(self._browse_batch_sources)
        source_row.addWidget(batch_browse)
        layout.addLayout(source_row)
        self._batch_sources = []
        self._source_tags = {}
        self.source_count_label = QLabel("")
        self.source_count_label.setProperty("role", "muted")
        layout.addWidget(self.source_count_label)
        self.source_edit.editingFinished.connect(self._source_path_edited)

        output_row = QHBoxLayout()
        self.output_edit = QLineEdit()
        self.output_edit.setPlaceholderText(tr("New file with edited metadata", "MediaTools"))
        output_row.addWidget(self.output_edit, 1)
        output_browse = QPushButton(tr("Save as...", "MediaTools"))
        output_browse.clicked.connect(self._browse_output)
        output_row.addWidget(output_browse)
        layout.addLayout(output_row)

        form_widget = QWidget()
        form = QGridLayout(form_widget)
        self.metadata_edits = {}
        for row, (key, label, _tag_name) in enumerate(self._fields()):
            form.addWidget(QLabel(label), row, 0)
            edit = QLineEdit()
            edit.textChanged.connect(self._refresh_metadata_preview)
            form.addWidget(edit, row, 1)
            self.metadata_edits[key] = edit
        metadata_scroll = QScrollArea()
        metadata_scroll.setWidgetResizable(True)
        metadata_scroll.setWidget(form_widget)
        metadata_scroll.setMinimumHeight(210)
        layout.addWidget(metadata_scroll, 1)

        self.preserve_metadata_check = QCheckBox(tr("Preserve metadata not listed above", "MediaTools"))
        self.preserve_metadata_check.setChecked(True)
        self.preserve_metadata_check.toggled.connect(self._refresh_metadata_preview)
        layout.addWidget(self.preserve_metadata_check)

        preview_label = QLabel(tr("Metadata preview", "MediaTools"))
        preview_label.setProperty("role", "title")
        layout.addWidget(preview_label)
        self.metadata_preview = QTextEdit()
        self.metadata_preview.setReadOnly(True)
        self.metadata_preview.setMaximumHeight(125)
        layout.addWidget(self.metadata_preview)

        edit_actions = QHBoxLayout()
        self.clear_metadata_button = QPushButton(tr("Clear metadata", "MediaTools"))
        self.clear_metadata_button.clicked.connect(self._clear_metadata)
        edit_actions.addWidget(self.clear_metadata_button)
        self.copy_metadata_button = QPushButton(tr("Copy metadata from another file...", "MediaTools"))
        self.copy_metadata_button.clicked.connect(self._copy_metadata_from_file)
        edit_actions.addWidget(self.copy_metadata_button)
        edit_actions.addStretch(1)
        layout.addLayout(edit_actions)

        self.template_hint = QLabel(
            tr(
                "Templates may use {stem}, {filename}, and {index}. Save/load templates to reuse tag sets.",
                "MediaTools",
            )
        )
        self.template_hint.setWordWrap(True)
        self.template_hint.setProperty("role", "muted")
        layout.addWidget(self.template_hint)
        template_row = QHBoxLayout()
        save_template = QPushButton(tr("Save template...", "MediaTools"))
        save_template.clicked.connect(self._save_template)
        load_template = QPushButton(tr("Load template...", "MediaTools"))
        load_template.clicked.connect(self._load_template)
        template_row.addWidget(save_template)
        template_row.addWidget(load_template)
        template_row.addStretch(1)
        layout.addLayout(template_row)
        self.replace_batch_check = QCheckBox(tr("Replace existing output copies (batch only)", "MediaTools"))
        layout.addWidget(self.replace_batch_check)

        self.status_label = QLabel("")
        self.status_label.setProperty("role", "muted")
        self.status_label.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status_label)
        self.save_button = QPushButton(tr("Write metadata copy", "MediaTools"))
        self.save_button.setProperty("variant", "accent")
        self.save_button.clicked.connect(self._save_copy)
        layout.addWidget(self.save_button, 0)
        self.finished.connect(self.deleteLater)

    def _browse_source(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr("Select media file", "MediaTools"))
        if path:
            self._batch_sources = []
            self.source_edit.setText(path)
            source = Path(path)
            self.output_edit.setText(str(source.with_name(f"{source.stem}_metadata{source.suffix}")))
            self.source_count_label.setText("")
            self._load_source_metadata(path)

    def _clear_batch_selection(self, _text: str) -> None:
        self._batch_sources = []
        self.source_count_label.clear()

    def _source_path_edited(self) -> None:
        self._clear_batch_selection(self.source_edit.text())
        path = self.source_edit.text().strip()
        if path and Path(path).is_file():
            self._load_source_metadata(path)
        else:
            self._source_tags = {}
            self._refresh_metadata_preview()

    def _load_source_metadata(self, path: str) -> None:
        self._source_tags = {}
        self.metadata_preview.setPlainText(tr("Reading source metadata...", "MediaTools"))
        run_in_background(
            probe_media_file,
            path,
            on_done=lambda data, source=path: self._source_metadata_loaded(source, data),
            on_error=lambda message, source=path: self._source_metadata_failed(source, message),
            pool=heavy_pool,
        )

    def _source_metadata_loaded(self, path: str, data: dict) -> None:
        if not _alive(self):
            return
        if os.path.abspath(self.source_edit.text().strip()) != os.path.abspath(path):
            return
        self._source_tags = extract_standard_metadata(data)
        self._refresh_metadata_preview()

    def _source_metadata_failed(self, path: str, message: str) -> None:
        if not _alive(self):
            return
        if os.path.abspath(self.source_edit.text().strip()) == os.path.abspath(path):
            self.metadata_preview.setPlainText(
                tr("Could not read source metadata: {error}", "MediaTools").format(error=message)
            )

    def _refresh_metadata_preview(self, *_args) -> None:
        preserved = dict(self._source_tags) if self.preserve_metadata_check.isChecked() else {}
        values = {field: edit.text().strip() for field, edit in self.metadata_edits.items()}
        merged = {**preserved, **{key: value for key, value in values.items() if value}}
        # L13c: iterate _fields() (which translates label at call time)
        # rather than METADATA_FIELDS directly. The raw tuple holds
        # English labels frozen at import; the preview would show them
        # even when every other label in the dialog is translated.
        lines = [
            f"{translated_label}: {merged[field]}"
            for field, translated_label, _tag_name in self._fields()
            if merged.get(field)
        ]
        if not self.preserve_metadata_check.isChecked():
            lines.insert(0, tr("Other source metadata will be removed.", "MediaTools"))
        elif self.source_edit.text().strip() and not self._source_tags:
            lines.insert(0, tr("Unlisted source tags will be preserved when available.", "MediaTools"))
        if not lines:
            lines.append(tr("No metadata values to write.", "MediaTools"))
        self.metadata_preview.setPlainText("\n".join(lines))

    def _clear_metadata(self) -> None:
        for edit in self.metadata_edits.values():
            edit.clear()
        self.preserve_metadata_check.setChecked(False)
        self.status_label.setText(tr("Existing metadata will be removed from the output copy.", "MediaTools"))

    def _copy_metadata_from_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr("Copy metadata from file", "MediaTools"),
            self.source_edit.text().strip(),
        )
        if not path:
            return
        self.copy_metadata_button.setEnabled(False)
        self.status_label.setText(tr("Reading metadata to copy...", "MediaTools"))
        # N9: remember what was typed when the copy started; anything the
        # user edits while the probe runs must survive it.
        typed_at_start = {field: edit.text() for field, edit in self.metadata_edits.items()}
        alive = {"ok": True}
        self.finished.connect(lambda *_: alive.update(ok=False))

        def loaded(data: dict) -> None:
            if not alive["ok"]:
                return
            self.copy_metadata_button.setEnabled(True)
            values = extract_standard_metadata(data)
            for field, value in values.items():
                edit = self.metadata_edits[field]
                if not value or edit.text() != typed_at_start.get(field, ""):
                    continue
                edit.setText(value)
            self.status_label.setText(tr("Metadata copied into the editor fields.", "MediaTools"))

        def failed(message: str) -> None:
            if not alive["ok"]:
                return
            self.copy_metadata_button.setEnabled(True)
            self.status_label.setText(tr("Could not copy metadata: {error}", "MediaTools").format(error=message))

        run_in_background(probe_media_file, path, on_done=loaded, on_error=failed, pool=heavy_pool)

    def _browse_batch_sources(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, tr("Select media files", "MediaTools"))
        if paths:
            self._batch_sources = list(dict.fromkeys(os.path.abspath(path) for path in paths))
            self.source_edit.setText(self._batch_sources[0])
            self.output_edit.setText(str(Path(self._batch_sources[0]).parent))
            self.source_count_label.setText(
                tr("{count} source file(s) selected; output copies go to the folder above.", "MediaTools").format(
                    count=len(self._batch_sources)
                )
            )
            self._load_source_metadata(self._batch_sources[0])

    def _browse_output(self) -> None:
        if self._batch_sources:
            path = QFileDialog.getExistingDirectory(
                self, tr("Select output folder", "MediaTools"), self.output_edit.text()
            )
        else:
            path, _ = QFileDialog.getSaveFileName(self, tr("Save metadata copy", "MediaTools"), self.output_edit.text())
        if path:
            self.output_edit.setText(path)

    def _save_template(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Save metadata template", "MediaTools"), "", tr("JSON files (*.json)", "MediaTools")
        )
        if not path:
            return
        data = {key: edit.text() for key, edit in self.metadata_edits.items()}
        try:
            with open(path, "w", encoding="utf-8") as template_file:
                json.dump(data, template_file, indent=2, ensure_ascii=False)
        except OSError as error:
            QMessageBox.critical(self, tr("Save template", "MediaTools"), str(error))

    def _load_template(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Load metadata template", "MediaTools"), "", tr("JSON files (*.json)", "MediaTools")
        )
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as template_file:
                data = json.load(template_file)
            if not isinstance(data, dict):
                raise ValueError(tr("Template must contain a JSON object.", "MediaTools"))
            # The legacy_fields migration and the fill loop have to run
            # on the *success* path. They used to be indented under the
            # `if not isinstance(data, dict):` above - i.e. after the
            # raise - so they were unreachable and "Load template"
            # silently did nothing (H13). Dedented below.
            legacy_fields = {
                "date": "year",
                "track": "track_number",
                "disc": "disc_number",
            }
            for key, value in data.items():
                field = legacy_fields.get(key, key)
                if field in self.metadata_edits and isinstance(value, str):
                    self.metadata_edits[field].setText(value)
        except (OSError, json.JSONDecodeError, ValueError) as error:
            QMessageBox.critical(self, tr("Load template", "MediaTools"), str(error))

    def _save_copy(self) -> None:
        sources = self._batch_sources or ([self.source_edit.text().strip()] if self.source_edit.text().strip() else [])
        sources = [path for path in sources if Path(path).is_file()]
        destination = self.output_edit.text().strip()
        batch = bool(self._batch_sources)
        if not sources or not destination:
            QMessageBox.warning(
                self,
                tr("Choose input and output", "MediaTools"),
                tr("Choose an existing source and a new output file or folder.", "MediaTools"),
            )
            return
        if batch:
            if not Path(destination).is_dir():
                QMessageBox.warning(
                    self,
                    tr("Choose output folder", "MediaTools"),
                    tr("Choose an existing output folder for batch editing.", "MediaTools"),
                )
                return
            replace_existing = self.replace_batch_check.isChecked()
            if replace_existing:
                reply = QMessageBox.question(
                    self,
                    tr("Replace output files", "MediaTools"),
                    tr("Replace existing metadata copies in the selected output folder?", "MediaTools"),
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if reply != QMessageBox.Yes:
                    return
        else:
            source = sources[0]
            if os.path.normcase(os.path.abspath(source)) == os.path.normcase(os.path.abspath(destination)):
                QMessageBox.warning(
                    self,
                    tr("Preserve the original", "MediaTools"),
                    tr("Choose a different output file to preserve the original.", "MediaTools"),
                )
                return
            replace_existing = False
            if Path(destination).exists():
                reply = QMessageBox.question(
                    self,
                    tr("Replace output file", "MediaTools"),
                    tr("The output file already exists. Replace it?", "MediaTools"),
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if reply != QMessageBox.Yes:
                    return
                replace_existing = True
        metadata = {tag_name: self.metadata_edits[field].text() for field, _label, tag_name in self._fields()}
        preserve_metadata = self.preserve_metadata_check.isChecked()
        if preserve_metadata and not any(value.strip() for value in metadata.values()):
            QMessageBox.information(
                self, tr("No metadata changes", "MediaTools"), tr("Enter at least one metadata value.", "MediaTools")
            )
            return
        self.status_label.setText(tr("Writing metadata copy/copies...", "MediaTools"))
        self.save_button.setEnabled(False)
        if batch:
            run_in_background(
                write_metadata_copies,
                sources,
                destination,
                metadata,
                replace_existing,
                preserve_metadata,
                on_done=self._save_batch_complete,
                on_error=self._save_failed,
                pool=heavy_pool,
            )
        else:
            # render_metadata_template is total: it never raises on
            # user text (see its docstring). The old code wrapped this
            # in `except ValueError`, which caught the "Invalid
            # metadata template" case but not the AttributeError /
            # IndexError that "{stem.x}" and "{0}" produced - those
            # propagated out of here and killed the write with a raw
            # traceback. With the regex-based renderer there's nothing
            # to catch, so the try/except is gone rather than left in
            # place as misleading "defensive" code.
            values = render_metadata_template(metadata, sources[0])
            run_in_background(
                write_metadata_copy,
                sources[0],
                destination,
                values,
                replace_existing,
                preserve_metadata,
                on_done=self._save_complete,
                on_error=self._save_failed,
                pool=heavy_pool,
            )

    def _save_complete(self, path: str) -> None:
        if not _alive(self):
            return
        self.save_button.setEnabled(True)
        self.status_label.setText(tr("Metadata copy written: {path}", "MediaTools").format(path=path))

    def _save_batch_complete(self, results: list) -> None:
        if not _alive(self):
            return
        self.save_button.setEnabled(True)
        counts = {
            status: sum(item["status"] == status for item in results) for status in ("written", "skipped", "failed")
        }
        lines = [
            tr("Batch complete: {written} written, {skipped} skipped, {failed} failed.", "MediaTools").format(**counts)
        ]
        lines.extend(
            f"{item['status'].title()}: {item['source']} -> {item['path']}"
            + (f" ({item['error']})" if item.get("error") else "")
            for item in results
        )
        self.status_label.setText("\n".join(lines))

    def _save_failed(self, message: str) -> None:
        if not _alive(self):
            return
        self.save_button.setEnabled(True)
        self.status_label.setText(tr("Metadata write failed: {error}", "MediaTools").format(error=message))
