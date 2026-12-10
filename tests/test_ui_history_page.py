"""U3: History has search plus a Filters button, removable chips and selection-aware header buttons."""

import unittest

from PySide6.QtWidgets import QApplication

import _testkit  # noqa: F401

app = QApplication.instance() or QApplication([])


class HistoryFilterTests(unittest.TestCase):
    def setUp(self):
        from ui.queue_view.lists import HistoryWidget

        self.w = HistoryWidget()
        self.addCleanup(self.w.deleteLater)
        self.w.history = [
            {
                "id": "a",
                "title": "Concert",
                "status": "Completed",
                "website": "youtube.com",
                "favorite": True,
                "url": "https://x/a",
            },
            {"id": "b", "title": "Talk", "status": "Failed", "website": "vimeo.com", "url": "https://x/b"},
        ]
        self.w._refresh()

    def test_filters_live_in_a_popover_and_the_page_keeps_search(self):
        pop = self.w.filters_popover
        for name in (
            "status_filter",
            "site_filter",
            "kind_filter",
            "date_filter",
            "length_filter",
            "tag_filter",
            "favorites_btn",
            "watch_later_btn",
            "saved_btn",
        ):
            self.assertTrue(pop.isAncestorOf(getattr(self.w, name)), name)
        self.assertFalse(pop.isAncestorOf(self.w.search_edit))
        self.assertTrue(self.w.filter_chip_row.isHidden())

    def test_active_filters_show_as_chips_that_clear_one_by_one(self):
        self.w.status_filter.setCurrentIndex(self.w.status_filter.findData("Failed"))
        self.w.favorites_btn.setChecked(True)
        keys = [k for k, _t, _c in self.w.active_filters()]
        self.assertEqual(keys, ["status", "favorites"])
        self.assertFalse(self.w.filter_chip_row.isHidden())
        self.assertIn("(2)", self.w.filters_btn.text())
        chip = self.w.filter_chip_row.findChild(type(self.w.filters_btn), "historyFilterChip_status")
        chip.click()
        self.assertEqual([k for k, _t, _c in self.w.active_filters()], ["favorites"])
        self.w.filter_chip_row.findChild(type(self.w.filters_btn), "historyFilterChip_favorites").click()
        self.assertTrue(self.w.filter_chip_row.isHidden())
        self.assertEqual(self.w.filters_btn.text(), "Filters")

    def test_popover_opens(self):
        self.w.filters_btn.click()
        self.assertTrue(self.w.filters_popover.isVisible())
        self.w.filters_popover.hide()

    def test_download_again_waits_for_a_selection_and_says_how_many(self):
        self.assertFalse(self.w.download_again_btn.isEnabled())
        self.w._set_selected_entry("a")
        self.assertTrue(self.w.download_again_btn.isEnabled())
        self.assertIn("(1)", self.w.download_again_btn.text())
        self.w._set_selected_entry(None)
        self.assertFalse(self.w.download_again_btn.isEnabled())

    def test_cards_load_a_page_at_a_time_and_the_table_waits_until_shown(self):
        self.w.history = [
            {"id": str(i), "title": f"V{i}", "status": "Completed", "website": "a.com", "url": f"https://a/{i}"}
            for i in range(250)
        ]
        self.w._refresh()
        self.assertEqual(len(self.w._cards), self.w.CARD_PAGE)
        self.assertEqual(self.w.tree.topLevelItemCount(), 0)  # not built while cards are shown
        self.w._more_cards_btn.click()
        self.assertEqual(len(self.w._cards), 2 * self.w.CARD_PAGE)
        self.w._more_cards_btn.click()
        self.assertEqual(len(self.w._cards), 250)
        self.assertIsNone(self.w._more_cards_btn)
        self.w._switch_view(self.w.VIEW_TABLE)
        self.assertEqual(self.w.tree.topLevelItemCount(), 250)
        self.w.search_edit.setText("V24")
        self.w._refresh()
        self.assertEqual(self.w.tree.topLevelItemCount(), 11)  # V24 and V240-V249


if __name__ == "__main__":
    unittest.main()
