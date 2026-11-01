"""
Part 6 tests: command search, raw yt-dlp options, palette and raw-options dialogs,
and the window wiring (Ctrl+K, merge into download options). Offscreen, no network.
"""

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["MD_REDUCED_MOTION"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "ui"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _qt_test_setup  # noqa: F401

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from ui import motion
from ui import theme
from core import command_search as cs
from core import raw_options as ro

app = None


def setUpModule():
    global app
    from ui import ui_kit
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet("light"))
    ui_kit.set_theme("light")
    motion.reset_cache()


CMDS = [
    cs.Command("go.download", "Go to Download", "Navigate", ("home",), "Ctrl+1"),
    cs.Command("go.queue", "Go to Queue", "Navigate", (), "Ctrl+2"),
    cs.Command("theme", "Toggle dark mode", "Appearance", ("theme", "light")),
    cs.Command("raw", "Raw yt-dlp options", "Power", ("flags", "cli")),
    cs.Command("off", "Hidden", "x", enabled=lambda: False),
    cs.Command("deps", "Check dependencies", "Tools"),
]


class Search(unittest.TestCase):
    def ids(self, q, recent=()):
        return [c.id for c in cs.rank(CMDS, q, recent)]

    def test_empty_query_lists_enabled_with_recent_first(self):
        ids = self.ids("")
        self.assertNotIn("off", ids)
        self.assertEqual(self.ids("", ["theme"])[0], "theme")

    def test_prefix_beats_substring_beats_letters(self):
        self.assertEqual(self.ids("go to q")[0], "go.queue")
        self.assertEqual(self.ids("dark")[0], "theme")
        self.assertIn("go.download", self.ids("gd"))          # in-order letters
        self.assertEqual(self.ids("zzzz"), [])

    def test_keywords_and_group(self):
        self.assertEqual(self.ids("flags")[0], "raw")
        self.assertEqual(self.ids("appearance")[0], "theme")

    def test_case_and_whitespace(self):
        self.assertEqual(self.ids("  QUEUE ")[0], "go.queue")

    def test_broken_enabled_callback_is_skipped(self):
        def boom():
            raise RuntimeError
        bad = cs.Command("bad", "Bad", enabled=boom)
        self.assertEqual([c.id for c in cs.rank([bad] + CMDS, "bad")], [])


class Raw(unittest.TestCase):
    def tearDown(self):
        ro.set_active("")

    def test_valid_flags(self):
        r = ro.parse("--limit-rate 2M\n# note\n-S 'res:720,codec:h264'\n--sleep-interval 3")
        self.assertTrue(r.ok, r.errors)
        self.assertEqual(r.options["ratelimit"], 2 * 1024 * 1024)
        self.assertEqual(r.options["format_sort"], ["res:720", "codec:h264"])
        self.assertNotIn("_warnings", r.options)

    def test_empty_and_comment_only(self):
        for text in ("", "   \n", "# nothing"):
            r = ro.parse(text)
            self.assertTrue(r.ok)
            self.assertEqual(r.options, {})

    def test_denied(self):
        for text in ("--exec 'rm x'", "--exec=calc", "--exec-before-download x", "-a list.txt",
                     "-o x", "--paths /tmp", "-U", "--simulate", "-J", "--config-locations x",
                     "--plugin-dirs x", "--load-info-json x", "-ofoo"):
            r = ro.parse(text)
            self.assertFalse(r.ok, text)
            self.assertTrue(r.errors, text)

    def test_junk(self):
        self.assertFalse(ro.parse("--bogus").ok)
        self.assertFalse(ro.parse("'unclosed").ok)
        self.assertFalse(ro.parse("--limit-rate").ok)
        r = ro.parse("https://example.com/x")
        self.assertFalse(r.ok)
        self.assertIn("Download page", r.errors[0])

    def test_app_managed_are_dropped_with_warning(self):
        r = ro.parse("--no-playlist")
        self.assertTrue(r.ok)
        self.assertEqual(r.options, {})
        self.assertTrue(r.warnings)
        r = ro.parse("-x --audio-format mp3")
        self.assertTrue(r.ok)
        self.assertNotIn("postprocessors", r.options)
        self.assertTrue(r.warnings)

    def test_postprocessors_without_noise(self):
        r = ro.parse("--embed-metadata")
        self.assertEqual([p["key"] for p in r.options["postprocessors"]], ["FFmpegMetadata"])

    def test_apply_merge_rules(self):
        ro.set_active("--limit-rate 1M\n-f 'bv*+ba'\n--embed-metadata")
        opts = {"format": "old", "ratelimit": 5, "outtmpl": "keep",
                "postprocessors": [{"key": "FFmpegMetadata", "add_chapters": True, "add_metadata": True,
                                    "add_infojson": "if_exists"}, {"key": "Other"}]}
        out = ro.apply(opts)
        self.assertEqual(out["format"], "bv*+ba")          # overridable
        self.assertEqual(out["ratelimit"], 5)              # app wins
        self.assertEqual(out["outtmpl"], "keep")
        self.assertEqual([p["key"] for p in out["postprocessors"]], ["FFmpegMetadata", "Other"])  # no duplicate

    def test_apply_does_not_share_mutable_state(self):
        ro.set_active("-S res:720")
        a, b = ro.apply({}), ro.apply({})
        a["format_sort"].append("x")
        self.assertEqual(b["format_sort"], ["res:720"])

    def test_invalid_text_activates_nothing(self):
        ro.set_active("--limit-rate 1M")
        ro.set_active("--exec x")
        self.assertEqual(ro.apply({}), {})
        self.assertFalse(ro.active().ok)


