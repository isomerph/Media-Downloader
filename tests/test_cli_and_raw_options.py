"""CLI helpers/run, raw yt-dlp options, and command search."""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["MD_REDUCED_MOTION"] = "1"

from pathlib import Path

_HERE = Path(__file__).resolve().parent
for _p in (_HERE.parent / "src", _HERE.parent / "src" / "ui", _HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import _qt_test_setup  # noqa: F401

import io
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
import kit as theme
import kit as ui_kit
import json
import logging
import re
from unittest.mock import MagicMock, patch
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
import kit as motion
from core import utils as cs
from core import media as ro

app = None


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet('light'))
    ui_kit.set_theme('light')
    motion.reset_cache()


CMDS = [
    cs.Command("go.download", "Go to Download", "Navigate", ("home",), "Ctrl+1"),
    cs.Command("go.queue", "Go to Queue", "Navigate", (), "Ctrl+2"),
    cs.Command("theme", "Toggle dark mode", "Appearance", ("theme", "light")),
    cs.Command("raw", "Raw yt-dlp options", "Power", ("flags", "cli")),
    cs.Command("off", "Hidden", "x", enabled=lambda: False),
    cs.Command("deps", "Check dependencies", "Tools"),
]


class CliHelperTests(unittest.TestCase):
    def test_negative_timeout_is_rejected_zero_and_positive_accepted(self):
        from core.integration import build_parser
        parser = build_parser()
        self.assertEqual(parser.parse_args(["--timeout", "0"]).timeout, 0)
        self.assertEqual(parser.parse_args(["--timeout", "30"]).timeout, 30)
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            parser.parse_args(["--timeout", "-1"])

    def test_find_profile_by_id_and_name(self):
        from core.integration import find_profile
        custom = [{"id": "custom:1", "name": "Mine"}]
        builtin = {"archive": {"name": "Archive MKV"}}
        self.assertEqual(find_profile("custom:1", "", custom, builtin), (custom[0], ""))
        self.assertEqual(find_profile("builtin:archive", "", custom, builtin)[0], builtin["archive"])
        self.assertEqual(find_profile("", "mine", custom, builtin)[0], custom[0])
        self.assertEqual(find_profile("", "ARCHIVE mkv", custom, builtin)[0], builtin["archive"])
        self.assertEqual(find_profile("", "", custom, builtin), (None, ""))

    def test_unknown_profile_gives_a_warning_not_silence(self):
        from core.integration import find_profile
        for pid, name in (("custom:zzz", ""), ("builtin:nope", ""), ("", "typo")):
            profile, warning = find_profile(pid, name, [], {})
            self.assertIsNone(profile)
            self.assertIn("no download profile", warning)

    def test_exit_codes(self):
        from core.integration import exit_code
        self.assertEqual(exit_code([], False), 0)
        self.assertEqual(exit_code(["x"], False), 1)
        self.assertEqual(exit_code([], True), 3)        # timeout with nothing failed yet
        self.assertEqual(exit_code(["x"], True), 3)


class CliRunTests(unittest.TestCase):
    def _run(self, argv, settings=None):
        import main
        from core.queue_manager import SettingsPanel as OptionsPanel
        calls = []
        real = OptionsPanel.current_settings_dict

        def spy(panel):
            values = real(panel)
            calls.append(dict(values))
            return values

        with patch("core.base.configure_logging"), \
                patch("core.base.load_settings", return_value=settings or {}), \
                patch("core.base.validate_settings", side_effect=lambda s: s), \
                patch.object(OptionsPanel, "current_settings_dict", spy), \
                patch("sys.stdout", io.StringIO()), redirect_stderr(io.StringIO()) as err:
            code = main._cli_main(argv)
        return code, calls, err.getvalue()

    def test_saved_settings_are_applied_without_a_profile(self):
        code, calls, _ = self._run(["--url", "https://example.com/v", "--dry-run"],
                                   {"media_type": "audio", "folder": "/x"})
        self.assertEqual(code, 0)
        self.assertTrue(calls and calls[0].get("media_type") == "audio")

    def test_dry_run_does_not_create_the_folder(self):
        parent = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, parent, True)
        target = parent / "new" / "folder"
        code, _, _ = self._run(["--url", "https://example.com/v", "--dry-run", "--folder", str(target)])
        self.assertEqual(code, 0)
        self.assertFalse(target.exists())

    def test_unknown_profile_is_reported_on_stderr(self):
        _, _, err = self._run(["--url", "https://example.com/v", "--dry-run", "--profile", "no such profile"])
        self.assertIn("no download profile named", err)


class RawOptionFlagTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_short_flag_clusters(self):
        from core import media as ro
        for denied in ("-xU", "-xs", "-xa /etc/hostname", "-xF", "-Uabc"):
            self.assertTrue(ro.parse(denied).errors, denied)
        for fine in ("-fbest", "-f best", "-x", "-qx", "--format best"):
            self.assertEqual(ro.parse(fine).errors, [], fine)


class CommandSearchTests(unittest.TestCase):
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


class RawOptionsTests(unittest.TestCase):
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


class PaletteAndRawOptionDialogTests(unittest.TestCase):
    def test_palette_filter_navigate_accept(self):
        from panels import CommandPalette
        p = CommandPalette(CMDS, ["theme"])
        self.addCleanup(p.deleteLater)
        self.assertEqual(p.visible_ids()[0], "theme")
        p.search.setText("go to")
        self.assertEqual(p.visible_ids()[:2], ["go.queue", "go.download"])   # shorter title first
        p._move(1)
        p._accept_current()
        self.assertEqual(p.chosen().id, "go.download")

    def test_palette_keyboard_via_event_filter(self):
        from panels import CommandPalette
        p = CommandPalette(CMDS)
        self.addCleanup(p.deleteLater)
        p.show()
        p.search.setText("go to")
        QTest.keyClick(p.search.edit, Qt.Key_Down)
        QTest.keyClick(p.search.edit, Qt.Key_Return)
        self.assertEqual(p.chosen().id, "go.download")

    def test_palette_no_match_and_accept_does_nothing(self):
        from panels import CommandPalette
        p = CommandPalette(CMDS)
        self.addCleanup(p.deleteLater)
        p.search.setText("qqqq")
        self.assertEqual(p.visible_ids(), [])
        p._accept_current()
        self.assertIsNone(p.chosen())

    def test_run_palette_runs_after_close_and_tracks_recent(self):
        import panels as command_palette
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
        from panels import RawOptionsDialog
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


if __name__ == "__main__":
    unittest.main()


class PostRulesSettingsTests(unittest.TestCase):
    def test_settings_validation_cleans_rules(self):
        from core.base import validate_settings
        v = validate_settings({"post_download_rules": [
            {"name": "ok", "action": "move", "dest_folder": "/x"}, "junk", {"action": "rm"}]}, {})
        self.assertEqual([r["action"] for r in v["post_download_rules"]], ["move", "convert_audio"])
        self.assertEqual(validate_settings({"post_download_rules": "no"}, {})["post_download_rules"], [])
        base = {"post_download_rules": [{"name": "kept"}]}
        self.assertEqual(validate_settings({}, base)["post_download_rules"][0]["name"], "kept")
