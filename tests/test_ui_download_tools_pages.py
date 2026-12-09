"""U5-U7: simpler Download page, uniform clickable Tools cards, type chip on the link card."""
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QGroupBox

import _testkit  # noqa: F401
from main_patch import main_patch

app = QApplication.instance() or QApplication([])


class PageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui import main
        cls.patchers = [patch("ui.queue_view.lists_history.save_history", return_value=True),
                        main_patch("load_settings", return_value={}), main_patch("save_settings", return_value=True),
                        main_patch("backup_config", return_value=None),
                        patch("core.downloads.state_store.save_queue_state", return_value=True)]
        for p in cls.patchers:
            p.start()
        cls.win = main.DownloaderWindow()
        cls.win.resize(1100, 720)
        cls.win.show()

    @classmethod
    def tearDownClass(cls):
        cls.win.close()
        for p in cls.patchers:
            p.stop()

    def test_disabled_download_button_says_why(self):
        w = self.win
        w._update_add_all_button()
        self.assertFalse(w.add_all_btn.isEnabled())
        self.assertEqual(w.add_all_btn.toolTip(), "Add a link to start")

    def test_simple_mode_hides_package_name_until_two_links(self):
        w = self.win
        w._apply_ui_level("simple")
        self.assertTrue(w.package_edit.isHidden())
        self.assertFalse(w.private_mode_check.isHidden())
        w.video_tabs = {"a": object(), "b": object()}
        try:
            w._sync_package_visibility()
            self.assertFalse(w.package_edit.isHidden())
        finally:
            w.video_tabs = {}
        w._sync_package_visibility()
        self.assertTrue(w.package_edit.isHidden())
        w._apply_ui_level("advanced")
        self.assertFalse(w.package_edit.isHidden())
        w._apply_ui_level("simple")

    def test_hint_appears_once(self):
        from PySide6.QtWidgets import QLabel
        hints = [lbl for lbl in self.win.findChildren(QLabel) if "one per line" in lbl.text()]
        self.assertEqual(hints, [])                       # the placeholder carries it, not a second line
        self.assertIn("one per line", self.win.url_text.placeholderText())

    def test_tool_cards_are_uniform_and_open_from_the_keyboard(self):
        from ui.window.main_win_links import ToolCard
        cards = self.win.findChildren(ToolCard)
        self.assertGreaterEqual(len(cards), 8)
        self.assertEqual({(c.width(), c.height()) for c in cards}, {(ToolCard.CARD_WIDTH, ToolCard.CARD_HEIGHT)})
        self.assertFalse([b for c in cards for b in c.findChildren(type(self.win.add_all_btn)) if b.text() == "Open"])
        opened = []
        card = ToolCard(lambda: opened.append("enter"))
        QTest.keyClick(card, Qt.Key_Return)
        QTest.keyClick(card, Qt.Key_Space)
        QTest.mouseClick(card, Qt.LeftButton)
        self.assertEqual(opened, ["enter"] * 3)
        self.assertEqual(card.focusPolicy(), Qt.StrongFocus)
        self.assertIsInstance(cards[0], QGroupBox)

    def test_link_card_names_the_kind_of_link(self):
        from ui.queue_view.lists import LinkCard
        card = LinkCard("https://e.com/v")
        self.addCleanup(card.deleteLater)
        card.set_result({"valid": True, "info": {"title": "T"}}, "1080p")
        self.assertEqual(card.type_label.text(), "Video")
        card.set_result({"valid": True, "info": {"title": "T"}, "is_playlist": True, "playlist_count": 3})
        self.assertEqual(card.type_label.text(), "Playlist")
        card.set_result({"valid": True, "info": {"title": "T"}, "direct": True, "file_kind": "archive"})
        self.assertEqual(card.type_label.text(), "File")
        card.set_result({"valid": False, "error": "Sign in to confirm"})
        self.assertTrue(card.type_label.isHidden())


if __name__ == "__main__":
    unittest.main()
