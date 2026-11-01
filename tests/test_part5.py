"""
Part 5 tests: core/format_choice (Qt-free) and ui/simple_panel.
Runs offscreen; no network.
"""

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["MD_REDUCED_MOTION"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "ui"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _qt_test_setup  # noqa: F401

from PySide6.QtWidgets import QApplication

from ui import motion
from ui import theme
from core import format_choice as fc


def fmt(height, vcodec, acodec="none", size=None, ext="mp4"):
    return {"format_id": f"{vcodec}-{height}", "height": height, "vcodec": vcodec,
            "acodec": acodec, "filesize": size, "ext": ext}


YT = [
    fmt(2160, "vp09.0", size=900), fmt(1080, "avc1.64", size=300), fmt(1080, "vp09.0", size=250, ext="webm"),
    fmt(720, "avc1.64", size=150), fmt(720, "vp09.0", size=120, ext="webm"), fmt(360, "avc1.4d", size=60),
    {"format_id": "140", "vcodec": "none", "acodec": "mp4a.40.2", "filesize": 40, "ext": "m4a"},
    {"format_id": "251", "vcodec": "none", "acodec": "opus", "filesize": 35, "ext": "webm"},
]
VP9_ONLY = [fmt(1080, "vp09.0", size=200, ext="webm"), fmt(720, "vp09.0", size=100, ext="webm"),
            {"format_id": "251", "vcodec": "none", "acodec": "opus", "ext": "webm"}]
COMBINED = [fmt(480, "avc1", "mp4a.40.2", size=50), fmt(240, "avc1", "mp4a.40.2", size=20)]


class Rules(unittest.TestCase):
    def test_heights(self):
        self.assertEqual(fc.available_heights(YT), [2160, 1080, 720, 360])
        self.assertEqual(fc.available_heights([]), [])
        self.assertEqual(fc.available_heights(None), [])
        self.assertEqual(fc.available_heights([{"vcodec": "none", "height": 720}, {"height": None, "vcodec": "avc1"},
                                               {"height": "bad", "vcodec": "avc1"}, "junk"]), [])

    def test_labels_and_parse(self):
        self.assertEqual(fc.height_label(1080), "1080p")
        self.assertEqual(fc.height_label(None), "Best")
        self.assertEqual(fc.height_caption(2160), "4K")
        self.assertEqual(fc.height_caption(333), "")
        self.assertEqual(fc.parse_height("1080p"), 1080)
        for bad in ("Best", "", None, "abc", "-5p", "0p"):
            self.assertIsNone(fc.parse_height(bad))

    def test_containers(self):
        def state(formats, h):
            return {c.value: c.available for c in fc.container_choices(formats, h)}
        s = state(YT, 1080)
        self.assertTrue(s["Auto"] and s["MKV"] and s["MP4"] and s["WebM"])
        s = state(VP9_ONLY, None)
        self.assertTrue(s["WebM"] and s["MKV"])
        self.assertFalse(s["MP4"])
        s = state(COMBINED, 480)
        self.assertTrue(s["MP4"])
        self.assertFalse(s["WebM"])
        self.assertTrue(state([], None)["Auto"])
        # height cap matters: 4K is VP9 only, so at 2160 MP4 still has 1080 avc1 below it
        self.assertTrue(state(YT, 2160)["MP4"])
        self.assertFalse(state([fmt(2160, "vp09.0"), {"vcodec": "none", "acodec": "mp4a"}], 1080)["MP4"])

    def test_selector(self):
        self.assertEqual(fc.selector_for(None, "Auto"), "bv*+ba/b")
        self.assertEqual(fc.selector_for(1080, "MKV"), "bv*[height<=1080]+ba/b[height<=1080]")
        self.assertTrue(fc.selector_for(720, "MP4").startswith("bv*[height<=720][ext=mp4]+ba[ext=m4a]/"))
        self.assertIn("[ext=webm]", fc.selector_for(720, "WebM"))
        self.assertEqual(fc.selector_for(720, "bogus"), fc.selector_for(720, "Auto"))

    def test_selector_is_valid_for_yt_dlp(self):
        try:
            from yt_dlp import YoutubeDL
        except ImportError:
            self.skipTest("yt-dlp not installed")
        ydl = YoutubeDL({"quiet": True})
        for c in fc.CONTAINERS:
            for h in (None, 1080):
                ydl.build_format_selector(fc.selector_for(h, c))

    def test_estimate_and_text(self):
        self.assertEqual(fc.estimate_size(YT, 720), 150 + 40)
        self.assertIsNone(fc.estimate_size([fmt(720, "avc1")], 720))
        self.assertEqual(fc.size_text(None), "")
        self.assertEqual(fc.size_text(2048), "2 KB")
        self.assertEqual(fc.size_text(5 * 1024 ** 2), "5.0 MB")

    def test_ui_level(self):
        self.assertEqual(fc.normalize_ui_level("Advanced"), "advanced")
        for bad in (None, "", "expert", 5):
            self.assertEqual(fc.normalize_ui_level(bad), "simple")


app = None


def setUpModule():
    global app
    from ui import ui_kit
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet("light"))
    ui_kit.set_theme("light")
    motion.reset_cache()


