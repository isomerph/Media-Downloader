"""Regression tests for mixed video/playlist links and playlist-scope choices."""

import os
import json
import tempfile
import unittest
from unittest.mock import patch
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # if UI-related
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

import utils
from dialogs import PlaylistDownloadDialog


class PlaylistUrlResolutionTests(unittest.TestCase):
    def test_follows_playlist_url_wrapper_and_keeps_selected_video(self):
        source_url = "https://www.youtube.com/watch?v=video-2&list=playlist-1"
        playlist_url = "https://www.youtube.com/playlist?list=playlist-1"
        entries = [
            {"id": "video-1", "url": "https://www.youtube.com/watch?v=video-1", "title": "First"},
            {"id": "video-2", "url": "https://www.youtube.com/watch?v=video-2", "title": "Selected"},
            {"id": "video-3", "url": "https://www.youtube.com/watch?v=video-3", "title": "Third"},
        ]
        calls = []

        class FakeYoutubeDL:
            def __init__(self, _options):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def extract_info(self, url, download=False):
                calls.append(url)
                if url == source_url:
                    return {"_type": "url", "ie_key": "YoutubeTab", "url": playlist_url}
                if url == playlist_url:
                    return {
                        "_type": "playlist", "id": "playlist-1", "title": "Playlist",
                        "extractor_key": "YoutubeTab", "entries": entries,
                    }
                return {
                    "id": "video-2", "title": "Selected", "formats": [],
                    "subtitles": {}, "automatic_captions": {},
                }

        with patch.object(utils.yt_dlp, "YoutubeDL", FakeYoutubeDL):
            result = utils.check_link_status(source_url)

        self.assertTrue(result["valid"])
        self.assertTrue(result["is_playlist"])
        self.assertEqual(result["playlist_count"], 3)
        self.assertEqual(result["selected_video_id"], "video-2")
        self.assertEqual(result["selected_video_entry"]["title"], "Selected")
        self.assertEqual(calls[:2], [source_url, playlist_url])


class PlaylistDownloadDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_requires_explicit_choice_before_continue(self):
        dialog = PlaylistDownloadDialog("Playlist", 40, "Selected video")
        self.assertFalse(dialog.all_radio.isChecked())
        self.assertFalse(dialog.continue_button.isEnabled())
        dialog.all_radio.setChecked(True)
        self.assertTrue(dialog.continue_button.isEnabled())
        dialog._accept_choice()
        self.assertEqual(dialog.choice(), {"mode": "all", "start": 1, "end": 40})

    def test_selected_video_choice(self):
        dialog = PlaylistDownloadDialog("Playlist", 40, "Selected video")
        dialog.video_radio.setChecked(True)
        dialog._accept_choice()
        self.assertEqual(dialog.choice(), {"mode": "video"})

    def test_custom_range_choice(self):
        dialog = PlaylistDownloadDialog("Playlist", 40)
        dialog.range_radio.setChecked(True)
        dialog.start_spin.setValue(5)
        dialog.end_spin.setValue(12)
        dialog._accept_choice()
        self.assertEqual(dialog.choice(), {"mode": "range", "start": 5, "end": 12})

    def test_selected_video_is_disabled_when_not_in_playlist(self):
        dialog = PlaylistDownloadDialog("Playlist", 40)
        self.assertFalse(dialog.video_radio.isEnabled())

    def test_select_matching_filters_by_date_duration_title_and_index(self):
        entries = [
            {
                "id": "a", "title": "Keep short", "upload_date": "20240112",
                "duration": 90,
            },
            {
                "id": "b", "title": "Keep long", "upload_date": "20240212",
                "duration": 600,
            },
            {
                "id": "c", "title": "Other", "upload_date": "20240120",
                "duration": 100,
            },
            {"id": "d", "title": "Missing date", "duration": 100},
        ]
        dialog = PlaylistDownloadDialog("Playlist", len(entries), entries=entries)
        dialog.filter_edit.setText("keep")
        dialog.date_from_edit.setText("20240101")
        dialog.date_to_edit.setText("20240131")
        dialog.duration_min_edit.setText("60")
        dialog.duration_max_edit.setText("120")
        dialog.index_from_edit.setText("1")
        dialog.index_to_edit.setText("3")

        dialog._select_matching_entries()

        selected_ids = [
            dialog.selected_list.item(i).data(Qt.UserRole)["id"]
            for i in range(dialog.selected_list.count())
            if dialog.selected_list.item(i).checkState() == Qt.Checked
        ]
        self.assertEqual(selected_ids, ["a"])
        self.assertTrue(dialog.selected_radio.isChecked())
        self.assertIn("4 items", dialog.playlist_stats_label.text())

    def test_invalid_playlist_filter_is_reported(self):
        dialog = PlaylistDownloadDialog("Playlist", 1, entries=[{"title": "One"}])
        dialog.date_from_edit.setText("not-a-date")
        with patch("dialogs.QMessageBox.warning") as warning:
            dialog._select_matching_entries()
        warning.assert_called_once()

    def test_select_failed_only_uses_extractor_failure_markers(self):
        entries = [
            {"id": "ok", "title": "Available", "availability": "public"},
            {"id": "private", "title": "Private", "availability": "private"},
            {"id": "error", "title": "Broken", "error": "Removed"},
            {
                "id": "blocked", "title": "Blocked",
                "status": "available", "availability": "unavailable",
            },
        ]
        dialog = PlaylistDownloadDialog("Playlist", len(entries), entries=entries)

        dialog._select_failed_entries()

        selected_ids = [
            dialog.selected_list.item(i).data(Qt.UserRole)["id"]
            for i in range(dialog.selected_list.count())
            if dialog.selected_list.item(i).checkState() == Qt.Checked
        ]
        self.assertEqual(selected_ids, ["private", "error", "blocked"])

    def test_playlist_filename_template_is_returned_with_choice(self):
        dialog = PlaylistDownloadDialog("Playlist", 2)
        dialog.all_radio.setChecked(True)
        dialog.naming_template_edit.setText("%(playlist_index)03d - %(title)s.%(ext)s")

        dialog._accept_choice()

        self.assertEqual(
            dialog.choice()["naming_template"],
            "%(playlist_index)03d - %(title)s.%(ext)s",
        )

    def test_configuration_save_and_load_restores_filters_selection_and_template(self):
        entries = [
            {"id": "one", "title": "One", "upload_date": "20240101", "duration": 12},
            {"id": "two", "title": "Two", "upload_date": "20240102", "duration": 24},
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "playlist.json")
            source = PlaylistDownloadDialog("Playlist", 2, entries=entries)
            source.selected_list.item(0).setCheckState(Qt.Unchecked)
            source.selected_list.item(1).setCheckState(Qt.Checked)
            source.range_radio.setChecked(True)
            source.start_spin.setValue(2)
            source.end_spin.setValue(2)
            source.filter_edit.setText("Two")
            source.date_from_edit.setText("20240101")
            source.naming_template_edit.setText("%(title)s.%(ext)s")
            with patch("dialogs.QFileDialog.getSaveFileName", return_value=(path, "")):
                source._save_configuration()
            with open(path, encoding="utf-8") as config_file:
                saved = json.load(config_file)
            self.assertEqual(saved["schema_version"], 1)
            self.assertEqual(saved["selected_entries"], ["id:two"])
            self.assertEqual(saved["selection_mode"], "range")
            self.assertEqual(saved["range_start"], 2)
            self.assertEqual(saved["range_end"], 2)

            restored = PlaylistDownloadDialog("Playlist", 2, entries=entries)
            with patch("dialogs.QFileDialog.getOpenFileName", return_value=(path, "")):
                restored._load_configuration()

        self.assertEqual(restored.filter_edit.text(), "Two")
        self.assertEqual(restored.date_from_edit.text(), "20240101")
        self.assertEqual(restored.naming_template_edit.text(), "%(title)s.%(ext)s")
        self.assertEqual(restored.selected_list.item(1).checkState(), Qt.Checked)
        self.assertTrue(restored.range_radio.isChecked())
        self.assertEqual(restored.start_spin.value(), 2)
        self.assertEqual(restored.end_spin.value(), 2)

class UrlPreviewProxyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_dialog_passes_proxy_to_batch(self):
        # URLPreviewDialog does NOT call _preview_url_batch directly -
        # it passes it as the first positional argument to
        # run_in_background, which is what actually invokes it on the
        # worker thread. Patching _preview_url_batch therefore replaces
        # a name that is only ever handed to run_in_background, and the
        # mock's .call_args stays None. Patch run_in_background instead
        # and assert on the function, URL list, and proxy it received.
        from dialogs import URLPreviewDialog
        import dialogs as dialogs_module
        with patch("dialogs.run_in_background") as run:
            URLPreviewDialog(["https://a.test/x"], proxy="http://p.example:8080")
        args, kwargs = run.call_args
        # run_in_background(fn, urls, proxy, on_done=...)
        self.assertIs(args[0], dialogs_module._preview_url_batch)
        self.assertEqual(args[1], ["https://a.test/x"])
        self.assertEqual(args[2], "http://p.example:8080")

if __name__ == "__main__":
    unittest.main()