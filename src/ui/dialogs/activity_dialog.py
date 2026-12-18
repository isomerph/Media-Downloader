"""The activity timeline of one download, with the plain "why is it waiting / slow" lines above it."""

from __future__ import annotations

import time

from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.base import tr

# What each stored event kind is called on screen (the kind itself stays a stable code).
_KIND_LABELS = {
    "queued": "Added to the queue",
    "started": "Started",
    "paused": "Paused",
    "resumed": "Resumed",
    "retry": "Retry scheduled",
    "redirect": "Sent to another server",
    "mirror": "Tried another address",
    "verifying": "Checking the file",
    "finished": "Finished",
    "failed": "Failed",
    "canceled": "Canceled",
    "note": "Note",
}


def timeline_lines(events: list[dict], now: float | None = None) -> list[str]:
    """One line per event: clock time, what happened, then the (already redacted) text and the error category."""
    lines = []
    for event in events:
        stamp = time.strftime("%H:%M:%S", time.localtime(event.get("time", now or time.time())))
        label = tr(_KIND_LABELS.get(event.get("kind", "note"), "Note"), "Activity")
        line = f"{stamp}  {label}"
        if event.get("category"):
            line += f" [{event['category']}]"
        if event.get("text"):
            line += f": {event['text']}"
        lines.append(line)
    return lines


def report_text(reasons: list[dict], events: list[dict]) -> str:
    parts = []
    if reasons:
        parts.append(tr("Right now", "Activity"))
        parts.extend(f"- {reason['text']}" for reason in reasons)
        parts.append("")
    parts.append(tr("Timeline", "Activity"))
    lines = timeline_lines(events)
    parts.extend(lines or [tr("Nothing has been recorded for this download.", "Activity")])
    return "\n".join(parts)


class ActivityDialog(QDialog):
    def __init__(self, reasons: list[dict], events: list[dict], parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Activity and status", "Activity"))
        self.setMinimumSize(520, 360)
        layout = QVBoxLayout(self)
        heading = QLabel(tr("What is happening with this download", "Activity"))
        heading.setAccessibleName(heading.text())
        layout.addWidget(heading)
        self.text = QPlainTextEdit(report_text(reasons, events))
        self.text.setReadOnly(True)
        self.text.setAccessibleName(tr("Activity timeline", "Activity"))
        layout.addWidget(self.text, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        self.copy_button = QPushButton(tr("Copy", "Activity"))
        self.copy_button.clicked.connect(lambda: QApplication.clipboard().setText(self.text.toPlainText()))
        close = QPushButton(tr("Close", "Activity"))
        close.clicked.connect(self.accept)
        row.addWidget(self.copy_button)
        row.addWidget(close)
        layout.addLayout(row)
