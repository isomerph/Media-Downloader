"""Phase 4 UI tests for the queue cards, view toggle, and detail panel."""

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

import ui_kit
from queue_manager import QueueManager
from queue_widget import QueueItemCard, QueueWidget


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])


def _make_widget():
    """A QueueWidget backed by a fresh QueueManager, with downloads
    disabled so enqueue() doesn't spin up a real worker."""
    manager = QueueManager()
    manager.max_concurrent = 0
    widget = QueueWidget(manager, lambda: False)
    return widget, manager


class QueueItemCardTests(unittest.TestCase):
    def test_card_updates_from_item_dict(self):
        card = QueueItemCard("item1")
        card.update_from_item({
            "title": "A test video", "url": "https://example.test/v",
            "status": "Downloading", "website": "YouTube",
            "percentage": 42, "speed": 1024 * 1024, "eta": 30,
        })
        self.assertEqual(card.title_label.text(), "A test video")
        self.assertIn("YouTube", card.meta_label.text())
        self.assertIn("42%", card.meta_label.text())
        self.assertEqual(card.progress_bar.value(), 42)
        self.assertTrue(card.quick_btn.isVisible() or card.quick_btn.isEnabled())
        card.deleteLater()

    def test_done_card_hides_quick_action(self):
        card = QueueItemCard("item1")
        card.update_from_item({"title": "x", "url": "https://x", "status": "Done",
                               "percentage": 100, "file_size_bytes": 1024})
        self.assertFalse(card.quick_btn.isVisible())
        self.assertEqual(card.progress_bar.value(), 100)
        card.deleteLater()

    def test_status_property_is_set_for_qss(self):
        card = QueueItemCard("item1")
        card.update_from_item({"title": "x", "url": "https://x", "status": "Failed",
                               "percentage": 0, "error_title": "Network Error"})
        self.assertEqual(card.property("status"), "failed")
        self.assertIn("Network Error", card.meta_label.text())
        card.deleteLater()

    def test_primary_action_signal_emits_on_quick_click(self):
        card = QueueItemCard("item1")
        card.update_from_item({"title": "x", "url": "https://x", "status": "Downloading",
                               "percentage": 10})
        received = []
        card.primary_action.connect(lambda iid, action: received.append((iid, action)))
        card._on_quick_clicked()
        self.assertEqual(received, [("item1", "pause")])
        card.deleteLater()

    def test_thumbnail_setter_falls_back_to_placeholder_on_null(self):
        from PySide6.QtGui import QPixmap
        card = QueueItemCard("item1")
        card.set_thumbnail(QPixmap())
        self.assertFalse(card.thumbnail.pixmap().isNull())
        self.assertFalse(card.has_thumbnail)
        card.deleteLater()


