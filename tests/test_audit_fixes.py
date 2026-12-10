"""Regression tests for the bug audit of November 2026 (one class per area; each test names the finding it guards)."""

import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_HERE = Path(__file__).resolve().parent
for _p in (_HERE.parent / "src", _HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from core import base, utils
from core.downloads import services
from core.processing import archives
from core.system import associations, integration
from core.system.integration import ApiServer, ApiService, _Handler
from test_default_manager import FakeRegistry
from test_integration import FakeBackend


class WindowsDefaultsTests(unittest.TestCase):
    CMD = '"C:\\Apps\\MediaDownloaderUltra.exe" "%1"'

    def test_h2_launcher_compare_ignores_line_endings(self):
        self.assertTrue(integration._same_text("a\r\nb\r\n", "a\nb\n"))
        self.assertFalse(integration._same_text("a\nb", "a\nc"))

    def test_h2_written_launcher_is_read_back_as_current(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = integration.write_launcher(Path(tmp))
            text = path.read_text(encoding="utf-8")
            self.assertTrue(integration._same_text(text, integration.launcher_text(path.suffix.lower() == ".cmd")))

    def test_h3_users_own_choice_wins_over_the_classes_key(self):
        reg = FakeRegistry()
        associations.register(reg, self.CMD)
        self.assertEqual(associations.status(reg), {"magnet": True, "mdu": True, "torrent": True})
        reg.set(associations._ASSOC_ROOT + r"\UrlAssociations\magnet\UserChoice", "ProgId", "Other.Magnet")
        reg.set(associations._FILEEXTS + r"\.torrent\UserChoice", "ProgId", "Other.Torrent")
        self.assertEqual(associations.status(reg), {"magnet": False, "mdu": True, "torrent": False})
        reg.set(associations._ASSOC_ROOT + r"\UrlAssociations\magnet\UserChoice", "ProgId", associations.PROG_URL)
        self.assertTrue(associations.status(reg)["magnet"])

    def test_h3_register_does_not_claim_a_type_the_user_gave_to_another_program(self):
        reg = FakeRegistry()
        reg.set(associations._ASSOC_ROOT + r"\UrlAssociations\magnet\UserChoice", "ProgId", "Other.Magnet")
        reg.set(associations._FILEEXTS + r"\.torrent\UserChoice", "ProgId", "Other.Torrent")
        associations.register(reg, self.CMD)
        self.assertIsNone(reg.get(r"Software\Classes\magnet\shell\open\command", ""))
        self.assertIsNone(reg.get(r"Software\Classes\.torrent", ""))
        self.assertTrue(associations.status(reg)["mdu"])

    def test_m9_another_python_apps_main_py_is_not_ours(self):
        self.assertFalse(associations._is_ours('"C:\\Python\\pythonw.exe" "D:\\other\\ui\\main.py" "%1"'))
        self.assertTrue(associations._is_ours(self.CMD))
        self.assertTrue(associations._is_ours(associations.open_command()))

    def test_m9_register_and_unregister_leave_another_programs_magnet_handler_alone(self):
        reg = FakeRegistry()
        other = '"C:\\Python\\pythonw.exe" "D:\\other\\ui\\main.py" "%1"'
        reg.set(r"Software\Classes\magnet\shell\open\command", "", other)
        associations.register(reg, self.CMD)
        self.assertEqual(reg.get(r"Software\Classes\magnet\shell\open\command", ""), other)
        associations.unregister(reg)
        self.assertEqual(reg.get(r"Software\Classes\magnet\shell\open\command", ""), other)

    def test_bug26_unregister_removes_the_torrent_default_value(self):
        reg = FakeRegistry()
        associations.register(reg, self.CMD)
        associations.unregister(reg)
        self.assertNotIn("", reg.keys.get(r"Software\Classes\.torrent", {}))


class LocalApiTests(unittest.TestCase):
    def start(self):
        server = ApiServer(ApiService(FakeBackend(), "t" * 24), 0)
        port = server.start()
        self.addCleanup(server.stop)
        return port

    def raw(self, port, head, wait=3.0):
        sock = socket.create_connection(("127.0.0.1", port), timeout=wait)
        try:
            sock.sendall(("POST /v1/downloads HTTP/1.1\r\nHost: 127.0.0.1\r\n" + head + "\r\n").encode())
            return sock.recv(4096)
        finally:
            sock.close()

    def test_m1_bad_content_length_is_a_400_not_a_crash(self):
        port = self.start()
        self.assertIn(b" 400 ", self.raw(port, "Content-Length: abc\r\n").split(b"\r\n")[0])
        self.assertIn(b" 400 ", self.raw(port, "Content-Length: -5\r\n").split(b"\r\n")[0])

    def test_m1_a_body_that_never_arrives_frees_the_handler(self):
        port = self.start()
        with patch.object(_Handler, "timeout", 1):
            sock = socket.create_connection(("127.0.0.1", port), timeout=5)
            self.addCleanup(sock.close)
            sock.sendall(b"POST /v1/downloads HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 500\r\n\r\n")
            started = time.monotonic()
            try:
                # recv_into, not recv: asking for bytes and getting none back crashes CPython 3.13 with -X dev on
                # Windows and macOS ("Fatal Python error: Aborted"); the server closing is exactly that case.
                got = sock.recv_into(bytearray(100))
                data = b"" if got == 0 else b"x"  # 0 bytes: the server gave up and closed, well before our timeout
            except ConnectionError:
                data = b""  # Windows may report the close as a reset instead
            self.assertEqual(data, b"")
            self.assertLess(time.monotonic() - started, 4)

    def test_m3_second_process_cannot_take_the_serve_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "serve.lock"
            first = integration.acquire_process_lock(path)
            self.assertIsNotNone(first)
            self.assertIsNone(integration.acquire_process_lock(path))
            first.close()
            again = integration.acquire_process_lock(path)
            self.assertIsNotNone(again)
            again.close()


class CoreFixTests(unittest.TestCase):
    def test_m6_extension_headers_are_not_written_to_the_queue_file(self):
        self.assertIn("direct_headers", base._QUEUE_SECRET_OPTION_KEYS)

    def test_m7_windows_paths_survive_the_post_download_command(self):
        seen = {}

        def fake_run(args, **kw):
            seen["args"] = args

            class R:
                returncode, stdout, stderr = 0, "", ""

            return R()

        command = '"C:\\Program Files\\Tool\\t.exe" {file} --out C:\\temp\\x'
        with patch.object(utils.os, "name", "nt"), patch.object(utils.subprocess, "run", fake_run):
            ok, _ = utils.run_post_download_command(command, "D:\\dl\\a b.mp4")
        self.assertTrue(ok)
        self.assertEqual(seen["args"], ["C:\\Program Files\\Tool\\t.exe", "D:\\dl\\a b.mp4", "--out", "C:\\temp\\x"])

    def test_bug27_a_slow_callback_cannot_make_two_timers(self):
        class Inline:
            def post(self, fn):
                fn()

        runs, release = [], threading.Event()

        def slow():
            runs.append(threading.get_ident())
            release.wait(2)

        timer = base.PeriodicTimer(0.05, slow, Inline())
        timer.start()
        time.sleep(0.2)
        timer.stop()
        self.assertFalse(timer.is_active())
        timer.start()
        time.sleep(0.2)
        release.set()
        time.sleep(0.2)
        timer.stop()
        self.assertEqual(len(set(runs)), 2)  # the old thread ended; exactly one new thread ran

    def test_bug29_stale_temp_file_does_not_keep_loose_permissions(self):
        if os.name == "nt":
            self.skipTest("permission bits are not meaningful on Windows")
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "state.json"
            stale = Path(tmp) / "state.json.tmp"
            stale.write_text("old")
            stale.chmod(0o666)
            self.assertTrue(base._atomic_write_json(target, {"a": 1}))
            self.assertEqual(json.loads(target.read_text()), {"a": 1})
            self.assertEqual(target.stat().st_mode & 0o077, 0)

    def test_bug30_export_scrub_reaches_nested_secrets(self):
        out = base.scrub_settings_for_export(
            {
                "keep": 1,
                "sites": {"a": {"proxy": "http://u:p@h", "speed": 5}},
                "list": [{"webhook_url": "https://x/token", "n": 2}],
            }
        )
        self.assertEqual(out, {"keep": 1, "sites": {"a": {"speed": 5}}, "list": [{"n": 2}]})

    def test_l2_settings_saved_with_a_bom_are_still_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_bytes(b"\xef\xbb\xbf" + json.dumps({"speed_limit": "1 MB/s", "sentinel_x": 1}).encode())
            with patch.object(base, "CONFIG_PATH", path):
                loaded = base.load_settings()
            self.assertEqual(loaded.get("speed_limit"), "1 MB/s")


class ServiceFixTests(unittest.TestCase):
    def test_bug12_history_rows_with_a_missing_duration_do_not_break_the_stats(self):
        result = services.kpis(
            [{"success": True, "duration": None, "size": "12"}, {"success": True, "duration": 2, "size": 8}]
        )
        self.assertEqual(result["total"], 2)

    def test_bug13_same_file_with_different_spelling_is_counted_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.bin"
            path.write_bytes(b"x" * 10)
            rows = [
                {"status": "Completed", "file_path": str(path), "website": "s"},
                {"status": "Completed", "file_path": str(Path(tmp) / "." / "a.bin"), "website": "s"},
            ]
            self.assertEqual(services.storage_breakdown(rows)["total_bytes"], 10)

    def test_bug14_unknown_length_matches_nothing(self):
        rows = [{"title": "a", "status": "Completed", "date": "2026-01-01 10:00:00"}]
        self.assertEqual(services.filter_entries(rows, length="nonsense"), [])
        self.assertEqual(len(services.filter_entries(rows)), 1)

    def test_bug15_bad_version_gives_a_friendly_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "h.json"
            path.write_text(json.dumps({"version": "abc", "entries": []}))
            with self.assertRaises(ValueError) as caught:
                services.read_history_file(str(path))
            self.assertIn("Media Downloader history", str(caught.exception))

    def test_bug16_export_leaves_no_temp_file_and_writes_the_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "export.json"
            ok, _ = services.export_all({}, str(target))
            self.assertTrue(ok)
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["export.json"])

    def test_bug33_csv_import_stops_at_the_entry_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "h.csv"
            path.write_text("title,url\n" + "".join(f"t{i},http://x/{i}\n" for i in range(50)), encoding="utf-8")
            with patch("core.history.library.MAX_IMPORT_ENTRIES", 7):
                self.assertEqual(len(services.read_history_file(str(path))), 7)

    def test_bug5_options_adapter_works_without_a_widget(self):
        class Panel:
            def aria2c_enabled(self):
                return False

            def aria2c_requested(self):
                return True

        self.assertTrue(Panel().aria2c_requested())
        self.assertIn("aria2c_requested", services.build_base_options.__code__.co_names)


class ArchiveFixTests(unittest.TestCase):
    def test_bug23_rar_parts_with_different_padding_are_one_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("movie.part1.rar", "movie.part02.rar", "movie.part3.rar"):
                (Path(tmp) / name).write_bytes(b"x")
            found = archives.archive_set(Path(tmp) / "movie.part1.rar")
            self.assertTrue(found.complete)

    def test_bug20_zip_count_is_the_files_on_disk(self):
        import zipfile

        with tempfile.TemporaryDirectory() as tmp:
            zpath = Path(tmp) / "a.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("one.txt", "1")
                zf.writestr("dir/two.txt", "2")
            out = Path(tmp) / "out"
            out.mkdir()
            self.assertEqual(archives.extract_set(zpath, out), 2)


class DialogFixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        __import__("_testkit")  # offscreen Qt and import paths
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])
        from ui.dialogs import dialogs

        cls.dialogs = dialogs

    def _drop(self, dialog):
        from PySide6.QtCore import QCoreApplication, QEvent

        dialog.close()
        dialog.finished.emit(0)
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def test_item4_a_file_is_not_a_writable_download_folder(self):
        with tempfile.NamedTemporaryFile() as handle:
            rows = self.dialogs.setup_check_lines(handle.name, "ffmpeg")
        self.assertEqual(rows[0][0], "warn")

    def test_item9_resolution_labels_with_decimals_sort_without_error(self):
        key = self.dialogs._number_sort_key
        self.assertEqual(sorted(["720p", "1080.0p", "360p"], key=key, reverse=True), ["1080.0p", "720p", "360p"])
        self.assertEqual(key("\u2014"), 0.0)

    def test_items_1_2_3_dependency_dialog_handles_a_failing_check(self):
        seen = []

        def fake_run(fn, *args, **kwargs):
            seen.append(kwargs)

        with tempfile.TemporaryDirectory() as tmp, patch("ui.dialogs.dialogs_deps_sites.run_in_background", fake_run):
            dialog = self.dialogs.DependencyDialog(tmp)
            self.assertIn("on_error", seen[-1])
            self.assertFalse(dialog.recheck_btn.isEnabled())
            self.assertFalse(dialog.run_all_btn.isEnabled())
            seen[-1]["on_error"]("boom")
            self.assertTrue(dialog.recheck_btn.isEnabled())
            self.assertTrue(dialog.run_all_btn.isEnabled())
            self.assertIn("boom", dialog.status_label.text())
            self._drop(dialog)

    def test_item8_a_finished_worker_does_not_touch_a_closed_dialog(self):
        seen = []
        with patch("ui.dialogs.dialogs_urls.run_in_background", lambda fn, *a, **k: seen.append(k)):
            dialog = self.dialogs.URLPreviewDialog(["http://example.invalid/a"])
        self.assertIn("on_error", seen[-1])  # item 13
        self._drop(dialog)
        row = {"original": "a", "normalized": "a", "redirected": "a", "url_type": "x"}
        seen[-1]["on_done"]([row])  # used to raise: C++ object already deleted
        seen[-1]["on_error"]("late")

    def test_items_5_7_range_follows_the_new_tab(self):
        dialog = self.dialogs.PlaylistDownloadDialog("Chan", 10, entries=[{"title": f"v{i}"} for i in range(10)])
        dialog._apply_new_entries([{"title": f"s{i}"} for i in range(50)])
        self.assertEqual(dialog.total_entries, 50)
        self.assertEqual(dialog.end_spin.maximum(), 50)
        self.assertEqual(dialog.end_spin.value(), 50)
        dialog._apply_new_entries([{"title": "only"}])
        self.assertEqual(dialog.end_spin.maximum(), 1)
        self._drop(dialog)

    def test_item14_public_time_check(self):
        self.assertTrue(base.is_hhmm("07:30"))
        self.assertFalse(base.is_hhmm("7:30"))
        self.assertFalse(base.is_hhmm(None))


