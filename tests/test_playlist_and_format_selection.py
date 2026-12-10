"""Playlist selection rules/picker, channel tabs and format choice."""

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

_testkit.install_quiet_qt_handler()  # quiet Qt messages; imports also put src/ and src/ui on sys.path

import json
import shutil
import tempfile
import time
import unittest
from datetime import UTC
from unittest.mock import patch

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from core.downloads import format_choice as fc
from core.downloads import playlist_selection as ps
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


def make_entries(n=6):
    out = []
    for i in range(n):
        out.append(
            {
                "id": f"v{i}",
                "title": f"Video {i}",
                "duration": 60 * (i + 1),
                "upload_date": f"2024030{i + 1}",
                "thumbnail": f"https://img.example/{i}.jpg",
            }
        )
    return out


def _png() -> bytes:
    from PySide6.QtCore import QBuffer, QByteArray

    image = QImage(16, 9, QImage.Format_RGB32)
    image.fill(QColor("#336699"))
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QBuffer.WriteOnly)
    image.save(buf, "PNG")
    return bytes(data)


class PickerBase(unittest.TestCase):
    def make(self, n=6, selected="Video 1", **kw):
        from ui.pages.panels import PlaylistPicker, ThumbnailCache

        cache = ThumbnailCache("", None, runner=self._run, fetch=lambda url, proxy="": _png())
        picker = PlaylistPicker("My list", n, selected, make_entries(n), None, thumbnail_cache=cache, **kw)
        self.addCleanup(picker.deleteLater)
        return picker

    @staticmethod
    def _run(fn, *args, on_done=None, on_error=None):
        on_done(fn(*args))


def fmt(height, vcodec, acodec="none", size=None, ext="mp4"):
    return {
        "format_id": f"{vcodec}-{height}",
        "height": height,
        "vcodec": vcodec,
        "acodec": acodec,
        "filesize": size,
        "ext": ext,
    }


YT = [
    fmt(2160, "vp09.0", size=900),
    fmt(1080, "avc1.64", size=300),
    fmt(1080, "vp09.0", size=250, ext="webm"),
    fmt(720, "avc1.64", size=150),
    fmt(720, "vp09.0", size=120, ext="webm"),
    fmt(360, "avc1.4d", size=60),
    {"format_id": "140", "vcodec": "none", "acodec": "mp4a.40.2", "filesize": 40, "ext": "m4a"},
    {"format_id": "251", "vcodec": "none", "acodec": "opus", "filesize": 35, "ext": "webm"},
]


VP9_ONLY = [
    fmt(1080, "vp09.0", size=200, ext="webm"),
    fmt(720, "vp09.0", size=100, ext="webm"),
    {"format_id": "251", "vcodec": "none", "acodec": "opus", "ext": "webm"},
]


COMBINED = [fmt(480, "avc1", "mp4a.40.2", size=50), fmt(240, "avc1", "mp4a.40.2", size=20)]