class Picker(unittest.TestCase):
    def make(self, formats=YT, quality="Best", container="Auto"):
        from ui.simple_panel import SimpleFormatPicker
        p = SimpleFormatPicker()
        self.addCleanup(p.deleteLater)
        p.set_state(formats, quality, container)
        self.q, self.c = [], []
        p.qualityChanged.connect(self.q.append)
        p.containerChanged.connect(self.c.append)
        return p

    def test_chips_match_formats(self):
        p = self.make()
        self.assertEqual(p.chips._order, ["Best", "2160p", "1080p", "720p", "360p"])
        self.assertEqual(p.chips.value(), "Best")
        self.assertFalse(p.content.isHidden())

    def test_restores_quality_and_snaps_missing(self):
        self.assertEqual(self.make(quality="720p").chips.value(), "720p")
        p = self.make(quality="1440p")           # not offered: nearest lower
        self.assertEqual(p.quality(), "1080p")
        p = self.make(quality="144p")            # below everything: lowest
        self.assertEqual(p.quality(), "360p")

    def test_click_emits_once_and_state_sync_is_silent(self):
        p = self.make()
        self.assertEqual(self.q, [])
        p.chips.setValue("1080p")
        self.assertEqual(self.q, ["1080p"])
        p.set_state(YT, "720p", "MKV")
        self.assertEqual(self.q, ["1080p"])
        self.assertEqual(self.c, [])

    def test_container_click_and_disabled(self):
        p = self.make(VP9_ONLY)
        self.assertFalse(p.container_switch.isValueEnabled("MP4"))
        self.assertTrue(p.container_switch.isValueEnabled("WebM"))
        p.container_switch.setValue("WebM")
        self.assertEqual(self.c, ["WebM"])
        self.assertEqual(p.container(), "WebM")

    def test_quality_change_resets_incompatible_container(self):
        formats = [fmt(2160, "vp09.0", ext="webm"), fmt(720, "avc1", ext="mp4"),
                   {"vcodec": "none", "acodec": "mp4a.40.2"}, {"vcodec": "none", "acodec": "opus"}]
        p = self.make(formats, "720p", "MP4")
        self.assertEqual(p.container(), "MP4")
        p.chips.setValue("2160p")                  # only VP9 at 4K -> MP4 not native...
        # MP4 is still fine because 720 avc1 exists below 2160, so it stays
        self.assertEqual(self.c, [])
        p2 = self.make([fmt(1080, "vp09.0", ext="webm"), {"vcodec": "none", "acodec": "opus"}], "Best", "Auto")
        p2.container_switch.setValue("WebM")
        self.c.clear()
        p2.set_state([fmt(1080, "vp09.0", ext="webm"), {"vcodec": "none", "acodec": "opus"}], "Best", "MP4")
        self.assertEqual(p2.container(), "Auto")   # unavailable MP4 falls back, silently

    def test_states(self):
        from ui.simple_panel import SimpleFormatPicker, make_level_switch
        p = SimpleFormatPicker()
        self.addCleanup(p.deleteLater)
        self.assertTrue(p.content.isHidden())
        p.set_state([{"vcodec": "none", "acodec": "opus"}])
        self.assertTrue(p.content.isHidden())
        p.set_unavailable("Audio only")
        self.assertEqual(p.empty_label.text(), "Audio only")
        p.clear()
        self.assertFalse(p.empty_label.isHidden())
        sw = make_level_switch("nonsense")
        self.addCleanup(sw.deleteLater)
        self.assertEqual(sw.value(), "simple")
        self.assertEqual(make_level_switch("advanced").value(), "advanced")

    def test_many_chips_wrap(self):
        formats = [fmt(h, "avc1", size=h) for h in range(100, 2200, 100)]
        p = self.make(formats)
        p.resize(420, 400)
        p.show()
        app.processEvents()
        self.assertGreater(p.chips.heightForWidth(420), p.chips.heightForWidth(2000))


