"""The dependency wizard: shows only what is missing, installs the chosen tools, and opens on first run once."""

import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication

import _testkit  # noqa: F401  (must be first)
from core.system import dependency_install as di
from ui.dialogs import dependency_wizard as wiz
from ui.window.controllers.events import EventsController

app = QApplication.instance() or QApplication([])


class Wizard(unittest.TestCase):
    def test_one_row_per_missing_tool_all_checked(self):
        dialog = wiz.DependencyWizard([di.TOOLS["ffmpeg"], di.TOOLS["deno"]], "/tmp")
        self.addCleanup(dialog.close)
        self.assertEqual(set(dialog.boxes), {"ffmpeg", "deno"})
        self.assertTrue(all(b.isChecked() for b in dialog.boxes.values()))

    def test_install_selected_only_installs_checked(self):
        dialog = wiz.DependencyWizard([di.TOOLS["ffmpeg"], di.TOOLS["deno"]], "/tmp")
        self.addCleanup(dialog.close)
        dialog.boxes["deno"].setChecked(False)
        seen = []
        with mock.patch.object(wiz, "run_in_background", lambda fn, tools, add, folder, on_done: seen.append(tools)):
            dialog._install_checked()
        self.assertEqual([t.key for t in seen[0]], ["ffmpeg"])

    def test_install_puts_a_found_folder_on_path_and_rechecks(self):
        tool = di.TOOLS["deno"]
        added = []
        with (
            mock.patch.object(di, "run_install", return_value=(True, "Deno installed")),
            mock.patch.object(di, "find_installed_folder", return_value="C:/deno/bin"),
            mock.patch.object(di, "use_in_this_process"),
            mock.patch.object(di, "add_to_user_path", side_effect=lambda d: added.append(d) or True),
            mock.patch.object(wiz, "run_dependency_checks", return_value=[{"name": "Deno", "ok": True}]),
        ):
            rows = wiz.install_selected([tool], True, "/tmp")
        self.assertEqual(rows[0]["added"], "C:/deno/bin")
        self.assertEqual(added, ["C:/deno/bin"])
        self.assertTrue(rows[0]["ok"])

    def test_still_missing_after_install_asks_for_a_restart(self):
        with (
            mock.patch.object(di, "run_install", return_value=(True, "FFmpeg installed")),
            mock.patch.object(di, "find_installed_folder", return_value=None),
            mock.patch.object(wiz, "run_dependency_checks", return_value=[{"name": "ffmpeg", "ok": False}]),
        ):
            rows = wiz.install_selected([di.TOOLS["ffmpeg"]], False, "/tmp")
        self.assertFalse(rows[0]["ok"])
        self.assertIn("Restart", rows[0]["message"])


class FirstRun(unittest.TestCase):
    def _window(self, done):
        calls = []
        window = SimpleNamespace(
            settings={"deps_wizard_done": done},
            log=lambda *_: None,
            _dismiss_banner=lambda *_: None,
            _show_banner=lambda *a, **k: calls.append("banner"),
            _toast=lambda *a, **k: None,
            _open_dependency_wizard=lambda: calls.append("wizard"),
            _manual_dependency_check=lambda: None,
        )
        return window, calls

    def test_opens_once_when_something_is_missing(self):
        results = [{"name": "ffmpeg", "ok": False, "required": True, "detail": "x"}]
        window, calls = self._window(False)
        with mock.patch("ui.window.controllers.events.QTimer.singleShot", lambda ms, fn: fn()):
            EventsController(window)._on_startup_dependencies_ready(results)
        self.assertIn("wizard", calls)
        self.assertTrue(window.settings["deps_wizard_done"])
        window, calls = self._window(True)
        with mock.patch("ui.window.controllers.events.QTimer.singleShot", lambda ms, fn: fn()):
            EventsController(window)._on_startup_dependencies_ready(results)
        self.assertNotIn("wizard", calls)


if __name__ == "__main__":
    unittest.main()
