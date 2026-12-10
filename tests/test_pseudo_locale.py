"""U10: pseudo-language, plural helper, and a clipping check on the main pages."""

import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QLabel, QPushButton

import _testkit  # noqa: F401
from core.base import reset_translator, set_translator, tr
from core.formatting import plural
from core.pseudo import pseudo
from main_patch import main_patch

app = QApplication.instance() or QApplication([])


class PseudoTests(unittest.TestCase):
    def test_brackets_longer_and_placeholders_kept(self):
        out = pseudo("Download {count} files")
        self.assertTrue(out.startswith("[") and out.endswith("]"))
        self.assertIn("{count}", out)
        self.assertGreater(len(out), len("Download {count} files") * 1.3)
        self.assertEqual(out.format(count=3).count("3"), 1)
        self.assertEqual(pseudo(""), "")

    def test_plural_helper(self):
        self.assertEqual(plural(1, "{n} file", "{n} files"), "{n} file")
        self.assertEqual(plural(0, "{n} file", "{n} files"), "{n} files")
        self.assertEqual(plural(3, "a", "many", few="few"), "few")
        self.assertEqual(plural(12, "a", "many", few="few"), "many")


class PseudoPagesTests(unittest.TestCase):
    def test_main_pages_build_and_buttons_are_not_clipped(self):
        set_translator(lambda text, _c: pseudo(text))
        self.addCleanup(reset_translator)
        from ui import main

        for p in (
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            main_patch("load_settings", return_value={}),
            main_patch("save_settings", return_value=True),
            main_patch("backup_config", return_value=None),
            patch("core.downloads.state_store.save_queue_state", return_value=True),
        ):
            p.start()
            self.addCleanup(p.stop)
        win = main.DownloaderWindow()
        self.addCleanup(win.close)
        win.resize(1100, 720)
        win.show()
        self.assertTrue(tr("Queue").startswith("["))
        clipped = []
        for index in range(win.pages.count()):
            win.pages.setCurrentIndex(index)
            app.processEvents()
            page = win.pages.currentWidget()
            for button in page.findChildren(QPushButton):
                if (
                    button.isVisible()
                    and button.text()
                    and button.width() < button.fontMetrics().horizontalAdvance(button.text().replace("&", ""))
                ):
                    clipped.append((index, button.text()))
            for label in page.findChildren(QLabel):
                if (
                    label.isVisible()
                    and label.text()
                    and not label.wordWrap()
                    and label.minimumWidth() > 0
                    and label.maximumWidth() == label.minimumWidth()
                    and label.width() < label.fontMetrics().horizontalAdvance(label.text())
                ):
                    clipped.append((index, label.text()))
        self.assertEqual(clipped, [])


if __name__ == "__main__":
    unittest.main()
