"""Main window behaviour: settings import, banners, link checks, countdown, shutdown, private mode and quality presets."""

import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["MD_REDUCED_MOTION"] = "1"

from pathlib import Path

_HERE = Path(__file__).resolve().parent
for _p in (_HERE.parent / "src", _HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import _testkit

_testkit.install_quiet_qt_handler()  # quiet Qt messages; imports also put src/ and src/ui on sys.path

import shutil
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QApplication, QPushButton

from core.processing import media as ro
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


class FakeRegistry:
    """Stands in for HKEY_CURRENT_USER: a dict of key path -> {value name: text}."""

    def __init__(self, preset=None):
        self.keys = {k: dict(v) for k, v in (preset or {}).items()}

    def set(self, path, name, value):
        self.keys.setdefault(path, {})[name] = value

    def get(self, path, name):
        return self.keys.get(path, {}).get(name)

    def delete_tree(self, path):
        for key in [k for k in self.keys if k == path or k.startswith(path + "\\")]:
            del self.keys[key]

    def delete_value(self, path, name):
        self.keys.get(path, {}).pop(name, None)


class LinkAndFileHandlerTests(unittest.TestCase):
    CMD = '"C:\\Apps\\MediaDownloaderUltra.exe" "%1"'

    def test_register_claims_every_free_type_and_lists_the_app_in_default_apps(self):
        from core.system import associations as a

        reg = FakeRegistry()
        result = a.register(reg, self.CMD)
        self.assertEqual(result, {"magnet": True, "mdu": True, "torrent": True})
        self.assertEqual(reg.get(r"Software\Classes\magnet\shell\open\command", ""), self.CMD)
        self.assertEqual(reg.get(r"Software\Classes\magnet", "URL Protocol"), "")
        self.assertEqual(reg.get(r"Software\Classes\.torrent", ""), a.PROG_TORRENT)
        self.assertEqual(reg.get(a.CAPABILITIES + r"\UrlAssociations", "magnet"), a.PROG_URL)
        self.assertEqual(reg.get(a.CAPABILITIES + r"\FileAssociations", ".torrent"), a.PROG_TORRENT)
        self.assertEqual(reg.get(a.REGISTERED_APPS, a.APP_KEY), a.CAPABILITIES)

    def test_another_programs_choice_is_not_overwritten(self):
        from core.system import associations as a

        reg = FakeRegistry(
            {
                r"Software\Classes\magnet\shell\open\command": {"": '"C:\\Other\\client.exe" "%1"'},
                r"Software\Classes\.torrent": {"": "OtherClient.torrent"},
            }
        )
        result = a.register(reg, self.CMD)
        self.assertEqual(result, {"magnet": False, "mdu": True, "torrent": False})
        self.assertEqual(reg.get(r"Software\Classes\.torrent", ""), "OtherClient.torrent")
        self.assertIn("client.exe", reg.get(r"Software\Classes\magnet\shell\open\command", ""))
        # ...but the app is still offered in Default apps so the person can pick it
        self.assertEqual(reg.get(a.CAPABILITIES + r"\UrlAssociations", "magnet"), a.PROG_URL)

    def test_register_is_repeatable_and_unregister_removes_only_what_it_added(self):
        from core.system import associations as a

        reg = FakeRegistry({r"Software\Classes\magnet\shell\open\command": {"": '"C:\\Other\\client.exe" "%1"'}})
        a.register(reg, self.CMD)
        a.register(reg, self.CMD)
        a.unregister(reg)
        self.assertEqual(a.status(reg), {"magnet": False, "mdu": False, "torrent": False})
        self.assertIn("client.exe", reg.get(r"Software\Classes\magnet\shell\open\command", ""))
        self.assertIsNone(reg.get(a.REGISTERED_APPS, a.APP_KEY))
        self.assertFalse([k for k in reg.keys if a.APP_KEY in k], reg.keys)

    def test_the_command_quotes_paths_with_spaces(self):
        from core.system import associations as a

        command = a.open_command(Path("C:/My Apps/media downloader/src/ui/main.py"))
        self.assertTrue(command.endswith('main.py" "%1"'), command)
        self.assertEqual(command.count('"'), 6)  # interpreter, script, %1

    def test_default_apps_link_names_the_app(self):
        from core.system import associations as a

        self.assertIn("registeredAppUser=" + a.APP_KEY, a.default_apps_uri())


class SecondLaunchTests(unittest.TestCase):
    def test_a_second_launch_hands_its_arguments_to_the_running_copy(self):
        """A real second process, as when a magnet link is clicked while the app is open."""
        import subprocess
        import time

        from ui.system import instance

        name = instance.socket_name(tempfile.mkdtemp())
        server = instance.InstanceServer(name)
        self.addCleanup(server.close)
        self.assertTrue(server.listening)
        got = []
        server.received.connect(got.append)
        src = Path(__file__).resolve().parents[1] / "src"
        code = (
            "import sys; sys.path[:0] = [sys.argv[1]]\n"
            "from PySide6.QtCore import QCoreApplication\n"
            "app = QCoreApplication([])\n"
            "from ui.system import instance\n"
            "print(instance.send_to_running(sys.argv[2], ['magnet:?xt=urn:btih:abc']))\n"
        )
        proc = subprocess.Popen([sys.executable, "-c", code, str(src), name], stdout=subprocess.PIPE, text=True)
        end = time.monotonic() + 30
        while proc.poll() is None and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        out, _ = proc.communicate(timeout=5)
        self.assertEqual(out.strip(), "True")
        self.assertEqual(got, [["magnet:?xt=urn:btih:abc"]])

    def test_a_launch_during_startup_waits_for_the_listener(self):
        """The lock is taken before the listener exists: the second launch must retry, not give up and lose the link."""
        import subprocess
        import time

        from ui.system import instance

        name = instance.socket_name(tempfile.mkdtemp())
        src = Path(__file__).resolve().parents[1] / "src"
        code = (
            "import sys; sys.path[:0] = [sys.argv[1]]\n"
            "from PySide6.QtCore import QCoreApplication\n"
            "app = QCoreApplication([])\n"
            "from ui.system import instance\n"
            "print(instance.send_to_running(sys.argv[2], ['magnet:?xt=urn:btih:late'], timeout_ms=300, attempts=40, pause_ms=100))\n"
        )
        proc = subprocess.Popen([sys.executable, "-c", code, str(src), name], stdout=subprocess.PIPE, text=True)
        start, server, got = time.monotonic(), None, []
        end = start + 40
        while proc.poll() is None and time.monotonic() < end:
            if server is None and time.monotonic() - start > 1.0:  # the listener appears late
                server = instance.InstanceServer(name)
                self.addCleanup(server.close)
                server.received.connect(got.append)
            app.processEvents()
            time.sleep(0.01)
        out, _ = proc.communicate(timeout=5)
        self.assertEqual(out.strip(), "True")
        self.assertEqual(got, [["magnet:?xt=urn:btih:late"]])

    def test_a_connection_that_goes_quiet_is_closed_and_split_messages_still_work(self):
        import time

        from PySide6.QtNetwork import QLocalSocket

        from ui.system import instance

        name = instance.socket_name(tempfile.mkdtemp())
        server = instance.InstanceServer(name, idle_ms=300)
        self.addCleanup(server.close)
        got = []
        server.received.connect(got.append)
        quiet = QLocalSocket()
        quiet.connectToServer(name)
        self.assertTrue(quiet.waitForConnected(2000))
        split = QLocalSocket()
        split.connectToServer(name)
        self.assertTrue(split.waitForConnected(2000))
        split.write(b'["magnet:?xt=urn:btih:s')
        split.flush()
        end = time.monotonic() + 0.1
        while time.monotonic() < end:
            app.processEvents()
        split.write(b'plit"]')
        split.flush()
        end = time.monotonic() + 3
        while time.monotonic() < end and (quiet.state() != QLocalSocket.UnconnectedState or not got):
            app.processEvents()
            time.sleep(0.01)
        self.assertEqual(quiet.state(), QLocalSocket.UnconnectedState)
        self.assertEqual(got, [["magnet:?xt=urn:btih:split"]])

    def test_nothing_is_listening_means_the_launch_carries_on(self):
        from ui.system import instance

        self.assertFalse(instance.send_to_running(instance.socket_name(tempfile.mkdtemp()), ["x"], timeout_ms=200))

    def test_different_data_folders_use_different_sockets(self):
        from ui.system import instance

        self.assertNotEqual(instance.socket_name("a"), instance.socket_name("b"))


class ApiHonoursUrlRulesTests(unittest.TestCase):
    """Addresses sent through the local API / MCP obey the same allow and block rules as pasted ones."""

    def make_backend(self, allowed):
        from unittest.mock import MagicMock

        from ui.system.tools import WindowBackend

        window = MagicMock()
        window._url_allowed.side_effect = lambda url: url in allowed
        window.options_panel.current_settings_dict.return_value = {}
        window.settings = {}
        return WindowBackend(window), window

    def test_a_blocked_address_is_refused(self):
        from core.system.integration import ApiError

        backend, _window = self.make_backend(allowed=set())
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ApiError) as caught:
                backend.add_urls(["https://blocked.test/a.mp4"], tmp)
        self.assertEqual(caught.exception.status, 403)

    def test_only_the_allowed_addresses_are_queued(self):
        backend, window = self.make_backend(allowed={"https://ok.test/a.mp4"})
        queued = []
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch(
                "core.downloads.queue_manager.build_download_job",
                side_effect=lambda panel, target, base, retry, url, src: (
                    queued.append(url) or unittest.mock.MagicMock(enqueue_with=lambda m, auto_start: "id-" + url)
                ),
            ),
            patch("core.downloads.queue_manager.apply_api_extras"),
        ):
            ids = backend.add_urls(["https://ok.test/a.mp4", "https://blocked.test/b.mp4"], tmp)
        self.assertEqual(queued, ["https://ok.test/a.mp4"])
        self.assertEqual(ids, ["id-https://ok.test/a.mp4"])


