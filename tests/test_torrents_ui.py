"""Torrents page, dialogs and main-window wiring (offscreen)."""
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _qt_test_setup  # noqa: E402
_qt_test_setup.install_quiet_qt_handler()

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402
import kit  # noqa: E402
from core import torrent as T  # noqa: E402
import torrents as ui  # noqa: E402

LOCAL = dict(dht=False, lsd=False, upnp=False, natpmp=False, use_ipv6=False, network_interface="127.0.0.1", listen_port=0)


def dispose(test, widget):
    """Close and delete a top-level widget when the test ends, so none are left for interpreter shutdown to destroy."""
    def _go():
        widget.close()
        widget.deleteLater()
        QApplication.sendPostedEvents(None, 0)
        QApplication.processEvents()
    test.addCleanup(_go)
    return widget


def setUpModule():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(kit.build_stylesheet("light"))
    kit.set_theme("light")


class SettingsDialogTests(unittest.TestCase):
    def test_every_setting_has_a_label_and_a_tab(self):
        keys = {row[0] for row in T.SETTINGS_TABLE}
        self.assertEqual(keys, set(ui.SETTING_UI), "settings table and dialog labels are out of step")
        for key, (tab, label, _tip, _suffix) in ui.SETTING_UI.items():
            self.assertIn(tab, ui.TAB_ORDER, key)
            self.assertTrue(label, key)

    def test_unchanged_dialog_returns_the_same_settings(self):
        initial = T.normalize_settings({"save_path": "C:/dl", "download_limit": 250, "encryption": "require",
                                        "extra_trackers": "udp://a/announce\nudp://b/announce", "proxy_type": "socks5",
                                        "ratio_limit": 1.5, "alt_speed_days": "weekdays", "alt_speed_start": "08:00"})
        dlg = dispose(self, ui.TorrentSettingsDialog(initial))
        self.assertEqual(dlg.values(), initial)

    def test_edits_come_back_clamped_and_restore_defaults_keeps_the_save_folder(self):
        dlg = dispose(self, ui.TorrentSettingsDialog({"save_path": "D:/keep"}))
        dlg._widgets["listen_port"].setValue(7000)
        dlg._widgets["dht"].setChecked(False)
        dlg._widgets["encryption"].setCurrentIndex(dlg._widgets["encryption"].findData("disable"))
        values = dlg.values()
        self.assertEqual((values["listen_port"], values["dht"], values["encryption"]), (7000, False, "disable"))
        dlg._restore_defaults()
        values = dlg.values()
        self.assertEqual((values["listen_port"], values["dht"], values["save_path"]), (6881, True, "D:/keep"))

    def test_every_control_has_an_accessible_name(self):
        dlg = dispose(self, ui.TorrentSettingsDialog({}))
        self.assertEqual([k for k, w in dlg._widgets.items() if not w.accessibleName()], [])


