"""macOS / Linux support: browser native-host manifests, start at login, folders. Windows-only paths are simulated."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from core.net import netpolicy  # noqa: E402
from core.system import autostart, integration


class NativeHostFiles(unittest.TestCase):
    def test_dirs_per_platform(self):
        home = Path("/h")
        linux = integration.host_manifest_dirs("linux", home)
        mac = integration.host_manifest_dirs("darwin", home)
        self.assertEqual(linux["Firefox"], home / ".mozilla/native-messaging-hosts")
        self.assertEqual(linux["Chrome"], home / ".config/google-chrome/NativeMessagingHosts")
        self.assertIn("Library/Application Support", mac["Edge"].as_posix())
        self.assertEqual(set(linux), set(integration.CHROMIUM_KEYS))
        self.assertEqual(integration.host_manifest_dirs("win32", home), {})

    @unittest.skipIf(sys.platform == "win32", "manifest files are the non-Windows route")
    def test_install_status_uninstall(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            dirs = integration.host_manifest_dirs("linux", home)
            data = Path(tmp) / "data"
            written = integration.install(data, dirs)
            self.assertIn("Firefox", written)
            manifest = home / ".mozilla/native-messaging-hosts" / f"{integration.HOST_NAME}.json"
            self.assertTrue(manifest.is_file())
            body = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(body["allowed_extensions"], [integration.FIREFOX_ID])
            self.assertTrue(Path(body["path"]).is_file())
            self.assertTrue(integration.host_status(dirs=dirs)["Firefox"])
            integration.uninstall(data, dirs)
            self.assertFalse(manifest.exists())
            self.assertFalse(integration.host_status(dirs=dirs)["Firefox"])


class AutostartFiles(unittest.TestCase):
    ARGS = ["/opt/mdu/python", "/opt/my apps/main.py", "--background"]

    def test_targets(self):
        home = Path("/h")
        self.assertEqual(
            autostart.file_target("linux", home), home / ".config/autostart/media-downloader-ultra.desktop"
        )
        self.assertEqual(autostart.file_target("darwin", home).suffix, ".plist")
        self.assertIsNone(autostart.file_target("win32", home))

    def test_desktop_entry_quotes_paths(self):
        text = autostart.file_text("linux", self.ARGS)
        self.assertIn("Exec=/opt/mdu/python '/opt/my apps/main.py' --background", text)
        self.assertTrue(text.startswith("[Desktop Entry]"))
        self.assertIn("%%", autostart.file_text("linux", ["/a/100%/x"]))

    def test_launch_agent_is_valid_plist(self):
        import plistlib

        data = plistlib.loads(autostart.file_text("darwin", self.ARGS).encode("utf-8"))
        self.assertEqual(data["ProgramArguments"], self.ARGS)
        self.assertTrue(data["RunAtLoad"])

    @unittest.skipIf(sys.platform == "win32", "file route is the non-Windows one")
    def test_enable_disable_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = autostart.file_target("linux", Path(tmp))
            self.assertFalse(autostart.is_enabled(target=target))
            self.assertTrue(autostart.set_enabled(True, target=target, cmd=autostart.file_text("linux", self.ARGS)))
            self.assertTrue(autostart.is_current(target=target, cmd=autostart.file_text("linux", self.ARGS)))
            self.assertFalse(autostart.is_current(target=target, cmd="other"))
            self.assertFalse(autostart.set_enabled(False, target=target))
            self.assertFalse(autostart.set_enabled(False, target=target))  # already gone is fine


class Battery(unittest.TestCase):
    def _supply(self, root, name, kind, online=None):
        d = Path(root) / name
        d.mkdir()
        (d / "type").write_text(kind + "\n")
        if online is not None:
            (d / "online").write_text(online + "\n")

    def test_linux(self):
        with patch.object(netpolicy.sys, "platform", "linux"):
            for online, expect in (("0", True), ("1", False)):
                with tempfile.TemporaryDirectory() as tmp:
                    self._supply(tmp, "BAT0", "Battery")
                    self._supply(tmp, "AC", "Mains", online)
                    self.assertEqual(netpolicy._on_battery_posix(tmp), expect)
            with tempfile.TemporaryDirectory() as tmp:  # a desktop: no battery
                self._supply(tmp, "AC", "Mains", "0")
                self.assertFalse(netpolicy._on_battery_posix(tmp))
            self.assertFalse(netpolicy._on_battery_posix("/nonexistent-dir"))

    def test_mac(self):
        with patch.object(netpolicy.sys, "platform", "darwin"):
            self.assertTrue(netpolicy._on_battery_posix(pmset=lambda: "Now drawing from 'Battery Power'"))
            self.assertFalse(netpolicy._on_battery_posix(pmset=lambda: "Now drawing from 'AC Power'"))


class CommandLineEntry(unittest.TestCase):
    """The packaged console program is checked in CI with --help: it must print usage and exit, not open the window."""

    def test_help_exits_without_opening_the_gui(self):
        import subprocess

        main_py = Path(__file__).resolve().parents[1] / "src" / "ui" / "main.py"
        for flag in ("--help", "-h"):
            done = subprocess.run(
                [sys.executable, str(main_py), flag],
                capture_output=True,
                text=True,
                timeout=60,
                env={**__import__("os").environ, "QT_QPA_PLATFORM": "offscreen"},
            )
            self.assertEqual(done.returncode, 0, done.stderr[-300:])
            self.assertIn("usage:", done.stdout)


if __name__ == "__main__":
    unittest.main()


class BundledAssetsLocation(unittest.TestCase):
    """The packaged app must look for its icon and fonts inside the PyInstaller bundle, not next to the .exe."""

    def test_frozen_build_uses_the_bundle_folder(self):
        from unittest import mock

        from core import base

        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.object(sys, "frozen", True, create=True),
                mock.patch.object(sys, "_MEIPASS", tmp, create=True),
            ):
                self.assertEqual(base._bundle_root(), Path(tmp))

    def test_source_checkout_uses_the_project_root(self):
        from core import base

        self.assertEqual(base._bundle_root(), base._SOURCE_ROOT)
        self.assertTrue(base.APP_ICON_PATH.is_file())