class MainWindowLayoutTests(unittest.TestCase):
    """The window can be snapped to half a screen: nothing forces a wide minimum or a horizontal scrollbar."""

    @classmethod
    def setUpClass(cls):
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

    def test_the_window_may_be_narrower_than_half_a_laptop_screen(self):
        self.assertLessEqual(self.win.minimumWidth(), 700)
        self.assertLessEqual(self.win.minimumHeight(), 520)

    def test_advanced_mode_wraps_instead_of_needing_a_wide_page(self):
        from PySide6.QtWidgets import QScrollArea

        self.win._show_page("download")
        self.win._on_ui_level_changed("advanced")
        app.processEvents()
        page = self.win.pages.widget(0)
        area = page.findChildren(QScrollArea)[0]
        self.assertLessEqual(area.widget().minimumSizeHint().width(), 420)
        self.assertFalse(area.horizontalScrollBar().isVisible())

    def test_navigation_collapses_to_icons_and_the_choice_is_remembered(self):
        win = self.win
        win.settings.pop("nav_collapsed", None)
        win._nav_user_choice = None
        win._set_nav_collapsed(False)
        self.assertEqual(win._sidebar.width() or win._sidebar.maximumWidth(), win.NAV_WIDE)
        win.nav_toggle_btn.click()
        self.assertTrue(win._nav_collapsed)
        self.assertEqual(win._sidebar.maximumWidth(), win.NAV_NARROW)
        self.assertTrue(win.settings["nav_collapsed"])
        win._auto_collapse_nav(2000)  # the user chose: the width no longer decides
        self.assertTrue(win._nav_collapsed)
        win.nav_toggle_btn.click()
        self.assertFalse(win._nav_collapsed)
        self.assertEqual(win._sidebar.maximumWidth(), win.NAV_WIDE)

    def test_a_narrow_window_collapses_the_navigation_until_the_user_chooses(self):
        win = self.win
        win._nav_user_choice = None
        win._set_nav_collapsed(False)
        win._auto_collapse_nav(700)
        self.assertTrue(win._nav_collapsed)
        win._auto_collapse_nav(1300)
        self.assertFalse(win._nav_collapsed)


class MainWindowBaseFolderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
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

    @classmethod
    def tearDownClass(cls):
        cls.win._force_exit = True
        for p in cls.patchers:
            p.stop()
        cls.win.close()

    def test_magnet_links_and_torrent_files_open_the_add_torrents_dialog(self):
        torrent = Path(tempfile.mkdtemp()) / "a.torrent"
        torrent.write_bytes(b"d4:infod4:name1:aee")
        self.addCleanup(shutil.rmtree, torrent.parent, True)
        with patch.object(self.win.torrents_page, "add_dialog", return_value=True) as dialog:
            self.win._handle_cli_args(["magnet:?xt=urn:btih:" + "a" * 40, str(torrent)])
        dialog.assert_called_once_with(["magnet:?xt=urn:btih:" + "a" * 40, str(torrent)])

    def test_second_launch_raises_the_window_and_adds_what_it_brought(self):
        with patch.object(self.win, "_handle_cli_args") as handler:
            self.win._on_second_launch(["--raise"])
            handler.assert_not_called()
            self.win._on_second_launch(["https://example.com/v"])
            handler.assert_called_once_with(["https://example.com/v"])

    def test_links_and_files_row_shows_which_types_belong_to_this_app(self):
        with (
            patch("core.system.associations.supported", return_value=True),
            patch("core.system.associations.status", return_value={"magnet": True, "mdu": False, "torrent": True}),
        ):
            self.win._refresh_associations()
        text = self.win.assoc_status_label.text()
        self.assertIn("\u2713 Magnet links", text)
        self.assertIn("\u2717 mdu:// links", text)
        self.assertIn("Open Default apps", text)

    def test_private_download_goes_to_hidden_folder(self):
        from core.base import PRIVATE_DOWNLOAD_DIR_NAME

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
        self.win.folder_edit.setText(str(b))  # what a site profile does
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


