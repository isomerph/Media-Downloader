"""Automatic stale-partial cleanup: off by default, validated, and only moves files when switched on."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import _testkit  # noqa: F401  (must be first)
from core.base import validate_settings
from core.downloads.partial_files import PartialFiles
from ui.window.controllers.events import EventsController


class AutoClean(unittest.TestCase):
    def test_defaults_and_validation(self):
        good = validate_settings({})
        self.assertFalse(good["auto_clean_stale_partials"])
        self.assertEqual(good["auto_clean_stale_days"], 30)
        bad = validate_settings({"auto_clean_stale_partials": "yes please", "auto_clean_stale_days": 100000})
        self.assertIn(bad["auto_clean_stale_days"], (30, 365))

    def _window(self, folder, on):
        manager = SimpleNamespace(queue_items={})
        partials = PartialFiles(manager)
        manager.find_orphaned_partials = partials.find_orphaned_partials
        manager.delete_orphaned_partials = partials.delete_orphaned_partials
        done = []
        window = SimpleNamespace(
            settings={"auto_clean_stale_partials": on, "auto_clean_stale_days": 30},
            folder_edit=SimpleNamespace(text=lambda: folder),
            queue_manager=manager,
            log=lambda *_: None,
            _toast=lambda *a, **k: None,
        )
        window._on_auto_clean_done = lambda moved: done.append(moved)
        return window, done

    def _run(self, on):
        with tempfile.TemporaryDirectory() as d:
            old = Path(d) / "a.mp4.part"
            old.write_text("x")
            past = time.time() - 60 * 86400
            os.utime(old, (past, past))
            window, done = self._window(d, on)
            sync = lambda fn, *a, on_done=None, **k: on_done(fn(*a))  # noqa: E731
            with mock.patch("ui.window.controllers.events.run_in_background", sync):
                EventsController(window)._auto_clean_stale_partials()
            return old.exists(), (Path(d) / "_stale" / "a.mp4.part").exists(), done

    def test_trash_choice_sends_old_partials_to_the_bin_not_the_stale_folder(self):
        with tempfile.TemporaryDirectory() as d:
            old = Path(d) / "a.mp4.part"
            old.write_text("x")
            past = time.time() - 60 * 86400
            os.utime(old, (past, past))
            window, done = self._window(d, True)
            window.settings["auto_clean_stale_action"] = "trash"
            sync = lambda fn, *a, on_done=None, **k: on_done(fn(*a))  # noqa: E731
            with (
                mock.patch("ui.window.controllers.events.run_in_background", sync),
                mock.patch("core.system.trash.move_to_trash") as mover,
            ):
                EventsController(window)._auto_clean_stale_partials()
            mover.assert_called_once()
            self.assertFalse((Path(d) / "_stale").exists())
            self.assertEqual(done, [1])

    def test_new_settings_default_off_and_are_validated(self):
        good = validate_settings({})
        self.assertEqual(good["auto_clean_stale_action"], "stale")
        self.assertFalse(good["auto_clean_stale_daily"])
        bad = validate_settings({"auto_clean_stale_action": "shred", "auto_clean_stale_daily": "maybe"})
        self.assertEqual(bad["auto_clean_stale_action"], "stale")
        self.assertFalse(bad["auto_clean_stale_daily"])

    def test_off_does_nothing(self):
        self.assertEqual(self._run(False), (True, False, []))

    def test_on_moves_old_partials(self):
        self.assertEqual(self._run(True), (False, True, [1]))


if __name__ == "__main__":
    unittest.main()
