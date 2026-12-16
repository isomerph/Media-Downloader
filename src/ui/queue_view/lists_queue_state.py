"""QueueStateMixin: part of QueueWidget (see lists_queue_widget.py).

Split out of lists_queue_widget.py so no single file holds the whole window."""

import os

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QMenu,
    QMessageBox,
)

from core.base import (
    PRIORITY_LEVELS,
    UNDO_BAR_HIDE_MS,
    tr,
)
from core.downloads.queue_item import QueueItem
from core.utils import (
    categorize_error,
    fix_actions_for,
    open_file,
    open_folder,
    retry_overrides,
    reveal_file,
    translated_error_text,
)
from ui.queue_view.lists_queue_cards import _confirm_plain, _priority_display


class QueueStateMixin:
    """One slice of QueueWidget's methods; QueueWidget inherits them all."""

    def _fill_retry_reason_menu(self) -> None:
        """One entry per failure reason with its count, so "all the timeouts" can be retried on their own."""
        menu = self.retry_reason_menu
        menu.clear()
        groups = self.manager.failed_by_reason()
        if not groups:
            menu.addAction(tr("No failed downloads", "QueueWidget")).setEnabled(False)
            return
        for category, ids in sorted(groups.items(), key=lambda pair: -len(pair[1])):
            name = category.replace("_", " ").capitalize() if category else tr("Unknown reason", "QueueWidget")
            menu.addAction(f"{name} ({len(ids)})", lambda _=False, c=category: self._retry_reason(c))

    def _retry_reason(self, category: str) -> None:
        n = self.manager.retry_all_failed(category)
        self.manager.log.emit(f"Retrying {n} failed download(s).")

    def _remove_all_failed(self) -> None:
        failed_ids = self.manager.ids_with_status("Failed", "Canceled")
        if not failed_ids:
            self.manager.log.emit("Remove Failed: no failed downloads to remove.")
            return
        self._remove_items_with_undo(failed_ids, tr("Removed", "QueueWidget"))
        self.manager.log.emit(f"Removed {len(failed_ids)} failed/canceled download(s) - use Undo to restore.")

    def _clear_completed(self) -> None:
        ids = self.manager.ids_with_status("Done", "Failed", "Canceled")
        if ids:
            self._remove_items_with_undo(ids, tr("Cleared", "QueueWidget"))

    # ------------------------------------------------------------------
    # Undo
    # ------------------------------------------------------------------

    def _remove_items_with_undo(self, item_ids: list[str], label: str) -> None:
        records = []
        removable_ids = []
        kept_active = 0
        for item_id in item_ids:
            item = self.manager.get_item(item_id)
            # N12: "Verifying" is an active state too; the manager defers its
            # removal, and Undo would queue the finished file again.
            if not item:
                continue
            if item["status"] in ("Downloading", "Verifying"):
                kept_active += 1
                continue
            import copy

            removable_ids.append(item_id)
            if item["status"] == "Done":
                # Undo would queue a finished file again and download it twice.
                continue
            records.append(
                {
                    "url": item["url"],
                    "options": copy.deepcopy(item["options"]),
                    "title": item["title"],
                    "folder": item.get("folder"),
                    "group_id": item.get("group_id"),
                    "group_title": item.get("group_title") or "",
                    "website": item.get("website"),
                    "reserved_folder": item.get("reserved_folder"),
                    "reserved_title": item.get("reserved_title"),
                    "priority": item.get("priority", "Normal"),
                    "retry_count": item.get("retry_count", 0),
                    # M25.2: fields that were silently dropped before.
                    # Private items came back public (defeating private
                    # mode); a video-only row lost its duplicate-detection
                    # id; a playlist child re-created its group under the
                    # default name "Playlist".
                    "video_id": item.get("video_id"),
                    "download_settings": copy.deepcopy(item.get("download_settings") or {}),
                    "retry_policy": copy.deepcopy(item.get("retry_policy") or {}),
                    "private": bool(item.get("private", False)),
                    "estimated_size_bytes": item.get("estimated_size_bytes"),
                    "queue": item.get("queue"),
                }
            )
        if kept_active:
            # N8: a running download is never cancelled by Remove; say so.
            self.manager.log.emit(f"Kept {kept_active} download(s) in progress - cancel them first to remove them.")
        if not removable_ids:
            return
        # N8: remove only what was recorded for Undo. Looping over every
        # requested id also cancelled running downloads that Undo could
        # not bring back.
        for item_id in removable_ids:
            self.manager.remove_item(item_id)
        if records:
            self._undo_batch = {"label": label, "items": records}
            self._show_undo_bar(len(records), label)

    def _cancel_with_undo(self, item_ids: list[str]) -> None:
        """Cancel items. A queued or paused item has nothing running, so cancelling it takes it off the list; that
        goes through the undo bar so a mis-click can be taken back. Running ones are cancelled as before (they stay
        in the list as Canceled, with Retry)."""
        waiting = []
        for item_id in item_ids:
            item = self.manager.get_item(item_id)
            if item and item["status"] in ("Queued", "Paused"):
                waiting.append(item_id)
            else:
                self.manager.cancel_item(item_id)
        if waiting:
            self._remove_items_with_undo(waiting, tr("Cancelled", "QueueWidget"))

    def _undo_last_remove(self) -> None:
        batch = self._undo_batch
        self._undo_batch = None
        self._hide_undo_bar()
        if not batch:
            return
        restored = 0
        for rec in batch["items"]:
            if self.manager.is_already_queued(rec["url"]):
                continue
            if rec.get("reserved_folder") and rec.get("reserved_title"):
                self.manager.add_reservation(rec["reserved_folder"], rec["reserved_title"])
            # M25.2: preserve every field that made this item what it
            # was. Without this an undone private item came back public
            # (landed in history/stats, defeating private mode), an
            # undone video-only row lost its duplicate-detection id (the
            # next "Add all" from the same URL re-downloaded it), and
            # an undone playlist child lost the group's real title
            # because the group was torn down when it was removed and
            # recreated as "Playlist" by the next enqueue.
            self.manager.enqueue(
                rec["url"],
                rec["options"],
                rec["title"],
                rec.get("folder"),
                group_id=rec.get("group_id"),
                website=rec.get("website"),
                reserved_folder=rec.get("reserved_folder"),
                reserved_title=rec.get("reserved_title"),
                priority=rec.get("priority"),
                retry_count=rec.get("retry_count", 0),
                group_title=rec.get("group_title") or None,
                private=rec.get("private", False),
                video_id=rec.get("video_id"),
                download_settings=rec.get("download_settings"),
                retry_policy=rec.get("retry_policy"),
                estimated_size_bytes=rec.get("estimated_size_bytes"),
                queue=rec.get("queue"),
            )
            restored += 1
        self.manager.log.emit(f"Undo: restored {restored} item(s) to the end of the queue.")

    def _show_undo_bar(self, count: int, label: str) -> None:
        self.undo_label.setText(tr("{label} {count} item(s).", "QueueWidget").format(label=label, count=count))
        self.undo_bar.setVisible(True)
        if self._undo_after_id is not None:
            self._undo_after_id.stop()
        self._undo_after_id = QTimer(self)
        self._undo_after_id.setSingleShot(True)
        self._undo_after_id.timeout.connect(self._hide_undo_bar)
        self._undo_after_id.start(UNDO_BAR_HIDE_MS)

    def _hide_undo_bar(self) -> None:
        if self._undo_after_id is not None:
            self._undo_after_id.stop()
            self._undo_after_id = None
        self.undo_bar.setVisible(False)

    # ------------------------------------------------------------------
    # Filter
    # ------------------------------------------------------------------

    def _apply_filter(self) -> None:
        for item_id in list(self._tree_items.keys()):
            self._apply_filter_to_row(item_id)
        for item_id in list(self._cards.keys()):
            self._apply_filter_to_card(item_id)
        for group_id in list(self._group_headers.keys()):
            self._apply_filter_to_group_header(group_id)
        self._refresh_content_state()

    def _apply_filter_to_row(self, item_id: str, query: str | None = None) -> None:
        if query is None:
            query = self.filter_edit.text().strip().lower()
        row = self._tree_items.get(item_id)
        if row is None:
            return
        if not query:
            row.setHidden(False)
            return
        item = self.manager.get_item(item_id)
        group = self.manager.get_group(item_id)
        haystack = ""
        if item:
            haystack = f"{item.get('title', '')} {item.get('url', '')} {item.get('folder') or ''}".lower()
        elif group:
            haystack = group.get("title", "").lower()
            # L11: a group row should also be visible when any of its
            # children matches, even if the group title doesn't. Before
            # this, searching for a video inside a playlist hid the
            # whole playlist in tree view (Qt hides a subtree whenever
            # the parent is hidden, so the matching child was also
            # gone). Computing the child match here rather than relying
            # on the child's own isHidden() makes this independent of
            # iteration order in _apply_filter.
            for child_id in group.get("child_ids", []):
                child_item = self.manager.get_item(child_id)
                if child_item:
                    child_haystack = f"{child_item.get('title', '')} {child_item.get('url', '')} {child_item.get('folder') or ''}".lower()
                    if query in child_haystack:
                        row.setHidden(False)
                        return
        row.setHidden(query not in haystack)

    def _apply_filter_to_card(self, item_id: str, query: str | None = None) -> None:
        if query is None:
            query = self.filter_edit.text().strip().lower()
        card = self._cards.get(item_id)
        if card is None:
            return
        if not query:
            card.setVisible(True)
            return
        item = self.manager.get_item(item_id)
        if item is None:
            card.setVisible(False)
            return
        haystack = f"{item.get('title', '')} {item.get('url', '')} {item.get('folder') or ''}".lower()
        matched = query in haystack
        if not matched and item.get("group_id"):
            group = self.manager.get_group(item["group_id"])
            if group and query in (group.get("title", "").lower()):
                matched = True
        card.setVisible(matched)

    def _apply_filter_to_group_header(self, group_id: str, query: str | None = None) -> None:
        if query is None:
            query = self.filter_edit.text().strip().lower()
        header = self._group_headers.get(group_id)
        group = self.manager.get_group(group_id)
        if header is None or group is None:
            return
        children_visible = any(not self._cards[c].isHidden() for c in group.get("child_ids", []) if c in self._cards)
        title_matches = bool(query) and query in group.get("title", "").lower()
        header.setVisible(children_visible or title_matches)

    def _edit_queues(self) -> None:
        from ui.dialogs.dialogs import QueuesDialog

        dialog = QueuesDialog(self.manager.queue_settings, self.manager.queue_names(), self)
        if dialog.exec() == QDialog.Accepted:
            self.manager.set_queue_settings(dialog.settings())

    def _add_queue_menu(self, menu, item_id: str, item: QueueItem) -> None:
        """ "Move to queue" submenu for a waiting or paused item."""
        queue_menu = menu.addMenu(tr("Move to queue", "QueueWidget"))
        current = item.get("queue", "Default")
        for name in self.manager.queue_names():
            label = f"\u2713 {name}" if name == current else name
            queue_menu.addAction(label, lambda n=name: self.manager.set_item_queue(item_id, n))

    # ------------------------------------------------------------------
    # Context menus
    # ------------------------------------------------------------------

    def _show_context_menu(self, pos) -> None:
        row = self.tree.itemAt(pos)
        if row is None:
            return
        global_pos = self.tree.viewport().mapToGlobal(pos)
        # Right-clicking inside a multi-selection keeps it and opens the
        # bulk menu; setCurrentItem would have collapsed it to one row.
        if row.isSelected() and len(self.tree.selectedItems()) > 1:
            ids = self._bulk_item_ids()
            if len(ids) > 1:
                self._show_bulk_menu(ids, global_pos)
                return
        self.tree.setCurrentItem(row)
        key = self._row_key_for(row)
        if key is None:
            return
        if self.manager.get_group(key) is not None:
            self._show_group_menu(key, global_pos)
        else:
            self._show_item_menu(key, global_pos)

    def _bulk_item_ids(self) -> list[str]:
        """Selected download rows (group header rows are skipped)."""
        ids = []
        for row in self.tree.selectedItems():
            key = self._row_key_for(row)
            if key is not None and key in self.manager.queue_items and self.manager.get_group(key) is None:
                ids.append(key)
        return ids

    def _bulk_buckets(self, ids: list[str]) -> dict[str, list[str]]:
        buckets = {"queued": [], "active": [], "paused": [], "failed": [], "done": [], "canceled": []}
        for item_id in ids:
            item = self.manager.get_item(item_id)
            if not item:
                continue
            status = item.get("status")
            if status == "Queued":
                buckets["queued"].append(item_id)
            elif status in ("Downloading", "Verifying"):
                buckets["active"].append(item_id)
            elif status == "Paused":
                buckets["paused"].append(item_id)
            elif status == "Failed":
                buckets["failed"].append(item_id)
            elif status == "Done":
                buckets["done"].append(item_id)
            elif status == "Canceled":
                buckets["canceled"].append(item_id)
        return buckets

    def _show_bulk_menu(self, ids: list[str], global_pos: QPoint) -> None:
        b = self._bulk_buckets(ids)
        menu = QMenu(self)
        menu.addAction(tr("{n} items selected", "QueueWidget").format(n=len(ids))).setEnabled(False)
        menu.addSeparator()
        if b["queued"]:
            prio = menu.addMenu(tr("Set priority ({n} queued)", "QueueWidget").format(n=len(b["queued"])))
            for level in PRIORITY_LEVELS:
                prio.addAction(
                    _priority_display(level),
                    lambda l=level: self._bulk_set_priority(b["queued"], l),
                )
        if b["active"]:
            menu.addAction(
                tr("Pause {n} running", "QueueWidget").format(n=len(b["active"])),
                lambda: [self.manager.pause_item(i) for i in b["active"]],
            )
        if b["paused"]:
            menu.addAction(
                tr("Resume {n} paused", "QueueWidget").format(n=len(b["paused"])),
                lambda: [self.manager.resume_item(i) for i in b["paused"]],
            )
        if b["failed"] or b["canceled"]:
            redo = b["failed"] + b["canceled"]
            menu.addAction(
                tr("Retry {n} failed/canceled", "QueueWidget").format(n=len(redo)),
                lambda: self._bulk_retry(redo),
            )
        if b["queued"] or b["active"] or b["paused"]:
            cancelable = b["queued"] + b["active"] + b["paused"]
            menu.addAction(
                tr("Cancel {n}", "QueueWidget").format(n=len(cancelable)),
                lambda: self._cancel_with_undo(cancelable),
            )
        menu.addSeparator()
        menu.addAction(
            tr("Copy {n} URLs", "QueueWidget").format(n=len(ids)),
            lambda: self._copy_to_clipboard(
                "\n".join(
                    (self.manager.get_item(i) or {}).get("url", "")
                    for i in ids
                    if (self.manager.get_item(i) or {}).get("url")
                )
            ),
        )
        menu.addAction(
            tr("Remove {n}", "QueueWidget").format(n=len(ids)),
            lambda: self._remove_items_with_undo(ids, tr("Removed", "QueueWidget")),
        )
        menu.exec(global_pos)

    def _bulk_set_priority(self, ids: list[str], level: str) -> None:
        for item_id in ids:
            self.manager.set_item_priority(item_id, level)

    def _bulk_retry(self, ids: list[str]) -> None:
        for item_id in list(ids):
            self.manager.retry_item(item_id)

    def _show_item_menu(self, item_id: str, global_pos: QPoint) -> None:
        item = self.manager.get_item(item_id)
        if item is None:
            return
        self._set_selected_item(item_id)

        menu = QMenu(self)
        status = item["status"]
        if status not in self.manager.EDITABLE_STATUSES_EXCLUDED:
            menu.addAction(tr("Properties...", "QueueWidget"), lambda: self._edit_properties(item_id))
            menu.addSeparator()
        if status == "Queued":
            menu.addAction(
                tr("Remove from Queue", "QueueWidget"),
                lambda: self._remove_items_with_undo([item_id], tr("Removed", "QueueWidget")),
            )
            menu.addSeparator()
            menu.addAction(tr("Move Up", "QueueWidget"), lambda: self.manager.move_item(item_id, "up"))
            menu.addAction(tr("Move Down", "QueueWidget"), lambda: self.manager.move_item(item_id, "down"))
            menu.addAction(tr("Move to Top", "QueueWidget"), lambda: self.manager.move_item(item_id, "top"))
            menu.addAction(tr("Move to Bottom", "QueueWidget"), lambda: self.manager.move_item(item_id, "bottom"))
            menu.addSeparator()
            priority_menu = menu.addMenu(tr("Priority", "QueueWidget"))
            current = item.get("priority", "Normal")
            for level in PRIORITY_LEVELS:
                label = f"\u2713 {_priority_display(level)}" if level == current else _priority_display(level)
                priority_menu.addAction(label, lambda l=level: self.manager.set_item_priority(item_id, l))
            self._add_queue_menu(menu, item_id, item)
        elif status in ("Downloading", "Verifying"):
            menu.addAction(tr("Pause", "QueueWidget"), lambda: self.manager.pause_item(item_id))
            menu.addAction(tr("Cancel Download", "QueueWidget"), lambda: self.manager.cancel_item(item_id))
        elif status == "Paused":
            menu.addAction(tr("Restart", "QueueWidget"), lambda: self._restart_item(item_id))
            menu.addAction(tr("Resume", "QueueWidget"), lambda: self.manager.resume_item(item_id))
            # M9: cancel a paused item. Previously only Remove existed,
            # which popped the item without going through the cancel
            # path - functionally the same for a Paused item, but
            # inconsistent with the Downloading/Verifying rows above
            # and with what "Cancel" means in the rest of the UI.
            menu.addAction(tr("Cancel", "QueueWidget"), lambda: self._cancel_with_undo([item_id]))
            menu.addAction(tr("Remove", "QueueWidget"), lambda: self.manager.remove_item(item_id))
        elif status in ("Failed", "Canceled"):
            if status == "Failed":
                fixes = fix_actions_for(categorize_error(item.get("error") or "")["category"])
                for action_id, label in fixes:
                    menu.addAction(
                        tr(label, "QueueWidget"),
                        lambda a=action_id: self.fix_action_requested.emit(a, item_id),
                    )
                if fixes:
                    menu.addSeparator()
            menu.addAction(tr("Restart", "QueueWidget"), lambda: self._restart_item(item_id))
            menu.addAction(tr("Retry", "QueueWidget"), lambda: self.manager.retry_item(item_id))
            self._add_retry_with_menu(menu, item_id, item)
            # Item 14: even a failed item has a URL worth copying -
            # whether to open it in a browser, share it, or paste it
            # somewhere else to retry manually. Previously only Done
            # items exposed Copy URL, which was inconsistent (history
            # cards expose it on every entry regardless of status).
            if item.get("url"):
                menu.addAction(
                    tr("Copy URL", "QueueWidget"),
                    lambda u=item["url"]: self._copy_to_clipboard(u),
                )
            # M9: a Failed row with an auto-retry timer armed offers
            # "Cancel Retry" - picking it kills the timer and removes
            # the row, so the pending auto-retry can't resurrect it.
            if self.manager.has_pending_retry(item_id):
                menu.addAction(
                    tr("Cancel Retry", "QueueWidget"),
                    lambda: self.manager.cancel_item(item_id),
                )
            menu.addAction(tr("Show Error Details", "QueueWidget"), lambda: self._show_error_details(item_id))
            # Explicit partial-cleanup action: a cancelled or failed
            # download leaves .part / .ytdl / .aria2 files behind so a
            # later Retry can resume. When the user is done with the
            # row entirely, they should have a one-click way to reclaim
            # that space without opening the folder and hunting for
            # matching filenames.
            menu.addAction(
                tr("Clean Up Partial Files", "QueueWidget"),
                lambda: self._cleanup_partials(item_id),
            )
            menu.addAction(tr("Remove", "QueueWidget"), lambda: self.manager.remove_item(item_id))
        elif status == "Done":
            menu.addAction(tr("Restart", "QueueWidget"), lambda: self._restart_item(item_id))
            if item.get("file_path") and os.path.isfile(item.get("file_path", "")):
                # Same wording as the finished-download notification: Open file / Show in folder.
                menu.addAction(tr("Open file", "QueueWidget"), lambda: open_file(item["file_path"]))
                menu.addAction(tr("Delete File", "QueueWidget"), lambda: self._delete_item_file(item_id))
            if item.get("file_path") and os.path.isfile(item.get("file_path", "")):
                menu.addAction(tr("Show in folder", "QueueWidget"), lambda: reveal_file(item["file_path"]))
            elif item.get("folder"):
                menu.addAction(tr("Show in folder", "QueueWidget"), lambda: open_folder(item["folder"]))
            if item.get("file_path"):
                menu.addAction(tr("Copy File Path", "QueueWidget"), lambda: self._copy_to_clipboard(item["file_path"]))
            if item.get("url"):
                menu.addAction(tr("Copy URL", "QueueWidget"), lambda: self._copy_to_clipboard(item["url"]))
            menu.addSeparator()
            menu.addAction(tr("Remove", "QueueWidget"), lambda: self.manager.remove_item(item_id))

        menu.addSeparator()
        menu.addAction(tr("Activity and status...", "QueueWidget"), lambda: self._show_activity(item_id))
        menu.exec(global_pos)

    def _show_activity(self, item_id: str) -> None:
        from ui.dialogs.activity_dialog import ActivityDialog

        ActivityDialog(self.manager.explain(item_id), self.manager.activity_for(item_id), self).exec()

    def _show_group_menu(self, group_id: str, global_pos: QPoint) -> None:
        group = self.manager.get_group(group_id)
        if not group:
            return
        child_ids = [c for c in group["child_ids"] if c in self.manager.queue_items]
        if not child_ids:
            return

        menu = QMenu(self)
        any_active = any(
            self.manager.queue_items[c]["status"] in ("Queued", "Downloading", "Verifying", "Paused") for c in child_ids
        )
        any_finished = any(self.manager.queue_items[c]["status"] in ("Done", "Failed", "Canceled") for c in child_ids)
        all_finished = all(self.manager.queue_items[c]["status"] in ("Done", "Failed", "Canceled") for c in child_ids)

        if any_active:
            menu.addAction(tr("Cancel All Remaining", "QueueWidget"), lambda: self.manager.cancel_group(group_id))
        if any_finished:
            menu.addAction(
                tr("Remove Finished from This Playlist", "QueueWidget"),
                lambda: self.manager.clear_group_finished(group_id),
            )
        if all_finished:
            menu.addAction(tr("Remove Playlist Group", "QueueWidget"), lambda: self.manager.remove_group(group_id))

        menu.exec(global_pos)

    def _edit_properties(self, item_id: str) -> None:
        """Address, referer, speed limit, connections and login for one download; saving restarts it."""
        from core.net import logins as login_store
        from ui.dialogs.logins import DownloadPropertiesDialog

        item = self.manager.get_item(item_id)
        if item is None:
            return
        dialog = DownloadPropertiesDialog(item, self)
        try:
            if not dialog.exec():
                return
            values = dialog.values()
            if values["login"] and values["login"][0]:
                try:
                    login_store.set_login(*values["login"])
                except OSError as error:
                    QMessageBox.warning(
                        self,
                        tr("Download properties", "QueueWidget"),
                        tr("The login could not be saved: {error}", "QueueWidget").format(error=error),
                    )
                    return
            new_id = self.manager.edit_item(item_id, values["url"] or None, values["overrides"])
            if new_id is None:
                QMessageBox.information(
                    self,
                    tr("Download properties", "QueueWidget"),
                    tr(
                        "This download is running or finished, so it can't be changed now. Pause or cancel it first.",
                        "QueueWidget",
                    ),
                )
        finally:
            dialog.deleteLater()

    def _restart_item(self, item_id: str) -> None:
        item = self.manager.get_item(item_id)
        if not item:
            return
        if item["status"] == "Done" and item.get("file_path") and os.path.isfile(item["file_path"]):
            reply = QMessageBox.question(
                self,
                tr("Restart download", "QueueWidget"),
                tr("Restarting will replace the existing downloaded file. Continue?", "QueueWidget"),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes or not self.manager.delete_downloaded_file(item_id):
                return
        self.manager.restart_item(item_id)

    def _cleanup_partials(self, item_id: str) -> None:
        """Ask the manager to sweep this item's leftover partial files.

        Delegates to QueueManager._clear_partial_download_files, which
        already resolves against the item's known file_path / outtmpl
        anchor, filters to partial suffixes, refuses wildcard-only
        patterns, and refuses anything outside the item's own folder.
        """
        item = self.manager.get_item(item_id)
        if not item:
            return
        if not _confirm_plain(
            self,
            tr("Clean Up Partial Files", "QueueWidget"),
            tr(
                "Delete leftover partial files for '{title}'? "
                "Any in-progress data from a previous attempt will be "
                "lost, so a future re-download will start from scratch.",
                "QueueWidget",
            ).format(title=item["title"]),
        ):
            return
        self.manager.cleanup_partial_files(item_id)
        self.manager.log.emit(f"Cleaned up partial files for {item['title']!r}")

    def _delete_item_file(self, item_id: str) -> None:
        item = self.manager.get_item(item_id)
        if not item or not item.get("file_path"):
            return
        if _confirm_plain(
            self,
            tr("Delete downloaded file", "QueueWidget"),
            tr("Permanently delete '{title}' from disk?", "QueueWidget").format(title=item["title"]),
        ):
            self.manager.delete_downloaded_file(item_id)

    def _copy_to_clipboard(self, text: str) -> None:
        QApplication.clipboard().setText(text)
        self.manager.log.emit(f"Copied to clipboard: {text[:60]}...")

    def _add_retry_with_menu(self, menu, item_id: str, item: QueueItem) -> None:
        """ "Retry with..." submenu: the same download with one thing changed."""
        options = item.get("options") or {}
        sub = menu.addMenu(tr("Retry with...", "QueueWidget"))
        sub.addAction(
            tr("Best available quality", "QueueWidget"),
            lambda: self._retry_with(item_id, "best_quality"),
        )
        sub.addAction(
            tr("Audio only", "QueueWidget"),
            lambda: self._retry_with(item_id, "audio_only"),
        )
        sub.addAction(tr("A new link...", "QueueWidget"), lambda: self._retry_with_new_link(item_id, item))
        if options.get("proxy"):
            sub.addAction(
                tr("No proxy", "QueueWidget"),
                lambda: self._retry_with(item_id, "no_proxy"),
            )
        try:
            from core.base import load_cookie_profiles

            profiles = load_cookie_profiles()
        except Exception:  # noqa: BLE001
            profiles = []
        if profiles:
            cookie_menu = sub.addMenu(tr("Cookie profile", "QueueWidget"))
            for profile in profiles:
                cookie_menu.addAction(
                    str(profile.get("name") or tr("Unnamed", "QueueWidget")),
                    lambda p=profile: self._retry_with(item_id, "cookies", p),
                )

    def _retry_with_new_link(self, item_id: str, item: QueueItem) -> None:
        """For a link that expired (signed download URLs do): paste the fresh one and the download starts again with
        the same settings and folder."""
        from PySide6.QtWidgets import QInputDialog

        from core.utils import validate_url

        text, accepted = QInputDialog.getText(
            self,
            tr("A new link", "QueueWidget"),
            tr("Paste the new link for this download:", "QueueWidget"),
            text=str(item.get("url") or ""),
        )
        url = text.strip()
        if not accepted or not url:
            return
        ok, message = validate_url(url)
        if not ok:
            QMessageBox.warning(self, tr("A new link", "QueueWidget"), message)
            return
        self.manager.retry_item(item_id, new_url=url)

    def _retry_with(self, item_id: str, kind: str, cookie_profile: dict | None = None):
        item = self.manager.get_item(item_id)
        if not item:
            return None
        overrides = retry_overrides(kind, item.get("options"), cookie_profile)
        if overrides is None:
            return None
        return self.manager.retry_item(item_id, option_overrides=overrides)

    def _show_error_details(self, item_id: str) -> None:
        item = self.manager.get_item(item_id)
        if not item:
            return
        error_msg = item.get("error") or "Unknown error"
        error_info = categorize_error(error_msg)
        title, suggestion = translated_error_text(error_info)
        box = QMessageBox(self)
        box.setWindowTitle(tr("Error Details", "QueueWidget"))
        box.setTextFormat(Qt.PlainText)
        box.setText(f"{error_info['icon']} {title}\n\n{suggestion}")
        box.setDetailedText(f"{error_msg}\n\nURL: {item.get('url', 'Unknown')}")
        fix_buttons = {}
        for action_id, label in fix_actions_for(error_info["category"]):
            fix_buttons[box.addButton(tr(label, "QueueWidget"), QMessageBox.ActionRole)] = action_id
        box.addButton(QMessageBox.Close)
        box.exec()
        action_id = fix_buttons.get(box.clickedButton())
        if action_id:
            self.fix_action_requested.emit(action_id, item_id)
