"""P3 #34: the torrent list shows the virus-scan state."""

import unittest

import _testkit  # noqa: F401
from ui.pages.torrents import scan_badge


class ScanBadgeTests(unittest.TestCase):
    def test_words_for_each_state(self):
        for status in ("clean", "infected", "running", "interrupted"):
            self.assertTrue(scan_badge(status), status)
        self.assertEqual(scan_badge(""), "")
        self.assertEqual(scan_badge(None), "")


if __name__ == "__main__":
    unittest.main()