@unittest.skipUnless(T.available(), "libtorrent is not installed")
class PageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        src = self.tmp / "share"
        src.mkdir()
        (src / "one.bin").write_bytes(os.urandom(300_000))
        (src / "two.bin").write_bytes(os.urandom(100_000))
        self.torrent = self.tmp / "t.torrent"
        self.info = T.create_torrent(str(src), str(self.torrent))
        self.hub = T.TorrentHub(self.tmp / "eng", {**LOCAL, "save_path": str(self.tmp / "dl")})
        self.page = ui.TorrentsPage(self.hub, lambda: str(self.tmp / "dl"))
        self.page.show()
        self.addCleanup(self.hub.shutdown)
        self.addCleanup(self.page.timer.stop)
        dispose(self, self.page)
        warn = patch.object(QMessageBox, "warning", return_value=QMessageBox.Ok)
        warn.start()
        self.addCleanup(warn.stop)

    def add(self, **kw):
        ids = self.page.add_sources([str(self.torrent)], paused=True, **kw)
        self.assertEqual(ids, [self.info["info_hash"]])
        return ids[0]

    def select(self, row=0):
        self.page.table.selectRow(row)
        QApplication.processEvents()

    def test_added_torrent_shows_in_the_list_and_filters(self):
        self.add(label="docs")
        self.assertEqual(self.page.table.rowCount(), 1)
        self.assertEqual(self.page.table.item(0, 11).text(), "docs")
        self.assertEqual(self.page.table.item(0, 4).text(), "Paused")
        self.page.filter_combo.setCurrentIndex(self.page.filter_combo.findData("Seeding"))
        self.assertTrue(self.page.table.isRowHidden(0))
        self.page.filter_combo.setCurrentIndex(self.page.filter_combo.findData("Paused"))
        self.assertFalse(self.page.table.isRowHidden(0))
        self.page.search_edit.setText("nomatch")
        self.assertTrue(self.page.table.isRowHidden(0))
        self.page.search_edit.setText("")
        self.assertFalse(self.page.table.isRowHidden(0))

    def test_buttons_act_on_the_selected_torrent(self):
        ident = self.add()
        self.select()
        engine = self.hub.engine()
        row = lambda: next(t for t in engine.torrents() if t["id"] == ident)  # noqa: E731
        self.page.buttons["resume"].click()
        self.assertFalse(row()["paused"])
        self.page.buttons["pause"].click()
        self.assertTrue(row()["paused"])
        self.page.buttons["force"].click()
        self.assertTrue(row()["force_start"])
        self.page.buttons["recheck"].click()

    def test_general_tab_reads_cleanly(self):
        self.assertFalse(self.page.general_hint.isHidden())          # nothing selected yet
        self.assertTrue(self.page.general_body.isHidden())
        self.add()
        self.select()
        self.page._refresh_detail(force=True)
        self.assertTrue(self.page.general_hint.isHidden())
        g = self.page.general
        self.assertEqual(g["done"].text(), "0 B (0.0%)")            # not "Unknown"
        self.assertEqual(g["uploaded"].text(), "0 B")
        for key in ("comment", "error", "completed"):             # empty rows are hidden, not blank gaps
            caption, value = self.page._general_rows[key]
            self.assertTrue(caption.isHidden() and value.isHidden(), key)
        self.assertFalse(self.page._general_rows["added"][1].isHidden())
        self.assertEqual(self.page.general_progress.value(), 0)
        self.page.piece_bar.set_buckets([1.0, 0.5, 0.0])
        self.assertTrue(self.page.piece_bar.grab().toImage().pixelColor(2, 9).alpha() > 0)
        self.page.table.clearSelection()
        self.page._refresh_detail(force=True)
        self.assertTrue(self.page.general_body.isHidden())

    def test_details_fill_in_and_content_priorities_apply(self):
        ident = self.add()
        self.select()
        self.page._refresh_detail(force=True)
        self.assertEqual(self.page.general["hash"].text(), ident)
        self.assertEqual(self.page.files_tree.topLevelItemCount(), 2)
        self.page.files_tree.topLevelItem(1).setSelected(True)
        self.page.priority_combo.setCurrentIndex(self.page.priority_combo.findData("skip"))
        self.page._apply_priority()
        self.assertEqual(self.page.files_tree.topLevelItem(1).text(3), "skip")
        self.assertEqual(self.page.files_tree.topLevelItem(0).text(3), "normal")

    def test_options_tab_applies_limits_and_label(self):
        ident = self.add()
        self.select()
        self.page._refresh_detail(force=True)
        self.page.opt_down.setValue(120)
        self.page.opt_up.setValue(30)
        self.page.opt_label.setText("linux")
        self.page.opt_seq.setChecked(True)
        self.page.opt_ratio.setValue(2.0)
        self.page._apply_options()
        row = next(t for t in self.hub.engine().torrents() if t["id"] == ident)
        self.assertEqual((row["download_limit"], row["upload_limit"], row["label"], row["sequential"], row["ratio_limit"]),
                         (120 * 1024, 30 * 1024, "linux", True, 2.0))

    def test_remove_asks_and_removes(self):
        self.add()
        self.select()
        with patch.object(QMessageBox, "exec", return_value=QMessageBox.Yes):
            self.page.remove_selected()
        self.assertEqual(self.page.table.rowCount(), 0)
        self.assertEqual(self.hub.engine().torrents(), [])

    def test_bad_source_is_reported_once_not_raised(self):
        self.assertEqual(self.page.add_sources(["magnet:?dn=bad", "nothing.torrent"]), [])

    def test_alt_speed_button_changes_the_limits(self):
        self.add()
        self.page.buttons["alt"].setChecked(True)
        self.page.buttons["alt"].click()                      # click toggles checked back to False, then handler reads it
        self.page.buttons["alt"].setChecked(True)
        self.page._toggle_alt()
        self.assertTrue(self.hub.settings()["alt_speed_enabled"])
        self.assertTrue(self.hub.engine()._alt_active)

    def test_sorting_orders_numbers_as_numbers(self):
        a = ui._SortItem("10")
        b = ui._SortItem("9")
        a.setData(ui.SORT_ROLE, 10)
        b.setData(ui.SORT_ROLE, 9)
        self.assertTrue(b < a)

    def test_status_line_and_finish_signal(self):
        self.add()
        self.page.refresh()
        self.assertIn("DHT", self.page.status_label.text())

    def test_add_dialog_lists_files_and_returns_priorities(self):
        dlg = dispose(self, ui.AddTorrentDialog(str(self.tmp / "dl"), sources=[str(self.torrent)]))
        self.assertEqual(dlg.tree.topLevelItemCount(), 2)
        self.assertIsNone(dlg.file_priorities())               # everything wanted -> no list
        dlg.tree.topLevelItem(1).setCheckState(0, Qt.Unchecked)
        self.assertEqual(dlg.file_priorities(), [4, 0])
        dlg.sources_edit.setPlainText(str(self.torrent) + "\nmagnet:?xt=urn:btih:" + "a" * 40)
        self.assertTrue(dlg.tree.isHidden())                    # several sources: no per-file choice
        self.assertEqual(len(dlg.sources()), 2)
        dlg.sources_edit.setPlainText(str(self.torrent) + "\n" + str(self.torrent))
        self.assertEqual(len(dlg.sources()), 1)                  # duplicates dropped

    def test_create_dialog_builds_a_torrent_and_can_seed_it(self):
        dlg = dispose(self, ui.CreateTorrentDialog())
        out = self.tmp / "made.torrent"
        got = []
        dlg.created.connect(lambda info, seed: got.append((info, seed)))
        dlg.path_edit.setText(str(self.tmp / "share"))
        dlg.version_combo.setCurrentIndex(dlg.version_combo.findData("v1"))
        with patch("torrents.QFileDialog.getSaveFileName", return_value=(str(out), "")):
            dlg._create()
            deadline = time.time() + 20
            while not got and time.time() < deadline:
                QApplication.processEvents()
                time.sleep(0.05)
        self.assertTrue(got, dlg.status.text())
        self.assertTrue(out.exists())
        self.page._on_created(got[0][0], True)
        self.assertEqual(len(self.hub.engine().torrents()), 1)


