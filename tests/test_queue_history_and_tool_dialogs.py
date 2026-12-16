"""Queue widget, history, link cards, video tab and the media tool dialogs."""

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

import csv
import os
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock
from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QApplication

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


class DialogEscapeTests(unittest.TestCase):
    def _check(self, cls):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QMessageBox

        d = cls()
        self.addCleanup(d.deleteLater)
        d.show()
        d._running = True
        d._abort_event = threading.Event()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            QTest.keyClick(d, Qt.Key_Escape)
        self.assertFalse(d._abort_event.is_set())
        self.assertTrue(d.isVisible())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            QTest.keyClick(d, Qt.Key_Escape)
        self.assertTrue(d._abort_event.is_set())  # Escape now cancels the worker
        self.assertFalse(d.isVisible())

    def test_audio_dialog(self):
        from ui.system.tools import AudioProcessingDialog

        self._check(AudioProcessingDialog)

    def test_video_dialog(self):
        from ui.system.tools import VideoProcessingDialog

        self._check(VideoProcessingDialog)

    def test_idle_dialog_closes_without_prompt(self):
        from PySide6.QtWidgets import QMessageBox

        from ui.system.tools import AudioProcessingDialog

        d = AudioProcessingDialog()
        self.addCleanup(d.deleteLater)
        d.show()
        with patch.object(QMessageBox, "question") as ask:
            d.reject()
            ask.assert_not_called()
        self.assertFalse(d.isVisible())


class StaleResultTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.file = self.dir / "a.mp4"
        self.file.write_bytes(b"x")

    def test_old_probe_result_is_dropped_after_the_path_changes(self):
        from ui.dialogs import media_tools_dialog as mtd

        captured = []
        with patch.object(mtd, "run_in_background", side_effect=lambda fn, *a, **kw: captured.append(kw)):
            d = mtd.FFprobeDialog()
            self.addCleanup(d.deleteLater)
            d.path_edit.setText(str(self.file))
            d._run()
            self.assertFalse(d.run_button.isEnabled())
            d.path_edit.setText(str(self.dir / "other.mp4"))  # user edits the path
            self.assertTrue(d.run_button.isEnabled())
            captured[0]["on_done"]({"streams": []})  # late answer for the OLD file
            self.assertIsNone(d.probe_data)
            self.assertFalse(d.export_button.isEnabled())
            d.path_edit.setText(str(self.file))
            d._run()
            captured[1]["on_done"]({"streams": []})
            self.assertEqual(d.probe_data, {"streams": []})
            self.assertTrue(d.export_button.isEnabled())

    def test_old_duplicate_scan_is_dropped_after_the_folder_changes(self):
        from ui.dialogs import media_tools_dialog as mtd

        captured = []
        with patch.object(mtd, "run_in_background", side_effect=lambda fn, *a, **kw: captured.append(kw)):
            d = mtd.DuplicateFilesDialog()
            self.addCleanup(d.deleteLater)
            with patch.object(d, "_show_results") as shown:
                d.folder_edit.setText(str(self.dir))
                d._scan()
                d.folder_edit.setText(str(self.dir / "elsewhere"))
                self.assertTrue(d.scan_button.isEnabled())
                captured[0]["on_done"]({"groups": []})  # answer for the OLD folder
                shown.assert_not_called()
                d.folder_edit.setText(str(self.dir))
                d._scan()
                captured[1]["on_done"]({"groups": []})
                shown.assert_called_once()


class VideoDialogProbeTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.files = []
        for name in ("a.mp4", "b.mkv"):
            p = self.dir / name
            p.write_bytes(b"x")
            self.files.append(str(p))

    def test_estimate_never_probes_on_the_ui_thread(self):
        from ui.dialogs import video_processing_dialog as vpd

        captured = []
        with (
            patch.object(vpd, "probe_video_info") as probe,
            patch.object(vpd, "run_in_background", side_effect=lambda fn, *a, **kw: captured.append((fn, a, kw))),
        ):
            d = vpd.VideoProcessingDialog()
            self.addCleanup(d.deleteLater)
            d._files = [self.files[0]]
            d._refresh_estimate()
            probe.assert_not_called()
            self.assertIn("reading", d.estimate_label.text())
            self.assertEqual(len(captured), 1)
            d._refresh_estimate()  # still pending: no second probe
            self.assertEqual(len(captured), 1)
            captured[0][2]["on_done"]({"duration": 60.0, "bitrate_kbps": 4000})
            self.assertIn("Estimated output size: ~", d.estimate_label.text())
            d._refresh_estimate()  # now cached
            self.assertEqual(len(captured), 1)

    def test_batch_label_says_first_file(self):
        from ui.dialogs import video_processing_dialog as vpd

        with patch.object(vpd, "run_in_background"):
            d = vpd.VideoProcessingDialog()
            self.addCleanup(d.deleteLater)
            d._files = list(self.files)
            key = d._probe_key(self.files[0])
            d._probe_cache[key] = {"duration": 60.0, "bitrate_kbps": 4000}
            d._refresh_estimate()
            self.assertIn("first file", d.estimate_label.text())

    def test_quality_warning_checks_every_file(self):
        from ui.dialogs import video_processing_dialog as vpd

        with patch.object(vpd, "run_in_background"):
            d = vpd.VideoProcessingDialog()
            self.addCleanup(d.deleteLater)
            d._files = list(self.files)
            infos = {self.files[0]: {"vcodec": "copyable"}, self.files[1]: {"vcodec": "needs-reencode"}}
            with (
                patch.object(d, "_has_any_effect", return_value=True),
                patch.object(vpd, "probe_video_info", side_effect=lambda p, timeout=10: infos[p]),
                patch.object(vpd, "can_stream_copy", side_effect=lambda o, info: info["vcodec"] == "copyable"),
                patch.object(d, "_confirm_quality_loss", return_value=False) as confirm,
            ):
                d._run()
                confirm.assert_called_once()  # the SECOND file triggers the warning
            self.assertFalse(d._running)


class ModuleIdentityTests(unittest.TestCase):
    def test_gallery_and_history(self):
        ui_dir = Path(__file__).resolve().parent.parent / "src" / "ui"
        self.assertIn("install_menu_style(app)", (ui_dir / "toolkit" / "ui_gallery.py").read_text(encoding="utf-8"))
        self.assertIn(
            'tr("Export history", "HistoryWidget"), "download_history.csv"',
            (ui_dir / "queue_view" / "lists_history.py").read_text(encoding="utf-8"),
        )