class TorrentActivityTests(unittest.TestCase):
    def _window(self):
        from ui import main

        for p in (
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            main_patch("load_settings", return_value={}),
            main_patch("save_settings", return_value=True),
            main_patch("backup_config", return_value=None),
        ):
            p.start()
            self.addCleanup(p.stop)
        win = main.DownloaderWindow()
        self.addCleanup(win.deleteLater)
        return win

    def test_running_torrents_count_in_the_status_bar_and_keep_the_app_in_the_tray(self):
        win = self._window()
        busy = {"active": 1, "queued": 2, "paused": 0, "seeding": 0}
        win._tray_icon = object()
        win._force_exit = False
        win.settings["close_behavior"] = "tray_if_active"
        with patch.object(win, "_torrent_activity", return_value=busy):
            win._update_queue_status_label()
            self.assertIn("1 active", win._queue_status_label.text())
            self.assertIn("2 queued", win._queue_status_label.text())
            self.assertTrue(win._should_hide_to_tray())
        idle = {"active": 0, "queued": 0, "paused": 0, "seeding": 3}  # seeding alone does not hold the window open
        with patch.object(win, "_torrent_activity", return_value=idle):
            win._update_queue_status_label()
            self.assertEqual(win._queue_status_label.text(), "")
            self.assertFalse(win._should_hide_to_tray())
        win._tray_icon = None


class ShutdownMarkerTests(unittest.TestCase):
    def _close(self, saved):
        from PySide6.QtGui import QCloseEvent
        from PySide6.QtWidgets import QMessageBox

        from ui import main

        patchers = [
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            main_patch("load_settings", return_value={}),
            main_patch("save_settings", return_value=True),
            main_patch("backup_config", return_value=None),
            patch("core.downloads.state_store.save_queue_state", return_value=saved),
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)
        win = main.DownloaderWindow()
        win._force_exit = True
        with (
            patch.object(win, "_should_hide_to_tray", return_value=False),
            patch("core.base.mark_session_clean") as mark,
        ):
            win.closeEvent(QCloseEvent())
        return mark

    def test_clean_marker_written_only_after_a_good_save(self):
        self._close(saved=True).assert_called_once()

    def test_clean_marker_skipped_after_a_failed_save(self):
        self._close(saved=False).assert_not_called()


class SettingsImportWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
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

    @classmethod
    def tearDownClass(cls):
        cls.win._force_exit = True
        for p in cls.patchers:
            p.stop()
        cls.win.close()

    def _payload(self):
        return {
            "settings": {},
            "download_profiles": [],
            "cookie_profiles": [],
            "url_rules": [],
            "site_profiles": {},
            "ignored_urls": [],
        }

    def _apply(self, **overrides):
        values = {
            "save_download_profiles": True,
            "save_cookie_profiles": True,
            "save_url_rules": True,
            "save_ignored_urls": True,
        }
        values.update(overrides)
        site = values.pop("save_site_profiles", True)
        stack = [patch(f"core.base.{name}", return_value=v) for name, v in values.items()]
        stack.append(patch("core.base.save_site_profiles", return_value=site))
        stack.append(
            patch("ui.window.controllers.exports.save_download_profiles", return_value=values["save_download_profiles"])
        )
        stack.append(patch.object(self.win, "_apply_window_level_settings"))
        for p in stack:
            p.start()
            self.addCleanup(p.stop)
        return self.win._apply_export_payload(self._payload())

    def test_import_reports_nothing_failed(self):
        self.assertEqual(self._apply(), [])

    def test_import_names_the_failed_sections(self):
        failed = self._apply(save_download_profiles=False, save_site_profiles=False)
        self.assertEqual(sorted(failed), ["download profiles", "site profiles"])

    def test_unreadable_watch_file_is_retried_not_skipped_forever(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        bad = folder / "links.txt"
        bad.mkdir()  # stat() works, open() raises OSError
        self.win.watch_folder_edit.setText(str(folder))
        self.win._watch_folder_seen.clear()
        self.win._poll_watch_folder()
        self.assertNotIn(str(bad), self.win._watch_folder_seen)
        bad.rmdir()
        bad.write_text("https://example.com/watch?v=1\n")
        self.win._poll_watch_folder()
        self.assertNotIn(str(bad), self.win._watch_folder_seen)  # written a moment ago: not settled yet
        old = time.time() - 60
        os.utime(bad, (old, old))
        self.win._poll_watch_folder()
        self.assertIn(str(bad), self.win._watch_folder_seen)
        self.win.watch_folder_edit.setText("")

    def test_tray_counts_verifying_as_active(self):
        from PySide6.QtGui import QIcon

        w = self.win
        fake_tray = MagicMock()
        saved = {
            name: getattr(w, name, None)
            for name in (
                "_tray_icon",
                "_tray_status_action",
                "_tray_pause_action",
                "_tray_resume_action",
                "_tray_base_icon",
            )
        }
        w._tray_icon, w._tray_status_action = fake_tray, MagicMock()
        w._tray_pause_action, w._tray_resume_action = MagicMock(), MagicMock()
        w._tray_base_icon = QIcon()
        self.addCleanup(lambda: [setattr(w, k, v) for k, v in saved.items()])
        w.queue_manager.queue_items.clear()
        w.queue_manager.queue_items["x"] = {"status": "Verifying", "percentage": 100}
        w._do_refresh_tray_state()
        self.assertIn("1 active", w._tray_status_action.setText.call_args[0][0])
        w._tray_pause_action.setEnabled.assert_called_with(True)
        w.queue_manager.queue_items.clear()


class MainWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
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

    @classmethod
    def tearDownClass(cls):
        cls.win._force_exit = True
        for p in cls.patchers:
            p.stop()
        cls.win.close()

    def test_size_cap_banner_is_per_link(self):
        w = self.win

        def pick(formats, cap):
            return {"format_id": formats[0].get("id"), "cap_enforced": True}

        with (
            patch.object(w.options_panel, "max_size_mb", return_value=100),
            patch("core.utils.pick_format_under_size", side_effect=pick),
        ):
            w._check_user_constraints_after_check("A", {"valid": True, "formats": [{"id": None}]})
            w._check_user_constraints_after_check("B", {"valid": True, "formats": [{"id": "x"}]})
        self.assertIn("size_cap_unavailable_A", w._banners)
        self.addCleanup(w._dismiss_banner, "size_cap_unavailable_A")

    def test_manual_quality_change_clears_pending_preset(self):
        w = self.win
        tab = MagicMock(preset_format_selector=None)
        w.video_tabs["u-n2"] = tab
        self.addCleanup(w.video_tabs.pop, "u-n2", None)
        w._pending_quality_preset = "bv*+ba"
        w._on_quality_selected("u-n2")
        self.assertIsNone(w._pending_quality_preset)

    def test_failed_checks_are_not_cached(self):
        w = self.win
        for url, result in (
            ("u-bad", {"valid": False, "error": "Sign in to confirm you're not a bot"}),
            ("u-ok", {"valid": True, "formats": [], "info": {"title": "t"}}),
        ):
            tab = MagicMock()
            tab.friendly_filters.return_value = (None, None, None)
            w.video_tabs[url] = tab
            self.addCleanup(w.video_tabs.pop, url, None)
            self.addCleanup(w._url_cache.pop, url, None)
            with patch.object(w, "_refresh_card_for_url"), patch.object(w, "_show_banner"), patch.object(w, "_toast"):
                w._on_tab_check_complete(url, result)
        self.assertNotIn("u-bad", w._url_cache)
        self.assertIn("u-ok", w._url_cache)

    def test_stale_thumbnail_ignored_after_wipe(self):
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice
        from PySide6.QtGui import QImage

        img = QImage(4, 4, QImage.Format_RGB32)
        img.fill(0xFF0000)
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.WriteOnly)
        img.save(buf, "PNG")
        w = self.win
        stale = w._thumbnail_epoch
        w._thumbnail_epoch += 1
        self.addCleanup(w._thumbnail_cache.pop, "u-n4", None)
        w._on_thumbnail_ready("u-n4", bytes(ba), stale)
        self.assertNotIn("u-n4", w._thumbnail_cache)
        w._on_thumbnail_ready("u-n4", bytes(ba), w._thumbnail_epoch)
        self.assertIn("u-n4", w._thumbnail_cache)

    def test_wav_switches_to_opus(self):
        w = self.win
        combo = w.options_panel.audio_format_combo
        old = combo.currentIndex()
        self.addCleanup(combo.setCurrentIndex, old)
        combo.setCurrentIndex(combo.findData("WAV"))
        with patch.object(w.options_panel, "media_type", return_value="audio"):
            w._apply_thumbnail_embed_container_choice()
        self.assertEqual(combo.currentData(), "Opus")

    def test_stale_check_result_is_ignored(self):
        w = self.win
        old_tab, new_tab = MagicMock(), MagicMock()
        w.video_tabs["u-n11"] = new_tab
        self.addCleanup(w.video_tabs.pop, "u-n11", None)
        w._on_tab_check_complete("u-n11", {"valid": True, "info": {}, "formats": []}, old_tab)
        new_tab.set_result.assert_not_called()

    def test_reused_banner_uses_new_action(self):
        w = self.win
        calls = []
        w._show_banner("b-35", "info", "one", "Go", on_action=lambda: calls.append("first"))
        w._show_banner("b-35", "info", "two", "Go", on_action=lambda: calls.append("second"))
        self.addCleanup(w._dismiss_banner, "b-35")
        w._banners["b-35"].action_clicked.emit()
        self.assertEqual(calls, ["second"])


