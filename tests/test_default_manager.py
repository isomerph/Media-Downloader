"""Phase 3: start with Windows, the setup checklist and its fixes, repair, extension detection, installer and winget."""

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

import json
import shutil
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from core.system import associations, autostart, defaults, integration
from ui.toolkit import kit as theme
from ui.toolkit import kit as ui_kit

ROOT = _HERE.parent
app = None


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet("light"))
    ui_kit.set_theme("light")


class FakeRegistry:
    def __init__(self):
        self.keys = {}

    def set(self, path, name, value):
        self.keys.setdefault(path, {})[name] = value

    def get(self, path, name):
        return self.keys.get(path, {}).get(name)

    def delete_tree(self, path):
        for key in [k for k in self.keys if k == path or k.startswith(path + "\\")]:
            del self.keys[key]

    def delete_value(self, path, name):
        self.keys.get(path, {}).pop(name, None)


CMD = '"C:\\Apps\\MediaDownloaderUltra.exe" "%1"'
RUN = '"C:\\Apps\\MediaDownloaderUltra.exe" --background'


class AutostartTests(unittest.TestCase):
    def test_enable_writes_the_background_command_and_disable_removes_it(self):
        reg = FakeRegistry()
        self.assertFalse(autostart.is_enabled(reg))
        self.assertTrue(autostart.set_enabled(True, reg, RUN))
        self.assertEqual(reg.get(autostart.RUN_KEY, autostart.VALUE_NAME), RUN)
        self.assertTrue(autostart.is_current(reg, RUN))
        self.assertFalse(autostart.is_current(reg, '"D:\\Other.exe" --background'))
        self.assertTrue(autostart.is_current(reg, RUN.upper()))  # path case does not matter on Windows
        reg.set(autostart.RUN_KEY, autostart.VALUE_NAME, "   ")
        self.assertFalse(autostart.is_enabled(reg))  # a blank value is not enabled
        self.assertFalse(autostart.is_current(reg, RUN))
        reg.set(autostart.RUN_KEY, autostart.VALUE_NAME, RUN)
        self.assertFalse(autostart.set_enabled(False, reg))
        self.assertFalse(autostart.is_enabled(reg))

    def test_command_always_carries_the_background_flag(self):
        self.assertTrue(autostart.command().endswith(autostart.BACKGROUND_FLAG))

    def test_not_windows_and_no_registry_gives_a_clear_error(self):
        with (
            patch.object(autostart, "file_target", return_value=None),
            patch.object(autostart.sys, "platform", "freebsd"),
            self.assertRaises(OSError),
        ):
            autostart.set_enabled(True)


class RepairTests(unittest.TestCase):
    def test_repair_repoints_our_entries_after_the_app_moved(self):
        reg = FakeRegistry()
        old = '"C:\\Old\\MediaDownloaderUltra.exe" "%1"'
        associations.register(reg, old)
        self.assertTrue(associations.repair(reg, CMD))
        self.assertEqual(reg.get(r"Software\Classes\magnet\shell\open\command", ""), CMD)
        self.assertEqual(reg.get(r"Software\Classes\MediaDownloaderUltra.Url\shell\open\command", ""), CMD)
        self.assertFalse(associations.repair(reg, CMD), "a second repair has nothing to do")

    def test_repair_never_takes_a_type_another_program_owns(self):
        reg = FakeRegistry()
        associations.register(reg, CMD)
        other = '"C:\\Torrent\\other.exe" "%1"'
        reg.set(r"Software\Classes\magnet\shell\open\command", "", other)
        associations.repair(reg, '"C:\\New\\MediaDownloaderUltra.exe" "%1"')
        self.assertEqual(reg.get(r"Software\Classes\magnet\shell\open\command", ""), other)

    def test_repair_does_nothing_if_the_app_was_never_registered(self):
        reg = FakeRegistry()
        self.assertFalse(associations.repair(reg, CMD))
        self.assertEqual(reg.keys, {})


class ChecklistTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def rows(self, reg, settings=None, host=None, seen=None, now=1_000_000.0):
        return {r.key: r for r in defaults.collect(settings or {}, reg, now, host if host is not None else {}, seen)}

    def test_everything_missing_on_a_fresh_machine(self):
        rows = self.rows(FakeRegistry())
        self.assertEqual({k for k, r in rows.items() if r.ok}, set())
        self.assertFalse(rows["extension"].fixable)
        self.assertIn("need attention", defaults.summary(list(rows.values())))

    def test_apply_fixes_makes_every_fixable_item_right(self):
        reg, settings, installed = FakeRegistry(), {}, []
        with (
            patch.object(associations, "open_command", return_value=CMD),
            patch.object(autostart, "command", return_value=RUN),
        ):
            errors = defaults.apply_fixes(settings, self.tmp, reg, host_installer=lambda d: installed.append(d))
            rows = self.rows(reg, settings, host={"Chrome": True}, seen=1_000_000.0 - 5)
        self.assertEqual(errors, {})
        self.assertEqual(installed, [self.tmp])
        self.assertTrue(all(r.ok for r in rows.values()), {k: r.detail for k, r in rows.items() if not r.ok})
        self.assertTrue(settings["api_enabled"] and settings["start_with_windows"] and settings["default_setup_done"])
        self.assertEqual(defaults.summary(list(rows.values())), "All set.")

    def test_a_failing_step_is_reported_and_the_others_still_run(self):
        reg, settings = FakeRegistry(), {}

        def broken(_dir):
            raise RuntimeError("no permission")

        with (
            patch.object(associations, "open_command", return_value=CMD),
            patch.object(autostart, "command", return_value=RUN),
        ):
            errors = defaults.apply_fixes(settings, self.tmp, reg, host_installer=broken)
        self.assertEqual(list(errors), ["host"])
        self.assertTrue(associations.status(reg)["magnet"])

    def test_old_extension_sighting_counts_as_not_installed(self):
        rows = self.rows(FakeRegistry(), seen=1_000_000.0 - defaults.EXTENSION_FRESH_SECONDS - 1)
        self.assertFalse(rows["extension"].ok)

    def test_repair_only_runs_after_the_user_chose_to_set_up_and_fixes_autostart(self):
        reg, settings = FakeRegistry(), {"start_with_windows": True}
        autostart.set_enabled(True, reg, '"C:\\Old\\a.exe" --background')
        with patch.object(autostart, "command", return_value=RUN):
            self.assertEqual(defaults.repair(settings, None, reg), [], "not set up yet: leave everything alone")
            settings["default_setup_done"] = True
            self.assertEqual(defaults.repair(settings, None, reg), ["autostart"])
            self.assertTrue(autostart.is_current(reg, RUN))

    def test_repair_reinstalls_a_browser_host_only_when_some_but_not_all_are_broken(self):
        calls = []
        settings = {"default_setup_done": True, "api_enabled": True}
        with patch.object(integration, "host_status", return_value={"Chrome": True, "Edge": False}):
            self.assertEqual(
                defaults.repair(settings, self.tmp, FakeRegistry(), lambda d: calls.append(d)), ["browser"]
            )
        with patch.object(integration, "host_status", return_value={"Chrome": False, "Edge": False}):
            self.assertEqual(defaults.repair(settings, self.tmp, FakeRegistry(), lambda d: calls.append(d)), [])
        self.assertEqual(len(calls), 1, "a browser the user never set up is not installed behind their back")

    def test_reminder_is_once_a_day_and_never_before_setup(self):
        rows = [defaults.Check("magnet", "Magnet links", False)]
        self.assertFalse(defaults.should_nag({}, rows, 1e9))
        settings = {"default_setup_done": True}
        self.assertTrue(defaults.should_nag(settings, rows, 1e9))
        settings["defaults_last_nag"] = 1e9 - 60
        self.assertFalse(defaults.should_nag(settings, rows, 1e9))
        settings["defaults_last_nag"] = 1e9 - defaults.NAG_INTERVAL_SECONDS
        self.assertTrue(defaults.should_nag(settings, rows, 1e9))
        self.assertFalse(defaults.should_nag(settings, [defaults.Check("extension", "x", False, fixable=False)], 1e9))

    def test_settings_keys_are_validated(self):
        from core.base import validate_settings

        out = validate_settings({"start_with_windows": ["x"], "default_setup_done": True, "defaults_last_nag": -5})
        self.assertIs(out["start_with_windows"], False)
        self.assertIs(out["default_setup_done"], True)
        self.assertEqual(out["defaults_last_nag"], 0)


