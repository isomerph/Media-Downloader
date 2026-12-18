"""P2 global search: one query over the live queue and History, shown in the command palette."""

import unittest

from PySide6.QtWidgets import QApplication

import _testkit  # noqa: F401
from core.history import command_search as cs
from core.history.global_search import search
from ui.pages.command_palette import CommandPalette

app = QApplication.instance() or QApplication([])

QUEUE = {"1": {"title": "Zebra documentary", "url": "https://a.test/1", "folder": "/media/nature", "status": "Queued"}}
HISTORY = [
    {"title": "Old zebra clip", "url": "https://b.test/2", "website": "b.test"},
    {"title": "Other", "url": "https://c.test/3", "website": "c.test"},
]


class SearchTests(unittest.TestCase):
    def test_matches_queue_then_history_newest_first(self):
        hits = search("zebra", QUEUE, HISTORY)
        self.assertEqual(
            [(h["source"], h["title"]) for h in hits], [("queue", "Zebra documentary"), ("history", "Old zebra clip")]
        )

    def test_every_word_must_match_and_folder_counts(self):
        self.assertEqual(len(search("nature zebra", QUEUE, HISTORY)), 1)
        self.assertEqual(search("zebra lion", QUEUE, HISTORY), [])

    def test_short_or_empty_queries_return_nothing_and_results_are_capped(self):
        self.assertEqual(search("z", QUEUE, HISTORY), [])
        self.assertEqual(search("", QUEUE, HISTORY), [])
        many = [{"title": f"clip {i}", "url": f"https://x.test/{i}"} for i in range(50)]
        self.assertEqual(len(search("clip", {}, many, limit=8)), 8)


class PaletteTests(unittest.TestCase):
    def test_palette_appends_search_results_under_commands(self):
        ran = []
        palette = CommandPalette(
            [cs.Command("go.queue", "Go to Downloads", "Navigate")],
            (),
            None,
            lambda q: [cs.Command("result.queue.1", "Zebra documentary", "Downloads", run=lambda: ran.append(1))],
        )
        self.addCleanup(palette.deleteLater)
        palette.search.edit.setText("zebra")
        self.assertIn("result.queue.1", palette.visible_ids())
        palette.search.edit.setText("")
        self.assertNotIn("result.queue.1", palette.visible_ids())


if __name__ == "__main__":
    unittest.main()
