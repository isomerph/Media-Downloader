"""
Part 4 tests: core/playlist_selection (Qt-free rules) and ui/playlist_page.

Runs offscreen. Thumbnail fetches and channel-tab loads are replaced with
synchronous fakes, so nothing touches the network.
"""

import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["MD_REDUCED_MOTION"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "ui"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _qt_test_setup  # noqa: F401

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

import ui.motion
import ui.theme
from core import playlist_selection as ps

app = None


def setUpModule():
    global app
    import ui.ui_kit
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(ui.theme.build_stylesheet("light"))
    ui.ui_kit.set_theme("light")
    ui.motion.reset_cache()


def _png() -> bytes:
    from PySide6.QtCore import QBuffer, QByteArray
    image = QImage(16, 9, QImage.Format_RGB32)
    image.fill(QColor("#336699"))
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QBuffer.WriteOnly)
    image.save(buf, "PNG")
    return bytes(data)


def make_entries(n=6):
    out = []
    for i in range(n):
        out.append({
            "id": f"v{i}", "title": f"Video {i}", "duration": 60 * (i + 1),
            "upload_date": f"2024030{i + 1}",
            "thumbnail": f"https://img.example/{i}.jpg",
        })
    return out


class SelectionRules(unittest.TestCase):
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
        self.assertEqual(c, {"mode": "all", "start": 1, "end": 5,
                             "naming_template": "x", "reverse_order": True})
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
        cfg = ps.build_config(playlist_title="P", mode="selected", range_start=1, range_end=5,
                              selected_keys=["id:a"], texts={"title_filter": "q"}, reverse_order=True)
        parsed = ps.parse_config(cfg, 5)
        self.assertEqual(parsed["selected_keys"], {"id:a"})
        self.assertEqual(parsed["texts"]["title_filter"], "q")
        for bad in ({}, {**cfg, "schema_version": 2}, {**cfg, "selection_mode": "zzz"},
                    {**cfg, "range_end": 99}, {**cfg, "selected_entries": [1]}):
            with self.assertRaises(ValueError):
                ps.parse_config(bad, 5)

    def test_thumbnail_url_rules(self):
        self.assertIsNone(ps.fetch_thumbnail_bytes("file:///etc/passwd"))
        self.assertIsNone(ps.entry_thumbnail_url({}))


class PickerBase(unittest.TestCase):
    def make(self, n=6, selected="Video 1", **kw):
        from ui.playlist_page import PlaylistPicker, ThumbnailCache
        cache = ThumbnailCache("", None, runner=self._run, fetch=lambda url, proxy="": _png())
        picker = PlaylistPicker("My list", n, selected, make_entries(n), None,
                                thumbnail_cache=cache, **kw)
        self.addCleanup(picker.deleteLater)
        return picker

    @staticmethod
    def _run(fn, *args, on_done=None, on_error=None):
        on_done(fn(*args))


class PickerTests(PickerBase):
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
            with patch("playlist_page.QFileDialog.getOpenFileName", return_value=(str(f), "")), \
                 patch("playlist_page.QMessageBox.critical") as crit:
                p._load_configuration()
                crit.assert_called_once()

    def test_load_other_playlist_asks_first(self):
        p = self.make()
        cfg = ps.build_config(playlist_title="Other", mode="all", range_start=1, range_end=6,
                              selected_keys=[], texts={}, reverse_order=False)
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "c.json"
            f.write_text(json.dumps(cfg), encoding="utf-8")
            with patch("playlist_page.QFileDialog.getOpenFileName", return_value=(str(f), "")), \
                 patch("playlist_page.QMessageBox.question", return_value=QMessageBox.No):
                p._load_configuration()
            self.assertEqual(p.scope.value(), "video")
            with patch("playlist_page.QFileDialog.getOpenFileName", return_value=(str(f), "")), \
                 patch("playlist_page.QMessageBox.question", return_value=QMessageBox.Yes):
                p._load_configuration()
            self.assertEqual(p.scope.value(), "all")

    def test_thumbnails_load_and_cache_is_bounded(self):
        from ui.playlist_page import ThumbnailCache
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
        from ui.playlist_page import PlaylistPicker
        p = PlaylistPicker("L", 4, "", entries, None)
        self.addCleanup(p.deleteLater)
        p.failed_button.click()
        self.assertEqual(p.model.checked_rows(), [2])

    def test_large_list_is_fast(self):
        import time
        from ui.playlist_page import PlaylistPicker
        entries = [{"id": f"i{i}", "title": f"T{i}", "duration": 10} for i in range(5000)]
        t = time.time()
        p = PlaylistPicker("Big", 5000, "", entries, None)
        p.search.setText("T49")
        self.addCleanup(p.deleteLater)
        self.assertLess(time.time() - t, 3.0)
        self.assertEqual(p.proxy.rowCount(), 111)


class ChannelTabs(PickerBase):
    def test_switch_success_replaces_entries(self):
        p = self.make(is_channel=True, url="https://youtube.com/@x")
        new = make_entries(3)
        with patch("playlist_page._run_background", side_effect=lambda fn, *a, on_done=None, on_error=None:
                   on_done({"valid": True, "entries": new})), \
             patch("core.utils.build_channel_tab_url", return_value="u"):
            p.channel_tabs.setValue("shorts")
        self.assertEqual(len(p.model.entries), 3)
        self.assertEqual(p.total_entries, 3)
        self.assertEqual(p.end_spin.maximum(), 3)

    def test_switch_failure_reverts(self):
        p = self.make(is_channel=True, url="https://youtube.com/@x")
        with patch("playlist_page._run_background", side_effect=lambda fn, *a, on_done=None, on_error=None:
                   on_done({"valid": False, "error": "nope"})), \
             patch("core.utils.build_channel_tab_url", return_value="u"), \
             patch("playlist_page.QMessageBox.warning") as warn:
            p.channel_tabs.setValue("streams")
        warn.assert_called_once()
        self.assertEqual(p.channel_tabs.value(), "videos")
        self.assertEqual(len(p.model.entries), 6)
        self.assertTrue(p.channel_tabs.isEnabled())

    def test_video_mode_falls_back_when_not_in_new_tab(self):
        p = self.make(is_channel=True, url="https://youtube.com/@x")
        other = [{"id": "z", "title": "Zed"}]
        with patch("playlist_page._run_background", side_effect=lambda fn, *a, on_done=None, on_error=None:
                   on_done({"valid": True, "entries": other})), \
             patch("core.utils.build_channel_tab_url", return_value="u"):
            p.channel_tabs.setValue("shorts")
        self.assertEqual(p.scope.value(), "all")

class Runner(unittest.TestCase):
    def test_default_runner_uses_package_bridge_and_survives_missing_scheduler(self):
        import ui.playlist_page
        errors = []
        with patch.dict(sys.modules, {"ui.qt_bridge": __import__("types").SimpleNamespace(
                run_in_background=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no scheduler")))}):
            ui.playlist_page._run_background(lambda: 1, on_done=lambda r: None, on_error=errors.append)
        self.assertEqual(errors, ["no scheduler"])


if __name__ == "__main__":
    unittest.main()