class QueueHistoryDialogTests(unittest.TestCase):
    def test_chip_check_returns(self):
        from ui.toolkit.kit import ChipGroup

        g = ChipGroup(exclusive=True)
        g.addChip("a", "A", checked=True)
        g.addChip("b", "B")
        c = g.chip("a")
        c.click()
        app.processEvents()
        self.assertTrue(c.isChecked())
        self.assertAlmostEqual(c._check.value, 1.0)

    def test_mixed_selection_only_removes_recorded(self):
        from ui.queue_view import lists as qw

        items = {
            "a": {"status": "Queued", "url": "u1", "options": {}, "title": "A"},
            "b": {"status": "Downloading", "url": "u2", "options": {}, "title": "B"},
        }
        fake = MagicMock()
        fake.manager.get_item.side_effect = items.get
        qw.QueueWidget._remove_items_with_undo(fake, ["a", "b"], "Removed")
        removed = [c.args[0] for c in fake.manager.remove_item.call_args_list]
        self.assertEqual(removed, ["a"])

    def test_cancel_of_waiting_items_goes_through_undo_and_running_ones_are_cancelled(self):
        from ui.queue_view import lists as qw

        items = {
            "q": {"status": "Queued", "url": "u1", "options": {}, "title": "Q"},
            "p": {"status": "Paused", "url": "u2", "options": {}, "title": "P"},
            "d": {"status": "Downloading", "url": "u3", "options": {}, "title": "D"},
        }
        fake = MagicMock()
        fake.manager.get_item.side_effect = items.get
        qw.QueueWidget._cancel_with_undo(fake, ["q", "p", "d"])
        fake.manager.cancel_item.assert_called_once_with("d")  # only the running one is cancelled directly
        fake._remove_items_with_undo.assert_called_once()
        self.assertEqual(fake._remove_items_with_undo.call_args.args[0], ["q", "p"])

    def test_retry_with_passes_overrides_to_manager(self):
        from ui.queue_view import lists as qw

        fake = MagicMock()
        fake.manager.get_item.return_value = {"options": {"proxy": "http://p"}, "status": "Failed"}
        qw.QueueWidget._retry_with(fake, "a", "no_proxy")
        fake.manager.retry_item.assert_called_once_with("a", option_overrides={"proxy": ""})
        fake.manager.retry_item.reset_mock()
        fake.manager.get_item.return_value = {"options": {}, "status": "Failed"}
        qw.QueueWidget._retry_with(fake, "a", "no_proxy")  # nothing to drop: no retry
        fake.manager.retry_item.assert_not_called()

    def test_retry_with_menu_lists_proxy_and_cookie_entries(self):
        from PySide6.QtWidgets import QMenu

        from ui.queue_view import lists as qw

        fake = MagicMock()
        menu = QMenu()
        profiles = [{"name": "Work", "source": "Browser", "browser": "firefox"}]
        with patch("core.base.load_cookie_profiles", return_value=profiles):
            qw.QueueWidget._add_retry_with_menu(fake, menu, "a", {"options": {"proxy": "http://p"}})
        sub = menu.actions()[0].menu()
        labels = [a.text() for a in sub.actions()]
        self.assertEqual(labels[:4], ["Best available quality", "Audio only", "A new link...", "No proxy"])
        self.assertEqual(labels[4], "Cookie profile")
        self.assertEqual(sub.actions()[4].menu().actions()[0].text(), "Work")
        fake2 = MagicMock()
        menu2 = QMenu()
        with patch("core.base.load_cookie_profiles", return_value=[]):
            qw.QueueWidget._add_retry_with_menu(fake2, menu2, "a", {"options": {}})
        self.assertEqual(
            [a.text() for a in menu2.actions()[0].menu().actions()],
            ["Best available quality", "Audio only", "A new link..."],
        )

    def test_link_card_failure_shows_reason_and_fix(self):
        from core.utils import categorize_error
        from ui.queue_view.lists import LinkCard

        card = LinkCard("https://example.com/x")
        self.addCleanup(card.deleteLater)
        msg = next(
            m
            for m in (
                "Unable to extract video data",
                "ERROR: Unable to extract uploader id",
                "Unable to extract initial player response",
            )
            if categorize_error(m)["category"] == "extraction"
        )
        got = []
        card.fix_requested.connect(lambda u, a: got.append((u, a)))
        card.set_result({"valid": False, "error": msg})
        self.assertTrue(card.fix_btn.isVisibleTo(card))
        self.assertEqual(card.title_label.text(), "Extraction Error")
        card.fix_btn.click()
        self.assertEqual(got, [("https://example.com/x", "update_ytdlp")])
        card.set_result({"valid": False, "error": "protected by DRM"})
        self.assertFalse(card.fix_btn.isVisibleTo(card))
        card.set_result({"valid": True, "info": {"title": "T"}, "website": "w"})
        self.assertFalse(card.fix_btn.isVisibleTo(card))
        self.assertEqual(card.title_label.text(), "T")

    def test_link_card_pulses_only_while_checking(self):
        from ui.queue_view.lists import LinkCard
        from ui.toolkit import kit as motion

        card = LinkCard("https://e.com/p")
        self.addCleanup(card.deleteLater)
        os.environ["MD_REDUCED_MOTION"] = "0"
        motion.reset_cache()
        try:
            card.set_checking()
            self.assertIsNotNone(card._pulse)
            self.assertIsNotNone(card.title_label.graphicsEffect())
            card.set_checking()  # a second check doesn't stack animations
            card.set_result({"valid": True, "info": {"title": "T"}})
            self.assertIsNone(card._pulse)
            self.assertIsNone(card.title_label.graphicsEffect())
            os.environ["MD_REDUCED_MOTION"] = "1"
            motion.reset_cache()
            card.set_checking()
            self.assertIsNone(getattr(card, "_pulse", None))
        finally:
            os.environ["MD_REDUCED_MOTION"] = "1"
            motion.reset_cache()

    def test_arrow_keys_move_focus_between_cards(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QVBoxLayout, QWidget

        from ui.queue_view.lists import LinkCard

        host = QWidget()
        self.addCleanup(host.deleteLater)
        lay = QVBoxLayout(host)
        cards = [LinkCard(f"https://e.com/{i}") for i in range(3)]
        for c in cards:
            lay.addWidget(c)
        host.show()
        app.processEvents()
        cards[0].setFocus()
        QTest.keyClick(cards[0], Qt.Key_Down)
        self.assertIs(app.focusWidget(), cards[1])
        QTest.keyClick(cards[1], Qt.Key_End)
        self.assertIs(app.focusWidget(), cards[2])
        QTest.keyClick(cards[2], Qt.Key_Up)
        self.assertIs(app.focusWidget(), cards[1])
        QTest.keyClick(cards[1], Qt.Key_Home)
        self.assertIs(app.focusWidget(), cards[0])
        QTest.keyClick(cards[0], Qt.Key_Up)  # at the top: stays put
        self.assertIs(app.focusWidget(), cards[0])

    def test_bulk_buckets_and_actions(self):
        from ui.queue_view import lists as qw

        items = {
            "q": {"status": "Queued"},
            "d": {"status": "Downloading"},
            "v": {"status": "Verifying"},
            "p": {"status": "Paused"},
            "f": {"status": "Failed"},
            "c": {"status": "Canceled"},
            "x": {"status": "Done"},
        }
        fake = MagicMock()
        fake.manager.get_item.side_effect = items.get
        b = qw.QueueWidget._bulk_buckets(fake, list(items) + ["gone"])
        self.assertEqual(b["queued"], ["q"])
        self.assertEqual(sorted(b["active"]), ["d", "v"])
        self.assertEqual((b["paused"], b["failed"], b["canceled"], b["done"]), (["p"], ["f"], ["c"], ["x"]))
        qw.QueueWidget._bulk_set_priority(fake, ["q", "r"], "High")
        self.assertEqual(
            [c.args for c in fake.manager.set_item_priority.call_args_list], [("q", "High"), ("r", "High")]
        )
        qw.QueueWidget._bulk_retry(fake, ["f", "c"])
        self.assertEqual([c.args[0] for c in fake.manager.retry_item.call_args_list], ["f", "c"])

    def test_bulk_menu_offers_only_applicable_actions(self):
        from ui.queue_view import lists as qw

        items = {"q": {"status": "Queued", "url": "u1"}, "f": {"status": "Failed", "url": "u2"}}
        fake = MagicMock()
        fake.manager.get_item.side_effect = items.get
        fake._bulk_buckets = lambda ids: qw.QueueWidget._bulk_buckets(fake, ids)
        texts = []
        from PySide6.QtWidgets import QMenu

        class RecordingMenu(QMenu):
            def __init__(self, parent=None):
                super().__init__()

            def exec(self, pos=None):
                texts.extend(a.text() for a in self.actions())

        with patch("ui.queue_view.lists_queue_state.QMenu", RecordingMenu):
            qw.QueueWidget._show_bulk_menu(fake, ["q", "f"], None)
        joined = " | ".join(texts)
        self.assertIn("2 items selected", joined)
        self.assertIn("Set priority (1 queued)", joined)
        self.assertIn("Retry 1 failed/canceled", joined)
        self.assertIn("Cancel 1", joined)
        self.assertIn("Remove 2", joined)
        self.assertNotIn("Pause", joined)
        self.assertNotIn("Resume", joined)

    def test_queue_enter_and_ctrl_r_shortcuts(self):
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent

        from ui.queue_view import lists as qw

        fake = MagicMock()
        fake._selected_item_ids.return_value = ["f"]
        fake.manager.get_item.return_value = {"status": "Failed"}
        fake._bulk_buckets = lambda ids: {"failed": ["f"], "canceled": []}

        def press(key, mods=Qt.NoModifier):
            return qw.QueueWidget.eventFilter(fake, fake.tree, QKeyEvent(QEvent.KeyPress, key, mods))

        self.assertTrue(press(Qt.Key_Return))
        fake._show_error_details.assert_called_once_with("f")
        self.assertTrue(press(Qt.Key_R, Qt.ControlModifier))
        fake._bulk_retry.assert_called_once_with(["f"])
        with patch("ui.queue_view.lists_queue_build.open_file") as opener:
            fake.manager.get_item.return_value = {"status": "Done", "file_path": "/x.mp4"}
            self.assertTrue(press(Qt.Key_Return))
            opener.assert_called_once_with("/x.mp4")

    def test_copy_metadata_keeps_typed_values(self):
        from PySide6.QtWidgets import QFileDialog

        from ui.dialogs import media_tools_dialog as mtd

        d = mtd.MetadataEditorDialog()
        self.addCleanup(d.deleteLater)
        captured = {}

        def fake_run(fn, path, on_done=None, on_error=None, pool=None):
            captured["done"] = on_done

        with (
            patch.object(mtd, "run_in_background", side_effect=fake_run),
            patch.object(QFileDialog, "getOpenFileName", return_value=("/tmp/x.mp3", "")),
        ):
            d._copy_metadata_from_file()
        d.metadata_edits["title"].setText("my title")  # typed while the probe runs
        data = {"format": {"tags": {"title": "other", "artist": "Someone"}}, "streams": []}
        captured["done"](data)
        self.assertEqual(d.metadata_edits["title"].text(), "my title")
        self.assertEqual(d.metadata_edits["artist"].text(), "Someone")
        self.assertEqual(d.metadata_edits["album"].text(), "")  # empty source values don't wipe fields

    def test_reverify_launch_failure_clears_state(self):
        from ui.queue_view import lists as hw

        fake = MagicMock()
        fake._reverifying_ids = set()
        fd, name = tempfile.mkstemp()
        os.close(fd)  # an open handle blocks the delete on Windows
        f = Path(name)
        self.addCleanup(f.unlink)
        entry = {"id": "1", "status": "Completed", "file_path": str(f)}
        with patch("ui.queue_view.lists_history.run_in_background", side_effect=RuntimeError("no scheduler")):
            hw.HistoryWidget._reverify_entries(fake, [entry])
        fake._on_reverify_failed.assert_called_once()

    def test_verifying_items_are_not_removed_or_recorded(self):
        from ui.queue_view import lists as qw

        items = {
            "a": {"status": "Queued", "url": "u1", "options": {}, "title": "A"},
            "v": {"status": "Verifying", "url": "u2", "options": {}, "title": "V"},
        }
        fake = MagicMock()
        fake.manager.get_item.side_effect = items.get
        qw.QueueWidget._remove_items_with_undo(fake, ["a", "v"], "Removed")
        self.assertEqual([c.args[0] for c in fake.manager.remove_item.call_args_list], ["a"])
        self.assertEqual([r["url"] for r in fake._undo_batch["items"]], ["u1"])

    def test_history_widget(self):
        from PySide6.QtWidgets import QApplication

        QApplication.instance() or QApplication([])
        from ui.queue_view import lists as hw

        data = [
            {"title": "=x", "status": "Completed", "website": None, "url": "u"},
            {"title": "b", "status": "Failed", "website": "s"},
        ]
        with (
            mock.patch("ui.queue_view.lists_history.load_history", return_value=data),
            mock.patch("ui.queue_view.lists_history.save_history", return_value=True),
        ):
            w = hw.HistoryWidget()
            ids = [h["id"] for h in w.history]
            self.assertEqual(len(set(ids)), 2)
            d = tempfile.mkdtemp()
            p = os.path.join(d, "h.csv")
            with mock.patch.object(hw.QFileDialog, "getSaveFileName", return_value=(p, "")):
                w._export_csv()
            with open(p, encoding="utf-8-sig") as fh:
                rows = list(csv.DictReader(fh))
            self.assertIn("'=x", [r["title"] for r in rows])

    def test_relabel_partial_and_card_warnings(self):
        from PySide6.QtWidgets import QApplication, QTabWidget

        QApplication.instance() or QApplication([])
        from ui.pages.panels import VideoTabWidget
        from ui.queue_view.lists import LinkCard

        t = VideoTabWidget("u")
        t.check_result = {"valid": True}
        tw = QTabWidget()
        tw.addTab(t, "x")
        t.relabel(tw, 1)
        c = LinkCard("u")
        c.set_warnings(["w"])
        c.set_checking()
        self.assertEqual(c.warning_label.text(), "")

    def test_notice_when_active_kept(self):
        from unittest.mock import MagicMock

        from ui.queue_view import lists as qw

        w = MagicMock()
        items = {"a": {"status": "Downloading"}, "b": {"status": "Downloading"}}
        w.manager.get_item.side_effect = items.get
        qw.QueueWidget._remove_items_with_undo(w, ["a", "b", "zz"], "Removed")
        msg = w.manager.log.emit.call_args[0][0]
        self.assertIn("2 download(s) in progress", msg)
        w.manager.remove_item.assert_not_called()


class PostRulesDialogAndHistoryTests(unittest.TestCase):
    def test_dialog_edits_reorders_and_returns_clean_rules(self):
        from ui.dialogs.dialogs import PostRulesDialog

        d = PostRulesDialog([])
        self.addCleanup(d.deleteLater)
        self.assertFalse(d.form_widget.isEnabled())
        d._add()
        d._add()
        self.assertEqual(d.list_widget.count(), 2)
        d.list_widget.setCurrentRow(0)
        d.name_edit.setText("First")
        d.action_combo.setCurrentIndex(d.action_combo.findData("move"))
        d.dest_edit.setText("/tmp/out")
        self.assertTrue(d.dest_row.isVisibleTo(d.form_widget))
        self.assertFalse(d.audio_row.isVisibleTo(d.form_widget))
        d.list_widget.setCurrentRow(1)
        d.name_edit.setText("Second")
        d.format_combo.setCurrentIndex(d.format_combo.findData("flac"))
        self.assertFalse(d.bitrate_spin.isEnabled())  # FLAC has no bitrate
        d._move(-1)
        self.assertEqual([r["name"] for r in d.rules()], ["Second", "First"])
        from PySide6.QtCore import Qt

        d.list_widget.item(0).setCheckState(Qt.Unchecked)
        self.assertFalse(d.rules()[0]["enabled"])
        d.list_widget.setCurrentRow(1)
        d._remove()
        self.assertEqual([r["name"] for r in d.rules()], ["Second"])

    def test_saved_searches_store_and_restore_the_history_filters(self):
        import tempfile
        from pathlib import Path

        from core.downloads import services
        from ui.queue_view.lists import HistoryWidget

        path = Path(tempfile.mkdtemp()) / "saved.json"
        w = HistoryWidget()
        self.addCleanup(w.deleteLater)
        w._saved_path = path
        w.history = [
            {"id": "a", "title": "Concert", "status": "Completed", "website": "youtube.com", "favorite": True},
            {"id": "b", "title": "Talk", "status": "Failed", "website": "vimeo.com"},
        ]
        w._refresh()
        w.search_edit.setText("conc")
        w.status_filter.setCurrentIndex(w.status_filter.findData("Completed"))
        w.favorites_btn.setChecked(True)
        w._save_current_search("Favourite concerts")
        w._save_current_search("favourite CONCERTS")  # same name: replaced, not repeated
        self.assertEqual([x["name"] for x in services.load_saved_searches(path)], ["favourite CONCERTS"])
        w._clear_filters()
        self.assertEqual(w.search_edit.text(), "")
        w.apply_search(services.load_saved_searches(path)[0])
        self.assertEqual(
            (w.search_edit.text(), w.status_filter.currentData(), w.favorites_btn.isChecked()),
            ("conc", "Completed", True),
        )
        w._fill_saved_menu()
        self.assertEqual(w.saved_menu.actions()[2].text(), "favourite CONCERTS")
        w._delete_saved_search("favourite CONCERTS")
        self.assertEqual(services.load_saved_searches(path), [])
        self.assertIsNone(services.clean_saved_search({"name": "  "}))
        self.assertIsNone(services.clean_saved_search("x"))

    def test_history_follows_a_relocated_file(self):
        from ui.queue_view.lists import HistoryWidget

        w = HistoryWidget()
        self.addCleanup(w.deleteLater)
        w.history = [
            {
                "id": "a",
                "file_path": "/m/a.webm",
                "folder": "/m",
                "format": "WEBM",
                "size": "1 KB",
                "file_sha256": "abc",
                "verification_status": "verified",
            },
            {"id": "b", "file_path": "/m/b.webm"},
        ]
        with patch("ui.queue_view.lists_history.save_history", return_value=True):
            w.relocate_file("/m/a.webm", "/music/a.mp3")
        a, b = w.history
        self.assertEqual((a["file_path"], a["folder"], a["format"]), ("/music/a.mp3", "/music", "MP3"))
        self.assertIsNone(a["file_sha256"])
        self.assertEqual(a["verification_status"], "unavailable")
        self.assertEqual(b["file_path"], "/m/b.webm")


class SubscriptionsDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_add_edit_remove_and_merge(self):
        from core.base import merge_user_edits, new_subscription
        from ui.dialogs.dialogs import SubscriptionsDialog, describe_status

        existing = new_subscription("https://example.com/c", "One")
        existing["pending"] = [{"id": "x", "url": "https://example.com/x", "title": ""}]
        dialog = SubscriptionsDialog([existing], default_url="https://example.com/new")
        dialog.list_widget.setCurrentRow(0)
        dialog.name_edit.setText("Renamed")
        dialog.interval_spin.setValue(12)
        self.assertTrue(dialog.review_btn.isEnabled())
        dialog._add()
        self.assertEqual(dialog.url_edit.text(), "https://example.com/new")
        self.assertEqual(len(dialog.subscriptions()), 2)
        dialog.list_widget.setCurrentRow(0)
        dialog._remove()
        self.assertEqual(len(dialog.subscriptions()), 1)
        edited = SubscriptionsDialog([existing])
        edited.list_widget.setCurrentRow(0)
        edited.name_edit.setText("Renamed")
        live = dict(existing, pending=[{"id": "y", "url": "https://example.com/y", "title": ""}])
        merged = merge_user_edits([live], edited.subscriptions())
        self.assertEqual(merged[0]["name"], "Renamed")
        self.assertEqual(merged[0]["pending"][0]["id"], "y")  # runtime state kept
        self.assertIn("Not checked yet", describe_status(existing))

    def test_changing_url_resets_state(self):
        from core.base import merge_user_edits, new_subscription

        old = new_subscription("https://example.com/a", "A")
        old.update(initialized=True, seen=["1"], pending=[{"id": "1", "url": "https://example.com/1", "title": ""}])
        edited = dict(old, url="https://example.com/b")
        merged = merge_user_edits([old], [edited])
        self.assertEqual(merged[0]["seen"], [])
        self.assertFalse(merged[0]["initialized"])


class LibraryWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _widget(self, entries):
        from ui.queue_view import lists as hw

        patches = [
            mock.patch("ui.queue_view.lists_history.load_history", return_value=entries),
            mock.patch("ui.queue_view.lists_history.save_history", return_value=True),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        w = hw.HistoryWidget()
        self.addCleanup(w.deleteLater)
        return w

    def _entries(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        f = os.path.join(d, "a.mp4")
        with open(f, "wb") as fh:
            fh.write(b"x" * 100)
        return [
            {
                "id": "a",
                "title": "Alpha",
                "status": "Completed",
                "website": "y.com",
                "date": "2026-11-10 10:00",
                "file_path": f,
                "folder": d,
                "format": "mp4",
                "duration": 90.0,
                "url": "https://y/a",
            },
            {
                "id": "b",
                "title": "Beta",
                "status": "Completed",
                "website": "s.com",
                "date": "2026-01-01 10:00",
                "file_path": os.path.join(d, "gone.mp3"),
                "format": "mp3",
                "url": "https://s/b",
            },
        ]

    def test_flags_tags_and_filters(self):
        w = self._widget(self._entries())
        w._toggle_flag(w.history[0], "favorite")
        with mock.patch.object(w, "_save_timer"):
            pass
        self.assertTrue(w.history[0]["favorite"])
        w.favorites_btn.setChecked(True)
        self.assertEqual([e["id"] for e in w._visible_rows()], ["a"])
        w.favorites_btn.setChecked(False)
        with mock.patch("ui.queue_view.lists.QInputDialog.getText", return_value=("Math, Study", True)):
            w._edit_tags(w.history[1])
        self.assertEqual(w.history[1]["tags"], ["math", "study"])
        self.assertGreaterEqual(w.tag_filter.count(), 3)
        w.tag_filter.setCurrentIndex(w.tag_filter.findData("math"))
        self.assertEqual([e["id"] for e in w._visible_rows()], ["b"])
        w._clear_filters()
        self.assertEqual(len(w._visible_rows()), 2)
        w.kind_filter.setCurrentIndex(w.kind_filter.findData("audio"))
        self.assertEqual([e["id"] for e in w._visible_rows()], ["b"])

    def test_card_buttons_and_watch_later_play(self):
        w = self._widget(self._entries())
        card = w._cards["a"]
        self.assertFalse(card.quick_buttons["play"].isHidden())
        self.assertFalse(w._cards["b"].quick_buttons["play"].isHidden())  # has a path, file checked on click
        w._toggle_flag(w.history[0], "watch_later")
        self.assertTrue(w.history[0]["watch_later"])
        with mock.patch("ui.queue_view.lists_history.open_file") as opened:
            w._on_card_action("a", "play")
        opened.assert_called_once()
        self.assertNotIn("watch_later", w.history[0])
        self.assertTrue(w.history[0]["watched"])
        with mock.patch("ui.queue_view.lists.QMessageBox.information") as info:
            w._on_card_action("b", "play")
        info.assert_called_once()
        with mock.patch("ui.queue_view.lists_history.open_folder") as folder:
            w._on_card_action("a", "folder")
        folder.assert_called_once()
        w._on_card_action("a", "copy")
        self.assertEqual(self.app.clipboard().text(), w.history[0]["file_path"])

    def test_grid_view_and_thumbnail_results(self):
        w = self._widget(self._entries())
        with mock.patch("ui.queue_view.lists_history.run_in_background") as bg:
            w._switch_view(w.VIEW_GRID)
        self.assertEqual(w.grid.count(), 2)
        self.assertEqual(w.content_stack.currentWidget(), w.grid)
        self.assertEqual(bg.call_count, 1)  # only the entry whose file exists is queued
        w._thumb_active = 1
        with mock.patch.object(w, "_pump_thumbnails"):
            w._on_thumbnail_ready(w.history[0], {"path": None, "duration": 12.0, "kind": "audio"})
        self.assertEqual(w.history[0]["kind"], "audio")
        w.grid.setCurrentRow(0)
        self.assertTrue(w._selected_entries())

    def test_import_export_and_delete_hooks(self):
        w = self._widget(self._entries())
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        p = os.path.join(d, "h.json")
        with (
            mock.patch("ui.queue_view.lists.QFileDialog.getSaveFileName", return_value=(p, "")),
            mock.patch("ui.queue_view.lists.QMessageBox.information"),
        ):
            w._export_json()
        w2 = self._widget([])
        with mock.patch("ui.queue_view.lists.QMessageBox.information"):
            self.assertEqual(w2.import_history_file(p), 2)
            self.assertEqual(w2.import_history_file(p), 0)
        w._on_files_deleted([w.history[0]["file_path"]])
        self.assertIsNone(w.history[0]["file_path"])
        self.assertEqual(w.history[0]["verification_status"], "unavailable")

    def test_storage_dialog_cleanup(self):
        from ui.queue_view.lists import StorageDashboardDialog

        rows = self._entries()
        d = StorageDashboardDialog(rows)
        self.addCleanup(d.deleteLater)
        self.assertEqual(d.site_table.rowCount(), 1)
        d.age_spin.setValue(0)
        d.find_candidates()
        self.assertEqual(d.cleanup_table.rowCount(), 1)
        from PySide6.QtCore import Qt

        d.cleanup_table.item(0, 0).setCheckState(Qt.Checked)
        seen = []
        d.files_deleted.connect(seen.append)
        self.assertEqual(len(d.delete_ticked(confirm=False)), 1)
        self.assertEqual(len(seen[0]), 1)
        self.assertFalse(os.path.exists(rows[0]["file_path"]))

    def test_storage_dialog_lists_and_deletes_duplicate_copies(self):
        import shutil
        import tempfile

        from PySide6.QtCore import Qt

        from ui.queue_view.lists import StorageDashboardDialog

        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        rows = []
        for n, name in enumerate(("first.mp4", "second.mp4")):
            path = os.path.join(folder, name)
            with open(path, "wb") as handle:
                handle.write(b"same content" * 100)
            rows.append({"title": name, "status": "Completed", "date": f"2021-01-0{n + 1} 10:00:00", "file_path": path})
        d = StorageDashboardDialog(rows)
        self.addCleanup(d.deleteLater)
        d.find_duplicates()
        self.assertEqual(d.cleanup_table.rowCount(), 1)
        self.assertEqual(d.cleanup_table.item(0, 1).text(), "second.mp4")  # the oldest copy is kept
        self.assertIn("first.mp4", d.cleanup_table.item(0, 2).text())
        d.cleanup_table.item(0, 0).setCheckState(Qt.Checked)
        self.assertEqual(len(d.delete_ticked(confirm=False)), 1)
        self.assertTrue(os.path.exists(rows[0]["file_path"]))
        self.assertFalse(os.path.exists(rows[1]["file_path"]))

    def test_storage_dialog_shows_a_bar_per_month(self):
        from datetime import datetime

        from core.downloads import services
        from ui.queue_view.lists import StorageDashboardDialog

        rows = [
            {"status": "Completed", "date": "2026-11-03 10:00:00", "size_bytes": 1000},
            {"status": "Completed", "date": "2026-11-20 10:00:00", "size_bytes": 500},
            {"status": "Completed", "date": "2026-09-01 10:00:00", "size_bytes": 200},
            {"status": "Failed", "date": "2026-10-01 10:00:00", "size_bytes": 999},
            {"status": "Completed", "date": "2024-01-01 10:00:00", "size_bytes": 7},
        ]
        months = services.monthly_totals(rows, 4, now=datetime(2026, 11, 25))
        self.assertEqual(months, [("2026-08", 0, 0), ("2026-09", 200, 1), ("2026-10", 0, 0), ("2026-11", 1500, 2)])
        d = StorageDashboardDialog(rows)
        self.addCleanup(d.deleteLater)
        self.assertEqual(len(d.trend_bars.rows), 12)
        d.trend_bars.resize(600, 240)
        self.assertFalse(d.trend_bars.grab().isNull())
        self.assertIn("2026-11", d.trend_bars.accessibleDescription())

    def test_folder_dialog_reports_results(self):
        from ui.queue_view.lists import FolderIntegrityDialog

        d = FolderIntegrityDialog("")
        self.addCleanup(d.deleteLater)
        got = []
        d.scan_finished.connect(got.append)
        d._on_done(
            {
                "results": [
                    {"path": "/x/a.mp4", "size": 5, "status": "failed", "error": "truncated"},
                    {"path": "/x/b.mp4", "size": 5, "status": "passed", "error": None},
                ],
                "partial": ["/x/c.part"],
                "checked": 2,
                "aborted": False,
            }
        )
        self.assertEqual(d.result_table.rowCount(), 2)
        self.assertIn("1 fine", d.status_label.text())
        self.assertEqual(len(got), 1)


if __name__ == "__main__":
    unittest.main()
