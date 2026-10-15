"""Phase 5 UI tests: History cards, Tools sections, Settings tabs."""

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication, QGroupBox, QTabWidget

import ui_kit
from history_card import HistoryCard
from history_widget import HistoryWidget


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])


class HistoryCardTests(unittest.TestCase):
    def test_completed_entry_renders_status_and_verification(self):
        card = HistoryCard("h1")
        card.update_from_entry({
            "title": "A test video", "website": "YouTube", "date": "2025-01-01 10:00",
            "size": "250 MB", "format": "MP4", "status": "Completed",
            "verification_status": "passed",
        })
        self.assertEqual(card.title_label.text(), "A test video")
        self.assertIn("Completed", card.status_chip.text())
        self.assertTrue(card.verification_chip.isVisible())
        self.assertIn("Verified", card.verification_chip.text())
        self.assertIn("YouTube", card.meta_label.text())
        self.assertIn("250 MB", card.meta_label.text())
        card.deleteLater()

    def test_failed_entry_shows_failed_chip_and_verification_failure(self):
        card = HistoryCard("h1")
        card.update_from_entry({
            "title": "Broken", "status": "Failed", "verification_status": "failed",
        })
        self.assertIn("Failed", card.status_chip.text())
        self.assertIn("Verification failed", card.verification_chip.text())
        card.deleteLater()

    def test_no_verification_hides_chip(self):
        card = HistoryCard("h1")
        card.update_from_entry({"title": "Old", "status": "Completed"})
        self.assertFalse(card.verification_chip.isVisible())
        card.deleteLater()

    def test_clicked_signal_emits_entry_id(self):
        card = HistoryCard("h1")
        card.resize(400, 80)
        received = []
        card.clicked.connect(received.append)
        from PySide6.QtTest import QTest
        from PySide6.QtCore import QPoint, Qt
        QTest.mouseClick(card, Qt.LeftButton, Qt.NoModifier, QPoint(10, 10))
        self.assertEqual(received, ["h1"])
        card.deleteLater()

    def test_selected_property_toggles(self):
        card = HistoryCard("h1")
        card.set_selected(True)
        self.assertTrue(card.property("selected"))
        card.set_selected(False)
        self.assertFalse(card.property("selected"))
        card.deleteLater()


class HistoryWidgetCardsTests(unittest.TestCase):
    def setUp(self):
        ui_kit.set_theme("light")
        self._load_patcher = patch("history_widget.load_history", return_value=[])
        self._save_patcher = patch("history_widget.save_history", return_value=True)
        self._load_patcher.start()
        self._save_patcher.start()
        self.widget = HistoryWidget()

    def tearDown(self):
        self.widget.close()
        self.widget.deleteLater()
        self._load_patcher.stop()
        self._save_patcher.stop()

    def _add(self, **extra):
        entry = {
            "title": "Movie", "website": "Example", "size": "1 MB", "format": "mp4",
            "status": "Completed", "folder": "/tmp", "url": "https://example.test/x",
        }
        entry.update(extra)
        self.widget.add_entry(entry)
        return self.widget.history[-1]

    def test_default_view_is_cards(self):
        self.assertEqual(self.widget._view_mode, HistoryWidget.VIEW_CARDS)
        self.assertTrue(self.widget.cards_view_btn.isChecked())

    def test_switch_to_table_flips_view(self):
        self.widget._switch_view(HistoryWidget.VIEW_TABLE)
        self.assertEqual(self.widget._view_mode, HistoryWidget.VIEW_TABLE)
        self.assertTrue(self.widget.table_view_btn.isChecked())

    def test_adding_entry_creates_a_card(self):
        entry = self._add()
        self.assertIn(entry["id"], self.widget._cards)

    def test_search_hides_non_matching_cards(self):
        self._add(title="Apple video")
        self._add(title="Banana video")
        self.widget.search_edit.setText("apple")
        self.widget._refresh()
        visible = [c for c in self.widget._cards.values() if c.isVisible()]
        self.assertEqual(len(visible), 1)

    def test_status_filter_narrows_list(self):
        self._add(title="A")
        self._add(title="B", status="Failed")
        self.widget.status_filter.setCurrentIndex(
            self.widget.status_filter.findData("Failed"),
        )
        self.widget._refresh()
        self.assertEqual(len(self.widget._cards), 1)

    def test_clear_history_resets_everything(self):
        self._add()
        self.widget._clear_history()
        # _clear_history asks a confirmation, which we didn't answer; the
        # history list should be unchanged. Patch the dialog to test the
        # positive path.
        self.assertGreaterEqual(len(self.widget.history), 1)
        from PySide6.QtWidgets import QMessageBox
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
                patch.object(self.widget, "_refresh"):
            self.widget._clear_history()
        self.assertEqual(self.widget.history, [])