class PlaylistSelectionRuleTests(unittest.TestCase):
    def test_duration_text(self):
        self.assertEqual(ps.duration_text(185), "3:05")
        self.assertEqual(ps.duration_text(3723), "1:02:03")
        self.assertEqual(ps.duration_text(None), "Unknown")

    def test_entry_key_and_title(self):
        self.assertEqual(ps.entry_key({"id": "x"}, 3), "id:x")
        self.assertTrue(ps.entry_key({}, 3).endswith("3"))
        self.assertEqual(ps.entry_title({"title": "T"}, 1), "T")

    def test_filters(self):
        entries = make_entries()
        got = ps.matching_indexes(entries, ps.PlaylistFilters(title="video 2"))
        self.assertEqual(got, [2])
        got = ps.matching_indexes(entries, ps.PlaylistFilters(index_from="2", index_to="3"))
        self.assertEqual(got, [1, 2])
        with self.assertRaises(ValueError):
            ps.validate_filters(ps.PlaylistFilters(index_from="x"), 6)

    def test_summarize(self):
        info = ps.summarize(make_entries(3), [1, 2])
        self.assertEqual(info["selected_count"], 2)
        self.assertEqual(info["selected_seconds"], 300)

    def test_build_choice_shapes(self):
        self.assertEqual(ps.build_choice("video", total=5), {"mode": "video"})
        c = ps.build_choice("all", total=5, reverse_order=True, naming_template="x")
        self.assertEqual(c, {"mode": "all", "start": 1, "end": 5, "naming_template": "x", "reverse_order": True})
        c = ps.build_choice("range", total=5, start=2, end=4)
        self.assertEqual((c["start"], c["end"], c["reverse_order"]), (2, 4, False))
        c = ps.build_choice("selected", total=5, selected_entries=[{"id": "a"}])
        self.assertNotIn("reverse_order", c)
        with self.assertRaises(ValueError):
            ps.build_choice("selected", total=5, selected_entries=[])
        with self.assertRaises(ValueError):
            ps.build_choice("range", total=5, start=4, end=2)
        with self.assertRaises(ValueError):
            ps.build_choice("all", total=5, naming_template="../x")

    def test_config_roundtrip(self):
        cfg = ps.build_config(
            playlist_title="P",
            mode="selected",
            range_start=1,
            range_end=5,
            selected_keys=["id:a"],
            texts={"title_filter": "q"},
            reverse_order=True,
        )
        parsed = ps.parse_config(cfg, 5)
        self.assertEqual(parsed["selected_keys"], {"id:a"})
        self.assertEqual(parsed["texts"]["title_filter"], "q")
        for bad in (
            {},
            {**cfg, "schema_version": 2},
            {**cfg, "selection_mode": "zzz"},
            {**cfg, "range_end": 99},
            {**cfg, "selected_entries": [1]},
        ):
            with self.assertRaises(ValueError):
                ps.parse_config(bad, 5)

    def test_thumbnail_url_rules(self):
        self.assertIsNone(ps.fetch_thumbnail_bytes("file:///etc/passwd"))
        self.assertIsNone(ps.entry_thumbnail_url({}))


