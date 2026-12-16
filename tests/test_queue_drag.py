"""Q09: queued items can be dragged into a new order."""

import unittest
from unittest import mock

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QDrag
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import _testkit  # noqa: F401
from core.base import SynchronousScheduler
from core.downloads.queue_manager import QueueManager

app = QApplication.instance() or QApplication([])


def saved(url):
    return {"url": url, "status": "Queued", "title": url, "options": {}, "folder": "/tmp", "priority": 0}


class MoveBeforeTests(unittest.TestCase):
    def setUp(self):
        self.manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(self.manager.shutdown, 200)
        with mock.patch.object(self.manager, "_try_start_next"):
            self.manager.restore_state(
                {
                    "items": {k: saved(f"https://a.test/{k}") for k in "abcd"},
                    "pending_ids": list("abcd"),
                }
            )
        self.ids = self.manager.get_pending_order()

    def test_move_before_a_target(self):
        a, b, c, d = self.ids
        self.assertTrue(self.manager.move_item_before(d, b))
        self.assertEqual(self.manager.get_pending_order(), [a, d, b, c])

    def test_move_to_the_end_and_noops(self):
        a, b, c, d = self.ids
        self.assertTrue(self.manager.move_item_before(a, None))
        self.assertEqual(self.manager.get_pending_order(), [b, c, d, a])
        self.assertFalse(self.manager.move_item_before(b, c))  # already just before c
        self.assertFalse(self.manager.move_item_before(b, b))
        self.assertFalse(self.manager.move_item_before("nope", b))


class CardDragTests(unittest.TestCase):
    def test_a_queued_card_starts_a_drag_after_moving_a_few_pixels(self):
        from ui.queue_view.lists_queue_cards import QUEUE_DRAG_MIME, QueueItemCard

        card = QueueItemCard("x")
        card.resize(500, 100)
        card.show()
        seen = {}

        def fake_exec(self_drag, *_):
            seen["mime"] = bytes(self_drag.mimeData().data(QUEUE_DRAG_MIME)).decode()
            return Qt.MoveAction

        clicked = []
        card.clicked.connect(clicked.append)
        with mock.patch.object(QDrag, "exec", fake_exec):
            QTest.mousePress(card, Qt.LeftButton, Qt.NoModifier, QPoint(50, 50))
            QTest.mouseMove(card, QPoint(50, 90))
            QTest.mouseRelease(card, Qt.LeftButton, Qt.NoModifier, QPoint(50, 90))
        self.assertEqual(seen.get("mime"), "x")
        self.assertEqual(clicked, [])  # a drag is not a click
        card.close()

    def test_a_card_that_is_not_waiting_does_not_drag(self):
        from ui.queue_view.lists_queue_cards import QueueItemCard

        card = QueueItemCard("x")
        card._status = "Downloading"
        card.resize(500, 100)
        card.show()
        with mock.patch.object(QDrag, "exec") as run:
            QTest.mousePress(card, Qt.LeftButton, Qt.NoModifier, QPoint(50, 50))
            QTest.mouseMove(card, QPoint(50, 90))
        run.assert_not_called()
        card.close()


if __name__ == "__main__":
    unittest.main()