class _QuietWindow:
    @classmethod
    def build(cls):
        patcher = patch("history_widget.save_history", return_value=True)
        patcher.start()
        cls._patcher = patcher

        import main

        class _Quiet(main.DownloaderWindow):
            def _startup_dependency_check(self): pass
            def _check_saved_queue_state(self): pass
            def _maybe_auto_check_ytdlp_update(self): pass
            def _maybe_auto_check_app_update(self): pass

        return _Quiet()


class ToolsPageTests(unittest.TestCase):
    def setUp(self):
        ui_kit.set_theme("light")
        self.window = _QuietWindow.build()

    def tearDown(self):
        _QuietWindow._patcher.stop()
        self.window.close()
        self.window.deleteLater()

    def test_tools_page_has_three_section_headers(self):
        from PySide6.QtWidgets import QLabel, QFrame
        headers = []
        for frame in self.window.findChildren(QFrame):
            if frame.property("toolSection"):
                # First QLabel child of the section is its header.
                label = frame.findChild(QLabel)
                if label:
                    headers.append(label.text())
        self.assertIn("Diagnostics", headers)
        self.assertIn("Authentication", headers)
        self.assertIn("Media", headers)


class SettingsPageTests(unittest.TestCase):
    def setUp(self):
        ui_kit.set_theme("light")
        self.window = _QuietWindow.build()

    def tearDown(self):
        _QuietWindow._patcher.stop()
        self.window.close()
        self.window.deleteLater()

    def test_settings_has_tabs_not_a_nav_column(self):
        # The old code had a QListWidget#settingsNavigation on the
        # settings page. That's gone now - categories are tabs.
        nav = self.window.findChild(type(self.window.nav_list), "settingsNavigation")
        self.assertIsNone(nav)
        tabs = self.window.findChild(QTabWidget, "settingsTabs")
        self.assertIsNotNone(tabs)

    def test_settings_has_a_tab_per_category(self):
        tabs = self.window.findChild(QTabWidget, "settingsTabs")
        expected = {"General", "Downloads", "Network", "Authentication",
                    "Appearance", "Automation", "Notifications", "Privacy",
                    "Dependencies", "Developer"}
        actual = {tabs.tabText(i) for i in range(tabs.count())}
        self.assertEqual(actual, expected)

    def test_show_settings_category_selects_tab(self):
        self.window._show_settings_category("Developer")
        tabs = self.window.findChild(QTabWidget, "settingsTabs")
        self.assertEqual(tabs.tabText(tabs.currentIndex()), "Developer")

    def test_general_page_has_application_updates_and_files_boxes(self):
        # Find the General tab's content and verify three QGroupBoxes.
        tabs = self.window.findChild(QTabWidget, "settingsTabs")
        general_index = next(i for i in range(tabs.count()) if tabs.tabText(i) == "General")
        general = tabs.widget(general_index)
        boxes = general.findChildren(QGroupBox)
        titles = [b.title() for b in boxes]
        self.assertIn("Application", titles)
        self.assertIn("Updates", titles)
        self.assertIn("Settings files", titles)

    def test_general_update_checkboxes_mirror_menu_actions(self):
        # Toggling the Settings checkbox must propagate to the menu action
        # and vice versa. Start by ensuring both start in a known state.
        self.window._auto_update_action.setChecked(True)
        self.assertTrue(self.window._general_auto_ytdlp_check.isChecked())
        self.window._general_auto_ytdlp_check.setChecked(False)
        self.assertFalse(self.window._auto_update_action.isChecked())


if __name__ == "__main__":
    unittest.main()