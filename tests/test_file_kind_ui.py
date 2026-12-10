"""Plain files (zip, iso...) are told apart from videos: no video/audio menus, and a type icon instead of a thumbnail."""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["MD_REDUCED_MOTION"] = "1"

from pathlib import Path

_HERE = Path(__file__).resolve().parent
for _p in (_HERE.parent / "src", _HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import _testkit

_testkit.install_quiet_qt_handler()

import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QMessageBox

from core.utils import DIRECT_EXTENSIONS, FILE_KIND_LABELS, check_direct_link, link_file_kind
from main_patch import main_patch
from ui.toolkit import kit as motion
from ui.toolkit import kit as theme
from ui.toolkit import kit as ui_kit

app = None


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet("light"))
    ui_kit.set_theme("light")
    motion.reset_cache()


class KindDetectionTests(unittest.TestCase):
    def test_kinds_by_extension(self):
        cases = {
            "https://h/Ubuntu-24.04.ISO?mirror=1": "disc",
            "disk.img": "disc",
            "https://h/a/b.zip": "archive",
            "x.tar.gz": "archive",
            "x.7z": "archive",
            "setup.exe": "installer",
            "tool.msi": "installer",
            "paper.pdf": "document",
            "song.mp3": "audio",
            "clip.mp4": "video",
            "pic.png": "image",
            "mystery": "other",
            "https://h/download?id=3": "other",
            "x.torrent": "torrent",
        }
        for name, kind in cases.items():
            self.assertEqual(link_file_kind(name), kind, name)

    def test_every_direct_extension_has_a_known_kind(self):
        for ext in DIRECT_EXTENSIONS:
            self.assertIn(link_file_kind("file" + ext), FILE_KIND_LABELS)
            if ext not in (".bin", ".dat"):  # genuinely unknown contents
                self.assertNotEqual(link_file_kind("file" + ext), "other", ext)

    def test_check_result_carries_the_kind(self):
        with patch("urllib.request.urlopen", side_effect=OSError("offline")):
            result = check_direct_link("https://example.invalid/pack/distro.iso")
        self.assertTrue(result["direct"])
        self.assertEqual(result["file_kind"], "disc")
        self.assertEqual(result["info"]["file_kind"], "disc")


class IconTests(unittest.TestCase):
    def test_every_kind_draws_something(self):
        for kind in FILE_KIND_LABELS:
            pm = ui_kit.file_kind_pixmap(kind, 160, 90, 2.0)
            self.assertFalse(pm.isNull(), kind)
            self.assertEqual((pm.width(), pm.height()), (320, 180))
            image = pm.toImage()
            opaque = sum(1 for x in range(0, 320, 4) for y in range(0, 180, 4) if image.pixelColor(x, y).alpha() > 120)
            self.assertGreater(opaque, 20, f"{kind} icon is blank")

    def test_disc_and_archive_differ(self):
        a = ui_kit.file_kind_pixmap("disc", 160, 90).toImage()
        b = ui_kit.file_kind_pixmap("archive", 160, 90).toImage()
        self.assertNotEqual(a, b)


FILE_RESULT = {
    "valid": True,
    "direct": True,
    "file_kind": "disc",
    "is_playlist": False,
    "url_type": "file",
    "size_bytes": 4_700_000_000,
    "formats": [],
    "audio_formats": [],
    "resolutions": [],
    "info": {"title": "distro.iso", "uploader": "h", "duration": None},
    "website": "h",
}
MEDIA_RESULT = {
    "valid": True,
    "is_playlist": False,
    "url_type": "video",
    "formats": [],
    "audio_formats": [],
    "resolutions": [],
    "info": {"title": "A video", "uploader": "u", "duration": 60},
    "website": "y",
}


class WindowFileModeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui.toolkit.kit import ButtonEffects

        ButtonEffects.install(app)
        from ui import main

        cls.patchers = [
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            main_patch("load_settings", return_value={}),
            main_patch("save_settings", return_value=True),
            main_patch("backup_config", return_value=None),
            patch("core.downloads.state_store.save_queue_state", return_value=True),
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
            # No real checks: the tests hand each tab its result.
            patch("ui.window.controllers.update.run_in_background", lambda *a, **k: None),
            patch("ui.window.controllers.services.run_in_background", lambda *a, **k: None),
            patch("ui.window.controllers.tabs.run_in_background", lambda *a, **k: None),
        ]
        for p in cls.patchers:
            p.start()
        cls.win = main.DownloaderWindow()

    @classmethod
    def tearDownClass(cls):
        cls.win._force_exit = True
        for p in cls.patchers:
            p.stop()
        cls.win.close()
        cls.win.deleteLater()

    def tearDown(self):
        for url in list(self.win.video_tabs):
            self.win._remove_video_tab(url)

    def _add(self, url, result):
        w = self.win
        w._add_video_tab(url)
        w._on_tab_check_complete(url, result)

    def test_file_link_hides_video_and_audio_choices(self):
        w = self.win
        self._add("https://h/distro.iso", FILE_RESULT)
        self.assertTrue(w._file_mode)
        self.assertTrue(w.options_panel.is_file_only())
        for widget in (w.media_type_combo, w.simple_picker, w.download_preset_combo, w.apply_to_all_btn):
            self.assertTrue(widget.isHidden(), widget.objectName() or type(widget).__name__)
        panel = w.options_panel
        self.assertTrue(panel.video_radio.isHidden() and panel.audio_radio.isHidden())
        tabs = panel._collapsed_frame
        shown = [tabs.tabText(i) for i in range(tabs.count()) if tabs.isTabVisible(i)]
        for name in ("Format", "Audio", "Subtitles", "Metadata", "Processing"):
            self.assertNotIn(name, shown)
        for name in ("Files", "Network"):
            self.assertIn(name, shown)
        self.assertIn("Disc image", w._format_summary_label.text())

    def test_card_shows_type_icon_not_thumbnail(self):
        w = self.win
        self._add("https://h/distro.iso", FILE_RESULT)
        card = w._link_cards["https://h/distro.iso"]
        self.assertTrue(card.change_btn.isHidden())
        shown = card.thumbnail.pixmap().toImage()
        expected = ui_kit.file_kind_pixmap(
            "disc", card.THUMB_WIDTH, card.THUMB_HEIGHT, card._device_pixel_ratio()
        ).toImage()
        self.assertEqual(shown, expected)

    def test_menus_come_back_when_a_video_joins(self):
        w = self.win
        self._add("https://h/distro.iso", FILE_RESULT)
        self.assertTrue(w._file_mode)
        self._add("https://y/watch?v=1", MEDIA_RESULT)
        self.assertFalse(w._file_mode)
        self.assertFalse(w.options_panel.is_file_only())
        self.assertFalse(w.media_type_combo.isHidden())
        self.assertFalse(w.options_panel.video_radio.isHidden())
        tabs = w.options_panel._collapsed_frame
        shown = [tabs.tabText(i) for i in range(tabs.count()) if tabs.isTabVisible(i)]
        self.assertIn("Format", shown)
        self._add_removal_check()

    def _add_removal_check(self):
        w = self.win
        w._remove_video_tab("https://y/watch?v=1")
        self.assertTrue(w._file_mode)  # only the file is left
        w._remove_video_tab("https://h/distro.iso")
        self.assertFalse(w._file_mode)  # nothing left: normal menus
        self.assertFalse(w.media_type_combo.isHidden())

    def test_settings_providers_reach_the_core_queue(self):
        """The window's verification and scan settings must be read by the queue that finishes downloads."""
        core = self.win._core_queue_manager
        self.assertIsNotNone(core.verification_rules_provider)
        self.assertEqual(core.scan_rules_provider()["mode"], "Risky files")
        panel = self.win.options_panel
        panel.virus_scan_combo.setCurrentIndex(panel.virus_scan_combo.findData("Off"))
        panel.virus_scan_delete_check.setChecked(True)
        self.assertEqual(core._current_scan_rules(), {"mode": "Off", "delete": True})
        saved = panel.current_settings_dict()
        self.assertEqual((saved["virus_scan"], saved["virus_scan_delete"]), ("Off", True))
        panel.virus_scan_combo.setCurrentIndex(0)
        panel.virus_scan_delete_check.setChecked(False)
        panel.auto_verify_check.setChecked(False)
        self.assertFalse(core._current_verification_rules()["enabled"])
        panel.auto_verify_check.setChecked(True)

    def test_media_only_never_enters_file_mode(self):
        self._add("https://y/watch?v=2", MEDIA_RESULT)
        self.assertFalse(self.win._file_mode)
        self.assertFalse(self.win.options_panel.is_file_only())

    def test_still_checking_keeps_the_current_mode(self):
        w = self.win
        self._add("https://h/a.zip", dict(FILE_RESULT, file_kind="archive"))
        self.assertTrue(w._file_mode)
        w._add_video_tab("https://h/unchecked.zip")  # no result yet
        w._sync_file_mode()
        self.assertTrue(w._file_mode)


if __name__ == "__main__":
    unittest.main()
