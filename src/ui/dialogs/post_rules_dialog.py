"""Editor for post-download rules (see core.processing.media).

Split out of dialogs.py; everything here is still importable from dialogs."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.base import (
    tr,
)
from core.processing.media import (
    AUDIO_FORMATS,
    MAX_RULES,
    POST_RULE_CONTAINERS,
    default_rule,
    normalize_rule,
    normalize_rules,
)

_KIND_LABELS = (
    ("audio", "Audio files"),
    ("video", "Video files"),
    ("any", "Audio or video"),
    ("archive", "Archives (zip, tar)"),
)
_ACTION_LABELS = (
    ("convert_audio", "Convert audio"),
    ("remux", "Change container (no re-encode)"),
    ("move", "Move to folder"),
    ("extract", "Extract archive"),
    ("rename", "Rename (template)"),
    ("command", "Run a command"),
)


class PostRulesDialog(QDialog):
    """Add, edit, reorder and switch off rules. ``rules()`` returns the
    normalised list after the dialog is accepted."""

    def __init__(self, rules: list[dict] | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("After-download rules", "Dialogs"))
        self.resize(760, 480)
        self._rules: list[dict] = normalize_rules(rules or [])
        self._loading = False

        outer = QVBoxLayout(self)
        intro = QLabel(
            tr(
                "When a download finishes, matching rules run top to bottom on the file. "
                "Nothing is overwritten; the original is only removed after the new file "
                'is made, and only if "Keep original" is off.',
                "Dialogs",
            )
        )
        intro.setWordWrap(True)
        intro.setProperty("role", "muted")
        outer.addWidget(intro)

        body = QHBoxLayout()
        left = QVBoxLayout()
        self.list_widget = QListWidget()
        self.list_widget.currentRowChanged.connect(self._on_row_changed)
        self.list_widget.itemChanged.connect(self._on_item_checked)
        left.addWidget(self.list_widget, 1)
        row = QHBoxLayout()
        self.add_btn = QPushButton(tr("Add", "Dialogs"))
        self.add_btn.clicked.connect(self._add)
        self.remove_btn = QPushButton(tr("Remove", "Dialogs"))
        self.remove_btn.setProperty("variant", "danger")
        self.remove_btn.clicked.connect(self._remove)
        self.up_btn = QPushButton("\u2191")
        self.up_btn.setAccessibleName(tr("Move rule up", "Dialogs"))
        self.up_btn.clicked.connect(lambda: self._move(-1))
        self.down_btn = QPushButton("\u2193")
        self.down_btn.setAccessibleName(tr("Move rule down", "Dialogs"))
        self.down_btn.clicked.connect(lambda: self._move(1))
        for b in (self.add_btn, self.remove_btn, self.up_btn, self.down_btn):
            row.addWidget(b)
        left.addLayout(row)
        body.addLayout(left, 2)

        self.form_widget = QWidget()
        form = QFormLayout(self.form_widget)
        self.name_edit = QLineEdit()
        form.addRow(tr("Name", "Dialogs"), self.name_edit)
        self.kind_combo = QComboBox()
        for key, label in _KIND_LABELS:
            self.kind_combo.addItem(tr(label, "Dialogs"), key)
        form.addRow(tr("Applies to", "Dialogs"), self.kind_combo)
        self.sites_edit = QLineEdit()
        self.sites_edit.setPlaceholderText(tr("any site; or e.g. youtube, vimeo", "Dialogs"))
        form.addRow(tr("Sites", "Dialogs"), self.sites_edit)
        self.ext_edit = QLineEdit()
        self.ext_edit.setPlaceholderText(tr("any; or e.g. webm, m4a", "Dialogs"))
        form.addRow(tr("Extensions", "Dialogs"), self.ext_edit)
        self.min_mb_spin = QDoubleSpinBox()
        self.min_mb_spin.setRange(0, 1_000_000)
        self.min_mb_spin.setDecimals(0)
        self.min_mb_spin.setSuffix(" MB")
        self.min_mb_spin.setSpecialValueText(tr("any size", "Dialogs"))
        form.addRow(tr("At least", "Dialogs"), self.min_mb_spin)
        self.action_combo = QComboBox()
        for key, label in _ACTION_LABELS:
            self.action_combo.addItem(tr(label, "Dialogs"), key)
        form.addRow(tr("Then", "Dialogs"), self.action_combo)
        self.format_combo = QComboBox()
        for key in AUDIO_FORMATS:
            self.format_combo.addItem(key.upper(), key)
        self.bitrate_spin = QSpinBox()
        self.bitrate_spin.setRange(32, 320)
        self.bitrate_spin.setSuffix(" kbps")
        self.audio_row = QWidget()
        audio_lay = QHBoxLayout(self.audio_row)
        audio_lay.setContentsMargins(0, 0, 0, 0)
        audio_lay.addWidget(self.format_combo)
        audio_lay.addWidget(self.bitrate_spin)
        form.addRow(tr("Convert to", "Dialogs"), self.audio_row)
        self.container_combo = QComboBox()
        for key in POST_RULE_CONTAINERS:
            self.container_combo.addItem(key.upper(), key)
        form.addRow(tr("Container", "Dialogs"), self.container_combo)
        self.dest_edit = QLineEdit()
        self.dest_browse = QPushButton(tr("Browse...", "Dialogs"))
        self.dest_browse.clicked.connect(self._browse)
        self.dest_row = QWidget()
        dest_lay = QHBoxLayout(self.dest_row)
        dest_lay.setContentsMargins(0, 0, 0, 0)
        dest_lay.addWidget(self.dest_edit, 1)
        dest_lay.addWidget(self.dest_browse)
        form.addRow(tr("Folder", "Dialogs"), self.dest_row)
        self.template_edit = QLineEdit()
        self.template_edit.setPlaceholderText("{date} - {name}")
        self.template_edit.setToolTip(tr("Tags: {name}, {ext}, {site}, {date}. The file extension is kept.", "Dialogs"))
        form.addRow(tr("New name", "Dialogs"), self.template_edit)
        self.command_edit = QLineEdit()
        self.command_edit.setPlaceholderText('"C:\\Tools\\scan.exe" {file}')
        self.command_edit.setToolTip(
            tr("Tags: {file}, {folder}, {name}, {site}. No shell is used; it stops after five minutes.", "Dialogs")
        )
        form.addRow(tr("Command", "Dialogs"), self.command_edit)
        self.keep_check = QCheckBox(tr("Keep the original file", "Dialogs"))
        form.addRow("", self.keep_check)
        self.passwords_edit = QPlainTextEdit()
        self.passwords_edit.setFixedHeight(64)
        self.passwords_edit.setPlaceholderText(
            tr("One per line. Tried in order for password-protected archives.", "Dialogs")
        )
        self.passwords_edit.setAccessibleName(tr("Archive passwords", "Dialogs"))
        self.passwords_label = QLabel(tr("Archive passwords:", "Dialogs"))
        self.passwords_label.setBuddy(self.passwords_edit)
        form.addRow(self.passwords_label, self.passwords_edit)
        self._form_rows = {
            "audio": (self.audio_row, form.labelForField(self.audio_row)),
            "container": (self.container_combo, form.labelForField(self.container_combo)),
            "dest": (self.dest_row, form.labelForField(self.dest_row)),
            "keep": (self.keep_check, None),
            "passwords": (self.passwords_edit, self.passwords_label),
            "template": (self.template_edit, form.labelForField(self.template_edit)),
            "command": (self.command_edit, form.labelForField(self.command_edit)),
        }
        body.addWidget(self.form_widget, 3)
        outer.addLayout(body, 1)

        for signal in (
            self.name_edit.textChanged,
            self.sites_edit.textChanged,
            self.ext_edit.textChanged,
            self.dest_edit.textChanged,
            self.template_edit.textChanged,
            self.command_edit.textChanged,
            self.kind_combo.currentIndexChanged,
            self.action_combo.currentIndexChanged,
            self.format_combo.currentIndexChanged,
            self.container_combo.currentIndexChanged,
            self.min_mb_spin.valueChanged,
            self.bitrate_spin.valueChanged,
            self.keep_check.toggled,
            self.passwords_edit.textChanged,
        ):
            signal.connect(self._on_edited)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton(tr("Cancel", "Dialogs"))
        cancel.clicked.connect(self.reject)
        ok = QPushButton(tr("Save", "Dialogs"))
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(ok)
        outer.addLayout(buttons)

        self._refresh_list(select=0)

    # -- public -----------------------------------------------------------
    def rules(self) -> list[dict]:
        return normalize_rules(self._rules)

    # -- list handling ----------------------------------------------------
    def _refresh_list(self, select: int = -1) -> None:
        self._loading = True
        self.list_widget.clear()
        for rule in self._rules:
            item = QListWidgetItem(rule["name"])
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if rule["enabled"] else Qt.Unchecked)
            self.list_widget.addItem(item)
        self._loading = False
        if self._rules:
            self.list_widget.setCurrentRow(max(0, min(select, len(self._rules) - 1)))
        else:
            self._on_row_changed(-1)

    def _current(self) -> int:
        return self.list_widget.currentRow()

    def _add(self) -> None:
        if len(self._rules) >= MAX_RULES:
            return
        self._rules.append(default_rule())
        self._refresh_list(select=len(self._rules) - 1)
        self.name_edit.setFocus()
        self.name_edit.selectAll()

    def _remove(self) -> None:
        row = self._current()
        if 0 <= row < len(self._rules):
            del self._rules[row]
            self._refresh_list(select=row)

    def _move(self, step: int) -> None:
        row = self._current()
        target = row + step
        if 0 <= row < len(self._rules) and 0 <= target < len(self._rules):
            self._rules[row], self._rules[target] = self._rules[target], self._rules[row]
            self._refresh_list(select=target)

    def _on_item_checked(self, item: QListWidgetItem) -> None:
        if self._loading:
            return
        row = self.list_widget.row(item)
        if 0 <= row < len(self._rules):
            self._rules[row]["enabled"] = item.checkState() == Qt.Checked

    # -- form <-> rule ----------------------------------------------------
    def _on_row_changed(self, row: int) -> None:
        has = 0 <= row < len(self._rules)
        self.form_widget.setEnabled(has)
        self.remove_btn.setEnabled(has)
        self.up_btn.setEnabled(has and row > 0)
        self.down_btn.setEnabled(has and row < len(self._rules) - 1)
        self.add_btn.setEnabled(len(self._rules) < MAX_RULES)
        if not has:
            return
        rule = self._rules[row]
        self._loading = True
        self.name_edit.setText(rule["name"])
        self.kind_combo.setCurrentIndex(max(0, self.kind_combo.findData(rule["kind"])))
        self.sites_edit.setText(rule["sites"])
        self.ext_edit.setText(rule["extensions"])
        self.min_mb_spin.setValue(rule["min_mb"])
        self.action_combo.setCurrentIndex(max(0, self.action_combo.findData(rule["action"])))
        self.format_combo.setCurrentIndex(max(0, self.format_combo.findData(rule["audio_format"])))
        self.bitrate_spin.setValue(rule["bitrate_kbps"])
        self.container_combo.setCurrentIndex(max(0, self.container_combo.findData(rule["container"])))
        self.dest_edit.setText(rule["dest_folder"])
        self.keep_check.setChecked(rule["keep_original"])
        self.passwords_edit.setPlainText(rule.get("passwords", ""))
        self.template_edit.setText(rule["name_template"])
        self.command_edit.setText(rule["command"])
        self._loading = False
        self._show_action_fields()

    def _show_action_fields(self) -> None:
        action = self.action_combo.currentData()
        visible = {
            "audio": action == "convert_audio",
            "container": action == "remux",
            "dest": action in ("move", "extract"),
            "keep": action in ("convert_audio", "remux", "extract"),
            "template": action == "rename",
            "passwords": action == "extract",
            "command": action == "command",
        }
        for key, (widget, label) in self._form_rows.items():
            widget.setVisible(visible[key])
            if label is not None:
                label.setVisible(visible[key])
        fmt = self.format_combo.currentData()
        self.bitrate_spin.setEnabled(bool(AUDIO_FORMATS.get(fmt, ("", "", True))[2]))

    def _on_edited(self, *_args) -> None:
        if self._loading:
            return
        row = self._current()
        if not (0 <= row < len(self._rules)):
            return
        rule = dict(self._rules[row])
        rule.update(
            {
                "name": self.name_edit.text(),
                "kind": self.kind_combo.currentData(),
                "sites": self.sites_edit.text(),
                "extensions": self.ext_edit.text(),
                "min_mb": self.min_mb_spin.value(),
                "action": self.action_combo.currentData(),
                "audio_format": self.format_combo.currentData(),
                "bitrate_kbps": self.bitrate_spin.value(),
                "container": self.container_combo.currentData(),
                "dest_folder": self.dest_edit.text(),
                "keep_original": self.keep_check.isChecked(),
                "passwords": self.passwords_edit.toPlainText(),
                "name_template": self.template_edit.text(),
                "command": self.command_edit.text(),
            }
        )
        self._rules[row] = normalize_rule(rule) or self._rules[row]
        item = self.list_widget.item(row)
        if item is not None and item.text() != self._rules[row]["name"]:
            self._loading = True
            item.setText(self._rules[row]["name"])
            self._loading = False
        self._show_action_fields()

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr("Choose a folder", "Dialogs"), self.dest_edit.text())
        if folder:
            self.dest_edit.setText(folder)
