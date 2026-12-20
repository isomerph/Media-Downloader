"""Quick download: one link card can queue itself while the rest of the batch stays on the page."""

import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication

import _testkit  # noqa: F401  (must be first)
from ui.queue_view.lists_link_card import LinkCard
from ui.window.controllers.enqueue import EnqueueController

app = QApplication.instance() or QApplication([])


class QuickDownload(unittest.TestCase):
    def test_button_appears_with_a_valid_result_and_emits_the_link(self):
        card = LinkCard("https://example.com/a")
        self.assertTrue(card.quick_btn.isHidden())
        card.set_result({"valid": True, "title": "A", "info": {}}, "1080p")
        self.assertFalse(card.quick_btn.isHidden())
        seen = []
        card.quick_download_requested.connect(seen.append)
        card.quick_btn.click()
        self.assertEqual(seen, ["https://example.com/a"])

    def test_only_the_chosen_link_is_worked_on_and_the_flag_is_cleared(self):
        window = SimpleNamespace(video_tabs={"a": 1, "b": 2}, _only_urls=None)
        controller = EnqueueController(window)
        window._add_all_to_queue = mock.Mock(side_effect=lambda: seen.append(controller._batch_tabs()))
        seen = []
        controller._quick_download("b")
        self.assertEqual(seen, [[("b", 2)]])
        self.assertIsNone(window._only_urls)
        self.assertEqual([u for u, _ in controller._batch_tabs()], ["a", "b"])

    def test_download_selected_uses_the_ticked_valid_links(self):
        def tab(valid):
            return SimpleNamespace(check_result={"valid": valid})

        cards = {u: LinkCard(u) for u in ("a", "b", "c")}
        cards["b"].select_box.setChecked(False)
        window = SimpleNamespace(
            video_tabs={"a": tab(True), "b": tab(True), "c": tab(False)}, _link_cards=cards, _only_urls=None
        )
        controller = EnqueueController(window)
        seen = []
        window._add_all_to_queue = lambda: seen.append(sorted(u for u, _ in controller._batch_tabs()))
        controller._download_selected()
        self.assertEqual(seen, [["a"]])
        self.assertIsNone(window._only_urls)

    def test_unknown_link_does_nothing(self):
        window = SimpleNamespace(video_tabs={}, _only_urls=None, _add_all_to_queue=mock.Mock())
        EnqueueController(window)._quick_download("zzz")
        window._add_all_to_queue.assert_not_called()


if __name__ == "__main__":
    unittest.main()