@unittest.skipUnless(T.available(), "libtorrent is not installed")
class MainWindowWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import main
        kit.ButtonEffects.install(QApplication.instance())
        kit.install_menu_style(QApplication.instance())
        cls.tmp = Path(tempfile.mkdtemp())
        cls.hub = T.TorrentHub(cls.tmp / "eng", {**LOCAL, "save_path": str(cls.tmp / "dl")})
        cls.patchers = [
            patch("lists.save_history", return_value=True), patch("main.load_settings", return_value={}),
            patch("main.save_settings", return_value=True), patch("main.backup_config", return_value=None),
            patch("core.queue_manager.save_queue_state", return_value=True),
            patch("core.torrent.hub", return_value=cls.hub),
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
        cls.hub.shutdown()
        shutil.rmtree(cls.tmp, True)

    def test_torrents_has_its_own_page_in_the_rail(self):
        self.assertIn("torrents", self.win._nav_rows)
        self.win._show_page("torrents")
        self.assertIs(self.win.pages.currentWidget(), self.win.torrents_page)
        self.win._show_page("download")

    def test_pasted_magnet_links_offer_the_torrents_page_and_make_no_video_card(self):
        magnet = "magnet:?xt=urn:btih:" + "ab" * 20 + "&dn=Example"
        link = "https://x.test/files/a.torrent"
        self.win.url_text.setPlainText(magnet + "\n" + link)
        self.win._scan_urls()                                   # no video link here, so nothing is fetched from the network
        self.assertFalse(self.win._torrent_links_btn.isHidden())
        self.assertIn("2", self.win._torrent_links_btn.text())
        self.assertNotIn(magnet, self.win.video_tabs)
        self.assertNotIn(link, self.win.video_tabs)              # a .torrent link is not a file-download card
        self.win.url_text.setPlainText("")
        self.win._scan_urls()
        self.assertTrue(self.win._torrent_links_btn.isHidden())

    def test_sending_links_adds_them_and_clears_them_from_the_box(self):
        magnet = "magnet:?xt=urn:btih:" + "cd" * 20 + "&dn=Other"
        self.win.url_text.setPlainText(magnet)
        self.win._scan_urls()
        with patch.object(self.win.torrents_page, "add_dialog", side_effect=lambda links: bool(
                self.win.torrents_page.add_sources(links, paused=True))):
            self.win._send_torrent_links()
        self.assertEqual(self.win.url_text.toPlainText().strip(), "")
        self.assertEqual([t["id"] for t in self.hub.engine().torrents()], ["cd" * 20])


class LinkExtractionTests(unittest.TestCase):
    def test_links_in_pasted_text(self):
        text = ("see magnet:?xt=urn:btih:" + "a" * 40 + "&dn=x, and https://x.test/a.torrent?z=1.\n"
                "also https://x.test/video.mp4 and (https://y.test/b.torrent)")
        links = T.torrent_links_from_text(text)
        self.assertEqual(len(links), 3)
        self.assertTrue(links[0].startswith("magnet:?xt=urn:btih:"))
        self.assertIn("https://x.test/a.torrent?z=1", links)
        self.assertIn("https://y.test/b.torrent", links)
        self.assertEqual(T.torrent_links_from_text("nothing here"), [])


if __name__ == "__main__":
    unittest.main()