class SecondRoundTests(unittest.TestCase):
    def test_g1_query_keys_that_only_start_like_tracking_ones_are_kept(self):
        from core.downloads.guards import normalize_url

        self.assertNotEqual(normalize_url("http://x/y?size=1"), normalize_url("http://x/y?size=2"))
        self.assertNotEqual(normalize_url("http://x/y?sid=1"), normalize_url("http://x/y?sid=2"))
        self.assertEqual(normalize_url("http://x/y?utm_source=a&id=1"), normalize_url("http://x/y?id=1"))

    def test_u1_a_bad_port_is_not_an_exception(self):
        from core.base import SynchronousScheduler
        from core.downloads.guards import normalize_url
        from core.downloads.queue_manager import QueueManager

        self.assertEqual(normalize_url("http://h:99999/x"), "http://h:99999/x")
        manager = QueueManager(scheduler=SynchronousScheduler())
        manager.duplicate_policy = "skip"
        self.assertTrue(manager.enqueue("http://h:99999/x", {}, title="t", auto_start=False))
        self.assertEqual(utils.direct_filename("http://[::1/x"), "download")
        self.assertEqual(utils.classify_url("http://[::1/x"), utils.MEDIA)

    def test_t3_base32_and_hex_magnets_are_the_same_download(self):
        import base64

        from core.downloads.guards import normalize_url

        raw = bytes(range(20))
        self.assertEqual(
            normalize_url("magnet:?xt=urn:btih:" + raw.hex()),
            normalize_url("magnet:?xt=urn:btih:" + base64.b32encode(raw).decode()),
        )

    def test_m1_utf16_metalink_cannot_smuggle_an_entity_past_the_check(self):
        from core.net import metalink

        xml = (
            '<?xml version="1.0"?><!DOCTYPE metalink [<!ENTITY a "AAAA">]>'
            '<metalink xmlns="urn:ietf:params:xml:ns:metalink"><file name="&a;.bin"><url>http://x/a</url></file></metalink>'
        )
        for data in (xml.encode("utf-8"), xml.encode("utf-16")):
            with self.assertRaises(metalink.MetalinkError):
                metalink.parse_metalink(data)
        plain = xml.split("]>")[1].replace("&a;", "a").encode()
        self.assertEqual(metalink.parse_metalink(b"\xef\xbb\xbf" + plain)[0].name, "a.bin")

    def test_f7_ftp_never_replaces_a_finished_file_when_overwrite_is_off(self):
        from core.net.ftp import FtpDownloader

        class Fake:
            def size(self, path):
                return 5

            def retrbinary(self, command, callback, blocksize=0, rest=None):
                callback(b"NEWNW")

            def quit(self):
                pass

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "a.bin").write_bytes(b"KEEP!")
            (folder / "a.bin.part").write_bytes(b"")
            downloader = FtpDownloader("ftp://h/a.bin", folder)
            downloader._connect = lambda: Fake()
            result = downloader.run()
            self.assertEqual((folder / "a.bin").read_bytes(), b"KEEP!")
            self.assertNotEqual(result.path.name, "a.bin")
            self.assertEqual(result.path.read_bytes(), b"NEWNW")
        self.assertFalse(__import__("core.net.ftp", fromlist=["x"]).is_ftp_url("http://[::1/x"))

    def test_q1_a_running_direct_downloads_part_file_is_not_an_orphan(self):
        from core.downloads.partial_files import PartialFiles

        class Fake:
            pass

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "movie.mp4.part").write_bytes(b"x")
            (folder / "movie (1).mp4.part").write_bytes(b"x")
            (folder / "stranger.zip.part").write_bytes(b"x")
            fake = Fake()
            fake.queue_items = {
                "1": {
                    "status": "Downloading",
                    "url": "http://h/movie.mp4",
                    "title": "movie.mp4",
                    "folder": str(folder),
                    "file_path": None,
                    "options": {"_job_kind": "direct"},
                }
            }
            names = [p.name for p in PartialFiles(fake).find_orphaned_partials(str(folder))]
            self.assertEqual(names, ["stranger.zip.part"])

    def test_lg1_saved_logins_file_is_owner_only_from_the_start(self):
        from core.net import logins

        if os.name == "nt":
            self.skipTest("permission bits are not meaningful on Windows")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "site_logins.json"
            stale = path.with_suffix(".tmp")
            stale.write_text("old")
            stale.chmod(0o666)
            logins.save_logins([{"host": "example.com", "username": "u", "password": "p"}], path)
            self.assertEqual(path.stat().st_mode & 0o077, 0)
            self.assertEqual(logins.load_logins(path)[0]["password"], "p")

    def test_t6_a_lone_ipv6_address_is_a_block_list_entry(self):
        from core.downloads.torrent import parse_ip_filter

        self.assertEqual(parse_ip_filter("::1\n10.0.0.1"), [("::1", "::1"), ("10.0.0.1", "10.0.0.1")])

    def test_s1_more_launchers_count_as_risky(self):
        from core.processing.scanner import should_scan

        for name in ("a.url", "a.sh", "a.py", "a.msp"):
            self.assertTrue(should_scan({"mode": "Risky files"}, name), name)
        self.assertFalse(should_scan({"mode": "Risky files"}, "a.mp4"))


