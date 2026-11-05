"""
Playlist/group bookkeeping for QueueManager, split out so grouped-download
logic (titles, child-item membership, group-wide cancel/clear/remove,
progress summaries) doesn't keep growing inside the same class as
individual-item lifecycle.

GroupTracker reads item status through a live reference to
QueueManager.queue_items (not a copy), and calls back into
`cancel_item_fn` / `remove_item_fn` for group-wide actions, since only
QueueManager knows how to apply the item-level side effects (releasing
title reservations, emitting signals, logging) those need.
"""

from typing import Any, Callable, Dict, List, Optional


class GroupTracker:
    def __init__(self, queue_items: Dict[str, Dict[str, Any]],
                 cancel_item_fn: Callable[[str], None],
                 remove_item_fn: Callable[[str], Optional[dict]]):
        self._groups: Dict[str, Dict[str, Any]] = {}
        self._queue_items = queue_items
        self._cancel_item = cancel_item_fn
        self._remove_item = remove_item_fn

    def add_child(self, group_id: str, item_id: str, default_title: str) -> bool:
        """Adds item_id under group_id, creating the group if needed.
        Returns True if the group was just created (caller should emit
        group_added), False if it already existed (group_changed)."""
        group = self._groups.get(group_id)
        is_new = group is None
        if is_new:
            group = {"title": default_title, "child_ids": []}
            self._groups[group_id] = group
        if item_id not in group["child_ids"]:
            group["child_ids"].append(item_id)
        return is_new

    def remove_child(self, item_id: str, group_id: str) -> Optional[str]:
        """Removes item_id from group_id. Returns "removed" if the group
        is now empty and was deleted, "changed" if children remain, or
        None if group_id isn't tracked."""
        group = self._groups.get(group_id)
        if not group:
            return None
        try:
            group["child_ids"].remove(item_id)
        except ValueError:
            pass
        if not group["child_ids"]:
            self._groups.pop(group_id, None)
            return "removed"
        return "changed"

    def get(self, group_id: str) -> Optional[dict]:
        return self._groups.get(group_id)

    def cancel_group(self, group_id: str) -> None:
        """Cancel every non-terminal child of this group.

        M9: previously only Downloading (via cancel) and Queued/Paused
        (via remove) were handled - Verifying items and Failed items
        with a pending auto-retry timer were silently skipped. Now every
        non-terminal status is routed through cancel_item, which owns
        the per-state dispatch (Downloading -> cancel_event, Verifying
        -> abort event, Queued/Paused/Failed-with-retry-pending ->
        remove + timer cleanup).

        Iterating over a copy of child_ids is deliberate: cancel_item
        for the remove-family states goes through QueueManager.remove_item,
        which calls GroupTracker.remove_child and mutates this group's
        child_ids (and, if it was the last child, pops the group). The
        list(...) snapshot keeps the iteration valid through that."""
        group = self._groups.get(group_id)
        if not group:
            return
        for child_id in list(group["child_ids"]):
            item = self._queue_items.get(child_id)
            if not item:
                continue
            if item["status"] in ("Done", "Canceled"):
                # Terminal - nothing to cancel.
                continue
            self._cancel_item(child_id)

    def clear_finished(self, group_id: str) -> None:
        group = self._groups.get(group_id)
        if not group:
            return
        for child_id in list(group["child_ids"]):
            item = self._queue_items.get(child_id)
            if item and item["status"] in ("Done", "Failed", "Canceled"):
                self._remove_item(child_id)

    def remove_group(self, group_id: str) -> List[dict]:
        group = self._groups.get(group_id)
        if not group:
            return []
        removed = []
        for child_id in list(group["child_ids"]):
            snap = self._remove_item(child_id)
            if snap:
                removed.append(snap)
        return removed

    def summary(self, group_id: str) -> Optional[dict]:
        group = self._groups.get(group_id)
        if not group:
            return None
        statuses = [
            self._queue_items[c]["status"] for c in group["child_ids"] if c in self._queue_items
        ]
        total = len(statuses)
        if total == 0:
            return None
        done = statuses.count("Done")
        # M25.3: a Verifying child has finished its bytes but is still
        # actively being processed. The previous count only saw literal
        # "Downloading", so a group whose remaining items were verifying
        # folded into the `else` branch below and reported "Queued" —
        # the most misleading tag, because it looks like the scheduler
        # is stalling.
        active = statuses.count("Downloading") + statuses.count("Verifying")
        downloading = active
        failed = statuses.count("Failed")
        canceled = statuses.count("Canceled")
        paused = statuses.count("Paused")
        queued = statuses.count("Queued")
        if done == total:
            tag, status_text = "done", "Done"
        elif downloading:
            tag, status_text = "downloading", "Downloading"
        elif paused:
            tag, status_text = "paused", "Paused"
        elif (failed or canceled) and not queued:
            # Only "failed" once nothing is left waiting; a group with one
            # failed child and others still queued is not finished.
            tag, status_text = "failed", f"{done}/{total} done"
        else:
            tag, status_text = "queued", "Queued"

        pct = (done / total) * 100
        etas = [
            self._queue_items[c].get("eta") for c in group["child_ids"]
            if c in self._queue_items and self._queue_items[c]["status"] == "Downloading"
            and isinstance(self._queue_items[c].get("eta"), (int, float))
        ]
        return {
            "title": group["title"], "total": total, "done": done, "failed": failed + canceled,
            "tag": tag, "status_text": status_text, "pct": pct,
            "max_eta": max(etas) if etas else None, "child_ids": list(group["child_ids"]),
        }