class HostStatusTests(unittest.TestCase):
    def test_host_status_detects_a_launcher_that_points_somewhere_else(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        launcher = integration.write_launcher(tmp / "native_host")
        manifest = tmp / "host.json"
        manifest.write_text(json.dumps({"path": str(launcher)}), encoding="utf-8")
        reg = FakeRegistry()
        for _browser, key in integration.CHROMIUM_KEYS.items():
            reg.set(key + "\\" + integration.HOST_NAME, "", str(manifest))
        self.assertTrue(all(integration.host_status(reg).values()))
        launcher.write_text("#!/bin/sh\nexec '/old/place/app'\n", encoding="utf-8")
        self.assertFalse(any(integration.host_status(reg).values()))
        self.assertFalse(any(integration.host_status(FakeRegistry()).values()))


class ExtensionSeenTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        patcher = patch("core.base.APP_DATA_DIR", self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)
        integration._extension_noted = 0.0

    def test_note_and_read_back(self):
        self.assertIsNone(integration.extension_last_seen())
        integration.note_extension_seen(1234.0)
        self.assertEqual(integration.extension_last_seen(), 1234.0)

    def test_the_service_notes_only_requests_that_say_they_come_from_the_extension(self):
        from test_integration import FakeBackend

        service = integration.ApiService(FakeBackend(), "tok")
        base = {"host": "127.0.0.1:8765", "authorization": "Bearer tok"}
        service.handle("GET", "/v1/status", dict(base))
        self.assertIsNone(integration.extension_last_seen())
        service.handle("GET", "/v1/status", {**base, "x-mdu-client": "extension"})
        self.assertIsNotNone(integration.extension_last_seen())

    def test_the_native_host_identifies_itself(self):
        client = integration.ApiClient("http://127.0.0.1:1", "tok", client="extension")
        self.assertEqual(client.client, "extension")
        self.assertEqual(integration._client.__code__.co_names.count("ApiClient"), 1)


class SetupDialogTests(unittest.TestCase):
    def test_dialog_shows_the_checklist_and_the_button_fixes_it(self):
        from ui.dialogs.setup_dialog import DefaultSetupDialog

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        reg, settings, saved = FakeRegistry(), {}, []
        with patch.object(integration, "extension_last_seen", return_value=None):
            dialog = DefaultSetupDialog(
                settings, lambda s: saved.append(dict(s)), None, reg=reg, host_installer=lambda d: None
            )
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.make_default_btn.isEnabled())
        self.assertIn("need attention", dialog.summary_label.text())
        with (
            patch.object(associations, "open_command", return_value=CMD),
            patch.object(autostart, "command", return_value=RUN),
        ):
            with patch.object(integration, "extension_last_seen", return_value=None):
                self.assertEqual(dialog.make_default(), {})
        self.assertTrue(saved and saved[-1]["default_setup_done"])
        marks = {
            lab.property("setupKey"): lab.property("ok")
            for lab in dialog.findChildren(type(dialog.summary_label))
            if lab.property("setupKey")
        }
        self.assertTrue(marks["magnet"] and marks["torrent"] and marks["autostart"])
        self.assertFalse(marks["extension"], "only the user can install the extension")


class BackgroundStartTests(unittest.TestCase):
    def test_main_handles_the_background_flag(self):
        text = (ROOT / "src" / "ui" / "main.py").read_text(encoding="utf-8")
        self.assertIn('"--background" in sys.argv[1:]', text)
        self.assertIn('a != "--background"', text, "the flag must not reach the link handler")
        self.assertIn("window.showMinimized()", text)


class PackagingTests(unittest.TestCase):
    def test_installer_offers_autostart_and_removes_everything_it_added(self):
        text = (ROOT / "packaging" / "installer.iss").read_text(encoding="utf-8")
        for needle in (
            'Name: "autostart"',
            "--background",
            "uninsdeletevalue",
            "MediaDownloaderUltra.Url",
            "MediaDownloaderUltra.Torrent",
            "RegisteredApplications",
            "PrivilegesRequired=lowest",
        ):
            self.assertIn(needle, text)

    def test_installer_and_app_write_the_same_run_value(self):
        text = (ROOT / "packaging" / "installer.iss").read_text(encoding="utf-8")
        self.assertIn(autostart.RUN_KEY, text)
        self.assertIn(f'ValueName: "{autostart.VALUE_NAME}"', text)

    def test_winget_manifest_generator(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "make_winget_manifest", ROOT / "packaging" / "make_winget_manifest.py"
        )
        mw = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mw)
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        exe = tmp / "Setup.exe"
        exe.write_bytes(b"installer bytes")
        out = tmp / "out"
        with patch("builtins.print"):
            code = mw.main(
                [
                    "--version",
                    "1.2.3",
                    "--url",
                    "https://example.com/Setup.exe",
                    "--installer",
                    str(exe),
                    "--out",
                    str(out),
                ]
            )
        self.assertEqual(code, 0)
        names = sorted(p.name for p in (out / "1.2.3").iterdir())
        self.assertEqual(
            names,
            [
                "isomerph.MediaDownloaderUltra.installer.yaml",
                "isomerph.MediaDownloaderUltra.locale.en-US.yaml",
                "isomerph.MediaDownloaderUltra.yaml",
            ],
        )
        installer = (out / "1.2.3" / "isomerph.MediaDownloaderUltra.installer.yaml").read_text(encoding="utf-8")
        self.assertIn(mw.sha256_of(exe), installer)
        self.assertIn("InstallerType: inno", installer)
        self.assertIn("Scope: user", installer)
        self.assertIn("PackageVersion: 1.2.3", installer)


