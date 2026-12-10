"""Named queues: parallel limit, pause switch and weekly window per queue.

Split out of dialogs.py; everything here is still importable from dialogs."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.base import (
    tr,
)


class QueuesDialog(QDialog):
    """Edit the named queues. ``settings()`` returns ``{name: {max_concurrent, paused, days, start, end}}``."""

    COLUMNS = ("Queue", "Parallel (0 = no limit)", "Paused", "Days", "From", "Until")

    def __init__(
        self, settings: dict | None = None, queue_names: list[str] | None = None, parent: QWidget | None = None
    ):
        super().__init__(parent)
        from core.base import DEFAULT_QUEUE, MAX_CONCURRENT_DOWNLOADS_CAP, MAX_QUEUES, normalize_queue_settings

        self._default, self._cap, self._max_rows = DEFAULT_QUEUE, MAX_CONCURRENT_DOWNLOADS_CAP, MAX_QUEUES
        self.setWindowTitle(tr("Queues", "Dialogs"))
        self.resize(720, 380)
        outer = QVBoxLayout(self)
        outer.addWidget(
            QLabel(
                tr(
                    "Each queue can have its own limit, be paused, and only run in a time window. "
                    "Days: daily, weekdays, weekend or e.g. mon,wed. A window that ends after midnight belongs to the day it starts.",
                    "Dialogs",
                )
            )
        )
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels([tr(c, "Dialogs") for c in self.COLUMNS])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        outer.addWidget(self.table, 1)
        clean = normalize_queue_settings(settings or {})
        names = [self._default] + [n for n in clean if n != self._default]
        for name in names:
            self._add_row(name, clean.get(name, {}))
        row = QHBoxLayout()
        self.add_btn = QPushButton(tr("Add queue", "Dialogs"))
        self.add_btn.clicked.connect(lambda: self._add_row("", {}))
        self.remove_btn = QPushButton(tr("Remove selected", "Dialogs"))
        self.remove_btn.clicked.connect(self._remove_selected)
        row.addWidget(self.add_btn)
        row.addWidget(self.remove_btn)
        row.addStretch(1)
        cancel = QPushButton(tr("Cancel", "Dialogs"))
        cancel.clicked.connect(self.reject)
        ok = QPushButton(tr("Save", "Dialogs"))
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        outer.addLayout(row)

    def _add_row(self, name: str, spec: dict) -> None:
        if self.table.rowCount() >= self._max_rows:
            return
        r = self.table.rowCount()
        self.table.insertRow(r)
        name_item = QTableWidgetItem(name)
        if name == self._default:
            name_item.setFlags(name_item.flags() & ~Qt.ItemIsEditable)
        self.table.setItem(r, 0, name_item)
        spin = QSpinBox()
        spin.setRange(0, self._cap)
        spin.setValue(int(spec.get("max_concurrent", 0) or 0))
        self.table.setCellWidget(r, 1, spin)
        paused = QTableWidgetItem()
        paused.setFlags((paused.flags() | Qt.ItemIsUserCheckable) & ~Qt.ItemIsEditable)
        paused.setCheckState(Qt.Checked if spec.get("paused") else Qt.Unchecked)
        self.table.setItem(r, 2, paused)
        for col, key, fallback in ((3, "days", "daily"), (4, "start", ""), (5, "end", "")):
            self.table.setItem(r, col, QTableWidgetItem(str(spec.get(key) or fallback)))

    def _remove_selected(self) -> None:
        for r in sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True):
            item = self.table.item(r, 0)
            if item is not None and item.text() != self._default:
                self.table.removeRow(r)

    def settings(self) -> dict:
        raw = {}
        for r in range(self.table.rowCount()):
            name = self.table.item(r, 0).text().strip()
            if not name:
                continue
            raw[name] = {
                "max_concurrent": self.table.cellWidget(r, 1).value(),
                "paused": self.table.item(r, 2).checkState() == Qt.Checked,
                "days": self.table.item(r, 3).text(),
                "start": self.table.item(r, 4).text(),
                "end": self.table.item(r, 5).text(),
            }
        from core.base import normalize_queue_settings

        return normalize_queue_settings(raw)