class PlaylistPickerTests(PickerBase):
    def test_default_mode_with_and_without_selected_video(self):
        self.assertEqual(self.make().scope.value(), "video")
        p = self.make(selected="")
        self.assertEqual(p.scope.value(), "selected")
        self.assertFalse(p.continue_button.isEnabled())

    def test_video_choice(self):
        p = self.make()
        p._accept_choice()
        self.assertEqual(p.result(), QDialog.Accepted)
        self.assertEqual(p.choice(), {"mode": "video"})

    def test_pick_videos_and_summary(self):
        p = self.make(selected="")
        p.model.set_checked([0, 2], True)
        self.assertTrue(p.continue_button.isEnabled())
        self.assertIn("2 of 6", p.summary.text())
        p._accept_choice()
        ch = p.choice()
        self.assertEqual(ch["mode"], "selected")
        self.assertEqual([e["id"] for e in ch["entries"]], ["v0", "v2"])

    def test_search_filters_and_select_shown(self):
        p = self.make(selected="")
        p.search.setText("video 4")
        self.assertEqual(p.proxy.rowCount(), 1)
        p.select_visible_button.click()
        self.assertEqual(p.model.checked_rows(), [4])
        p.search.setText("")
        self.assertEqual(p.proxy.rowCount(), 6)
        p.invert_button.click()
        self.assertEqual(len(p.model.checked_rows()), 5)
        p.clear_button.click()
        self.assertEqual(p.model.checked_rows(), [])

    def test_filter_error_does_not_crash_and_keeps_list(self):
        p = self.make(selected="")
        p.index_from.setText("abc")
        self.assertFalse(p.error_label.isHidden())
        self.assertEqual(p.proxy.rowCount(), 6)
        p.index_from.setText("")
        self.assertTrue(p.error_label.isHidden())

    def test_shift_click_range(self):
        p = self.make(selected="")
        view = p.list_view
        view.toggle_index(p.proxy.index(1, 0))
        view.toggle_index(p.proxy.index(4, 0), extend=True)
        self.assertEqual(p.model.checked_rows(), [1, 2, 3, 4])

    def test_range_and_all_and_reverse(self):
        p = self.make()
        p._set_mode("range")
        self.assertTrue(p.reverse_switch.isEnabled())
        p.start_spin.setValue(2)
        p.end_spin.setValue(4)
        p.reverse_switch.setChecked(True)
        p._accept_choice()
        self.assertEqual(p.choice(), {"mode": "range", "start": 2, "end": 4, "reverse_order": True})
        p = self.make()
        p._set_mode("all")
        p.template_field.setText("%(title)s")
        p._accept_choice()
        self.assertEqual(p.choice()["end"], 6)
        self.assertEqual(p.choice()["naming_template"], "%(title)s")
        p = self.make()
        p._set_mode("selected")
        self.assertFalse(p.reverse_switch.isEnabled())

    def test_bad_template_blocks_accept(self):
        p = self.make()
        p.template_field.setText("../x")
        p._accept_choice()
        self.assertFalse(p.error_label.isHidden())
        self.assertNotEqual(p.result(), QDialog.Accepted)

    def test_range_end_before_start_disables_download(self):
        p = self.make()
        p._set_mode("range")
        p.start_spin.setValue(5)
        p.end_spin.setValue(2)
        self.assertFalse(p.continue_button.isEnabled())

    def test_config_save_load_roundtrip(self):
        p = self.make(selected="")
        p.model.set_checked([1, 3], True)
        p.search.setText("video")
        p.template_field.setText("tpl")
        p.reverse_switch.setChecked(True)
        data = p.configuration_data()
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["selected_entries"], ["id:v1", "id:v3"])
        q = self.make(selected="")
        q.apply_configuration(json.loads(json.dumps(data)))
        self.assertEqual(q.model.checked_rows(), [1, 3])
        self.assertEqual(q.search.text(), "video")
        self.assertEqual(q.template_field.text(), "tpl")
        self.assertTrue(q.reverse_switch.isChecked())

    def test_load_bad_file_shows_error(self):
        p = self.make()
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "c.json"
            f.write_text("{not json", encoding="utf-8")
            with (
                patch("PySide6.QtWidgets.QFileDialog.getOpenFileName", return_value=(str(f), "")),
                patch("PySide6.QtWidgets.QMessageBox.critical") as crit,
            ):
                p._load_configuration()
                crit.assert_called_once()

    def test_load_other_playlist_asks_first(self):
        p = self.make()
        cfg = ps.build_config(
            playlist_title="Other",
            mode="all",
            range_start=1,
            range_end=6,
            selected_keys=[],
            texts={},
            reverse_order=False,
        )
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "c.json"
            f.write_text(json.dumps(cfg), encoding="utf-8")
            with (
                patch("PySide6.QtWidgets.QFileDialog.getOpenFileName", return_value=(str(f), "")),
                patch("PySide6.QtWidgets.QMessageBox.question", return_value=QMessageBox.No),
            ):
                p._load_configuration()
            self.assertEqual(p.scope.value(), "video")
            with (
                patch("PySide6.QtWidgets.QFileDialog.getOpenFileName", return_value=(str(f), "")),
                patch("PySide6.QtWidgets.QMessageBox.question", return_value=QMessageBox.Yes),
            ):
                p._load_configuration()
            self.assertEqual(p.scope.value(), "all")

    def test_thumbnails_load_and_cache_is_bounded(self):
        from ui.pages.panels import ThumbnailCache

        p = self.make()
        url = "https://img.example/0.jpg"
        p.cache.request(url)
        self.assertIsNotNone(p.cache.get(url))
        cache = ThumbnailCache("", None, runner=self._run, fetch=lambda u, proxy="": _png())
        cache.MAX_ITEMS = 5
        for i in range(20):
            cache.request(f"https://x/{i}")
        self.assertLessEqual(len(cache._items), 5)
        bad = ThumbnailCache("", None, runner=self._run, fetch=lambda u, proxy="": None)
        bad.request("https://x/y")
        bad.request("https://x/y")
        self.assertIn("https://x/y", bad._failed)

    def test_failed_entries_selectable(self):
        entries = make_entries(4)
        entries[2] = {"id": "v2", "title": "[Private video]", "availability": "private"}
        from ui.pages.panels import PlaylistPicker

        p = PlaylistPicker("L", 4, "", entries, None)
        self.addCleanup(p.deleteLater)
        p.failed_button.click()
        self.assertEqual(p.model.checked_rows(), [2])

    def test_large_list_is_fast(self):
        from ui.pages.panels import PlaylistPicker

        entries = [{"id": f"i{i}", "title": f"T{i}", "duration": 10} for i in range(5000)]
        t = time.time()
        p = PlaylistPicker("Big", 5000, "", entries, None)
        p.search.setText("T49")
        self.addCleanup(p.deleteLater)
        self.assertLess(time.time() - t, 3.0)
        self.assertEqual(p.proxy.rowCount(), 111)