class MediaOptionTests(unittest.TestCase):
    def test_abbreviated_and_exec_flags_are_denied(self):
        from core.processing import media

        for flag in (
            "--config-loc x",
            "--batch-f /etc/hosts",
            "--plugin-d /tmp",
            "--netrc-c x",
            "--netrc-location /x",
            "--downloader x",
            "--external-downloader x",
            "--write-pages",
            "--cache-dir /tmp",
        ):
            result = media.parse(flag)
            self.assertTrue(result.errors, flag)
            self.assertFalse(result.options, flag)

    def test_normal_flags_still_pass(self):
        from core.processing import media

        result = media.parse("--merge-output-format mkv --embed-metadata")
        self.assertFalse(result.errors)
        self.assertEqual(result.options["merge_output_format"], "mkv")

    def test_site_in_a_file_name_is_not_expanded_twice(self):
        import sys
        import tempfile

        from core.processing import media

        out = Path(tempfile.mkdtemp()) / "out.txt"
        target = out.parent / "x{site}y.txt"
        target.write_text("")
        code = "import sys;open(sys.argv[1],'w').write(sys.argv[2])"
        rule = {"command": f'{sys.executable} -c "{code}" {out} {{name}}'}
        media._run_command(rule, str(target), "evil.com", None)
        self.assertEqual(out.read_text(), "x{site}y.txt")