class HotkeyTests(unittest.TestCase):
    def test_parse_accepts_normal_combinations_only(self):
        from ui.system.hotkey import MOD_ALT, MOD_CONTROL, MOD_SHIFT, parse_hotkey

        self.assertEqual(parse_hotkey("Ctrl+Alt+D"), (MOD_CONTROL | MOD_ALT, ord("D")))
        self.assertEqual(parse_hotkey("ctrl + shift + f5"), (MOD_CONTROL | MOD_SHIFT, 0x74))
        self.assertEqual(parse_hotkey("Alt+7"), (MOD_ALT, ord("7")))
        for bad in (
            "",
            "D",
            "Ctrl",
            "Shift+D",
            "Ctrl+Alt",
            "Ctrl+Alt+DD",
            "Ctrl+F13",
            "Ctrl+Ctrl+Foo",
            "Foo+D",
            "Ctrl+Alt+D+E",
        ):
            self.assertIsNone(parse_hotkey(bad), bad)

    def test_settings_validation_matches_the_parser(self):
        from core.base import validate_settings
        from ui.system.hotkey import parse_hotkey

        for text in ("Ctrl+Alt+D", "Win+F2", "Shift+D", "nonsense", "", "Ctrl+Alt+F13"):
            kept = validate_settings({"global_hotkey": text})["global_hotkey"]
            self.assertEqual(bool(kept), parse_hotkey(text) is not None and bool(text), text)
        self.assertEqual(validate_settings({})["global_hotkey"], "", "off by default")

    def test_register_reports_a_taken_combination_and_never_claims_success(self):
        from ui.system.hotkey import GlobalHotkey

        class Api:
            def __init__(self, ok):
                self.ok, self.calls = ok, []

            def register(self, hwnd, hid, mods, vk):
                self.calls.append(("register", mods, vk))
                return self.ok

            def unregister(self, hwnd, hid):
                self.calls.append(("unregister",))

        taken = GlobalHotkey(lambda: None, Api(False))
        self.assertIn("already used", taken.register("Ctrl+Alt+D"))
        self.assertEqual((taken.active, taken.installed), ("", False))
        self.assertIn("Use Ctrl", GlobalHotkey(lambda: None, Api(True)).register("D"))
        api = Api(True)
        pressed = []
        hotkey = GlobalHotkey(lambda: pressed.append(1), api)
        self.assertEqual(hotkey.register("Ctrl+Alt+D"), "")
        self.addCleanup(hotkey.unregister)
        self.assertEqual(hotkey.active, "Ctrl+Alt+D")
        self.assertTrue(api.calls[0][1] & 0x4000, "no key repeat")
        self.assertFalse(hotkey.handle_message(0x0100, hotkey.HOTKEY_ID))
        self.assertFalse(hotkey.handle_message(0x0312, 1))
        self.assertTrue(hotkey.handle_message(0x0312, hotkey.HOTKEY_ID))
        self.assertEqual(pressed, [1])
        hotkey.unregister()
        self.assertEqual(api.calls[-1], ("unregister",))
        self.assertEqual(hotkey.active, "")

    def test_register_says_so_when_not_on_windows(self):
        from ui.system.hotkey import GlobalHotkey

        if sys.platform == "win32":
            return
        self.assertIn("Windows only", GlobalHotkey(lambda: None).register("Ctrl+Alt+D"))


