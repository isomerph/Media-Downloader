"""Keyboard shortcuts: see every key and change the ones the person wants (U12)."""

from __future__ import annotations

from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QKeySequenceEdit,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core import shortcuts
from core.base import tr


class ShortcutsDialog(QDialog):
    """Edit the shortcuts. ``overrides()`` returns the changes to store in the ``shortcuts`` setting."""

    def __init__(self, overrides: dict | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Keyboard shortcuts", "Dialogs"))
        self.setMinimumWidth(480)
        self.bindings = shortcuts.effective(overrides)
        self._edits: dict[str, QKeySequenceEdit] = {}
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(tr("Click a box and press the keys you want. Clear removes the shortcut.", "Dialogs")))
        grid = QGridLayout()
        for row, (action, (label, default)) in enumerate(shortcuts.ACTIONS.items()):
            grid.addWidget(QLabel(tr(label, "Dialogs")), row, 0)
            edit = QKeySequenceEdit(QKeySequence(self.bindings[action]))
            edit.setMaximumSequenceLength(1)
            edit.setAccessibleName(tr(label, "Dialogs"))
            edit.keySequenceChanged.connect(lambda seq, a=action: self._changed(a, seq))
            self._edits[action] = edit
            grid.addWidget(edit, row, 1)
            reset = QPushButton(tr("Default", "Dialogs"))
            reset.setToolTip(tr("Back to {key}", "Dialogs").format(key=default))
            reset.clicked.connect(lambda _c=False, a=action, d=default: self._edits[a].setKeySequence(QKeySequence(d)))
            grid.addWidget(reset, row, 2)
        layout.addLayout(grid)
        fixed = ", ".join(f"{key} ({tr(what, 'Dialogs')})" for key, what in list(shortcuts.RESERVED.items())[:6])
        note = QLabel(tr("Fixed keys: {keys}", "Dialogs").format(keys=fixed))
        note.setWordWrap(True)
        note.setProperty("role", "muted")
        layout.addWidget(note)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.message.setAccessibleName(tr("Shortcut message", "Dialogs"))
        layout.addWidget(self.message)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _changed(self, action: str, sequence: QKeySequence) -> None:
        key = shortcuts.normalize(sequence.toString(QKeySequence.PortableText))
        swapped = shortcuts.swap_if_possible(self.bindings, action, key)
        if swapped:
            # Two actions trade keys, so nobody has to clear one first.
            other_edit = self._edits[swapped]
            other_edit.blockSignals(True)
            other_edit.setKeySequence(QKeySequence(self.bindings[swapped]))
            other_edit.blockSignals(False)
            self.message.setText(
                tr("{key} was used for: {what}. The two shortcuts were swapped.", "Dialogs").format(
                    key=key, what=tr(shortcuts.ACTIONS[swapped][0], "Dialogs")
                )
            )
            return
        why = shortcuts.find_conflict(self.bindings, action, key)
        if why:
            # Refuse: put the old key back and say what uses the new one.
            self.message.setText(
                tr("{key} is already used for: {what}", "Dialogs").format(key=key, what=tr(why, "Dialogs"))
            )
            edit = self._edits[action]
            edit.blockSignals(True)
            edit.setKeySequence(QKeySequence(self.bindings[action]))
            edit.blockSignals(False)
            return
        self.message.setText("")
        self.bindings[action] = key

    def overrides(self) -> dict[str, str]:
        return {a: k for a, k in self.bindings.items() if k != shortcuts.normalize(shortcuts.ACTIONS[a][1])}


def edit_shortcuts(parent: QWidget, current: dict | None) -> dict | None:
    """Open the editor; the new overrides when saved, None when cancelled."""
    dialog = ShortcutsDialog(current, parent)
    return dialog.overrides() if dialog.exec() else None
