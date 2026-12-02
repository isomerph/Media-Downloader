"""Manage subscriptions (channels / playlists watched for new uploads).

Split out of dialogs.py; everything here is still importable from dialogs."""

import math
import time
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)
from typing import List, Optional
from core.base import (
    MAX_SUBSCRIPTIONS,
    new_subscription,
    normalize_subscriptions,
    tr,
)


def describe_status(sub: dict, now: Optional[float] = None) -> str:
    """One line: when it last ran, what's waiting, or what went wrong."""
    now = time.time() if now is None else now
    parts = []
    try:
        last = float(sub.get("last_checked") or 0)
    except (TypeError, ValueError):
        last = 0.0
    if not math.isfinite(last) or last <= 0:
        parts.append(tr("Not checked yet", "Dialogs"))
    else:
        minutes = max(0, int((now - last) // 60))
        if minutes < 1:
            ago = tr("just now", "Dialogs")
        elif minutes < 60:
            ago = tr("{n} min ago", "Dialogs").format(n=minutes)
        elif minutes < 48 * 60:
            ago = tr("{n} h ago", "Dialogs").format(n=minutes // 60)
        else:
            ago = tr("{n} days ago", "Dialogs").format(n=minutes // (24 * 60))
        parts.append(tr("Checked {ago}", "Dialogs").format(ago=ago))
    waiting = len(sub.get("pending") or [])
    if waiting:
        parts.append(tr("{n} new waiting", "Dialogs").format(n=waiting))
    if sub.get("last_error"):
        parts.append(tr("Last check failed: {error}", "Dialogs").format(error=sub["last_error"]))
    return " · ".join(parts)


class SubscriptionsDialog(QDialog):
    check_now_requested = Signal(str)     # subscription id
    review_requested = Signal(str)        # subscription id

    def __init__(self, subs: Optional[List[dict]] = None, parent: Optional[QWidget] = None,
                 default_url: str = ""):
        super().__init__(parent)
        self.setWindowTitle(tr("Subscriptions", "Dialogs"))
        self.resize(780, 520)
        self._subs: List[dict] = normalize_subscriptions(subs or [])
        self._default_url = default_url
        self._loading = False

        outer = QVBoxLayout(self)
        intro = QLabel(tr(
            "Watch a channel or playlist for new uploads. The first check only notes what "
            "is already there, so nothing downloads until something new appears.", "Dialogs"))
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
        row.addWidget(self.add_btn)
        row.addWidget(self.remove_btn)
        left.addLayout(row)
        body.addLayout(left, 2)

        self.form_widget = QWidget()
        form = QFormLayout(self.form_widget)
        self.name_edit = QLineEdit()
        form.addRow(tr("Name", "Dialogs"), self.name_edit)
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("https://www.youtube.com/@channel/videos")
        form.addRow(tr("Link", "Dialogs"), self.url_edit)
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(1, 168)
        self.interval_spin.setSuffix(tr(" hours", "Dialogs"))
        form.addRow(tr("Check every", "Dialogs"), self.interval_spin)
        self.mode_combo = QComboBox()
        self.mode_combo.addItem(tr("Tell me, I'll review", "Dialogs"), "notify")
        self.mode_combo.addItem(tr("Add to the queue automatically", "Dialogs"), "queue")
        self.mode_combo.setToolTip(tr(
            "Automatic mode uses your current download options. It only starts when the "
            "Download page's link box is empty; otherwise you're told instead.", "Dialogs"))
        form.addRow(tr("New videos", "Dialogs"), self.mode_combo)
        self.include_edit = QLineEdit()
        self.include_edit.setPlaceholderText(tr("only titles containing any of: word, word", "Dialogs"))
        form.addRow(tr("Include", "Dialogs"), self.include_edit)
        self.exclude_edit = QLineEdit()
        self.exclude_edit.setPlaceholderText(tr("skip titles containing: word, word", "Dialogs"))
        form.addRow(tr("Exclude", "Dialogs"), self.exclude_edit)
        self.min_spin = QSpinBox()
        self.min_spin.setRange(0, 100000)
        self.min_spin.setSuffix(tr(" min", "Dialogs"))
        self.min_spin.setSpecialValueText(tr("no minimum", "Dialogs"))
        form.addRow(tr("Shorter than this is skipped", "Dialogs"), self.min_spin)
        self.max_spin = QSpinBox()
        self.max_spin.setRange(0, 100000)
        self.max_spin.setSuffix(tr(" min", "Dialogs"))
        self.max_spin.setSpecialValueText(tr("no maximum", "Dialogs"))
        form.addRow(tr("Longer than this is skipped", "Dialogs"), self.max_spin)
        self.backfill_spin = QSpinBox()
        self.backfill_spin.setRange(0, 50)
        self.backfill_spin.setSpecialValueText(tr("none", "Dialogs"))
        self.backfill_spin.setToolTip(tr(
            "On the first check, also take this many of the most recent videos.", "Dialogs"))
        form.addRow(tr("Also grab the latest", "Dialogs"), self.backfill_spin)
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.setTextFormat(Qt.PlainText)    # last_error comes from yt-dlp / the site
        self.status_label.setProperty("role", "muted")
        form.addRow(self.status_label)
        actions = QHBoxLayout()
        self.check_btn = QPushButton(tr("Check now", "Dialogs"))
        self.check_btn.clicked.connect(self._on_check_now)
        self.review_btn = QPushButton(tr("Review new videos", "Dialogs"))
        self.review_btn.clicked.connect(self._on_review)
        actions.addWidget(self.check_btn)
        actions.addWidget(self.review_btn)
        actions.addStretch(1)
        form.addRow(actions)
        body.addWidget(self.form_widget, 3)
        outer.addLayout(body, 1)

        for signal in (
            self.name_edit.textChanged, self.url_edit.textChanged, self.include_edit.textChanged,
            self.exclude_edit.textChanged, self.interval_spin.valueChanged,
            self.mode_combo.currentIndexChanged, self.min_spin.valueChanged,
            self.max_spin.valueChanged, self.backfill_spin.valueChanged,
        ):
            signal.connect(self._on_edited)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton(tr("Cancel", "Dialogs"))
        cancel.clicked.connect(self.reject)
        save = QPushButton(tr("Save", "Dialogs"))
        save.setDefault(True)
        save.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        outer.addLayout(buttons)
        self._refresh_list(select=0)

    def subscriptions(self) -> List[dict]:
        return normalize_subscriptions(self._subs)

    def _current_id(self) -> Optional[str]:
        row = self.list_widget.currentRow()
        return self._subs[row]["id"] if 0 <= row < len(self._subs) else None

    def _refresh_list(self, select: int = -1) -> None:
        self._loading = True
        self.list_widget.clear()
        for sub in self._subs:
            item = QListWidgetItem(sub["name"])
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if sub["enabled"] else Qt.Unchecked)
            self.list_widget.addItem(item)
        self._loading = False
        if self._subs:
            self.list_widget.setCurrentRow(max(0, min(select, len(self._subs) - 1)))
        else:
            self._on_row_changed(-1)

    def _add(self) -> None:
        if len(self._subs) >= MAX_SUBSCRIPTIONS:
            return
        # normalize_subscription needs a real URL, so a blank one starts as a placeholder
        # the user must replace; it is dropped on save if they don't.
        sub = new_subscription(self._default_url or "https://")
        sub["name"] = tr("New subscription", "Dialogs")
        self._subs.append(sub)
        self._refresh_list(select=len(self._subs) - 1)
        self.url_edit.setFocus()
        self.url_edit.selectAll()

    def _remove(self) -> None:
        row = self.list_widget.currentRow()
        if 0 <= row < len(self._subs):
            del self._subs[row]
            self._refresh_list(select=row)

    def _on_item_checked(self, item: QListWidgetItem) -> None:
        if self._loading:
            return
        row = self.list_widget.row(item)
        if 0 <= row < len(self._subs):
            self._subs[row]["enabled"] = item.checkState() == Qt.Checked

    def _on_row_changed(self, row: int) -> None:
        has = 0 <= row < len(self._subs)
        for w in (self.form_widget, self.remove_btn):
            w.setEnabled(has)
        self.add_btn.setEnabled(len(self._subs) < MAX_SUBSCRIPTIONS)
        if not has:
            return
        sub = self._subs[row]
        self._loading = True
        self.name_edit.setText(sub["name"])
        self.url_edit.setText(sub["url"])
        self.interval_spin.setValue(sub["interval_hours"])
        self.mode_combo.setCurrentIndex(max(0, self.mode_combo.findData(sub["mode"])))
        self.include_edit.setText(sub["include"])
        self.exclude_edit.setText(sub["exclude"])
        self.min_spin.setValue(sub["min_minutes"])
        self.max_spin.setValue(sub["max_minutes"])
        self.backfill_spin.setValue(sub["backfill"])
        self._loading = False
        self._refresh_status()

    def _refresh_status(self) -> None:
        row = self.list_widget.currentRow()
        if not (0 <= row < len(self._subs)):
            return
        sub = self._subs[row]
        self.status_label.setText(describe_status(sub))
        self.review_btn.setEnabled(bool(sub.get("pending")))
        self.review_btn.setText(
            tr("Review {n} new video(s)", "Dialogs").format(n=len(sub["pending"]))
            if sub.get("pending") else tr("Review new videos", "Dialogs")
        )

    def _on_edited(self, *_args) -> None:
        if self._loading:
            return
        row = self.list_widget.currentRow()
        if not (0 <= row < len(self._subs)):
            return
        sub = self._subs[row]
        sub.update({
            "name": self.name_edit.text().strip() or sub["name"],
            "url": self.url_edit.text().strip(),
            "interval_hours": self.interval_spin.value(),
            "mode": self.mode_combo.currentData(),
            "include": self.include_edit.text(), "exclude": self.exclude_edit.text(),
            "min_minutes": self.min_spin.value(), "max_minutes": self.max_spin.value(),
            "backfill": self.backfill_spin.value(),
        })
        item = self.list_widget.item(row)
        if item is not None and item.text() != sub["name"]:
            self._loading = True
            item.setText(sub["name"])
            self._loading = False

    def _on_check_now(self) -> None:
        sub_id = self._current_id()
        if sub_id:
            self.check_now_requested.emit(sub_id)

    def _on_review(self) -> None:
        sub_id = self._current_id()
        if sub_id:
            self.review_requested.emit(sub_id)
            self.accept()