class ChannelTabTests(PickerBase):
    def test_switch_success_replaces_entries(self):
        p = self.make(is_channel=True, url="https://youtube.com/@x")
        new = make_entries(3)
        with (
            patch(
                "ui.pages.playlist_page._run_background",
                side_effect=lambda fn, *a, on_done=None, on_error=None: on_done({"valid": True, "entries": new}),
            ),
            patch("core.utils.build_channel_tab_url", return_value="u"),
        ):
            p.channel_tabs.setValue("shorts")
        self.assertEqual(len(p.model.entries), 3)
        self.assertEqual(p.total_entries, 3)
        self.assertEqual(p.end_spin.maximum(), 3)

    def test_switch_failure_reverts(self):
        p = self.make(is_channel=True, url="https://youtube.com/@x")
        with (
            patch(
                "ui.pages.playlist_page._run_background",
                side_effect=lambda fn, *a, on_done=None, on_error=None: on_done({"valid": False, "error": "nope"}),
            ),
            patch("core.utils.build_channel_tab_url", return_value="u"),
            patch("PySide6.QtWidgets.QMessageBox.warning") as warn,
        ):
            p.channel_tabs.setValue("streams")
        warn.assert_called_once()
        self.assertEqual(p.channel_tabs.value(), "videos")
        self.assertEqual(len(p.model.entries), 6)
        self.assertTrue(p.channel_tabs.isEnabled())

    def test_video_mode_falls_back_when_not_in_new_tab(self):
        p = self.make(is_channel=True, url="https://youtube.com/@x")
        other = [{"id": "z", "title": "Zed"}]
        with (
            patch(
                "ui.pages.playlist_page._run_background",
                side_effect=lambda fn, *a, on_done=None, on_error=None: on_done({"valid": True, "entries": other}),
            ),
            patch("core.utils.build_channel_tab_url", return_value="u"),
        ):
            p.channel_tabs.setValue("shorts")
        self.assertEqual(p.scope.value(), "all")


class PlaylistRunnerTests(unittest.TestCase):
    def test_default_runner_uses_package_bridge_and_survives_missing_scheduler(self):
        from ui.pages import panels as playlist_page

        errors = []
        with patch.dict(
            sys.modules,
            {
                "ui.system.tools": __import__("types").SimpleNamespace(
                    run_in_background=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no scheduler"))
                )
            },
        ):
            playlist_page._run_background(lambda: 1, on_done=lambda r: None, on_error=errors.append)
        self.assertEqual(errors, ["no scheduler"])


