"""UI-2: Feeds is its own destination, and the other destinations use the agreed names."""

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

import _testkit  # noqa: F401
from core.net import rss
from ui.pages.feeds_page import FeedsPage
from ui.window.main_helpers import _NAV_ITEMS

app = QApplication.instance() or QApplication([])


class FeedsDestinationTests(unittest.TestCase):
    def test_nav_names_and_order(self):
        self.assertEqual(
            [(name, label) for name, _icon, label in _NAV_ITEMS],
            [
                ("download", "Add"),
                ("queue", "Downloads"),
                ("torrents", "Torrents"),
                ("feeds", "Feeds"),
                ("history", "History"),
                ("tools", "Tools"),
                ("settings", "Settings"),
            ],
        )

    def test_page_lists_feeds_and_reloads_when_shown(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "feeds.json"
            rss.save_feeds([{"url": "https://f.test/a", "name": "A", "kind": "media"}], path)
            page = FeedsPage(None, None, path)
            self.addCleanup(page.deleteLater)
            self.assertEqual(page.panel.table.rowCount(), 1)
            rss.save_feeds([*rss.load_feeds(path), {"url": "https://f.test/b", "name": "B"}], path)
            page.show()
            app.processEvents()
            self.assertEqual(page.panel.table.rowCount(), 2)

    def test_check_now_calls_the_callback(self):
        calls = []
        with tempfile.TemporaryDirectory() as d:
            page = FeedsPage(lambda: calls.append(1), None, Path(d) / "feeds.json")
            self.addCleanup(page.deleteLater)
            page.panel.check_now()
        self.assertEqual(calls, [1])


if __name__ == "__main__":
    unittest.main()
