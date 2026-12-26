"""Storage cleanup dialog.

Split out of dialogs_basic.py; everything here is still importable from dialogs_basic."""

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.base import (
    tr,
)
from core.system import suppressed
from core.utils import (
    open_folder,
)
from ui.dialogs.dialogs_common import _muted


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

    def __init__(
        self, folder: str, queue_manager, history: list | None = None, on_changed=None, parent: QWidget | None = None
    ):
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

        from core.utils import format_size, free_disk_bytes  # local import

        self._format_size = format_size
        self._free_disk_bytes = free_disk_bytes

        self.setWindowTitle(tr("Storage cleanup", "Dialogs"))
        self.resize(580, 520)

        layout = QVBoxLayout(self)
        layout.addWidget(
            _muted(
                tr(
                    "Free space at: {folder}",
                    "Dialogs",
                ).format(folder=folder)
            )
        )

        free = free_disk_bytes(folder)
        self.free_label = QLabel(
            tr("Currently free: {size}", "Dialogs").format(
                size=format_size(free) if free is not None else tr("unknown", "Dialogs"),
            )
        )
        self.free_label.setProperty("role", "header")
        layout.addWidget(self.free_label)

        # --- Recoverable space summary (R14) ---
        self.summary_label = QLabel()
        self.summary_label.setWordWrap(True)
        self.summary_label.setProperty("role", "muted")
        layout.addWidget(self.summary_label)

        layout.addSpacing(10)

        # ---- 1. Open folder ---------------------------------------
        open_btn = QPushButton(tr("Open folder", "Dialogs"))
        open_btn.clicked.connect(lambda: open_folder(folder))
        layout.addWidget(open_btn)
        layout.addWidget(
            _muted(
                tr(
                    "Inspect the folder manually in your file manager.",
                    "Dialogs",
                )
            )
        )

        layout.addSpacing(8)

        # ---- 2. Delete orphaned partial files ---------------------
        self.partial_label = _muted("")
        self._refresh_partial_label()
        partial_btn = QPushButton(tr("Remove orphaned partial files...", "Dialogs"))
        partial_btn.setToolTip(
            tr(
                "Deletes .part / .ytdl / .aria2 files that don't belong to any "
                "item currently in the queue. Partial files that ARE owned by a "
                "queued or active download are kept so it can still resume.",
                "Dialogs",
            )
        )
        partial_btn.clicked.connect(self._remove_partials)
        self.partial_age = QComboBox()
        for days, label in (
            (0, "Any age"),
            (1, "Not touched for 1 day"),
            (7, "Not touched for 7 days"),
            (30, "Not touched for 30 days"),
        ):
            self.partial_age.addItem(tr(label, "Dialogs"), days)
        self.partial_age.setAccessibleName(tr("Age of partial files to remove", "Dialogs"))
        self.partial_age.currentIndexChanged.connect(self._refresh_summary)
        self.partial_action = QComboBox()
        self.partial_action.addItem(tr("Move them to a _stale folder", "Dialogs"), "stale")
        self.partial_action.addItem(tr("Move them to the Recycle Bin / Trash", "Dialogs"), "trash")
        self.partial_action.addItem(tr("Delete them for good", "Dialogs"), "delete")
        self.partial_action.setAccessibleName(tr("What to do with partial files", "Dialogs"))
        self.partial_sidecars = QCheckBox(
            tr("Also leftover .info.json and .description files whose video is gone", "Dialogs")
        )
        self.partial_sidecars.toggled.connect(self._refresh_summary)
        layout.addWidget(self.partial_age)
        layout.addWidget(self.partial_sidecars)
        layout.addWidget(self.partial_action)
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

        # Initial summary
        self._refresh_summary()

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
        self.partial_label.setText(
            tr(
                "{count} partial file(s) on disk, {size} total.",
                "Dialogs",
            ).format(count=self._partial_count, size=self._format_size(total))
        )
        self._refresh_summary()

    def _remove_partials(self) -> None:
        # Only orphaned partials are removed. `find_orphaned_partials`
        # applies the same ownership rules as `_clear_partial_download_files`
        # (recorded file_path + title-anchored outtmpl) and refuses to
        # claim a file it can't safely attribute - which means any
        # partial that MIGHT belong to a live download shows up as
        # orphaned and is left for the confirmation dialog below,
        # where the user sees exactly what will be deleted.
        orphans = self.queue_manager.find_orphaned_partials(
            self.folder, self.partial_age.currentData() or 0, self.partial_sidecars.isChecked()
        )
        if not orphans:
            QMessageBox.information(
                self,
                tr("Remove partial files", "Dialogs"),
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
                "\n  \u2026 and {n} more",
                "Dialogs",
            ).format(n=len(orphans) - 10)
        reply = QMessageBox.question(
            self,
            tr("Remove partial files", "Dialogs"),
            tr(
                "{action} {count} orphaned partial file(s) ({size})?\n\n{preview}",
                "Dialogs",
            ).format(
                action=tr("Delete", "Dialogs")
                if self.partial_action.currentData() == "delete"
                else tr("Move", "Dialogs"),
                count=len(orphans),
                size=self._format_size(total),
                preview=preview,
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        action = self.partial_action.currentData()
        quarantine = Path(self.folder) / "_stale" if action == "stale" else None
        deleted, errors = self.queue_manager.delete_orphaned_partials(orphans, quarantine, action == "trash")
        if errors:
            QMessageBox.warning(
                self,
                tr("Remove partial files", "Dialogs"),
                tr(
                    "Deleted {deleted} of {total} file(s). The rest could not be removed (first error: {err}).",
                    "Dialogs",
                ).format(
                    deleted=deleted,
                    total=len(orphans),
                    err=errors[0],
                ),
            )
        else:
            QMessageBox.information(
                self,
                tr("Remove partial files", "Dialogs"),
                tr(
                    "Deleted {count} orphaned partial file(s).",
                    "Dialogs",
                ).format(count=deleted),
            )
        self._refresh_partial_label()
        self._refresh_oldest_label()
        self._refresh_summary()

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
            self.oldest_label.setText(
                tr(
                    "No completed downloads with files in this folder.",
                    "Dialogs",
                )
            )
            return
        try:
            total = sum(p.stat().st_size for _, p, _ in rows)
        except OSError:
            total = 0
        self.oldest_label.setText(
            tr(
                "{count} completed download(s), {size} total. Oldest: {name}.",
                "Dialogs",
            ).format(count=len(rows), size=self._format_size(total), name=rows[0][1].name)
        )

    def _refresh_summary(self) -> None:
        """Update the recoverable space summary using PartialFiles.summarize() (R14)."""
        try:
            partial_files = self.queue_manager.partial_files
            summary = partial_files.summarize(
                self.folder,
                min_age_days=self.partial_age.currentData() or 0,
                include_sidecars=self.partial_sidecars.isChecked(),
            )
        except Exception:  # noqa: BLE001 - a failed estimate must not stop the dialog from opening
            suppressed.note()
            self.summary_label.setText(tr("Could not compute recoverable space.", "Dialogs"))
            return

        lines = []
        # Partials
        if summary["partial_count_after_age"] > 0:
            lines.append(
                tr(
                    "Orphaned partial files: {count} ({size}) — deletable at current age filter.",
                    "Dialogs",
                ).format(
                    count=summary["partial_count_after_age"],
                    size=self._format_size(summary["partial_size_after_age"]),
                )
            )
        elif summary["partial_count"] > 0:
            lines.append(
                tr(
                    "Orphaned partial files: {count} ({size}) — none match the current age filter.",
                    "Dialogs",
                ).format(
                    count=summary["partial_count"],
                    size=self._format_size(summary["partial_size_bytes"]),
                )
            )
        else:
            lines.append(tr("No orphaned partial files found.", "Dialogs"))

        # Sidecars
        if summary["sidecar_count"] > 0:
            lines.append(
                tr(
                    "Orphaned sidecars (.info.json, .description): {count} ({size}).",
                    "Dialogs",
                ).format(
                    count=summary["sidecar_count"],
                    size=self._format_size(summary["sidecar_size_bytes"]),
                )
            )

        # Completed downloads
        if summary["completed_count"] > 0:
            lines.append(
                tr(
                    "Completed downloads in this folder: {count} ({size}). Oldest: {name} ({age:.0f} days old).",
                    "Dialogs",
                ).format(
                    count=summary["completed_count"],
                    size=self._format_size(summary["completed_size_bytes"]),
                    name=summary["oldest_completed_name"] or "—",
                    age=summary["oldest_completed_age_days"],
                )
            )
        else:
            lines.append(tr("No completed downloads with files in this folder.", "Dialogs"))

        self.summary_label.setText("\n".join(lines))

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
                "\n  \u2026 and {n} more",
                "Dialogs",
            ).format(n=len(targets) - 5)
        reply = QMessageBox.question(
            self,
            tr("Delete oldest completed downloads", "Dialogs"),
            tr(
                "Permanently delete {count} file(s) ({size})?\n\n"
                "{preview}\n\n"
                "The corresponding history entries are kept, but the files "
                "on disk will be removed and the entries will no longer show "
                "as verified.",
                "Dialogs",
            ).format(count=n, size=self._format_size(total), preview=preview),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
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
                    "File deleted to free space.",
                    "Dialogs",
                )
                entry["file_sha256"] = None
            except OSError as error:
                errors.append(f"{path.name}: {error}")
        if self._on_changed is not None:
            try:
                self._on_changed()
            except Exception:  # noqa: BLE001 - a save failure must not crash the dialog
                suppressed.note()
        if errors:
            QMessageBox.warning(
                self,
                tr("Delete oldest completed downloads", "Dialogs"),
                tr(
                    "Deleted {deleted} of {total} file(s). The rest could not be removed (first error: {err}).",
                    "Dialogs",
                ).format(deleted=deleted, total=n, err=errors[0]),
            )
        else:
            QMessageBox.information(
                self,
                tr("Delete oldest completed downloads", "Dialogs"),
                tr(
                    "Deleted {count} file(s), freeing roughly {size}.",
                    "Dialogs",
                ).format(count=deleted, size=self._format_size(total)),
            )
        self._refresh_partial_label()
        self._refresh_oldest_label()
        self._refresh_summary()