class FormatChoiceRuleTests(unittest.TestCase):
    def test_heights(self):
        self.assertEqual(fc.available_heights(YT), [2160, 1080, 720, 360])
        self.assertEqual(fc.available_heights([]), [])
        self.assertEqual(fc.available_heights(None), [])
        self.assertEqual(
            fc.available_heights(
                [
                    {"vcodec": "none", "height": 720},
                    {"height": None, "vcodec": "avc1"},
                    {"height": "bad", "vcodec": "avc1"},
                    "junk",
                ]
            ),
            [],
        )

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
        self.assertEqual(fc.size_text(5 * 1024**2), "5.0 MB")

    def test_ui_level(self):
        self.assertEqual(fc.normalize_ui_level("Advanced"), "advanced")
        for bad in (None, "", "expert", 5):
            self.assertEqual(fc.normalize_ui_level(bad), "simple")


class FormatPickerTests(unittest.TestCase):
    def make(self, formats=YT, quality="Best", container="Auto"):
        from ui.pages.panels import SimpleFormatPicker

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
        p = self.make(quality="1440p")  # not offered: nearest lower
        self.assertEqual(p.quality(), "1080p")
        p = self.make(quality="144p")  # below everything: lowest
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
        formats = [
            fmt(2160, "vp09.0", ext="webm"),
            fmt(720, "avc1", ext="mp4"),
            {"vcodec": "none", "acodec": "mp4a.40.2"},
            {"vcodec": "none", "acodec": "opus"},
        ]
        p = self.make(formats, "720p", "MP4")
        self.assertEqual(p.container(), "MP4")
        p.chips.setValue("2160p")  # only VP9 at 4K -> MP4 not native...
        # MP4 is still fine because 720 avc1 exists below 2160, so it stays
        self.assertEqual(self.c, [])
        p2 = self.make([fmt(1080, "vp09.0", ext="webm"), {"vcodec": "none", "acodec": "opus"}], "Best", "Auto")
        p2.container_switch.setValue("WebM")
        self.c.clear()
        p2.set_state([fmt(1080, "vp09.0", ext="webm"), {"vcodec": "none", "acodec": "opus"}], "Best", "MP4")
        self.assertEqual(p2.container(), "Auto")  # unavailable MP4 falls back, silently

    def test_states(self):
        from ui.pages.panels import SimpleFormatPicker, make_level_switch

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