class Integration(unittest.TestCase):
    """The real DownloaderWindow with one fake checked link."""

    @classmethod
    def setUpClass(cls):
        from unittest.mock import patch
        from PySide6.QtWidgets import QMessageBox
        from ui import ui_kit
        from ui.kit_base import ButtonEffects
        from ui import surfaces
        ButtonEffects.install(app)
        surfaces.install_menu_style(app)
        from ui import main
        cls.patchers = [
            patch("history_widget.save_history", return_value=True),
            patch("main.load_settings", return_value={}),
            patch("main.save_settings", return_value=True),
            patch("main.backup_config", return_value=None),
            patch("core.queue_manager.save_queue_state", return_value=True),
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
        ]
        for p in cls.patchers:
            p.start()
        cls.win = main.DownloaderWindow()
        cls.win.resize(1100, 760)
        cls.win.show()
        app.processEvents()

    @classmethod
    def tearDownClass(cls):
        cls.win._force_exit = True
        for p in cls.patchers:
            p.stop()
        cls.win.close()

    def add_link(self, formats=YT):
        from ui.video_tab import VideoTabWidget
        w = self.win
        url = "https://example.com/watch?v=1"
        tab = VideoTabWidget(url)
        tab.check_result = {"valid": True, "is_playlist": False, "formats": formats,
                            "resolutions": fc.available_heights(formats), "audio_formats": [],
                            "info": {"title": "T"}}
        w.video_tabs.clear()
        w.video_tabs[url] = tab
        w._selected_url = url
        tab.refresh_quality_options("video", False, "Best")
        w._on_selection_changed()
        app.processEvents()
        return tab

    def test_simple_is_default_and_hides_advanced(self):
        w = self.win
        self.assertEqual(w.level_switch.value(), "simple")
        self.assertFalse(w.simple_picker.isHidden())
        self.assertTrue(w.download_preset_combo.isHidden())
        self.assertTrue(w._format_summary_label.isHidden())

    def test_picker_follows_selected_link(self):
        tab = self.add_link()
        self.assertEqual(self.win.simple_picker.chips._order[:3], ["Best", "2160p", "1080p"])
        self.win.simple_picker.chips.setValue("720p")
        self.assertEqual(tab.quality_combo.currentText(), "720p")
        self.win.simple_picker.container_switch.setValue("MKV")
        self.assertEqual(self.win.options_panel.container(), "MKV")

    def test_level_switch_roundtrip(self):
        w = self.win
        self.add_link()
        w.level_switch.setValue("advanced")
        self.assertTrue(w.simple_picker.isHidden())
        self.assertFalse(w.download_preset_combo.isHidden())
        self.assertEqual(w.settings["ui_level"], "advanced")
        self.assertEqual(w._current_settings_dict()["ui_level"], "advanced")
        w.level_switch.setValue("simple")
        self.assertFalse(w.simple_picker.isHidden())

    def test_audio_and_no_selection_states(self):
        w = self.win
        self.add_link()
        w.options_panel.audio_radio.setChecked(True)
        w._refresh_format_summary()
        self.assertTrue(w.simple_picker.content.isHidden())
        w.options_panel.video_radio.setChecked(True)
        w._refresh_format_summary()
        self.assertFalse(w.simple_picker.content.isHidden())
        w.video_tabs.clear()
        w._selected_url = None
        w._refresh_format_summary()
        self.assertTrue(w.simple_picker.content.isHidden())

    def test_persistence_validates_level(self):
        from core import persistence
        out = persistence.validate_settings({"ui_level": "advanced"})
        self.assertEqual(out["ui_level"], "advanced")
        self.assertEqual(persistence.validate_settings({"ui_level": "x"})["ui_level"], "simple")


if __name__ == "__main__":
    unittest.main()