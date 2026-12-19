"""Set up the helper tools (FFmpeg, aria2, Deno): see what is missing, choose, install, and get them on PATH."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from core.base import tr
from core.system import dependency_install as di
from core.utils import run_dependency_checks
from ui.dialogs.dialogs_common import _muted
from ui.system.tools import run_in_background


def install_selected(tools: list, add_to_path: bool, folder: str) -> list[dict]:
    """Install each tool, put its folder on PATH when it is installed but not findable, and check again.

    Runs on a worker thread. One result per tool: key, ok, message and the folder added to PATH (or "")."""
    out: list[dict] = []
    for tool in tools:
        ok, message = di.run_install(tool)
        added = ""
        if ok:
            where = di.find_installed_folder(tool)
            if where:
                di.use_in_this_process(where)
                if add_to_path and di.add_to_user_path(where):
                    added = where
        out.append({"key": tool.key, "ok": ok, "message": message, "added": added})
    results = run_dependency_checks(folder)
    still_missing = {t.key for t in di.missing_tools(results)}
    for row in out:
        if row["ok"] and row["key"] in still_missing:
            row["ok"] = False
            row["message"] += " - but it is not found yet. Restart the app so it picks up the new PATH."
    return out


class DependencyWizard(QDialog):
    def __init__(self, tools: list, folder: str, parent=None):
        super().__init__(parent)
        self.tools = list(tools)
        self.folder = folder
        self.setWindowTitle(tr("Set up helper tools", "Dialogs"))
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)

        intro = QLabel(
            tr(
                "Some helper programs are missing. Downloads that need them will fail until they are installed. "
                "Programs must be on your PATH for the app to find them; installing here takes care of that.",
                "Dialogs",
            )
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.boxes: dict[str, QCheckBox] = {}
        self.status: dict[str, QLabel] = {}
        for tool in self.tools:
            box = QCheckBox(
                tool.label + (tr(" (required)", "Dialogs") if tool.required else tr(" (optional)", "Dialogs"))
            )
            box.setChecked(True)
            self.boxes[tool.key] = box
            layout.addWidget(box)
            label = QLabel("")
            label.setWordWrap(True)
            command = di.install_command(tool) is None and di.manual_command(tool)
            if command:
                label.setText(tr("Install it yourself: {command}", "Dialogs").format(command=command))
            label.setProperty("role", "muted")
            self.status[tool.key] = label
            layout.addWidget(label)

        self.path_box = QCheckBox(tr("Add the install folders to my PATH if they are not there", "Dialogs"))
        self.path_box.setChecked(True)
        self.path_box.setVisible(di.current_system() == "windows")
        layout.addWidget(self.path_box)
        self.note = _muted(tr("Installing may take a minute and may ask for permission.", "Dialogs"))
        layout.addWidget(self.note)

        row = QHBoxLayout()
        self.install_all_btn = QPushButton(tr("Install all", "Dialogs"))
        self.install_all_btn.setProperty("variant", "accent")
        self.install_all_btn.clicked.connect(lambda: self._install(self.tools))
        self.install_selected_btn = QPushButton(tr("Install selected", "Dialogs"))
        self.install_selected_btn.clicked.connect(self._install_checked)
        self.close_btn = QPushButton(tr("Not now", "Dialogs"))
        self.close_btn.clicked.connect(self.accept)
        row.addWidget(self.install_all_btn)
        row.addWidget(self.install_selected_btn)
        row.addStretch(1)
        row.addWidget(self.close_btn)
        layout.addLayout(row)
        if all(di.install_command(t) is None for t in self.tools):
            self.install_all_btn.setEnabled(False)
            self.install_selected_btn.setEnabled(False)

    def _install_checked(self) -> None:
        self._install([t for t in self.tools if self.boxes[t.key].isChecked()])

    def _install(self, tools: list) -> None:
        if not tools:
            return
        for button in (self.install_all_btn, self.install_selected_btn):
            button.setEnabled(False)
        for tool in tools:
            self.status[tool.key].setText(tr("Installing...", "Dialogs"))
        run_in_background(install_selected, tools, self.path_box.isChecked(), self.folder, on_done=self._done)

    def _done(self, rows) -> None:
        for row in rows if isinstance(rows, list) else []:
            text = row["message"]
            if row["added"]:
                text += tr(" Added {folder} to your PATH.", "Dialogs").format(folder=row["added"])
            self.status[row["key"]].setText(text)
        self.install_all_btn.setEnabled(True)
        self.install_selected_btn.setEnabled(True)