class FormatChoiceIntegrationTests(unittest.TestCase):
    """The real DownloaderWindow with one fake checked link."""

    @classmethod
    def setUpClass(cls):
        from unittest.mock import patch

        from PySide6.QtWidgets import QMessageBox

        from ui.toolkit import kit as surfaces
        from ui.toolkit.kit import ButtonEffects

        ButtonEffects.install(app)
        surfaces.install_menu_style(app)
        from ui import main

        cls.patchers = [
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            main_patch("load_settings", return_value={}),
            main_patch("save_settings", return_value=True),
            main_patch("backup_config", return_value=None),
            patch("core.downloads.state_store.save_queue_state", return_value=True),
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
        from ui.pages.panels import VideoTabWidget

        w = self.win
        url = "https://example.com/watch?v=1"
        tab = VideoTabWidget(url)
        tab.check_result = {
            "valid": True,
            "is_playlist": False,
            "formats": formats,
            "resolutions": fc.available_heights(formats),
            "audio_formats": [],
            "info": {"title": "T"},
        }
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
        from core import base as persistence

        out = persistence.validate_settings({"ui_level": "advanced"})
        self.assertEqual(out["ui_level"], "advanced")
        self.assertEqual(persistence.validate_settings({"ui_level": "x"})["ui_level"], "simple")


class PlaylistSelectionFixTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_timestamp_date_is_utc(self):
        """The date comes from UTC, whatever the machine's zone is (simulated, so it also runs on Windows)."""
        from datetime import datetime as real_datetime
        from datetime import timedelta

        from core.downloads import playlist_selection as ps

        class Auckland(real_datetime):  # a machine in UTC+13: naive local conversions shift the date
            @classmethod
            def fromtimestamp(cls, ts, tz=None):
                if tz is None:
                    return real_datetime.fromtimestamp(ts, UTC).replace(tzinfo=None) + timedelta(hours=13)
                return real_datetime.fromtimestamp(ts, tz)

        with patch.object(ps, "datetime", Auckland):
            self.assertEqual(ps.entry_date({"timestamp": 1735689599}), "20241231")  # 23:59:59 UTC on 31 Dec

    def test_range_start_below_one(self):
        from core.downloads import playlist_selection as ps

        with self.assertRaises(ValueError):
            ps.build_choice("range", total=10, start=0, end=5)


class PlaylistAnchorTests(unittest.TestCase):
    def test_shift_click_range_survives_filtering(self):
        from ui.pages.panels import EntryModel, EntryView, SearchProxy

        entries = [{"id": str(i), "title": f"video {i}"} for i in range(10)]
        model = EntryModel(entries)
        proxy = SearchProxy()
        proxy.setSourceModel(model)
        view = EntryView()
        view.setModel(proxy)
        view.toggle_index(proxy.index(5, 0))  # anchor = source row 5
        proxy.set_allowed([2, 3, 5, 7, 8])  # view rows: 2,3,5,7,8
        self.assertEqual(proxy.rowCount(), 5)
        view.toggle_index(proxy.index(4, 0), extend=True)  # source row 8
        self.assertEqual(sorted(model.checked_rows()), [5, 7, 8])

    def test_hidden_anchor_falls_back_to_a_plain_toggle(self):
        from ui.pages.panels import EntryModel, EntryView, SearchProxy

        model = EntryModel([{"id": str(i), "title": f"v{i}"} for i in range(6)])
        proxy = SearchProxy()
        proxy.setSourceModel(model)
        view = EntryView()
        view.setModel(proxy)
        view.toggle_index(proxy.index(1, 0))
        proxy.set_allowed([3, 4])  # anchor row 1 now hidden
        view.toggle_index(proxy.index(1, 0), extend=True)  # source row 4 only
        self.assertEqual(sorted(model.checked_rows()), [1, 4])


class SelectNewOnlyTests(unittest.TestCase):
    ENTRIES = [
        {"id": "a1", "title": "One"},
        {"id": "b2", "title": "Two", "url": "https://www.youtube.com/watch?v=b2"},
        {"id": "c3", "title": "Three", "url": "https://example.com/v/3"},
        {"id": "d4", "title": "Four"},
    ]

    def test_downloaded_indexes_match_by_id_and_url(self):
        from core.downloads import playlist_selection as ps
        from core.utils import normalize_url

        got = ps.downloaded_indexes(self.ENTRIES, {"a1"}, {normalize_url("https://example.com/v/3")})
        self.assertEqual(got, [0, 2])
        self.assertEqual(ps.downloaded_indexes(self.ENTRIES, (), ()), [])
        self.assertEqual(ps.downloaded_indexes([{"title": "no id"}], {"x"}, {"y"}), [])

    def test_picker_selects_only_new_entries(self):
        from ui.pages.panels import PlaylistPicker

        p = PlaylistPicker("L", 4, "", self.ENTRIES, None, known_ids={"a1", "d4"})
        self.addCleanup(p.deleteLater)
        self.assertTrue(p.new_only_button.isEnabled())
        self.assertIn("2 of these", p.new_only_button.toolTip())
        p.model.set_checked([0, 1], True)  # a leftover tick on a downloaded entry
        p._select_new_only()
        self.assertEqual(p.model.checked_rows(), [1, 2])

    def test_button_disabled_when_nothing_downloaded(self):
        from ui.pages.panels import PlaylistPicker

        p = PlaylistPicker("L", 4, "", self.ENTRIES, None)
        self.addCleanup(p.deleteLater)
        self.assertFalse(p.new_only_button.isEnabled())


if __name__ == "__main__":
    unittest.main()
