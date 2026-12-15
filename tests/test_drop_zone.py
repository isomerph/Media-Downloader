"""The drop zone: what a drop turns into, the widget, and the window wiring."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _testkit  # noqa: E402

_testkit.install_quiet_qt_handler()

from PySide6.QtCore import QMimeData, QPoint, QUrl  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from core.downloads.dropped import MAX_ITEMS, items_from_dropped, magnets_in_text  # noqa: E402
from main_patch import main_patch  # noqa: E402
from ui.system.drop_zone import DropZone, mime_parts, visible_position  # noqa: E402

BTIH = "a" * 40


class ItemsFromDroppedTests(unittest.TestCase):
    def test_web_links_magnets_and_files_come_through_in_order(self):
        with tempfile.TemporaryDirectory() as folder:
            torrent = Path(folder, "x.torrent")
            torrent.write_text("d")
            items = items_from_dropped(
                ["https://a.test/v", f"magnet:?xt=urn:btih:{BTIH}&dn=x"], [str(torrent)], "see https://b.test/w"
            )
        self.assertEqual(items[0], str(torrent))
        self.assertIn("https://a.test/v", items)
        self.assertIn(f"magnet:?xt=urn:btih:{BTIH}&dn=x", items)
        self.assertIn("https://b.test/w", items)

    def test_unsafe_links_and_files_are_ignored(self):
        with tempfile.TemporaryDirectory() as folder:
            exe = Path(folder, "run.exe")
            exe.write_text("x")
            items = items_from_dropped(
                ["file:///etc/passwd", "javascript:alert(1)", "ftp://h/x", "data:text/html,hi", 5, None],
                [str(exe), "/no/such/file.txt", 7],
                "",
            )
        self.assertEqual(items, [])

    def test_a_magnet_without_a_hash_is_not_a_download(self):
        self.assertEqual(magnets_in_text("magnet:?dn=just-a-name"), [])
        self.assertEqual(magnets_in_text(f"x magnet:?xt=urn:btih:{BTIH}). y"), [f"magnet:?xt=urn:btih:{BTIH}"])

    def test_duplicates_are_dropped_and_the_list_is_capped(self):
        self.assertEqual(
            items_from_dropped(["https://a.test/1", "https://a.test/1"], [], "https://a.test/1"), ["https://a.test/1"]
        )
        many = [f"https://a.test/{i}" for i in range(MAX_ITEMS + 50)]
        self.assertEqual(len(items_from_dropped(many, [], "")), MAX_ITEMS)

    def test_junk_never_raises(self):
        for text in ("", "\x00" * 50, "http://" * 1000, "magnet:?" * 500, "‮١"):
            items_from_dropped([], [], text)
        items_from_dropped(None, None, None)


class FakeDrop:
    def __init__(self, mime):
        self._mime = mime
        self.accepted = False

    def mimeData(self):
        return self._mime

    def acceptProposedAction(self):
        self.accepted = True


class DropZoneWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_dropping_links_emits_the_items(self):
        zone = DropZone()
        got = []
        zone.items_dropped.connect(got.append)
        mime = QMimeData()
        mime.setUrls([QUrl("https://a.test/v")])
        event = FakeDrop(mime)
        zone.dropEvent(event)
        self.assertTrue(event.accepted)
        self.assertEqual(got, [["https://a.test/v"]])

    def test_dropping_nothing_useful_says_so_and_emits_nothing(self):
        zone = DropZone()
        got = []
        zone.items_dropped.connect(got.append)
        mime = QMimeData()
        mime.setText("no links in here")
        zone.dropEvent(FakeDrop(mime))
        self.assertEqual(got, [])

    def test_counter_and_reset(self):
        zone = DropZone()
        zone.note_added(3)
        zone.note_added(-5)  # junk never lowers the count
        self.assertEqual(zone._added, 3)
        zone.reset_count()
        self.assertEqual(zone._added, 0)

    def test_it_stays_on_top_and_is_a_tool_window(self):
        from PySide6.QtCore import Qt

        flags = DropZone().windowFlags()
        self.assertTrue(flags & Qt.WindowStaysOnTopHint)
        self.assertTrue(flags & Qt.Tool)

    def test_mime_parts_splits_local_and_remote(self):
        mime = QMimeData()
        mime.setUrls([QUrl("https://a.test/v"), QUrl.fromLocalFile("/tmp/x.txt")])
        mime.setText("t")
        remote, local, text = mime_parts(mime)
        self.assertEqual((remote, local, text), (["https://a.test/v"], ["/tmp/x.txt"], "t"))

    def test_saved_position_must_be_on_a_screen(self):
        self.assertIsNone(visible_position([10**6, 10**6]))
        self.assertIsNone(visible_position(None))
        self.assertIsNone(visible_position(["a", "b"]))
        self.assertIsInstance(visible_position([10, 10]), QPoint)


class WindowWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        from ui import main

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

    @classmethod
    def tearDownClass(cls):
        cls.win._force_exit = True
        for p in cls.patchers:
            p.stop()
        zone = getattr(cls.win, "_drop_zone", None)
        if zone is not None:
            zone.close()
        cls.win.close()

    def test_toggle_shows_and_hides_the_zone(self):
        self.win.drop_zone_check.setChecked(True)
        self.assertTrue(self.win._drop_zone.isVisible())
        self.win.drop_zone_check.setChecked(False)
        self.assertFalse(self.win._drop_zone.isVisible())

    def test_hiding_from_the_zone_unticks_the_setting(self):
        self.win.drop_zone_check.setChecked(True)
        self.win._drop_zone.hide_by_user()
        self.assertFalse(self.win.drop_zone_check.isChecked())

    def test_dropped_links_land_in_the_box_without_changing_page(self):
        self.win.url_text.setPlainText("")
        page = self.win._current_page_name()
        self.win.drop_zone_check.setChecked(True)
        self.win._on_drop_zone_items(["https://a.test/one", "https://a.test/two"])
        self.assertEqual(self.win.url_text.toPlainText().splitlines(), ["https://a.test/one", "https://a.test/two"])
        self.assertEqual(self.win._current_page_name(), page)
        self.assertEqual(self.win._drop_zone._added, 2)
        self.win._on_drop_zone_items(["https://a.test/one"])  # already there: nothing new is counted
        self.assertEqual(self.win._drop_zone._added, 2)
        self.win.drop_zone_check.setChecked(False)
        self.win.url_text.setPlainText("")

    def test_magnets_go_to_the_torrent_dialog(self):
        magnet = f"magnet:?xt=urn:btih:{BTIH}"
        with patch.object(self.win.torrents_page, "add_dialog", MagicMock()) as dialog:
            self.win._on_drop_zone_items([magnet])
        dialog.assert_called_once_with([magnet])

    def test_download_with_nothing_dropped_only_warns(self):
        self.win.url_text.setPlainText("")
        self.win._scan_urls()
        with patch.object(self.win, "_add_all_to_queue") as add:
            self.win._drop_zone_download()
        add.assert_not_called()


class SettingsValidationTests(unittest.TestCase):
    def test_position_and_flag_are_validated(self):
        from core.base import validate_settings

        for bad in ("x", [1], [1, 2, 3], [True, 1], [10**9, 0], {"a": 1}, [1.5, 2]):
            self.assertIsNone(validate_settings({"drop_zone_pos": bad})["drop_zone_pos"], bad)
        self.assertEqual(validate_settings({"drop_zone_pos": [-50, 80]})["drop_zone_pos"], [-50, 80])
        self.assertIs(validate_settings({"drop_zone_visible": "banana"})["drop_zone_visible"], False)
        self.assertIs(validate_settings({"drop_zone_visible": True})["drop_zone_visible"], True)


class SpellingDedupeTests(unittest.TestCase):
    def test_same_address_in_different_spellings_is_one_item(self):
        from core.downloads.dropped import items_from_dropped

        out = items_from_dropped(
            [
                "HTTPS://Example.com/a",
                "https://example.com/a",
                "https://example.com:443/a#frag",
                "https://example.com:8443/a",
            ],
            [],
        )
        self.assertEqual(len(out), 2)


if __name__ == "__main__":
    unittest.main()
