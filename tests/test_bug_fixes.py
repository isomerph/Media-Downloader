"""Tests for the audit fixes: output paths, Verifying restore, in-place audio
safety, completion countdown, private folder, playlist shift-click anchor."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["MD_REDUCED_MOTION"] = "1"
import _qt_test_setup  # noqa: F401

from PySide6.QtWidgets import QApplication

import theme
import ui_kit

app = None


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet("light"))
    ui_kit.set_theme("light")


class OutputPathTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_free_name_is_kept(self):
        from core.output_paths import unique_output_path
        used = set()
        self.assertEqual(unique_output_path(self.dir, "a/song.mp3", used).name, "song.mp3")
        self.assertIn("song.mp3", used)

    def test_existing_file_on_disk_is_never_reused(self):
        from core.output_paths import unique_output_path
        (self.dir / "song.mp3").write_bytes(b"x")
        (self.dir / "song_1.mp3").write_bytes(b"x")
        self.assertEqual(unique_output_path(self.dir, "song.mp3", set()).name, "song_2.mp3")

    def test_same_batch_names_still_deduplicated(self):
        from core.output_paths import unique_output_path
        used = set()
        names = [unique_output_path(self.dir, "x/song.mp3", used).name for _ in range(3)]
        self.assertEqual(names, ["song.mp3", "song_1.mp3", "song_2.mp3"])

    def test_output_folder_equal_to_source_folder_never_returns_the_source(self):
        from core.output_paths import unique_output_path
        src = self.dir / "song.mp3"
        src.write_bytes(b"x")
        self.assertNotEqual(unique_output_path(self.dir, str(src), set()), src)

    def test_video_dialog_helper_uses_it(self):
        from video_processing_dialog import VideoProcessingDialog
        (self.dir / "a.mp4").write_bytes(b"x")
        fake = type("F", (), {"_current_out": str(self.dir), "_used_output_names": set()})()
        out = VideoProcessingDialog._unique_output_path(fake, "somewhere/a.mp4")
        self.assertEqual(Path(out).name, "a_1.mp4")


class VerifyingRestoreTests(unittest.TestCase):
    def test_verifying_item_is_restored_as_queued(self):
        from core.queue_manager import QueueManager
        from core.scheduler import SynchronousScheduler
        manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(manager.shutdown, 200)
        state = {"version": 1, "timestamp": 0, "pending_ids": [], "skipped_private": 0, "items": {
            "1": {"status": "Verifying", "url": "https://example.com/v", "title": "T",
                  "folder": tempfile.gettempdir(), "options": {}, "website": "x", "priority": 0},
        }}
        restored, _ = manager.restore_state(state)
        self.assertEqual(restored, 1)              # before the fix this was 0
        # Re-queued like any interrupted download; the scheduler may already
        # have started it, so "Downloading" is fine too - but never "Verifying".
        self.assertIn(next(iter(manager.queue_items.values()))["status"], ("Queued", "Downloading"))


def _make_audio(path, seconds=2):
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
         "-c:a", "flac", str(path)], check=True)


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
class InPlaceAudioTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.file = self.dir / "a.flac"
        _make_audio(self.file)
        self.before = self.file.read_bytes()

    def _options(self, **kw):
        from core.audio_processing import AudioProcessingOptions
        return AudioProcessingOptions(write_replaygain=True, volume_db=6.0, **kw)

    def _leftovers(self):
        return sorted(p.name for p in self.dir.iterdir() if p.name != "a.flac")

    def test_failed_tagging_leaves_original_untouched(self):
        from core import audio_processing as ap
        with patch.object(ap, "_write_replaygain_tags",
                          return_value={"ok": False, "error": "boom", "aborted": False}):
            result = ap.run_audio_processing(self._options(), str(self.file), str(self.file))
        self.assertFalse(result["ok"])
        self.assertEqual(self.file.read_bytes(), self.before)
        self.assertEqual(self._leftovers(), [])

    def test_failed_analysis_leaves_original_untouched(self):
        from core import audio_processing as ap
        with patch.object(ap, "measure_replaygain",
                          return_value={"ok": False, "error": "x", "aborted": False}):
            result = ap.run_audio_processing(self._options(), str(self.file), str(self.file))
        self.assertFalse(result["ok"])
        self.assertEqual(self.file.read_bytes(), self.before)
        self.assertEqual(self._leftovers(), [])

    def test_success_replaces_original(self):
        from core import audio_processing as ap
        result = ap.run_audio_processing(self._options(), str(self.file), str(self.file))
        self.assertTrue(result["ok"], result)
        self.assertNotEqual(self.file.read_bytes(), self.before)
        self.assertEqual(self._leftovers(), [])

    def test_trim_then_fade_reports_tag_failure_and_keeps_original(self):
        from core import audio_processing as ap
        options = self._options(trim_silence=True, fade_out_seconds=0.5)
        with patch.object(ap, "_write_replaygain_tags",
                          return_value={"ok": False, "error": "boom", "aborted": False}):
            result = ap.run_audio_processing(options, str(self.file), str(self.file))
        self.assertFalse(result["ok"])
        self.assertEqual(self.file.read_bytes(), self.before)
        self.assertEqual(self._leftovers(), [])


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QMessageBox
        import surfaces
        from kit_base import ButtonEffects
        ButtonEffects.install(app)
        surfaces.install_menu_style(app)
        import main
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

    @classmethod
    def tearDownClass(cls):
        cls.win._force_exit = True
        for p in cls.patchers:
            p.stop()
        cls.win.close()

    def test_private_download_goes_to_hidden_folder(self):
        from core.constants import PRIVATE_DOWNLOAD_DIR_NAME
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        self.win.folder_edit.setText(str(folder))
        self.assertEqual(self.win._effective_base_folder(True), folder / PRIVATE_DOWNLOAD_DIR_NAME)
        self.assertTrue((folder / PRIVATE_DOWNLOAD_DIR_NAME).is_dir())
        self.assertEqual(self.win._effective_base_folder(False), folder)

    def test_base_folder_follows_a_changed_folder_box(self):
        a, b = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, a, True)
        self.addCleanup(shutil.rmtree, b, True)
        self.win.folder_edit.setText(str(a))
        self.win.folder_edit.setText(str(b))     # what a site profile does
        self.assertEqual(self.win._effective_base_folder(False), b)

    def test_countdown_survives_only_while_idle_and_unchanged(self):
        w = self.win
        w.settings["completion_action"] = "shutdown"
        w.queue_manager.queue_items.clear()
        self.assertTrue(w._completion_still_valid("shutdown"))
        w.queue_manager.queue_items["x"] = {"status": "Queued"}
        self.assertFalse(w._completion_still_valid("shutdown"))
        w.queue_manager.queue_items["x"] = {"status": "Completed"}
        self.assertTrue(w._completion_still_valid("shutdown"))
        w.settings["completion_action"] = "none"
        self.assertFalse(w._completion_still_valid("shutdown"))
        w.queue_manager.queue_items.clear()

    def test_new_work_cancels_the_countdown_and_nothing_is_executed(self):
        w = self.win
        w.settings["completion_action"] = "shutdown"
        w.queue_manager.queue_items.clear()
        w._on_queue_complete()
        self.assertTrue(w._completion_action_timer.isActive())
        w.queue_manager.queue_items["x"] = {"status": "Downloading"}
        with patch("subprocess.Popen") as popen:
            w._completion_action_remaining = 1
            w._tick_completion_action()
            w._completion_action_kind = "shutdown"
            w._execute_completion_action()
            popen.assert_not_called()
        self.assertFalse(w._completion_action_timer.isActive())
        w.queue_manager.queue_items.clear()
        w.settings["completion_action"] = "none"


class PlaylistAnchorTests(unittest.TestCase):
    def test_shift_click_range_survives_filtering(self):
        from playlist_page import EntryModel, EntryView, SearchProxy
        entries = [{"id": str(i), "title": f"video {i}"} for i in range(10)]
        model = EntryModel(entries)
        proxy = SearchProxy()
        proxy.setSourceModel(model)
        view = EntryView()
        view.setModel(proxy)
        view.toggle_index(proxy.index(5, 0))                  # anchor = source row 5
        proxy.set_allowed([2, 3, 5, 7, 8])                    # view rows: 2,3,5,7,8
        self.assertEqual(proxy.rowCount(), 5)
        view.toggle_index(proxy.index(4, 0), extend=True)     # source row 8
        self.assertEqual(sorted(model.checked_rows()), [5, 7, 8])

    def test_hidden_anchor_falls_back_to_a_plain_toggle(self):
        from playlist_page import EntryModel, EntryView, SearchProxy
        model = EntryModel([{"id": str(i), "title": f"v{i}"} for i in range(6)])
        proxy = SearchProxy()
        proxy.setSourceModel(model)
        view = EntryView()
        view.setModel(proxy)
        view.toggle_index(proxy.index(1, 0))
        proxy.set_allowed([3, 4])                             # anchor row 1 now hidden
        view.toggle_index(proxy.index(1, 0), extend=True)     # source row 4 only
        self.assertEqual(sorted(model.checked_rows()), [1, 4])


if __name__ == "__main__":
    unittest.main()