class LastRoundTests(unittest.TestCase):
    def test_hotkey_callback_error_does_not_escape(self):
        from ui.system.hotkey import WM_HOTKEY, GlobalHotkey

        def boom():
            raise RuntimeError("x")

        key = GlobalHotkey(boom, api=object())
        with self.assertLogs("ui.system.hotkey", level="ERROR"):
            self.assertTrue(key.handle_message(WM_HOTKEY, key.HOTKEY_ID))

    def test_logins_dialog_survives_an_unwritable_file(self):
        import tempfile
        from unittest import mock

        from ui.dialogs.logins import SiteLoginsDialog

        blocker = Path(tempfile.mkdtemp()) / "file"
        blocker.write_text("x")
        dialog = SiteLoginsDialog(path=blocker / "ui.dialogs.logins.json")  # its parent is a file, so saving fails
        dialog.host_edit.setText("a.example.com")
        dialog.user_edit.setText("u")
        with mock.patch("PySide6.QtWidgets.QMessageBox.warning") as warned:
            dialog._save_entry()
        self.assertTrue(warned.called)

    def test_imported_history_is_never_offered_for_deletion(self):
        import tempfile

        from core.downloads import services

        victim = Path(tempfile.mkdtemp()) / "keep.pdf"
        victim.write_bytes(b"x" * 100)
        base = {"title": "t", "status": "Completed", "date": "2020-01-01 10:00:00", "file_path": str(victim)}
        self.assertEqual(len(services.cleanup_candidates([dict(base)], older_than_days=30)), 1)
        self.assertEqual(services.cleanup_candidates([dict(base, imported=True)], older_than_days=30), [])

    def test_cleanup_ignores_files_outside_the_saved_folder(self):
        import tempfile

        from core.downloads import services

        root = Path(tempfile.mkdtemp())
        (root / "dl").mkdir()
        inside, outside = root / "dl" / "a.mp4", root / "other.pdf"
        inside.write_bytes(b"x" * 10)
        outside.write_bytes(b"x" * 10)
        base = {"title": "t", "status": "Completed", "date": "2020-01-01 10:00:00", "folder": str(root / "dl")}
        rows = services.cleanup_candidates(
            [dict(base, file_path=str(inside)), dict(base, file_path=str(outside))], older_than_days=30
        )
        self.assertEqual([entry["file_path"] for entry, _ in rows], [str(inside)])

    def test_duplicate_finder_compares_content_not_names_or_sizes(self):
        import os
        import tempfile

        from core.downloads import services

        root = Path(tempfile.mkdtemp())
        same = os.urandom(3 * 1024 * 1024)
        tweaked = bytearray(same)
        tweaked[len(same) // 2] ^= 0xFF  # same size, same ends, different middle
        files = {
            "a.bin": same,
            "copy of a.bin": same,
            "middle.bin": bytes(tweaked),
            "other.bin": os.urandom(100),
            "empty.bin": b"",
        }
        entries = []
        for n, (name, data) in enumerate(files.items()):
            (root / name).write_bytes(data)
            entries.append(
                {
                    "title": name,
                    "status": "Completed",
                    "date": f"2020-01-0{n + 1} 10:00:00",
                    "file_path": str(root / name),
                }
            )
        entries.append(dict(entries[0], title="same file, second row"))  # the same path twice is not a duplicate
        entries.append(dict(entries[0], title="imported", imported=True, file_path=str(root / "copy of a.bin")))
        groups = services.find_duplicate_files(entries)
        self.assertEqual([[e["title"] for e, _ in g] for g in groups], [["a.bin", "copy of a.bin"]])

    def test_ytdlp_update_rolls_back_when_the_new_version_does_not_start(self):
        from types import SimpleNamespace as R

        from core.utils import update_ytdlp_with_rollback

        def runner(script):
            calls = []

            def run(cmd, **kw):
                calls.append(cmd)
                return script(cmd)

            return run, calls

        ok = lambda out="": R(returncode=0, stdout=out, stderr="")
        # starts fine: no rollback
        run, calls = runner(lambda cmd: ok("2026.9.1") if "-c" in cmd else ok())
        self.assertEqual(update_ytdlp_with_rollback("py", "2026.8.1", run), (True, ""))
        self.assertEqual(len(calls), 2)
        # does not start: the previous version is installed again
        run, calls = runner(lambda cmd: R(returncode=1, stdout="", stderr="boom") if "-c" in cmd else ok())
        done, text = update_ytdlp_with_rollback("py", "2026.8.1", run)
        self.assertFalse(done)
        self.assertIn("2026.8.1 was put back", text)
        self.assertIn("yt-dlp==2026.8.1", calls[-1])
        # pip itself fails: nothing else is tried
        run, calls = runner(lambda cmd: R(returncode=1, stdout="", stderr="no network"))
        self.assertEqual(update_ytdlp_with_rollback("py", "1", run), (False, "no network"))
        self.assertEqual(len(calls), 1)

    def test_serve_and_desktop_share_one_lock(self):
        import tempfile

        from core.system.integration import acquire_process_lock

        path = Path(tempfile.mkdtemp()) / "mdu_serve.lock"
        first = acquire_process_lock(path)
        self.assertIsNotNone(first)
        self.assertIsNone(acquire_process_lock(path))
        first.close()


if __name__ == "__main__":
    unittest.main()


class NetworkPathOpenerTests(unittest.TestCase):
    def test_openers_ignore_network_paths(self):
        from unittest.mock import patch

        from core import utils

        with patch.object(utils.subprocess, "run") as run, patch.object(utils, "_open_with_default_handler") as opener:
            for bad in ("\\\\server\\share\\a.mp4", "//server/share/a.mp4", "smb://h/a.mp4", "http://x/a.mp4"):
                utils.reveal_file(bad)
                utils.open_file(bad)
                utils.open_folder(bad)
        run.assert_not_called()
        opener.assert_not_called()


class BatchScriptCommandTests(unittest.TestCase):
    def test_batch_script_refuses_shell_characters_in_file_name(self):
        from unittest.mock import patch

        from core import utils

        with patch.object(utils.os, "name", "nt"), patch.object(utils.subprocess, "run") as run:
            ok, message = utils.run_post_download_command("hook.cmd {file}", "a & calc.mp4")
        self.assertFalse(ok)
        self.assertIn("Refused", message)
        run.assert_not_called()


class PostRuleBatchCommandTests(unittest.TestCase):
    def test_rule_command_refuses_shell_characters_for_a_batch_script_on_windows(self):
        from pathlib import PurePosixPath
        from unittest.mock import patch

        from core.processing import post_rules

        with (
            patch.object(post_rules.os, "name", "nt"),
            patch.object(post_rules, "Path", PurePosixPath),
            patch.object(post_rules.subprocess, "Popen") as popen,
        ):
            result = post_rules._run_command({"command": "hook.cmd {file}"}, "/x/a & calc.mp4", "", None)
        self.assertFalse(result["ok"])
        self.assertIn("Refused", result["error"])
        popen.assert_not_called()

    def test_rule_command_with_a_plain_name_still_runs(self):
        from pathlib import PurePosixPath
        from unittest.mock import MagicMock, patch

        from core.processing import post_rules

        proc = MagicMock()
        proc.communicate.return_value = ("done", None)
        proc.returncode = 0
        with (
            patch.object(post_rules.os, "name", "nt"),
            patch.object(post_rules, "Path", PurePosixPath),
            patch.object(post_rules.subprocess, "Popen", return_value=proc) as popen,
        ):
            result = post_rules._run_command({"command": "hook.cmd {file}"}, "/x/movie.mp4", "", None)
        popen.assert_called_once()
        self.assertTrue(result["ok"])


class RedirectToInternalTests(unittest.TestCase):
    def test_public_host_cannot_redirect_to_loopback(self):
        import urllib.error
        import urllib.request
        from unittest.mock import patch

        from core.net import netpolicy

        handler = netpolicy._SameHostCredentialsRedirect()
        req = urllib.request.Request("http://example.test/a")
        with patch.object(netpolicy, "_host_is_internal", side_effect=lambda h: h == "127.0.0.1"):
            with self.assertRaises(urllib.error.URLError):
                handler.redirect_request(req, None, 302, "Found", {}, "http://127.0.0.1/secret")
            handler.redirect_request(req, None, 302, "Found", {}, "http://cdn.test/file")

    def test_a_redirect_from_a_public_host_is_marked_for_the_connect_time_check(self):
        import urllib.request
        from unittest.mock import patch

        from core.net import netpolicy

        handler = netpolicy._SameHostCredentialsRedirect()
        req = urllib.request.Request("http://example.test/a")
        with patch.object(netpolicy, "_host_is_internal", return_value=False):
            hop = handler.redirect_request(req, None, 302, "Found", {}, "http://cdn.test/file")
            self.assertTrue(hop._mdu_public_origin)
            again = handler.redirect_request(hop, None, 302, "Found", {}, "http://cdn2.test/file")
            self.assertTrue(again._mdu_public_origin)
        with patch.object(netpolicy, "_host_is_internal", return_value=True):  # a LAN origin stays unchecked
            lan = handler.redirect_request(
                urllib.request.Request("http://nas.lan/a"), None, 302, "Found", {}, "http://other.lan/b"
            )
            self.assertFalse(getattr(lan, "_mdu_public_origin", False))

    def test_a_connection_that_reaches_an_internal_address_is_refused_after_a_public_redirect(self):
        import threading
        import urllib.error
        import urllib.request
        from http.server import BaseHTTPRequestHandler, HTTPServer

        from core.net import netpolicy

        class Hello(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, *a):
                pass

        server = HTTPServer(("127.0.0.1", 0), Hello)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        opener = netpolicy.NetworkPolicy().opener()
        url = f"http://127.0.0.1:{server.server_address[1]}/"
        with opener.open(urllib.request.Request(url), timeout=5) as resp:  # typed by the user: allowed
            self.assertEqual(resp.read(), b"ok")
        marked = urllib.request.Request(url)
        marked._mdu_public_origin = True  # arrived through a public redirect
        with self.assertRaises(urllib.error.URLError):
            opener.open(marked, timeout=5)

    def test_internal_checks(self):
        from core.net import netpolicy

        self.assertTrue(netpolicy._host_is_internal("127.0.0.1"))
        self.assertTrue(netpolicy._host_is_internal("169.254.169.254"))
        self.assertFalse(netpolicy._host_is_internal("8.8.8.8"))


class UpdateUnpackCapTests(unittest.TestCase):
    def test_oversized_unpack_is_refused_before_anything_is_written(self):
        import hashlib
        import io
        import tempfile
        import zipfile
        from pathlib import Path
        from unittest.mock import patch

        from core import utils

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("app/file.txt", "x" * 100)
        data = buf.getvalue()

        class Resp(io.BytesIO):
            headers = {"Content-Length": str(len(data))}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        class Opener:
            def open(self, url, timeout=0):
                return Resp(data)

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(utils, "build_proxy_opener", return_value=Opener()),
            patch("core.system.app_update._MAX_UPDATE_UNPACKED_BYTES", 10),
        ):
            ok, message = utils.download_and_apply_app_update(
                "https://github.com/o/r/releases/download/v1/a.zip",
                tmp,
                expected_sha256=hashlib.sha256(data).hexdigest(),
            )
            self.assertFalse(ok)
            self.assertIn("unpacks", message)
            self.assertFalse((Path(tmp) / "file.txt").exists())


