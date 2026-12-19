"""Settings say that they are defaults for new downloads, not per-download options."""

import unittest

from PySide6.QtWidgets import QApplication, QLabel

import _testkit  # noqa: F401  (must be first)

app = QApplication.instance() or QApplication([])


class ScopeNote(unittest.TestCase):
    def test_note_is_on_the_settings_page(self):
        from ui import main

        w = main.DownloaderWindow()
        self.addCleanup(w.close)
        w._show_page("settings")
        notes = [lb for lb in w.findChildren(QLabel, "settingsScopeNote")]
        self.assertEqual(len(notes), 1)
        self.assertIn("defaults", notes[0].text())


if __name__ == "__main__":
    unittest.main()
