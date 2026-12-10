"""U12: customisable shortcuts, conflict refusal, saved in settings, shown in the palette."""

import unittest
from unittest.mock import patch

from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QApplication

import _testkit  # noqa: F401
from core import shortcuts
from core.base import validate_settings
from main_patch import main_patch

app = QApplication.instance() or QApplication([])


class ShortcutLogicTests(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(shortcuts.normalize("shift+ctrl+d"), "Ctrl+Shift+D")
        self.assertEqual(shortcuts.normalize("f5"), "F5")
        self.assertEqual(shortcuts.normalize("ctrl+"), "")
        self.assertEqual(shortcuts.normalize(""), "")

    def test_defaults_have_no_conflicts_with_each_other_or_reserved_keys(self):
        bindings = shortcuts.effective(None)
        self.assertEqual(len(set(bindings.values())), len(bindings))
        for action, key in bindings.items():
            self.assertIsNone(shortcuts.find_conflict(bindings, action, key), action)

    def test_a_swap_trades_two_keys_and_never_touches_a_reserved_one(self):
        bindings = shortcuts.effective(None)
        self.assertEqual(shortcuts.swap_if_possible(bindings, "url.focus", "Ctrl+K"), "palette")
        self.assertEqual((bindings["url.focus"], bindings["palette"]), ("Ctrl+K", "Ctrl+N"))
        self.assertIsNone(shortcuts.swap_if_possible(bindings, "url.focus", "Ctrl+Q"))
        self.assertIsNone(shortcuts.swap_if_possible(bindings, "url.focus", "Ctrl+Alt+U"), "a free key is no swap")
        bindings["dropzone"] = ""  # an action with no key has nothing to hand over
        self.assertIsNone(shortcuts.swap_if_possible(bindings, "dropzone", "Ctrl+2"))
        self.assertEqual(bindings["go.queue"], "Ctrl+2")

    def test_conflicts_name_what_uses_the_key(self):
        bindings = shortcuts.effective(None)
        self.assertEqual(shortcuts.find_conflict(bindings, "url.focus", "Ctrl+K"), "Command palette")
        self.assertEqual(shortcuts.find_conflict(bindings, "url.focus", "ctrl+q"), "Quit")
        self.assertIsNone(shortcuts.find_conflict(bindings, "url.focus", "Ctrl+Alt+U"))

    def test_settings_keep_valid_changes_and_drop_bad_ones(self):
        cleaned = validate_settings(
            {
                "shortcuts": {
                    "palette": "ctrl+p",
                    "bogus": "Ctrl+B",
                    "url.focus": "Ctrl+K",
                    "dropzone": "nonsense+",
                    "shortcuts": "",
                }
            }
        )["shortcuts"]
        self.assertEqual(cleaned, {"palette": "Ctrl+P", "shortcuts": ""})
        self.assertEqual(validate_settings({})["shortcuts"], {})


class ShortcutWindowTests(unittest.TestCase):
    def test_dialog_refuses_conflicts_and_window_rebinds(self):
        from ui import main
        from ui.dialogs.shortcuts_dialog import ShortcutsDialog

        for p in (
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            main_patch("load_settings", return_value={}),
            main_patch("save_settings", return_value=True),
            main_patch("backup_config", return_value=None),
            patch("core.downloads.state_store.save_queue_state", return_value=True),
        ):
            p.start()
            self.addCleanup(p.stop)
        win = main.DownloaderWindow()
        self.addCleanup(win.close)
        keys = lambda: {s.key().toString() for s in win._shortcut_objects}  # noqa: E731
        self.assertIn("Ctrl+K", keys())

        dialog = ShortcutsDialog({}, win)
        self.addCleanup(dialog.deleteLater)
        dialog._edits["url.focus"].setKeySequence(QKeySequence("Ctrl+Q"))  # a fixed key: refused
        self.assertIn("already used", dialog.message.text())
        self.assertEqual(dialog.bindings["url.focus"], "Ctrl+N")
        dialog._edits["url.focus"].setKeySequence(QKeySequence("Ctrl+K"))  # the palette's key: the two swap
        self.assertIn("swapped", dialog.message.text())
        self.assertEqual((dialog.bindings["url.focus"], dialog.bindings["palette"]), ("Ctrl+K", "Ctrl+N"))
        self.assertEqual(dialog._edits["palette"].keySequence().toString(), "Ctrl+N")
        dialog._edits["url.focus"].setKeySequence(QKeySequence("Ctrl+N"))  # and swap back
        self.assertEqual((dialog.bindings["url.focus"], dialog.bindings["palette"]), ("Ctrl+N", "Ctrl+K"))
        dialog._edits["palette"].setKeySequence(QKeySequence("Ctrl+P"))
        self.assertEqual(dialog.overrides(), {"palette": "Ctrl+P"})

        win.settings["shortcuts"] = dialog.overrides()
        win._bind_shortcuts()
        self.assertIn("Ctrl+P", keys())
        self.assertNotIn("Ctrl+K", keys())
        palette_keys = {c.id: c.shortcut for c in win._build_commands()}
        self.assertEqual(palette_keys["go.queue"], "Ctrl+2")
        self.assertEqual(win._current_settings_dict()["shortcuts"], {"palette": "Ctrl+P"})


if __name__ == "__main__":
    unittest.main()
