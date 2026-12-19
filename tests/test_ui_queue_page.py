"""U1: the Queue page puts the list first and keeps settings one click away."""

import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QPushButton

import _testkit  # noqa: F401  (makes Qt headless)
from main_patch import main_patch

app = QApplication.instance() or QApplication([])


class QueueToolbarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui import main
        from ui.toolkit import kit as surfaces

        surfaces.install_menu_style(app)
        cls.patchers = [
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            main_patch("load_settings", return_value={}),
            main_patch("save_settings", return_value=True),
            main_patch("backup_config", return_value=None),
            patch("core.downloads.state_store.save_queue_state", return_value=True),
        ]
        for p in cls.patchers:
            p.start()
        cls.win = main.DownloaderWindow()
        cls.win.resize(1100, 720)
        cls.win.show()
        cls.win.pages.setCurrentIndex(1)
        app.processEvents()
        cls.q = cls.win.queue_widget

    @classmethod
    def tearDownClass(cls):
        cls.win.close()
        for p in cls.patchers:
            p.stop()

    def test_list_starts_near_the_top_of_the_page(self):
        q = self.q
        top = q.content_stack.mapTo(q, q.content_stack.rect().topLeft()).y()
        self.assertLess(top, 140)

    def test_settings_live_in_the_popover(self):
        pop = self.q.settings_popover
        for name in (
            "concurrency_spin",
            "per_domain_spin",
            "speed_limit_combo",
            "scheduled_start_edit",
            "notify_on_complete_check",
            "notify_all_done_check",
        ):
            self.assertTrue(pop.isAncestorOf(getattr(self.q, name)), name)

    def test_button_summarises_the_settings_and_follows_changes(self):
        q = self.q
        q.concurrency_spin.setValue(3)
        self.assertIn("3 at a time", q.settings_btn.text())
        q.speed_limit_combo.setCurrentText("1 MB/s")
        self.assertIn("1 MB/s", q.settings_btn.text())
        q.scheduled_start_edit.setText("22:00")
        self.assertIn("22:00", q.settings_btn.text())
        q.scheduled_start_edit.setText("")
        q.speed_limit_combo.setCurrentText("Unlimited")
        q.concurrency_spin.setValue(2)
        self.assertIn("unlimited", q.settings_btn.text())

    def test_popover_opens_from_the_button(self):
        self.q.settings_btn.click()
        self.assertTrue(self.q.settings_popover.isVisible())
        self.q.settings_popover.hide()

    def test_bulk_buttons_have_visible_labels_and_names(self):
        labels = {b.text() for b in self.q.findChildren(QPushButton)}
        for text in ("Pause all", "Resume all", "Cancel all"):
            self.assertIn(text, labels)
        for b in self.q.findChildren(QPushButton):
            if not b.text():
                self.assertTrue(b.accessibleName() or b.toolTip())

    def test_choosing_a_bandwidth_preset_sets_both_controls_and_resets_the_box(self):
        from core.downloads.bandwidth_profiles import PROFILES

        q = self.q
        name, parallel, limit = PROFILES[2]
        index = q.preset_combo.findData(name)
        self.assertGreater(index, 0)
        q._apply_preset(index)
        self.assertEqual(q.concurrency_spin.value(), parallel)
        self.assertEqual(q.speed_limit_combo.currentText(), limit)
        self.assertEqual(q.preset_combo.currentIndex(), 0)

    def test_filter_matches_the_destination_folder(self):
        from PySide6.QtWidgets import QWidget

        q = self.q
        card = QWidget()
        item = {"title": "Alpha clip", "url": "https://a.test/a", "folder": "/data/zebra-stuff"}
        with (
            patch.dict(q._cards, {"fake": card}),
            patch.object(q.manager, "get_item", return_value=item),
        ):
            q._apply_filter_to_card("fake", "zebra-stuff")
            self.assertFalse(card.isHidden())
            q._apply_filter_to_card("fake", "no-such-folder")
            self.assertTrue(card.isHidden())

    def test_speed_graph_is_hidden_until_the_button_is_on(self):
        q = self.q
        self.assertFalse(q.total_graph.isVisible())
        q.speed_btn.setChecked(True)
        self.assertTrue(q.total_graph.isVisible())
        self.assertEqual(q.total_graph.height(), 80)
        q.speed_btn.setChecked(False)
        self.assertFalse(q.total_graph.isVisible())

    def test_click_on_empty_space_deselects(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        q = self.q
        q._selected_item_id = "a"
        QTest.mouseClick(q._cards_host, Qt.LeftButton)
        self.assertIsNone(q._selected_item_id)

    def test_second_click_on_a_card_deselects_it(self):
        q = self.q
        q._selected_item_id = None
        q._on_card_clicked("a")
        self.assertEqual(q._selected_item_id, "a")
        q._on_card_clicked("b")
        self.assertEqual(q._selected_item_id, "b")
        q._on_card_clicked("b")
        self.assertIsNone(q._selected_item_id)
        self.assertFalse(q.detail_container.isVisible())

    def test_details_pane_is_hidden_until_switched_on(self):
        from PySide6.QtCore import Qt

        q = self.q
        self.assertFalse(q.details_btn.isChecked())
        q._show_detail(True)
        self.assertFalse(q.detail_container.isVisibleTo(q))
        q.details_btn.setChecked(True)
        q._selected_item_id = ""
        q._show_detail(True)
        self.assertTrue(q.detail_container.isVisibleTo(q))
        q.details_btn.setChecked(False)
        self.assertFalse(q.detail_container.isVisibleTo(q))
        q.resize(1200, 700)
        q._place_details_pane()
        self.assertEqual(q.detail_split.orientation(), Qt.Horizontal)
        q.resize(700, 700)
        q._place_details_pane()
        self.assertEqual(q.detail_split.orientation(), Qt.Vertical)
        q.resize(1100, 720)
        app.processEvents()

    def test_details_tabs_show_activity_and_files(self):
        from unittest import mock

        q = self.q
        item = {"title": "T", "file_path": "/d/T.mp4", "file_size_bytes": 2048, "url": "https://x.test/v"}
        events = [{"time": 0, "kind": "started", "text": "go"}]
        q._selected_item_id = "id1"
        with (
            mock.patch.object(q.manager, "get_item", return_value=item),
            mock.patch.object(q.manager, "activity_for", return_value=events),
        ):
            q.detail_tabs.setCurrentIndex(1)
            self.assertIn("Started: go", q.detail_activity.toPlainText())
            q.detail_tabs.setCurrentIndex(2)
            text = q.detail_files.toPlainText()
            self.assertIn("/d/T.mp4", text)
            self.assertIn("https://x.test/v", text)
        q.detail_tabs.setCurrentIndex(0)
        q._selected_item_id = ""


if __name__ == "__main__":
    unittest.main()
