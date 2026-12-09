"""U4: Settings categories are a list on the left; categories changed from the defaults get a dot."""

import unittest

from PySide6.QtWidgets import QApplication, QLabel

import _testkit  # noqa: F401

app = QApplication.instance() or QApplication([])


class SettingsCategoriesTests(unittest.TestCase):
    def make(self):
        from ui.window.settings_nav import SettingsCategories

        nav = SettingsCategories()
        self.addCleanup(nav.deleteLater)
        for name in ("General", "Downloads", "Network"):
            nav.addTab(QLabel(name), name, name)
        return nav

    def test_list_selects_the_page_and_tab_api_still_works(self):
        nav = self.make()
        self.assertEqual((nav.count(), nav.currentIndex()), (3, 0))
        nav.setCurrentIndex(2)
        self.assertEqual(nav.currentIndex(), 2)
        self.assertEqual(nav.list.currentRow(), 2)
        nav.list.setCurrentRow(1)
        self.assertEqual(nav.stack.currentWidget().text(), "Downloads")

    def test_search_marker_and_changed_dot_are_separate(self):
        nav = self.make()
        nav.tabBar().setTabText(1, "• Downloads")
        self.assertTrue(nav.tabText(1).startswith("•"))
        nav.set_changed({"Network"})
        self.assertTrue(nav.is_changed("Network"))
        self.assertIn("●", nav.list.item(2).text())
        self.assertNotIn("●", nav.list.item(1).text())
        self.assertEqual(nav.tabText(2), "Network")  # the dot is display-only
        nav.set_changed(set())
        self.assertNotIn("●", nav.list.item(2).text())

    def test_no_scroll_arrows_even_when_narrow(self):
        nav = self.make()
        nav.resize(600, 400)
        nav.show()
        self.assertFalse(hasattr(nav, "scrollButtons"))
        self.assertEqual(nav.list.horizontalScrollBar().isVisible(), False)

    def test_changed_keys_ignores_unsaved_and_equal_values(self):
        from ui.window.settings_nav import changed_keys

        defaults = {"a": 1, "b": 2, "c": 3}
        self.assertEqual(changed_keys({"a": 1, "b": 5}, defaults, ("a", "b", "c", "zzz")), ["b"])

    def test_every_listed_key_is_a_real_setting(self):
        from core.base import validate_settings
        from ui.window.settings_nav import CATEGORY_KEYS

        defaults = validate_settings({})
        missing = [k for keys in CATEGORY_KEYS.values() for k in keys if k not in defaults]
        self.assertEqual(missing, [])


class SettingsPageTests(unittest.TestCase):
    def test_window_uses_the_list_and_fresh_defaults_show_no_dots(self):
        from unittest.mock import patch

        from main_patch import main_patch
        from ui import main

        patchers = [
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            main_patch("load_settings", return_value={}),
            main_patch("save_settings", return_value=True),
            main_patch("backup_config", return_value=None),
            patch("core.downloads.state_store.save_queue_state", return_value=True),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)
        win = main.DownloaderWindow()
        self.addCleanup(win.close)
        from ui.window.settings_nav import SettingsCategories

        self.assertIsInstance(win.settings_tabs, SettingsCategories)
        self.assertEqual(win.settings_tabs.count(), 10)
        win._show_page("settings")
        self.assertEqual([i for i in win._settings_category_rows if win.settings_tabs.is_changed(i)], [])


if __name__ == "__main__":
    unittest.main()
