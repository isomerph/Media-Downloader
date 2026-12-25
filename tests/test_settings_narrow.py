"""At a narrow width the Settings categories sit above the page instead of beside it, so nothing is cut off (U3)."""

import unittest

from PySide6.QtWidgets import QApplication, QBoxLayout, QLabel

import _testkit  # noqa: F401
from ui.window.settings_nav import SettingsCategories

app = QApplication.instance() or QApplication([])


class NarrowSettingsTests(unittest.TestCase):
    def make(self):
        nav = SettingsCategories()
        for name in ("General", "Downloads", "Network"):
            nav.addTab(QLabel(name), name)
        self.addCleanup(nav.deleteLater)
        return nav

    def test_wide_keeps_the_list_on_the_left_at_a_fixed_width(self):
        nav = self.make()
        nav.resize(1000, 600)
        nav.show()
        app.processEvents()
        self.assertEqual(nav._row.direction(), QBoxLayout.LeftToRight)
        self.assertEqual(nav.list.width(), 190)

    def test_narrow_moves_the_list_above_and_back_again(self):
        nav = self.make()
        nav.show()
        nav.resize(600, 600)
        app.processEvents()
        self.assertEqual(nav._row.direction(), QBoxLayout.TopToBottom)
        self.assertGreater(nav.list.width(), 400)
        nav.resize(1000, 600)
        app.processEvents()
        self.assertEqual(nav._row.direction(), QBoxLayout.LeftToRight)
        self.assertEqual(nav.list.width(), 190)

    def test_choosing_a_category_still_changes_the_page_when_narrow(self):
        nav = self.make()
        nav.show()
        nav.resize(600, 600)
        app.processEvents()
        nav.setCurrentIndex(2)
        self.assertEqual(nav.currentIndex(), 2)
        self.assertEqual(nav.tabText(2), "Network")


if __name__ == "__main__":
    unittest.main()