class MainWindowBatch8Tests(unittest.TestCase):
    """Fixes from the main.py audit (settings import, profiles, URL files)."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QMessageBox

        from ui.toolkit import kit as surfaces
        from ui.toolkit.kit import ButtonEffects

        ButtonEffects.install(app)
        surfaces.install_menu_style(app)
        from ui import main

        cls.main = main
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

    @classmethod
    def tearDownClass(cls):
        cls.win._force_exit = True
        for p in cls.patchers:
            p.stop()
        cls.win.close()

    def test_import_reactivates_raw_options_and_ui_level(self):
        from core.processing import media as raw_options

        win = self.win
        settings = win._current_settings_dict()
        settings["raw_ydl_options"] = "--no-mtime"
        settings["ui_level"] = "simple"
        win._apply_window_level_settings(settings)
        self.addCleanup(raw_options.set_active, "")
        self.assertEqual(raw_options.active_text(), "--no-mtime")
        self.assertEqual(win.settings["ui_level"], "simple")
        settings = dict(settings, raw_ydl_options="", ui_level="advanced")
        win._apply_window_level_settings(settings)
        self.assertEqual(raw_options.active_text(), "")
        self.assertEqual(win.settings["ui_level"], "advanced")

    def test_advanced_options_ok_keeps_selected_profile(self):
        win = self.win
        combo = win.download_preset_combo
        index = next(i for i in range(combo.count()) if str(combo.itemData(i) or "").startswith("builtin:"))
        combo.setCurrentIndex(index)
        selected = combo.currentData()
        tab = MagicMock()
        win.video_tabs["https://example.com/x"] = tab
        self.addCleanup(win.video_tabs.pop, "https://example.com/x", None)

        class FakeDialog:
            def __init__(self, settings, preset, category, parent):
                self.options_panel = win.options_panel

            tools_requested = MagicMock()

            def exec(self):
                return True

        with main_patch("AdvancedOptionsDialog", FakeDialog):
            win._open_advanced_options()
        self.assertEqual(combo.currentData(), selected)
        tab.apply_preset_format_selector.assert_not_called()

    def test_failed_check_list_follows_removed_and_rechecked_links(self):
        win = self.win
        win._failed_check_urls = {"https://a.example/1", "https://b.example/2"}
        win._show_banner("check_failed", "error", "2 failed", "Retry", lambda: None)
        win._forget_failed_check("https://a.example/1")
        self.assertEqual(win._failed_check_urls, {"https://b.example/2"})
        self.assertIn("check_failed", win._banners)
        win._forget_failed_check("https://b.example/2")
        self.assertNotIn("check_failed", win._banners)

    def test_import_urls_reads_only_the_capped_prefix(self):
        win = self.win
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "u.txt")
        lines = [f"https://example.com/v{i:03d}" for i in range(50)]
        Path(path).write_text("\n".join(lines), encoding="utf-8")
        win.url_text.clear()
        with (
            main_patch("_MAX_URL_FILE_BYTES", 100),
            patch.object(self.main.QFileDialog, "getOpenFileName", return_value=(path, "")),
        ):
            win._import_urls()
        shown = win.url_text.toPlainText().splitlines()
        self.assertTrue(0 < len(shown) < 10, shown)
        win.url_text.clear()

    def test_bad_completion_delay_does_not_raise(self):
        win = self.win
        win.settings["completion_action"] = "sleep"
        win.settings["completion_action_delay_seconds"] = "abc"
        self.addCleanup(win.settings.pop, "completion_action_delay_seconds", None)
        self.addCleanup(win.settings.pop, "completion_action", None)
        win._on_queue_complete()
        self.addCleanup(win._cancel_completion_action)
        self.assertEqual(win._completion_action_remaining, 60)


class MainWindowLinkTests(unittest.TestCase):
    def test_skip_removes_line(self):
        src = Path(__import__("ui.window.controllers.fallbacks", fromlist=["x"]).__file__).read_text(encoding="utf-8")
        self.assertIn("if line.strip() not in to_skip", src)


class PaletteAndRawOptionWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QMessageBox

        from ui.toolkit import kit as surfaces
        from ui.toolkit.kit import ButtonEffects

        ButtonEffects.install(app)
        surfaces.install_menu_style(app)
        from ui import main

        cls.saved = []
        cls.patchers = [
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            main_patch("load_settings", return_value={}),
            main_patch("save_settings", side_effect=lambda s: cls.saved.append(s) or True),
            main_patch("backup_config", return_value=None),
            patch("core.downloads.state_store.save_queue_state", return_value=True),
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
        ]
        for pt in cls.patchers:
            pt.start()
        cls.win = main.DownloaderWindow()
        cls.win.resize(1100, 760)
        cls.win.show()
        app.processEvents()

    @classmethod
    def tearDownClass(cls):
        cls.win._force_exit = True
        for pt in cls.patchers:
            pt.stop()
        ro.set_active("")
        cls.win.close()

    def test_commands_registered_and_unique(self):
        cmds = self.win._build_commands()
        ids = [c.id for c in cmds]
        self.assertEqual(len(ids), len(set(ids)))
        for needed in (
            "go.download",
            "go.queue",
            "go.history",
            "go.tools",
            "go.settings",
            "level.simple",
            "level.advanced",
            "ui.toolkit.kit.toggle",
            "raw.options",
            "shortcuts",
        ):
            self.assertIn(needed, ids)
        self.assertTrue(all(c.run for c in cmds))

    def test_go_commands_change_page(self):
        by_id = {c.id: c for c in self.win._build_commands()}
        by_id["go.history"].run()
        self.assertEqual(self.win.nav_list.currentRow(), self.win._nav_rows["history"])
        by_id["go.download"].run()
        self.assertEqual(self.win.nav_list.currentRow(), self.win._nav_rows["download"])

    def test_level_commands_enabled_state(self):
        by_id = {c.id: c for c in self.win._build_commands()}
        self.win.level_switch.setValue("simple")
        self.assertFalse(by_id["level.simple"].enabled())
        self.assertTrue(by_id["level.advanced"].enabled())
        by_id["level.advanced"].run()
        self.assertEqual(self.win.level_switch.value(), "advanced")
        self.win.level_switch.setValue("simple")

    def test_ctrl_k_opens_palette(self):
        with main_patch("run_palette") as run:
            self.win.activateWindow()
            self.win._open_command_palette()
            run.assert_called_once()

    def test_raw_options_saved_and_applied(self):
        from ui.pages.panels import RawOptionsDialog

        with patch.object(RawOptionsDialog, "exec", lambda self: (self.editor.setPlainText("--limit-rate 3M"), 1)[1]):
            self.win._open_raw_options()
        self.assertEqual(self.win.settings["raw_ydl_options"], "--limit-rate 3M")
        built = self.win.options_panel.build_media_options("Best")
        self.assertEqual(built["ratelimit"], 3 * 1024 * 1024)

    def test_raw_options_cancel_changes_nothing(self):
        from ui.pages.panels import RawOptionsDialog

        before = self.win.settings.get("raw_ydl_options", "")
        with patch.object(RawOptionsDialog, "exec", lambda self: (self.editor.setPlainText("--limit-rate 9M"), 0)[1]):
            self.win._open_raw_options()
        self.assertEqual(self.win.settings.get("raw_ydl_options", ""), before)

    def test_persistence_roundtrip(self):
        from core import base as persistence

        out = persistence.validate_settings({"raw_ydl_options": "--limit-rate 1M"})
        self.assertEqual(out["raw_ydl_options"], "--limit-rate 1M")
        self.assertEqual(persistence.validate_settings({})["raw_ydl_options"], "")
        self.assertEqual(persistence.validate_settings({"raw_ydl_options": 5})["raw_ydl_options"], "")


class MainWindowEverydayUxTests(MainWindowBatch8Tests):
    """Window memory and drop-anywhere."""

    def test_window_state_round_trips_through_settings(self):
        win = self.win
        win._show_page("history")
        d = win._current_settings_dict()
        self.assertEqual(d["last_page"], "history")
        self.assertTrue(d["window_geometry"])
        win._show_page("download")
        win.settings["last_page"] = "queue"
        win.settings["window_geometry"] = d["window_geometry"]
        win._restore_window_state()
        self.assertEqual(win._current_page_name(), "queue")
        win._show_page("download")

    def test_bad_saved_geometry_is_ignored(self):
        win = self.win
        win.settings["window_geometry"] = "!!not base64!!"
        win.settings["last_page"] = "nonsense"
        win._restore_window_state()  # must not raise
        from core.base import validate_settings

        v = validate_settings({"window_geometry": "!!bad!!", "last_page": "x"}, {})
        self.assertEqual(v["window_geometry"], "")
        self.assertEqual(v["last_page"], "download")
        v = validate_settings({"window_geometry": "QUJD", "last_page": "queue"}, {})
        self.assertEqual((v["window_geometry"], v["last_page"]), ("QUJD", "queue"))

    def test_drop_anywhere_adds_links_and_opens_download_page(self):
        from PySide6.QtCore import QMimeData

        win = self.win
        win.url_text.clear()
        win._show_page("queue")
        mime = QMimeData()
        mime.setText("see https://example.com/a and https://example.com/b")
        event = MagicMock()
        event.mimeData.return_value = mime
        win.dropEvent(event)
        text = win.url_text.toPlainText()
        self.assertIn("https://example.com/a", text)
        self.assertIn("https://example.com/b", text)
        self.assertEqual(win._current_page_name(), "download")
        win.dropEvent(event)  # same links again: no duplicates
        self.assertEqual(win.url_text.toPlainText().count("https://example.com/a"), 1)
        win.url_text.clear()

    def test_drop_without_links_changes_nothing(self):
        from PySide6.QtCore import QMimeData

        win = self.win
        win.url_text.clear()
        mime = QMimeData()
        mime.setText("just some words")
        event = MagicMock()
        event.mimeData.return_value = mime
        win.dropEvent(event)
        self.assertEqual(win.url_text.toPlainText(), "")

    def test_fix_actions_route_to_handlers(self):
        win = self.win
        with (
            patch.object(win, "_check_ytdlp_update") as upd,
            patch.object(win, "_manual_dependency_check") as diag,
            patch.object(win, "_open_cookie_profiles_dialog") as cookies,
            patch.object(win, "_open_login_browser") as login,
            patch.object(win, "_open_url_in_browser") as browser,
        ):
            win._on_fix_action("update_ytdlp", "x")
            upd.assert_called_once_with(silent=False)
            win._on_fix_action("diagnostics", "x")
            diag.assert_called_once()
            win._on_fix_action("login", "x")
            self.assertEqual(login.call_count + cookies.call_count, 1)
            win._on_fix_action("open_url", "missing")  # unknown item: nothing to open
            browser.assert_not_called()

    def test_clear_links_offers_undo(self):
        win = self.win
        win.url_text.setPlainText("https://example.com/a\nhttps://example.com/b")
        calls = []
        with patch.object(win, "_toast", side_effect=lambda *a, **k: calls.append((a, k))):
            win._clear_urls()
        self.assertEqual(win.url_text.toPlainText(), "")
        self.assertEqual(calls[0][1]["action_text"], "Undo")
        calls[0][1]["on_action"]()
        self.assertEqual(win.url_text.toPlainText(), "https://example.com/a\nhttps://example.com/b")
        calls.clear()
        with patch.object(win, "_toast", side_effect=lambda *a, **k: calls.append((a, k))):
            win._clear_urls()
            win._clear_urls()  # already empty: no second toast
        self.assertEqual(len(calls), 1)
        win.url_text.setPlainText("https://example.com/new")
        calls[0][1]["on_action"]()  # undo never overwrites newer input
        self.assertIn("https://example.com/new", win.url_text.toPlainText())
        self.assertIn("https://example.com/a", win.url_text.toPlainText())
        win.url_text.clear()

    def test_clear_history_can_be_undone(self):
        from PySide6.QtWidgets import QMessageBox

        hw = self.win.history_widget
        old = hw.history
        self.addCleanup(lambda: setattr(hw, "history", old))
        hw.history = [
            {"id": "h1", "title": "One", "status": "Completed"},
            {"id": "h2", "title": "Two", "status": "Completed"},
        ]
        calls = []
        with (
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
            patch.object(self.win, "_toast", side_effect=lambda *a, **k: calls.append((a, k))),
        ):
            hw._clear_history()
        self.assertEqual(hw.history, [])
        self.assertEqual(calls[0][1]["action_text"], "Undo")
        hw.history = [{"id": "h3", "title": "New", "status": "Completed"}]  # added after the clear
        calls[0][1]["on_action"]()
        self.assertEqual(sorted(e["id"] for e in hw.history), ["h1", "h2", "h3"])
        calls[0][1]["on_action"]()  # a second undo adds nothing twice
        self.assertEqual(len(hw.history), 3)

    def test_settings_search_finds_and_marks_tabs(self):
        win = self.win
        hits = win._settings_search_matches("proxy")
        self.assertIn("Network", hits)
        self.assertEqual(win._settings_search_matches(""), [])
        self.assertEqual(win._settings_search_matches("zzzqqq"), [])
        win._show_settings_category("General")
        win.settings_search_edit.setText("webhook")
        row = win._settings_category_rows["Automation"]
        self.assertEqual(win.settings_tabs.currentIndex(), row)
        self.assertTrue(win.settings_tabs.tabText(row).startswith("\u2022"))
        self.assertFalse(win.settings_tabs.tabText(win._settings_category_rows["Privacy"]).startswith("\u2022"))
        win.settings_search_edit.setText("notify")  # matches more than one tab: Enter moves on
        first = win.settings_tabs.currentIndex()
        if len(win._settings_search_hits) > 1:
            win._next_settings_search_hit()
            self.assertNotEqual(win.settings_tabs.currentIndex(), first)
        win.settings_search_edit.clear()
        self.assertFalse(win.settings_tabs.tabText(row).startswith("\u2022"))

    def test_reset_group_puts_the_page_back_to_the_defaults(self):
        win = self.win
        from core.base import validate_settings
        from ui.window.settings_nav import RESETTABLE

        defaults = validate_settings({})
        self.assertEqual(
            set(RESETTABLE),
            {
                "Downloads",
                "Network",
                "Authentication",
                "Privacy",
                "Appearance",
                "Automation",
                "Notifications",
                "General",
            },
        )
        for stable_id in RESETTABLE:  # every resettable page has its button
            page = win.settings_tabs.widget(win._settings_category_rows[stable_id])
            self.assertIsNotNone(page.findChild(QPushButton, "resetGroupButton"), stable_id)
        panel = win.options_panel
        settings = win._current_settings_dict()
        settings["user_agent"] = "my-agent/1.0"
        settings["max_retries"] = 9
        panel.apply_settings(settings)
        self.assertEqual(win._current_settings_dict()["user_agent"], "my-agent/1.0")
        win._refresh_settings_marks()
        self.assertTrue(win.settings_tabs.is_changed("Network"))
        self.assertTrue(win._reset_settings_group("Network", ask=False))
        now = win._current_settings_dict()
        self.assertEqual(now["user_agent"], defaults["user_agent"])
        self.assertEqual(now["max_retries"], defaults["max_retries"])
        self.assertFalse(win.settings_tabs.is_changed("Network"))  # the dot goes away with the reset

    def test_cloud_upload_group_saves_and_resets(self):
        win = self.win
        cloud = win.cloud_settings
        cloud.enable_check.setChecked(True)
        cloud.dest_combo.setCurrentText("mydrive:Media")
        cloud._on_destination()
        cloud.mode_combo.setCurrentIndex(cloud.mode_combo.findData("move"))
        self.assertTrue(win.settings["cloud_upload_enabled"])
        self.assertEqual(win.settings["cloud_remote"], "mydrive:Media")
        self.assertEqual(win.settings["cloud_upload_mode"], "move")
        self.assertEqual(win.queue_manager.cloud_upload_provider(), (True, "mydrive:Media", "move"))
        self.assertTrue(win._reset_settings_group("Automation", ask=False))
        self.assertFalse(win.settings["cloud_upload_enabled"])
        self.assertFalse(cloud.enable_check.isChecked())
        self.assertEqual(win.settings["cloud_remote"], "mydrive:Media")  # the address you typed is kept

    def test_reset_applied_groups_keep_what_the_user_wrote(self):
        win = self.win
        from core.base import validate_settings

        defaults = validate_settings({})
        win.settings["ui_density"] = "compact"
        win.settings["theme_preset"] = "graphite"
        win.settings["webhook_url"] = "https://example.com/hook"
        win.settings["notify_on_complete"] = False
        win.settings["auto_check_app_updates"] = False
        self.assertTrue(win._reset_settings_group("Appearance", ask=False))
        self.assertEqual(win.settings["ui_density"], defaults["ui_density"])
        self.assertEqual(win.settings["theme_preset"], defaults["theme_preset"])
        self.assertTrue(win._reset_settings_group("Notifications", ask=False))
        self.assertTrue(win.settings["notify_on_complete"])
        self.assertTrue(win._reset_settings_group("General", ask=False))
        self.assertEqual(win.settings["auto_check_app_updates"], defaults["auto_check_app_updates"])
        self.assertTrue(win._reset_settings_group("Automation", ask=False))
        self.assertEqual(win.settings["webhook_url"], "https://example.com/hook")  # never reset
        self.assertFalse(win._reset_settings_group("Nonexistent", ask=False))

    def test_failed_link_can_be_tried_as_a_plain_file(self):
        from core.downloads.queue_manager import DownloadJob

        win = self.win
        seen = []
        with (
            patch.object(DownloadJob, "enqueue_with", lambda job, manager: seen.append(job)),
            patch.object(win, "_toast"),
        ):
            win._on_card_fix("https://example.com/files/a.zip", "as_file")  # from a link card whose check failed
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0].options["_job_kind"], "direct")
        self.assertEqual(seen[0].url, "https://example.com/files/a.zip")
        # from a failed queue item: the same item is re-queued with the file engine
        manager = win.queue_manager
        with (
            patch.object(manager, "get_item", return_value={"url": "https://example.com/b.zip", "website": "x"}),
            patch.object(manager, "retry_item", return_value="new") as retry,
        ):
            self.assertEqual(win._retry_as_file("old"), "new")
        self.assertEqual(retry.call_args.kwargs["option_overrides"]["_job_kind"], "direct")

    def test_history_can_hand_a_file_to_the_processing_dialogs_without_blocking(self):
        import tempfile

        win = self.win
        with tempfile.NamedTemporaryFile(suffix=".mp4") as f:
            entry = {"file_path": f.name, "status": "Completed"}
            win._handle_history_action("process_video", entry)
            dialogs = win.__dict__.get("_open_tool_dialogs", [])
            self.assertEqual(len(dialogs), 1)
            dialog = dialogs[0]
            self.assertFalse(dialog.isModal())
            self.assertTrue(dialog.isVisible())
            self.assertEqual(dialog._files, [f.name])
            dialog.close()
            QApplication.processEvents()
            QApplication.sendPostedEvents(None, 0)
        with patch.object(win, "_toast") as toast:  # a file that has gone: say so, open nothing
            win._handle_history_action("process_audio", {"file_path": "/no/such/file.mp3"})
        toast.assert_called_once()

    def test_adding_with_nothing_to_add_is_a_notice_not_a_dialog(self):
        win = self.win
        win.video_tabs.clear()
        win.url_text.clear()
        with patch.object(win, "_toast") as toast, patch("PySide6.QtWidgets.QMessageBox.exec") as box:
            win._add_all_to_queue()
        box.assert_not_called()
        self.assertEqual(toast.call_args.args[1], "warning")

    def test_search_settings_command_exists(self):
        ids = [c.id for c in self.win._build_commands()]
        self.assertIn("settings.search", ids)

    def test_advanced_options_have_help_tooltips(self):
        panel = self.win.options_panel
        for name in ("proxy_edit", "sponsorblock_check", "retry_delay_spin", "container_combo"):
            self.assertTrue(getattr(panel, name).toolTip(), name)

    def test_density_setting_shrinks_padding_and_persists(self):
        from core.base import validate_settings
        from ui.toolkit import kit as theme

        qss = "QPushButton {\n    padding: 10px 20px;\n    padding-right: 28px;\n}\nQLabel { padding: 0 0 8px 0; }\n"
        self.assertEqual(theme.apply_density(qss, "comfortable"), qss)
        compact = theme.apply_density(qss, "compact")
        self.assertIn("padding: 7px 14px;", compact)
        self.assertIn("padding-right: 28px;", compact)  # arrow room kept
        win = self.win
        before = len(QApplication.instance().styleSheet())
        win.density_combo.setCurrentIndex(win.density_combo.findData("compact"))
        self.addCleanup(lambda: win.density_combo.setCurrentIndex(win.density_combo.findData("comfortable")))
        self.assertEqual(win._current_settings_dict()["ui_density"], "compact")
        self.assertNotEqual(len(QApplication.instance().styleSheet()), before)
        self.assertEqual(validate_settings({"ui_density": "huge"}, {})["ui_density"], "comfortable")
        self.assertEqual(validate_settings({"ui_density": "compact"}, {})["ui_density"], "compact")

    def test_space_shortfall_math(self):
        from core.utils import space_shortfall

        gb = 1024**3
        self.assertIsNone(space_shortfall(None, 10 * gb))
        self.assertIsNone(space_shortfall(0, 10 * gb))
        self.assertIsNone(space_shortfall(5 * gb, None))  # unknown free space: don't nag
        self.assertIsNone(space_shortfall(5 * gb, 10 * gb))
        self.assertIsNone(space_shortfall(10 * gb, 10 * gb + 600 * 1024**2))  # fits with margin
        self.assertEqual(space_shortfall(10 * gb, 10 * gb), int(10 * gb * 0.05))

    def test_enough_space_prompt_only_when_batch_does_not_fit(self):
        from pathlib import Path

        win = self.win
        gb = 1024**3
        with (
            patch.object(win, "_estimate_batch_bytes", return_value=(20 * gb, True)),
            main_patch("free_disk_bytes", return_value=100 * gb),
            main_patch("_confirm_plain") as warn,
        ):
            self.assertTrue(win._confirm_enough_space(Path("/tmp")))
            warn.assert_not_called()
        with (
            patch.object(win, "_estimate_batch_bytes", return_value=(20 * gb, True)),
            main_patch("free_disk_bytes", return_value=5 * gb),
            main_patch("_confirm_plain", return_value=False) as warn,
        ):
            self.assertFalse(win._confirm_enough_space(Path("/tmp")))
            self.assertEqual(warn.call_count, 1)
            self.assertIn("short", warn.call_args.args[2])
        with (
            patch.object(win, "_estimate_batch_bytes", return_value=(20 * gb, True)),
            main_patch("free_disk_bytes", return_value=5 * gb),
            main_patch("_confirm_plain", return_value=True),
        ):
            self.assertTrue(win._confirm_enough_space(Path("/tmp")))
        win._dry_run_dialog_shown = True  # the playlist prompt already covered it
        with main_patch("_confirm_plain") as warn:
            self.assertTrue(win._confirm_enough_space(Path("/tmp")))
            warn.assert_not_called()
        win._dry_run_dialog_shown = False

    def test_batch_estimate_sums_single_videos(self):
        win = self.win

        class Tab:
            def __init__(self, size, playlist=False):
                self.check_result = {"valid": True, "is_playlist": playlist}
                self._size = size

            def estimate_size_bytes(self, media, adv):
                return self._size

        old = win.video_tabs
        try:
            win.video_tabs = {"a": Tab(100), "b": Tab(250), "c": Tab(None)}
            with patch.object(win, "_playlist_dry_run_specs", return_value=[{"estimate": 1000, "count": 4}]):
                total, complete = win._estimate_batch_bytes()
            self.assertEqual((total, complete), (1350, False))  # one video had no estimate
        finally:
            win.video_tabs = old

    def test_history_lookup_sets_for_playlist_picker(self):
        hw = self.win.history_widget
        old = hw.history
        self.addCleanup(lambda: setattr(hw, "history", old))
        hw.history = [
            {"id": "1", "status": "Completed", "video_id": "abc", "url": "https://example.com/watch?v=abc"},
            {"id": "2", "status": "Failed", "video_id": "bad", "url": "https://example.com/bad"},
            {"id": "3", "status": "Completed", "url": "https://example.com/only-url"},
        ]
        self.assertEqual(self.win._history_video_ids(), {"abc"})
        urls = self.win._history_urls()
        self.assertEqual(len(urls), 2)  # the failed one is not "already downloaded"
        self.assertNotIn(None, urls)

    def test_post_download_settings_controls(self):
        win = self.win
        old = dict(win.settings)
        self.addCleanup(lambda: win.settings.update(old))
        fake = MagicMock()
        fake.exec.return_value = True
        fake.rules.return_value = [{"name": "r", "enabled": True}]
        with (
            patch("ui.dialogs.dialogs.PostRulesDialog", return_value=fake),
            patch.object(win, "_save_settings_now") as save,
        ):
            win._open_post_rules()
        self.assertEqual(win.settings["post_download_rules"], [{"name": "r", "enabled": True}])
        self.assertIn("1 of 1", win.post_rules_label.text())
        save.assert_called_once()
        with patch.object(win, "_save_settings_now") as save:
            win.post_download_command_edit.setText("  tool {file} ")
            win._on_post_command_edited()
            self.assertEqual(win.settings["post_download_command"], "tool {file}")
            win._on_post_command_edited()  # unchanged: no second save
            save.assert_called_once()
        provider = win.queue_manager.post_download_rules_provider
        self.assertEqual(provider(), [{"name": "r", "enabled": True}])

    def _sub_fixture(self, mode="notify"):
        from core.base import new_subscription

        win = self.win
        old = (win.subscriptions, win._sub_check_running, win._sub_auto_queue)

        def restore():
            win.subscriptions, win._sub_check_running, win._sub_auto_queue = old

        self.addCleanup(restore)
        sub = new_subscription("https://example.com/channel", "Chan")
        sub["mode"] = mode
        win.subscriptions = [sub]
        patcher = patch.object(win, "_save_subscriptions")
        patcher.start()
        self.addCleanup(patcher.stop)
        return win, sub

    def test_subscription_result_notifies_with_review_action(self):
        win, sub = self._sub_fixture()
        updated = dict(
            sub,
            pending=[{"id": "a", "url": "https://example.com/a", "title": "A"}],
            initialized=True,
            last_checked=5.0,
            seen=["a"],
        )
        win._sub_check_running = True
        with patch.object(win, "_toast") as toast, patch.object(win, "_check_due_subscriptions"):
            win._on_subscription_checked(sub["id"], (updated, updated["pending"]))
        self.assertFalse(win._sub_check_running)
        self.assertEqual(win.subscriptions[0]["pending"], updated["pending"])
        self.assertIn("1 new video", toast.call_args[0][0])
        self.assertEqual(toast.call_args[0][2], "Review")

    def test_subscription_review_moves_pending_into_link_box(self):
        win, sub = self._sub_fixture()
        sub["pending"] = [{"id": "a", "url": "https://example.com/a", "title": "A"}]
        before = win.url_text.toPlainText()
        self.addCleanup(lambda: win.url_text.setPlainText(before))
        win._review_subscription(sub["id"])
        self.assertIn("https://example.com/a", win.url_text.toPlainText())
        self.assertEqual(sub["pending"], [])

    def test_subscription_queue_mode_falls_back_when_box_busy(self):
        win, sub = self._sub_fixture(mode="queue")
        sub["pending"] = [{"id": "a", "url": "https://example.com/a", "title": "A"}]
        win._checking_count += 1
        self.addCleanup(lambda: setattr(win, "_checking_count", max(0, win._checking_count - 1)))
        self.assertFalse(win._start_subscription_queue(sub))
        self.assertIsNone(win._sub_auto_queue)

    def test_subscription_auto_queue_waits_for_checks_then_adds(self):
        import time as _t

        win, sub = self._sub_fixture(mode="queue")
        sub["pending"] = [{"id": "a", "url": "https://example.com/a", "title": "A"}]
        win._sub_auto_queue = (sub["id"], _t.time() + 60)
        saved_tabs = win.video_tabs
        win.video_tabs = {"u": object()}
        self.addCleanup(lambda: setattr(win, "video_tabs", saved_tabs))
        with patch.object(win, "_add_all_to_queue") as add, patch.object(win, "_toast"):
            win._checking_count += 1
            win._maybe_auto_queue_subscription()
            add.assert_not_called()
            win._checking_count -= 1
            win._maybe_auto_queue_subscription()
            add.assert_called_once()
        self.assertEqual(sub["pending"], [])
        self.assertIsNone(win._sub_auto_queue)

    def test_subscription_check_due_skips_when_running(self):
        win, sub = self._sub_fixture()
        with patch.object(win, "_check_subscription") as chk:
            win._sub_check_running = True
            win._check_due_subscriptions()
            chk.assert_not_called()
            win._sub_check_running = False
            win._check_due_subscriptions()
            chk.assert_called_once_with(sub["id"])


class CloseBehaviorPersistenceTests(MainWindowBaseFolderTests):
    """The X-button choice is written as soon as it changes, not only on a clean exit."""

    def test_choice_is_saved_immediately(self):
        saved = []
        combo = self.win.close_behavior_combo
        before = combo.currentIndex()
        self.addCleanup(combo.setCurrentIndex, before)
        with main_patch("save_settings", side_effect=lambda d: saved.append(dict(d)) or True):
            combo.setCurrentIndex(combo.findData("quit"))
        self.assertTrue(saved, "nothing was written when the choice changed")
        self.assertEqual(saved[-1]["close_behavior"], "quit")
        self.assertFalse(saved[-1]["minimize_to_tray"])


if __name__ == "__main__":
    unittest.main()


class SafetySettingsMirrorTests(unittest.TestCase):
    """The Settings page's disk and duplicate controls stay in step with the options panel."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QMessageBox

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

    @classmethod
    def tearDownClass(cls):
        cls.win.close()
        for p in cls.patchers:
            p.stop()

    def test_disk_reserve_and_duplicate_action_mirror_in_both_directions(self):
        win = self.win
        win.settings_min_free_spin.setValue(1234)
        self.assertEqual(win.options_panel.current_settings_dict()["min_free_space_mb"], 1234)
        win.options_panel.min_free_space_spin.setValue(0)
        self.assertEqual(win.settings_min_free_spin.value(), 0)
        win.settings_duplicate_combo.setCurrentIndex(win.settings_duplicate_combo.findData("Allow"))
        self.assertEqual(win.options_panel.current_settings_dict()["duplicate_action"], "Allow")
        win.options_panel.duplicate_action_combo.setCurrentIndex(
            win.options_panel.duplicate_action_combo.findData("Skip")
        )
        self.assertEqual(win.settings_duplicate_combo.currentData(), "Skip")
        self.assertEqual(win._guard_settings(), {"min_free_space_mb": 0, "duplicate_action": "Skip"})
