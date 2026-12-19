"""QueueActionsMixin: part of QueueWidget (see lists_queue_widget.py).

Split out of lists_queue_widget.py so no single file holds the whole window."""

import math

from PySide6.QtCore import QPoint, QSize, Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QProgressBar,
    QTreeWidgetItem,
)

from core.base import (
    tr,
)
from core.downloads.bandwidth_profiles import profile_values
from core.downloads.queue_item import QueueItem
from core.utils import (
    format_bytes_progress,
    format_duration,
    format_eta,
    format_size,
    format_speed,
    open_folder,
)
from ui.queue_view.lists_queue_cards import (
    QueueGroupHeader,
    QueueItemCard,
    _group_status_display,
    _priority_display,
    _safe_pct,
    _status_display,
)
from ui.toolkit import kit as theme


class QueueActionsMixin:
    """One slice of QueueWidget's methods; QueueWidget inherits them all."""

    # ------------------------------------------------------------------
    # Card positioning
    # ------------------------------------------------------------------

    def _reposition_cards(self) -> None:
        """Insert cards and group headers into `_cards_layout` in the
        manager's canonical display order.

        The display order is built as: non-queued items (Downloading,
        Verifying, Paused, Done, Failed, Canceled) keep their original
        insertion-order slots; queued items fill the queued slots in
        ``manager.get_pending_order()`` order. This mirrors what
        ``_on_queue_reordered`` does for the tree view, and is what
        makes the "Move Up / Down / Top / Bottom" menu actions visible
        on the cards view.

        Before this fix the method iterated ``queue_items`` (dict
        insertion order) for the whole list, so ``pending_ids`` - which
        is the only thing ``move_item`` mutates - was ignored entirely.
        The tree re-laid out correctly; the cards did not.

        ``insertWidget`` at a given index *moves* a widget that's
        already in the layout, so this both adds new widgets and
        reorders existing ones in a single pass.
        """
        pending_order = list(self.manager.get_pending_order())

        # First pass: build an ordered list of item_ids. Walk the
        # queue_items insertion order; each slot occupied by a
        # currently-Queued item is refilled with the next id from
        # pending_order, and non-queued slots are emitted as-is. The
        # "shape" of the queue - where the queued rows sit relative to
        # Downloading / Done rows - is preserved; only the queued rows
        # themselves are permuted, which is exactly what Move Up/Down
        # should do.
        display_ids: list = []
        pending_iter = iter(pending_order)
        placed: set = set()

        for item_id, item in self.manager.queue_items.items():
            if item.get("status") == "Queued":
                next_id = next(pending_iter, None)
                if next_id is None:
                    # More queued slots than pending ids (transient
                    # during a status change). Skip this slot rather
                    # than dropping a real item into the wrong place.
                    continue
                if next_id in self.manager.queue_items:
                    display_ids.append(next_id)
                    placed.add(next_id)
                continue
            display_ids.append(item_id)
            placed.add(item_id)

        # Defensive: any pending ids we didn't place (e.g. a queued
        # item was added between the pending_order snapshot and this
        # loop) go at the end, in pending order, so nothing can be
        # orphaned in the layout.
        for item_id in pending_order:
            if item_id not in placed and item_id in self.manager.queue_items:
                display_ids.append(item_id)
                placed.add(item_id)

        # Defensive: any queue_items entries still not placed (should
        # be unreachable) go at the end too - a card that isn't in the
        # layout at all would visually vanish.
        for item_id in self.manager.queue_items:
            if item_id not in placed:
                display_ids.append(item_id)

        # Second pass: translate ids to widgets, emitting a group
        # header the first time each group_id is seen.
        seen_groups: set = set()
        ordered_widgets: list = []
        for item_id in display_ids:
            item = self.manager.queue_items.get(item_id)
            if item is None:
                continue
            gid = item.get("group_id")
            if gid and gid not in seen_groups:
                header = self._group_headers.get(gid)
                if header is not None:
                    ordered_widgets.append(header)
                seen_groups.add(gid)
            card = self._cards.get(item_id)
            if card is not None:
                ordered_widgets.append(card)

        for i, widget in enumerate(ordered_widgets):
            current = self._cards_layout.itemAt(i)
            if current is not None and current.widget() is widget:
                continue  # already in place: re-inserting a thousand cards per add made adding quadratic
            self._cards_layout.insertWidget(i, widget)

    # ------------------------------------------------------------------
    # Thumbnail plumbing
    # ------------------------------------------------------------------

    def apply_thumbnail(self, url: str, pixmap: QPixmap) -> None:
        """Push a newly-fetched thumbnail to every queue card for `url`.
        Called by main.py when the Download page's thumbnail fetch
        completes, so a card whose item was queued before the fetch
        finished still gets the image."""
        for item_id, item in self.manager.queue_items.items():
            if item.get("url") == url:
                card = self._cards.get(item_id)
                if card is not None and not card.has_thumbnail:
                    card.set_thumbnail(pixmap)

    def _apply_thumbnail_to_card(self, item_id: str) -> None:
        card = self._cards.get(item_id)
        item = self.manager.get_item(item_id)
        if (
            card is not None
            and item is not None
            and not card.has_thumbnail
            and (item.get("options") or {}).get("_job_kind") == "direct"
        ):
            # A plain file never has a thumbnail: give it its type icon instead of a grey box.
            from core.utils import link_file_kind

            card.set_kind_icon(link_file_kind(item.get("url", "")))
            return
        if card is None or item is None or self.thumbnail_provider is None:
            return
        if card.has_thumbnail:
            return
        url = item.get("url", "")
        if not url:
            return
        pm = self.thumbnail_provider(url)
        if pm is not None and not pm.isNull():
            card.set_thumbnail(pm)

    # ------------------------------------------------------------------
    # Worker signal handlers -> both views
    # ------------------------------------------------------------------

    def _status_tag_color(self, tag: str) -> QColor:
        name = "dark" if self._dark_mode_getter() else "light"
        colors = theme.status_colors(name)
        return QColor(colors.get(tag, colors["queued"]))

    def _status_row_values(self, item: QueueItem) -> tuple:
        status_text = _status_display(item)
        site = item.get("website") or "Unknown site"
        status = item.get("status", "")
        # Size column: the "file size / how much downloaded" info the
        # tree used to omit entirely. Ordering matches _item_detail_text
        # so the two surfaces read the same way:
        #   Done       -> file_size_bytes
        #   else       -> downloaded_bytes / total_bytes (falling back
        #                 to final_* / file_size_bytes after the
        #                 attempt ends, e.g. during Verifying)
        #   nothing    -> em dash
        if status == "Done":
            size_text = format_size(item["file_size_bytes"]) if item.get("file_size_bytes") else "\u2014"
        else:
            downloaded = item.get("downloaded_bytes") or item.get("final_downloaded_bytes")
            total = item.get("total_bytes") or item.get("file_size_bytes")
            size_text = format_bytes_progress(downloaded, total) or "\u2014"
            # B2: a queued item has no bytes yet, so the progress
            # formatter returns the "—" placeholder. Surface the
            # enqueue-time estimate instead, tagged so the user knows
            # it's not a measurement.
            if size_text == "\u2014" and status in ("Queued", "Paused") and item.get("estimated_size_bytes"):
                size_text = format_size(item["estimated_size_bytes"]) + " (est.)"
        return (
            f"{item['title']}\n{site}",
            status_text,
            _priority_display(item.get("priority", "Normal")),
            "",  # Progress column - replaced by the bar widget below
            size_text,  # NEW: Size column
            format_speed(item.get("speed")),
            format_eta(item.get("eta")),
        )

    def _status_tag(self, status: str) -> str:
        return {
            "Queued": "queued",
            "Downloading": "downloading",
            "Verifying": "downloading",
            "Done": "done",
            "Failed": "failed",
            "Canceled": "canceled",
            "Paused": "paused",
        }.get(status, "queued")

    def _update_row_progress(self, key: str, row: QTreeWidgetItem, item: QueueItem) -> None:
        bar = self._progress_bars.get(key)
        if bar is None:
            bar = QProgressBar()
            bar.setRange(0, 100)
            # M25.1: theme.py's QProgressBar rule sets max-height:8px and
            # color:transparent, so even with setTextVisible(True) the
            # percentage text was clipped out of the 8px box and drawn
            # in transparent ink — the tree progress column looked empty.
            # Every other bar in the app (queue card, group header,
            # overall, detail) already passes setTextVisible(False).
            # The setFormat() calls below remain as no-ops so this stays
            # a one-line change if a future theme wants text back.
            bar.setTextVisible(False)
            bar.setFixedHeight(18)
            self._progress_bars[key] = bar
            self.tree.setItemWidget(row, 3, bar)
        percentage = int(_safe_pct(item.get("percentage")))
        fragment_count = item.get("fragment_count")
        fragment_index = item.get("fragment_index") or 0
        fragment_text = ""
        if isinstance(fragment_count, int) and fragment_count > 0:
            fragment_text = f" \u2022 {fragment_index}/{fragment_count}"
        bar.setValue(percentage)
        if item["status"] == "Verifying":
            bar.setFormat(tr("Verifying file...", "QueueWidget"))
        elif item["status"] in ("Queued", "Paused") and percentage == 0:
            label = tr("Waiting", "QueueWidget") if item["status"] == "Queued" else tr("Paused", "QueueWidget")
            bar.setFormat(label + fragment_text)
        else:
            bar.setFormat(f"{percentage}%{fragment_text}")

    def _on_item_added(self, item_id: str) -> None:
        item = self.manager.get_item(item_id)
        if item is None:
            return

        # -- Tree row (table view) ----------------------------------------
        parent_row = self._tree_items.get(item["group_id"]) if item.get("group_id") else None
        row = QTreeWidgetItem()
        if parent_row is not None:
            parent_row.addChild(row)
            parent_row.setExpanded(True)
        else:
            self.tree.addTopLevelItem(row)
        for col, value in enumerate(self._status_row_values(item)):
            row.setText(col, str(value))
        row.setSizeHint(0, QSize(0, 44))
        row.setToolTip(0, item.get("url", ""))
        row.setForeground(1, self._status_tag_color(self._status_tag(item["status"])))
        self._update_row_progress(item_id, row, item)
        self._tree_items[item_id] = row

        # -- Card (cards view) --------------------------------------------
        card = QueueItemCard(item_id)
        card.clicked.connect(self._on_card_clicked)
        card.double_clicked.connect(self._on_card_double_clicked)
        card.primary_action.connect(self._on_card_primary_action)
        card.menu_requested.connect(self._on_card_menu_requested)
        self._cards[item_id] = card
        card.update_from_item(item)
        self._apply_thumbnail_to_card(item_id)

        self._reposition_cards()
        self._apply_filter_to_row(item_id)
        self._apply_filter_to_card(item_id)

    def _on_item_changed(self, item_id: str) -> None:
        item = self.manager.get_item(item_id)
        row = self._tree_items.get(item_id)
        if item is None or row is None:
            return
        for col, value in enumerate(self._status_row_values(item)):
            row.setText(col, str(value))
        row.setForeground(1, self._status_tag_color(self._status_tag(item["status"])))
        row.setToolTip(0, item.get("url", ""))
        self._update_row_progress(item_id, row, item)

        card = self._cards.get(item_id)
        if card is not None:
            card.update_from_item(item)
            self._apply_thumbnail_to_card(item_id)

        if self._selected_item_id == item_id:
            self._refresh_detail(item_id)

    def _on_item_removed(self, item_id: str) -> None:
        row = self._tree_items.pop(item_id, None)
        self._progress_bars.pop(item_id, None)
        if row is not None:
            parent = row.parent()
            if parent is not None:
                parent.removeChild(row)
            else:
                idx = self.tree.indexOfTopLevelItem(row)
                if idx != -1:
                    self.tree.takeTopLevelItem(idx)

        card = self._cards.pop(item_id, None)
        if card is not None:
            self._cards_layout.removeWidget(card)
            card.deleteLater()

        if self._selected_item_id == item_id:
            self._set_selected_item(None)

    def _on_group_added(self, group_id: str) -> None:
        group = self.manager.get_group(group_id)
        if group is None:
            return

        row = QTreeWidgetItem()
        row.setText(0, group["title"])
        # M25.4: derive the status from the summary rather than
        # hard-coding "Queued". For the very first item in a new group
        # this looks identical (it really is Queued at emit time), but
        # a batch restore enqueues every member with auto_start=False
        # and only kicks the scheduler at the end — so if any member
        # was already "Downloading" when restore ran, its group would
        # show "Queued" until the next group_changed fired. Cheap and
        # correct either way.
        initial_summary = self.manager.group_summary(group_id)
        row.setText(
            1,
            _group_status_display(initial_summary) if initial_summary else tr("Queued", "QueueWidget"),
        )
        self.tree.addTopLevelItem(row)
        row.setExpanded(True)
        self._tree_items[group_id] = row

        header = QueueGroupHeader(group_id)
        header.menu_requested.connect(self._on_group_menu_requested)
        self._group_headers[group_id] = header
        self._reposition_cards()

    def _on_group_changed(self, group_id: str) -> None:
        summary = self.manager.group_summary(group_id)
        row = self._tree_items.get(group_id)
        if summary is None:
            return
        if row is not None:
            extra = tr(", {failed} failed", "QueueWidget").format(failed=summary["failed"]) if summary["failed"] else ""
            eta_note = f" \u00b7 ~{format_eta(summary['max_eta'])} left" if summary["max_eta"] else ""
            row.setText(
                0,
                tr("{title}  ({done}/{total} done{extra}{eta})", "QueueWidget").format(
                    title=summary["title"],
                    done=summary["done"],
                    total=summary["total"],
                    extra=extra,
                    eta=eta_note,
                ),
            )
            row.setText(1, _group_status_display(summary))
            row.setText(3, f"{_safe_pct(summary['pct']):.0f}%")
            row.setForeground(1, self._status_tag_color(summary["tag"]))

        header = self._group_headers.get(group_id)
        if header is not None:
            header.update_from_summary(summary)

        if self._selected_item_id == group_id:
            self._refresh_detail(group_id)

    def _on_group_removed(self, group_id: str) -> None:
        row = self._tree_items.pop(group_id, None)
        if row is not None:
            idx = self.tree.indexOfTopLevelItem(row)
            if idx != -1:
                self.tree.takeTopLevelItem(idx)

        header = self._group_headers.pop(group_id, None)
        if header is not None:
            self._cards_layout.removeWidget(header)
            header.deleteLater()

    def _on_queue_reordered(self) -> None:
        """Re-lay-out only the rows/cards whose status is Queued to match
        manager.get_pending_order(); Downloading/Done/etc. keep their
        positions."""
        order = self.manager.get_pending_order()
        # Tree view: same logic as before.
        for item_id in order:
            row = self._tree_items.get(item_id)
            if row is None:
                continue
            parent = row.parent()
            container = parent if parent is not None else self.tree.invisibleRootItem()
            container.removeChild(row)
        for item_id in order:
            item = self.manager.get_item(item_id)
            row = self._tree_items.get(item_id)
            if item is None or row is None:
                continue
            parent_id = item.get("group_id")
            parent_row = self._tree_items.get(parent_id) if parent_id else None
            if parent_row is not None:
                parent_row.addChild(row)
            else:
                self.tree.addTopLevelItem(row)
        # Cards view: full re-layout is cheap at queue sizes.
        self._reposition_cards()

    def _drop_card(self, item_id: str, pos: QPoint) -> None:
        """A queued card was dropped at ``pos`` (cards-host coordinates): put it before the waiting card under
        the pointer, or after the last waiting card when dropped below them."""
        waiting = set(self.manager.get_pending_order())
        target = None
        for other_id in self.manager.get_pending_order():
            card = self._cards.get(other_id)
            if card is None or other_id == item_id or not card.isVisible():
                continue
            if pos.y() < card.geometry().center().y():
                target = other_id
                break
        if item_id in waiting:
            self.manager.move_item_before(item_id, target)

    def _apply_preset(self, index: int) -> None:
        name = self.preset_combo.itemData(index)
        values = profile_values(name) if name else None
        if values:
            parallel, limit = values
            self.concurrency_spin.setValue(parallel)
            self.speed_limit_combo.setCurrentText(limit)
        self.preset_combo.setCurrentIndex(0)

    def _toggle_total_graph(self, on: bool) -> None:
        self.total_graph.setVisible(bool(on))
        if on:
            self.total_graph.set_data(self.manager.sample_total_speed())

    def _tick_total_speed(self) -> None:
        history = self.manager.sample_total_speed()
        if self.speed_btn.isChecked():
            self.total_graph.set_data(history)

    def _refresh_summary(self) -> None:
        counts = self.manager.summary_counts()
        total = sum(counts.values())
        if total == 0:
            text = tr("Nothing queued yet", "QueueWidget")
        else:
            text = tr(
                "Active: {active}   |   Queued: {queued}   |   "
                "Paused: {paused}   |   Done: {done}   |   "
                "Failed/Canceled: {failed}",
                "QueueWidget",
            ).format(
                active=counts["active"],
                queued=counts["queued"],
                paused=counts["paused"],
                done=counts["done"],
                failed=counts["failed"],
            )
        # #27: colour-blind-safe glyph prefix on the queue summary.
        # Same glyphs as the queue card status chips and the status
        # bar, so the paused / active / idle states read consistently
        # without relying on the label wording alone.
        if self.manager.queue_paused:
            text = tr("\u23f8 Queue paused \u2014 {summary}", "QueueWidget").format(summary=text)
        self.summary_label.setText(text)

    def _refresh_overall_progress(self) -> None:
        p = self.manager.overall_progress()
        if p["total"] == 0:
            self.overall_progress_label.setText("")
            self.overall_progress_bar.setValue(0)
            return
        text = tr("Overall: {done}/{total} done", "QueueWidget").format(done=p["done"], total=p["total"])
        if p["downloading"]:
            text += tr(" \u2022 {active} active", "QueueWidget").format(active=p["downloading"])

        # B2: remaining bytes across Downloading / Verifying / Paused
        # / Queued items. When total_bytes is known (an active or
        # paused item), use the real figure. When it isn't (a queued
        # item that's never started), fall back to the enqueue-time
        # estimate threaded through DownloadJob.estimated_size_bytes.
        # Before this, queued items contributed nothing, so a
        # 20-item queue showed "1 GB left" (the one active item)
        # instead of the 20 GB the user was actually waiting for.
        def _remaining_bytes(item: QueueItem) -> int:
            status = item.get("status")
            if status not in ("Downloading", "Verifying", "Paused", "Queued"):
                return 0
            downloaded = item.get("downloaded_bytes") or 0
            total = item.get("total_bytes") or 0
            if total:
                return max(0, total - downloaded)
            estimate = item.get("estimated_size_bytes") or 0
            if estimate:
                return max(0, estimate - downloaded)
            return 0

        remaining_bytes = sum(_remaining_bytes(item) for item in self.manager.queue_items.values())
        if remaining_bytes > 0:
            text += tr(" \u2022 {size} left", "QueueWidget").format(
                size=format_size(remaining_bytes),
            )
        total_eta = self.manager.queue_total_eta()
        if total_eta is not None:
            text += tr(" \u2022 Queue ETA ~{eta}", "QueueWidget").format(eta=format_eta(total_eta))
        elif p["queued"] or p["downloading"]:
            text += tr(" \u2022 Queue ETA estimating", "QueueWidget")
        self.overall_progress_label.setText(text)
        self.overall_progress_bar.setValue(int(_safe_pct(p["pct"])))

    # ------------------------------------------------------------------
    # Selection
    # ------------------------------------------------------------------

    def _set_selected_item(self, item_id: str | None) -> None:
        self._selected_item_id = item_id
        for iid, card in self._cards.items():
            card.set_selected(iid == item_id)
        if item_id is None:
            self.tree.clearSelection()
            self._show_detail(False)
            return
        row = self._tree_items.get(item_id)
        if row is not None and self.tree.currentItem() is not row:
            self.tree.blockSignals(True)
            self.tree.setCurrentItem(row)
            self.tree.blockSignals(False)
        self._refresh_detail(item_id)

    def _on_card_clicked(self, item_id: str) -> None:
        # A second click on the selected card clears the selection.
        self._set_selected_item(None if item_id == self._selected_item_id else item_id)

    def _on_card_double_clicked(self, item_id: str) -> None:
        item = self.manager.get_item(item_id)
        if item and item["status"] == "Done" and item.get("folder"):
            open_folder(item["folder"])

    def _on_double_click(self, item, _col: int) -> None:
        """Tree-view double-click handler: opens the containing folder
        for a Done item. The cards view uses _on_card_double_clicked
        for the same purpose - kept as two methods because the tree
        signal passes a QTreeWidgetItem and a column index, while the
        card signal passes the item_id string."""
        key = self._row_key_for(item)
        if key is None:
            return
        entry = self.manager.get_item(key)
        if entry and entry["status"] == "Done" and entry.get("folder"):
            open_folder(entry["folder"])

    def _on_card_primary_action(self, item_id: str, action: str) -> None:
        self._dispatch_item_action(item_id, action)

    def _on_card_menu_requested(self, item_id: str, global_pos: QPoint) -> None:
        item = self.manager.get_item(item_id)
        if item is None:
            return
        self._show_item_menu(item_id, global_pos)

    def _on_group_menu_requested(self, group_id: str, global_pos: QPoint) -> None:
        self._show_group_menu(group_id, global_pos)

    def _dispatch_item_action(self, item_id: str, action: str) -> None:
        if action == "pause":
            self.manager.pause_item(item_id)
        elif action == "resume":
            self.manager.resume_item(item_id)
        elif action == "retry":
            self.manager.retry_item(item_id)
        elif action == "remove":
            self._remove_items_with_undo([item_id], tr("Removed", "QueueWidget"))

    def _on_tree_selection_changed(self) -> None:
        current = self.tree.currentItem()
        if current is None:
            return
        key = self._row_key_for(current)
        if key is not None:
            self._selected_item_id = key
            for iid, card in self._cards.items():
                card.set_selected(iid == key)
            self._refresh_detail(key)

    def _selected_item_ids(self) -> list[str]:
        # Cards view has single selection; if the tree is focused, use its
        # multi-selection so Delete and bulk actions keep working.
        if self._view_mode == self.VIEW_CARDS and self._selected_item_id:
            return [self._selected_item_id]
        ids = []
        for row in self.tree.selectedItems():
            key = self._row_key_for(row)
            if key is not None and key in self.manager.queue_items:
                ids.append(key)
        return ids

    def _row_key_for(self, row: QTreeWidgetItem) -> str | None:
        for key, r in self._tree_items.items():
            if r is row:
                return key
        return None

    def _update_selection_actions(self, key: str) -> None:
        # Detail-panel buttons are gone in Phase 4 - actions live on the
        # card now. Kept as a no-op hook for any future per-selection
        # control that isn't on the card itself.
        pass

    def _show_detail(self, visible: bool) -> None:
        """The details pane follows the selection, but only while the user has switched it on."""
        self.detail_container.setVisible(bool(visible) and self.details_btn.isChecked())

    def _toggle_details(self, on: bool) -> None:
        self._show_detail(bool(on) and bool(self._selected_item_id))
        if on and self._selected_item_id:
            self._refresh_detail(self._selected_item_id)

    def _place_details_pane(self) -> None:
        """Beside the list on a wide window, under it on a narrow one."""
        wide = self.width() >= 1000
        want = Qt.Horizontal if wide else Qt.Vertical
        if self.detail_split.orientation() != want:
            self.detail_split.setOrientation(want)
            if wide:
                self.detail_split.setSizes([max(300, self.width() - 360), 340])

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_details_pane()

    def _refresh_detail(self, key: str) -> None:
        if not key:
            self._show_detail(False)
            return
        if self.manager.get_group(key) is not None:
            summary = self.manager.group_summary(key)
            if summary:
                self.speed_graph.setVisible(False)
                self.segment_map.setVisible(False)
                self.detail_progress.setValue(int(_safe_pct(summary["pct"])))
                self.detail_label.setText(
                    tr("{title} - {done}/{total} videos done", "QueueWidget").format(
                        title=summary["title"],
                        done=summary["done"],
                        total=summary["total"],
                    )
                )
                self._show_detail(True)
            return
        item = self.manager.get_item(key)
        if not item:
            self._show_detail(False)
            return
        self.detail_progress.setValue(int(_safe_pct(item.get("percentage"))))
        self.detail_label.setText(self._item_detail_text(item))
        self._refresh_detail_graphs(item)
        self._refresh_detail_tabs()
        self._show_detail(True)

    def _refresh_detail_tabs(self) -> None:
        """Fill the tab that is showing (Activity and Files are only built when someone looks at them)."""
        key = self._selected_item_id
        item = self.manager.get_item(key) if key else None
        if not item:
            return
        tab = self.detail_tabs.currentIndex()
        if tab == 1:
            from ui.dialogs.activity_dialog import timeline_lines

            lines = timeline_lines(self.manager.activity_for(key))
            self.detail_activity.setPlainText(
                "\n".join(lines) or tr("Nothing has been recorded for this download.", "QueueWidget")
            )
        elif tab == 2:
            self.detail_files.setPlainText(self._item_files_text(item))

    @staticmethod
    def _item_files_text(item: QueueItem) -> str:
        path = item.get("file_path")
        lines = [tr("Saved to:", "QueueWidget") + " " + str(path)] if path else [tr("Not saved yet.", "QueueWidget")]
        if item.get("file_size_bytes"):
            lines.append(tr("Size:", "QueueWidget") + " " + format_size(item["file_size_bytes"]))
        if item.get("destination"):
            lines.append(tr("Folder:", "QueueWidget") + " " + str(item["destination"]))
        lines.append(tr("Link:", "QueueWidget") + " " + str(item.get("url") or ""))
        return "\n".join(lines)

    def _refresh_detail_graphs(self, item: QueueItem) -> None:
        """The speed graph (any download with a few samples) and the connection map (downloads split into parts)."""
        history = item.get("speed_history") or []
        self.speed_graph.setVisible(len(history) >= 2)
        if len(history) >= 2:
            self.speed_graph.set_data(history)
        running = item.get("status") in ("Downloading", "Paused", "Verifying")
        segments = item.get("segments") if running else None
        self.segment_map.setVisible(bool(segments))
        if segments:
            self.segment_map.set_data(segments, item.get("segments_total"))

    @staticmethod
    def _item_detail_text(item: QueueItem) -> str:
        parts = [item["title"], f"{_safe_pct(item.get('percentage')):.1f}%"]
        bytes_text = format_bytes_progress(item.get("downloaded_bytes"), item.get("total_bytes"))
        if bytes_text:
            parts.append(bytes_text)
        elif item.get("status") == "Done" and item.get("file_size_bytes"):
            parts.append(format_size(item["file_size_bytes"]))
        parts.append(format_speed(item.get("speed")))
        parts.append(tr("ETA {eta}", "QueueWidget").format(eta=format_eta(item.get("eta"))))
        fragment_count = item.get("fragment_count")
        if fragment_count:
            parts.append(
                tr("Fragment {index}/{count}", "QueueWidget").format(
                    index=item.get("fragment_index") or 0,
                    count=fragment_count,
                )
            )
        detail = [" - ".join(parts)]
        total = item.get("total_bytes") or item.get("final_total_bytes")
        downloaded = item.get("downloaded_bytes")
        if downloaded is None:
            downloaded = item.get("final_downloaded_bytes", 0)
        if item.get("status") == "Done":
            remaining = "0 B"
        elif total is not None:
            remaining = format_size(max(0, total - downloaded))
        else:
            remaining = tr("Unknown", "QueueWidget")
        stats = [tr("Remaining {size}", "QueueWidget").format(size=remaining)]
        if item.get("average_speed") is not None:
            stats.append(tr("Avg {speed}", "QueueWidget").format(speed=format_speed(item["average_speed"])))
        if item.get("peak_speed") is not None:
            stats.append(tr("Peak {speed}", "QueueWidget").format(speed=format_speed(item["peak_speed"])))
        elapsed = item.get("downloaded_time")
        if isinstance(elapsed, (int, float)) and math.isfinite(elapsed):
            stats.append(
                tr("Downloaded {time}", "QueueWidget").format(
                    time=format_duration(max(1, int(elapsed))),
                )
            )
        connections = item.get("connection_count")
        if connections is not None:
            stats.append(tr("Connections {count}", "QueueWidget").format(count=connections))
        detail.append("  |  ".join(stats))
        return "\n".join(detail)

    # ------------------------------------------------------------------
    # Bulk action buttons
    # ------------------------------------------------------------------

    def _pause_all(self) -> None:
        n = self.manager.pause_all()
        if n == 0:
            self.manager.log.emit(
                "Pause All: nothing was downloading, but the queue is now "
                "held - new downloads will wait until you click Resume All."
            )
        else:
            self.manager.log.emit(f"Pause All: pausing {n} download(s). The queue is held until you click Resume All.")

    def _resume_all(self) -> None:
        n = self.manager.resume_all()
        if n == 0:
            # Distinguished from the old "nothing is paused" message -
            # the flag itself has changed, so the queue is no longer
            # held, even if there were no Paused rows to requeue.
            self.manager.log.emit("Resume All: the queue is no longer held.")
        else:
            self.manager.log.emit(f"Resume All: resumed {n} download(s).")

    def _cancel_all(self) -> None:
        # M9: cancel_all now covers Verifying and Paused and
        # Failed-with-retry-pending too, so the second return value is
        # no longer just "queued" - call it what it is.
        active, removed = self.manager.cancel_all()
        if active == 0 and removed == 0:
            self.manager.log.emit("Cancel All: nothing in the queue to cancel.")
        else:
            self.manager.log.emit(f"Cancel All: cancelled {active} active download(s) and removed {removed} item(s).")

    def _retry_all_failed(self) -> None:
        n = self.manager.retry_all_failed()
        if n == 0:
            self.manager.log.emit("Retry Failed: no failed downloads to retry.")
        else:
            self.manager.log.emit(f"Retrying {n} failed download(s).")