class Dialogs(unittest.TestCase):
    def test_palette_filter_navigate_accept(self):
        from ui.command_palette import CommandPalette
        p = CommandPalette(CMDS, ["theme"])
        self.addCleanup(p.deleteLater)
        self.assertEqual(p.visible_ids()[0], "theme")
        p.search.setText("go to")
        self.assertEqual(p.visible_ids()[:2], ["go.queue", "go.download"])   # shorter title first
        p._move(1)
        p._accept_current()
        self.assertEqual(p.chosen().id, "go.download")

    def test_palette_keyboard_via_event_filter(self):
        from ui.command_palette import CommandPalette
        p = CommandPalette(CMDS)
        self.addCleanup(p.deleteLater)
        p.show()
        p.search.setText("go to")
        QTest.keyClick(p.search.edit, Qt.Key_Down)
        QTest.keyClick(p.search.edit, Qt.Key_Return)
        self.assertEqual(p.chosen().id, "go.download")

    def test_palette_no_match_and_accept_does_nothing(self):
        from ui.command_palette import CommandPalette
        p = CommandPalette(CMDS)
        self.addCleanup(p.deleteLater)
        p.search.setText("qqqq")
        self.assertEqual(p.visible_ids(), [])
        p._accept_current()
        self.assertIsNone(p.chosen())

    def test_run_palette_runs_after_close_and_tracks_recent(self):
        from ui import command_palette
        ran = []
        cmds = [cs.Command("a", "Alpha", run=lambda: ran.append("a")), cs.Command("b", "Beta")]
        recent = ["b"]
        with patch.object(command_palette.CommandPalette, "exec", lambda self: (self._refilter(), self._accept_current(), 1)[2]):
            self.assertEqual(command_palette.run_palette(None, cmds, recent), "b")
        self.assertEqual(recent, ["b"])
        with patch.object(command_palette.CommandPalette, "exec", lambda self: (self.search.setText("alp"), self._accept_current(), 1)[2]):
            self.assertEqual(command_palette.run_palette(None, cmds, recent), "a")
        self.assertEqual(recent, ["a", "b"])
        QTest.qWait(30)
        self.assertEqual(ran, ["a"])

    def test_raw_dialog_validation_gates_save(self):
        from ui.command_palette import RawOptionsDialog
        d = RawOptionsDialog("--limit-rate 1M")
        self.addCleanup(d.deleteLater)
        self.assertTrue(d.save_button.isEnabled())
        self.assertIn("1 option", d.status.text())
        d.editor.setPlainText("--exec calc")
        self.assertFalse(d.save_button.isEnabled())
        self.assertIn("not allowed", d.status.text())
        d.clear_button.click()
        self.assertTrue(d.save_button.isEnabled())
        self.assertEqual(d.text(), "")


class Window(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QMessageBox
        from ui import surfaces
        from ui.kit_base import ButtonEffects
        ButtonEffects.install(app)
        surfaces.install_menu_style(app)
        from ui import main
        cls.saved = []
        cls.patchers = [
            patch("history_widget.save_history", return_value=True),
            patch("main.load_settings", return_value={}),
            patch("main.save_settings", side_effect=lambda s: cls.saved.append(s) or True),
            patch("main.backup_config", return_value=None),
            patch("core.queue_manager.save_queue_state", return_value=True),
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
        for needed in ("go.download", "go.queue", "go.history", "go.tools", "go.settings",
                       "level.simple", "level.advanced", "theme.toggle", "raw.options", "shortcuts"):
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
        with patch("main.run_palette") as run:
            self.win.activateWindow()
            self.win._open_command_palette()
            run.assert_called_once()

    def test_raw_options_saved_and_applied(self):
        from ui.command_palette import RawOptionsDialog
        with patch.object(RawOptionsDialog, "exec", lambda self: (self.editor.setPlainText("--limit-rate 3M"), 1)[1]):
            self.win._open_raw_options()
        self.assertEqual(self.win.settings["raw_ydl_options"], "--limit-rate 3M")
        built = self.win.options_panel.build_media_options("Best")
        self.assertEqual(built["ratelimit"], 3 * 1024 * 1024)

    def test_raw_options_cancel_changes_nothing(self):
        from ui.command_palette import RawOptionsDialog
        before = self.win.settings.get("raw_ydl_options", "")
        with patch.object(RawOptionsDialog, "exec", lambda self: (self.editor.setPlainText("--limit-rate 9M"), 0)[1]):
            self.win._open_raw_options()
        self.assertEqual(self.win.settings.get("raw_ydl_options", ""), before)

    def test_persistence_roundtrip(self):
        from core import persistence
        out = persistence.validate_settings({"raw_ydl_options": "--limit-rate 1M"})
        self.assertEqual(out["raw_ydl_options"], "--limit-rate 1M")
        self.assertEqual(persistence.validate_settings({})["raw_ydl_options"], "")
        self.assertEqual(persistence.validate_settings({"raw_ydl_options": 5})["raw_ydl_options"], "")


if __name__ == "__main__":
    unittest.main()