class RollbackTests(unittest.TestCase):
    def setUp(self):
        self.app = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.app, True)
        (self.app / "app.txt").write_text("new", encoding="utf-8")
        old = self.app / "backups" / "20260101_101500"
        old.mkdir(parents=True)
        (old / "app.txt").write_text("old", encoding="utf-8")
        (old / "sub").mkdir()
        (old / "sub" / "lib.txt").write_text("old lib", encoding="utf-8")

    def test_list_shows_backups_newest_first_and_ignores_strangers(self):
        from core.utils import list_app_backups

        newer = self.app / "backups" / "20260301_000000"
        newer.mkdir()
        (newer / "x").write_text("x", encoding="utf-8")
        (self.app / "backups" / "notes").mkdir()
        (self.app / "backups" / "20260201_000000").mkdir()  # empty: nothing to restore
        rows = list_app_backups(str(self.app))
        self.assertEqual([r["name"] for r in rows], ["20260301_000000", "20260101_101500"])
        self.assertEqual(rows[1]["files"], 2)
        self.assertEqual(rows[1]["when"], "2026-01-01 10:15")
        self.assertEqual(list_app_backups(str(self.app / "missing")), [])

    def test_restore_puts_old_files_back_and_keeps_the_current_ones_in_a_new_backup(self):
        from core.utils import list_app_backups, restore_app_backup

        ok, message = restore_app_backup(str(self.app), "20260101_101500")
        self.assertTrue(ok, message)
        self.assertEqual((self.app / "app.txt").read_text(encoding="utf-8"), "old")
        self.assertEqual((self.app / "sub" / "lib.txt").read_text(encoding="utf-8"), "old lib")
        names = [b["name"] for b in list_app_backups(str(self.app))]
        self.assertEqual(len(names), 2, "the replaced files were saved so the rollback can be undone")
        newest = [n for n in names if n != "20260101_101500"][0]
        self.assertEqual((self.app / "backups" / newest / "app.txt").read_text(encoding="utf-8"), "new")
        ok, _ = restore_app_backup(str(self.app), newest)
        self.assertTrue(ok)
        self.assertEqual((self.app / "app.txt").read_text(encoding="utf-8"), "new")

    def test_restore_refuses_bad_names_and_paths_outside_the_app(self):
        from core.utils import restore_app_backup

        for name in ("", "..", "../..", "20260101_101500/../..", "latest", "backups"):
            self.assertFalse(restore_app_backup(str(self.app), name)[0], name)
        self.assertFalse(restore_app_backup(str(self.app), "20200101_000000")[0])
        self.assertEqual((self.app / "app.txt").read_text(encoding="utf-8"), "new")

    def test_a_locked_file_is_staged_for_the_next_start(self):
        from core import utils
        from core.utils import restore_app_backup

        real = shutil.copy2

        def locked(src, dst, *a, **k):
            if str(dst).endswith("app.txt") and "backups" not in str(dst):
                raise PermissionError("in use")
            return real(src, dst, *a, **k)

        with patch.object(shutil, "copy2", locked):
            ok, message = restore_app_backup(str(self.app), "20260101_101500")
        self.assertTrue(ok, message)
        self.assertIn("Restart", message)
        self.assertEqual((self.app / "app.txt").read_text(encoding="utf-8"), "new")
        self.assertTrue((self.app / "app.txt.update_staged").exists())
        utils.apply_pending_app_update(str(self.app))
        self.assertEqual((self.app / "app.txt").read_text(encoding="utf-8"), "old")


class FirstRunTests(unittest.TestCase):
    def test_three_screens_and_nothing_else_is_asked(self):
        from ui.dialogs.dialogs import FirstRunWizard

        w = FirstRunWizard()
        self.addCleanup(w.deleteLater)
        self.assertEqual((w.TOTAL_STEPS, w.pages.count()), (3, 3))
        self.assertFalse(w.next_btn.isEnabled(), "the terms must be accepted first")
        w.accept_check.setChecked(True)
        self.assertTrue(w.next_btn.isEnabled())
        w._go_next()
        self.assertTrue(hasattr(w, "default_check"))
        w._go_next()
        self.assertEqual(w.next_btn.text(), "Finish")
        result = w.result_settings()
        self.assertEqual(set(result), {"folder", "minimize_to_tray", "media_type", "preferred_quality", "make_default"})
        self.assertIs(result["minimize_to_tray"], True)

    def test_make_default_is_offered_only_where_it_works(self):
        from ui.dialogs.dialogs import FirstRunWizard

        w = FirstRunWizard()
        self.addCleanup(w.deleteLater)
        self.assertEqual(w.default_check.isEnabled(), associations.supported())
        self.assertEqual(w.result_settings()["make_default"], associations.supported())
        w.default_check.setEnabled(True)
        w.default_check.setChecked(False)
        self.assertIs(w.result_settings()["make_default"], False)


if __name__ == "__main__":
    unittest.main()