class FtpProbeProxyTests(unittest.TestCase):
    def test_ftp_probe_is_skipped_when_a_proxy_is_set(self):
        from unittest.mock import patch

        from core.net import link_router, netpolicy

        before = netpolicy.default_proxy()
        netpolicy.set_default_proxy("http://127.0.0.1:9")
        self.addCleanup(netpolicy.set_default_proxy, before)
        with patch("core.net.ftp.FtpDownloader") as ftp:
            self.assertIsNone(link_router._ftp_size("ftp://example.com/a.bin"))
        ftp.assert_not_called()


class PreviewPeerCheckTests(unittest.TestCase):
    def test_preview_refuses_a_connection_that_lands_on_loopback(self):
        """A public-looking name that resolves to 127.0.0.1 after the up-front check is still refused."""
        import http.server
        import threading
        from unittest.mock import patch

        from core import utils

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_HEAD(self):
                Handler.hit = True
                self.send_response(200)
                self.end_headers()

            do_GET = do_HEAD

            def log_message(self, *a):
                pass

        Handler.hit = False
        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://rebind.example:{server.server_address[1]}/x"
        import socket

        orig = socket.getaddrinfo

        def fake(host, *a, **k):
            return orig("127.0.0.1", *a, **k) if host == "rebind.example" else orig(host, *a, **k)

        with (
            patch.object(utils, "_is_public_http_url", return_value=(True, "")),
            patch.object(socket, "getaddrinfo", fake),
        ):
            result = utils.expand_url_redirect(url, timeout=3)
        self.assertEqual(result, url)
        self.assertFalse(Handler.hit, "the request reached the loopback server")