class QueueWidgetViewTests(unittest.TestCase):
    def setUp(self):
        ui_kit.set_theme("light")
        self.widget, self.manager = _make_widget()

    def tearDown(self):
        self.widget.close()
        self.widget.deleteLater()

    def test_default_view_is_cards(self):
        self.assertEqual(self.widget._view_mode, QueueWidget.VIEW_CARDS)
        self.assertTrue(self.widget.cards_view_btn.isChecked())

    def test_switching_to_table_updates_state(self):
        self.widget._switch_view(QueueWidget.VIEW_TABLE)
        self.assertEqual(self.widget._view_mode, QueueWidget.VIEW_TABLE)
        self.assertTrue(self.widget.table_view_btn.isChecked())

    def test_adding_item_creates_a_card(self):
        item_id = self.manager.enqueue("https://example.test/v", {}, "Example",
                                       auto_start=False)
        self.assertIn(item_id, self.widget._cards)
        self.assertIn(item_id, self.widget._tree_items)

    def test_removing_item_removes_card(self):
        item_id = self.manager.enqueue("https://example.test/v", {}, "Example",
                                       auto_start=False)
        self.manager.remove_item(item_id)
        self.assertNotIn(item_id, self.widget._cards)

    def test_detail_container_hidden_when_nothing_selected(self):
        self.assertFalse(self.widget.detail_container.isVisible())
        item_id = self.manager.enqueue("https://example.test/v", {}, "Example",
                                       auto_start=False)
        self.assertFalse(self.widget.detail_container.isVisible())
        self.widget._set_selected_item(item_id)
        self.assertTrue(self.widget.detail_container.isVisible())
        self.widget._set_selected_item(None)
        self.assertFalse(self.widget.detail_container.isVisible())

    def test_card_click_selects_card(self):
        a = self.manager.enqueue("https://example.test/a", {}, "A", auto_start=False)
        b = self.manager.enqueue("https://example.test/b", {}, "B", auto_start=False)
        self.widget._on_card_clicked(b)
        self.assertEqual(self.widget._selected_item_id, b)
        self.assertTrue(self.widget._cards[b].property("selected"))
        self.assertFalse(self.widget._cards[a].property("selected"))

    def test_filter_hides_non_matching_cards(self):
        self.manager.enqueue("https://example.test/apple", {}, "Apple video", auto_start=False)
        self.manager.enqueue("https://example.test/banana", {}, "Banana video", auto_start=False)
        self.widget.filter_edit.setText("apple")
        self.widget._apply_filter()
        widgets = list(self.widget._cards.values())
        visible = [w for w in widgets if not w.isHidden()]
        self.assertEqual(len(visible), 1)

    def test_clear_completed_removes_only_finished_items(self):
        a = self.manager.enqueue("https://example.test/a", {}, "A", auto_start=False)
        b = self.manager.enqueue("https://example.test/b", {}, "B", auto_start=False)
        self.manager.queue_items[a]["status"] = "Done"
        self.widget._clear_completed()
        self.assertNotIn(a, self.widget._cards)
        self.assertIn(b, self.widget._cards)

    def test_thumbnail_provider_populates_card(self):
        from PySide6.QtGui import QPixmap, QColor
        pm = QPixmap(100, 60)
        pm.fill(QColor("#FF0000"))
        self.widget.thumbnail_provider = lambda url: pm if url.endswith("/v") else None
        item_id = self.manager.enqueue("https://example.test/v", {}, "Example",
                                       auto_start=False)
        self.widget._apply_thumbnail_to_card(item_id)
        self.assertTrue(self.widget._cards[item_id].has_thumbnail)

    def test_apply_thumbnail_pushes_to_matching_queue_cards(self):
        from PySide6.QtGui import QPixmap, QColor
        item_id = self.manager.enqueue("https://example.test/v", {}, "Example",
                                       auto_start=False)
        pm = QPixmap(100, 60)
        pm.fill(QColor("#00FF00"))
        self.widget.apply_thumbnail("https://example.test/v", pm)
        self.assertTrue(self.widget._cards[item_id].has_thumbnail)

    def test_move_up_reorders_cards_view(self):
        """Phase 4 bug: Move Up/Down/Top/Bottom only mutated pending_ids,
        and _reposition_cards ignored it, so the cards view never
        reflected a reorder. This asserts the card widgets appear in
        pending_order after a move."""
        a = self.manager.enqueue("https://example.test/a", {}, "A", auto_start=False)
        b = self.manager.enqueue("https://example.test/b", {}, "B", auto_start=False)
        c = self.manager.enqueue("https://example.test/c", {}, "C", auto_start=False)
        self.widget._switch_view(QueueWidget.VIEW_CARDS)

        # Move C to the top: pending_ids should become [c, a, b].
        self.manager.move_item(c, "top")
        self.assertEqual(self.manager.get_pending_order(), [c, a, b])

        # Read the cards back in layout order. The layout has a trailing
        # stretch, so stop at the first non-card widget.
        layout = self.widget._cards_layout
        ordered_ids = []
        for i in range(layout.count()):
            widget = layout.itemAt(i).widget()
            if widget is None:
                break
            for item_id, card in self.widget._cards.items():
                if card is widget:
                    ordered_ids.append(item_id)
                    break
        self.assertEqual(ordered_ids, [c, a, b])

    def test_move_down_reorders_cards_view(self):
        a = self.manager.enqueue("https://example.test/a", {}, "A", auto_start=False)
        b = self.manager.enqueue("https://example.test/b", {}, "B", auto_start=False)
        self.widget._switch_view(QueueWidget.VIEW_CARDS)
        self.manager.move_item(a, "down")
        self.assertEqual(self.manager.get_pending_order(), [b, a])

        layout = self.widget._cards_layout
        ordered_ids = []
        for i in range(layout.count()):
            widget = layout.itemAt(i).widget()
            if widget is None:
                break
            for item_id, card in self.widget._cards.items():
                if card is widget:
                    ordered_ids.append(item_id)
                    break
        self.assertEqual(ordered_ids, [b, a])

    def test_non_queued_card_stays_in_place_during_reorder(self):
        """Slot-filling contract: a Downloading / Done card keeps its
        position relative to the layout when a queued item moves."""
        a = self.manager.enqueue("https://example.test/a", {}, "A", auto_start=False)
        done = self.manager.enqueue("https://example.test/done", {}, "Done", auto_start=False)
        b = self.manager.enqueue("https://example.test/b", {}, "B", auto_start=False)
        self.manager.queue_items[done]["status"] = "Done"
        self.widget._switch_view(QueueWidget.VIEW_CARDS)
        self.widget._reposition_cards()

        # Move B (last queued) to the top of the queued section; the
        # Done card between a and b must stay between them.
        self.manager.move_item(b, "top")
        self.assertEqual(self.manager.get_pending_order(), [b, a])

        layout = self.widget._cards_layout
        ordered_ids = []
        for i in range(layout.count()):
            widget = layout.itemAt(i).widget()
            if widget is None:
                break
            for item_id, card in self.widget._cards.items():
                if card is widget:
                    ordered_ids.append(item_id)
                    break
        self.assertEqual(ordered_ids, [b, done, a])

if __name__ == "__main__":
    unittest.main()