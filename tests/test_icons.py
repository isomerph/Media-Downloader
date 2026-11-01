"""Tests for ui.icons.py (Material Symbols, single file)."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _qt_test_setup  # noqa: F401

from PySide6.QtWidgets import QApplication

import ui.icons

_app = QApplication.instance() or QApplication([])


def _ink(pixmap) -> int:
    image = pixmap.toImage()
    return sum(1 for x in range(image.width()) for y in range(image.height())
               if image.pixelColor(x, y).alpha() > 40)


class DataTests(unittest.TestCase):
    def test_every_legacy_name_maps_to_data(self):
        missing = {k: v for k, v in ui.icons.LEGACY_TO_MATERIAL.items() if v not in ui.icons.SYMBOLS}
        self.assertEqual(missing, {})

    def test_icon_names_cover_old_and_material_names(self):
        required = {
            "download", "list-checks", "history", "wrench", "settings", "play", "pause", "x",
            "rotate-ccw", "trash-2", "folder-open", "plus", "search", "ellipsis", "info",
            "circle-check", "triangle-alert", "circle-alert", "inbox", "shield-check",
            "sliders-horizontal",
        }
        self.assertLessEqual(required, set(ui.icons.ICON_NAMES))
        self.assertLessEqual(set(ui.icons.SYMBOLS), set(ui.icons.ICON_NAMES))

    def test_each_symbol_has_outlined_and_filled_paths(self):
        for name, pair in ui.icons.SYMBOLS.items():
            with self.subTest(name=name):
                self.assertEqual(len(pair), 2)
                for path in pair:
                    self.assertIn(path[0], "Mm")
                    self.assertNotRegex(path, r'[<>"]')

    def test_material_name_resolution(self):
        self.assertEqual(ui.icons.material_name("trash-2"), "delete")
        self.assertEqual(ui.icons.material_name("delete"), "delete")
        self.assertEqual(ui.icons.material_name("not-an-icon"), "not-an-icon")

    def test_lucide_is_gone(self):
        for attr in ("svg_markup", "_ICONS", "EXTRA_ICONS"):
            self.assertFalse(hasattr(ui.icons, attr), attr)
        text = Path(ui.icons.__file__).read_text(encoding="utf-8")
        self.assertNotIn("lucide", text.lower().replace("lucide-style", ""))


class RenderTests(unittest.TestCase):
    def test_symbol_markup_is_filled_not_stroked(self):
        svg = ui.icons.symbol_markup("download", "#abcdef")
        self.assertIn('fill="#abcdef"', svg)
        self.assertNotIn("stroke", svg)

    def test_filled_flag_changes_shape(self):
        self.assertNotEqual(ui.icons.symbol_markup("home", "#000"), ui.icons.symbol_markup("home", "#000", True))

    def test_every_icon_renders_in_both_forms(self):
        for name in ui.icons.ICON_NAMES:
            for filled in (False, True):
                with self.subTest(name=name, filled=filled):
                    pm = ui.icons.pixmap(name, "#112233", 18, 2, filled)
                    self.assertFalse(pm.isNull())
                    self.assertGreater(_ink(pm), 10)

    def test_requested_colour_is_used(self):
        image = ui.icons.pixmap("home", "#ff0000", 24, 2, True).toImage()
        colours = {image.pixelColor(x, y).name() for x in range(image.width()) for y in range(image.height())
                   if image.pixelColor(x, y).alpha() == 255}
        self.assertIn("#ff0000", colours)

    def test_unknown_name_raises_a_helpful_error(self):
        with self.assertRaises(KeyError) as ctx:
            ui.icons.pixmap("definitely-not-an-icon", "#000000", 18, 2)
        self.assertIn("--regenerate", str(ctx.exception))

    def test_cache_is_per_filled_flag(self):
        ui.icons.pixmap.cache_clear()
        a = ui.icons.pixmap("home", "#000000", 18, 2, False)
        self.assertIs(a, ui.icons.pixmap("home", "#000000", 18, 2, False))
        self.assertIsNot(a, ui.icons.pixmap("home", "#000000", 18, 2, True))

    def test_qicon_helper(self):
        self.assertFalse(ui.icons.icon("home", "#000000", 18).isNull())
        self.assertFalse(ui.icons.icon("home", "#000000", 18, filled=True).isNull())


@unittest.skipUnless(os.environ.get("MATERIAL_SYMBOLS_SRC"), "set MATERIAL_SYMBOLS_SRC to the svg-400 folder to test --regenerate")
class RegenerateTests(unittest.TestCase):
    def _run(self, *extra):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        copy = tmp / "ui.icons.py"
        shutil.copy(ui.icons.__file__, copy)
        result = subprocess.run(
            [sys.executable, str(copy), "--regenerate", "--source", os.environ["MATERIAL_SYMBOLS_SRC"], *extra],
            capture_output=True, text=True,
        )
        return copy, result

    def test_regenerate_keeps_data_and_line_endings(self):
        copy, result = self._run()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(copy.read_bytes(), Path(ui.icons.__file__).read_bytes())

    def test_regenerate_adds_extra_icons(self):
        copy, result = self._run("--extra", "swap_horiz")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = copy.read_text(encoding="utf-8")
        self.assertIn("'swap_horiz'", text)
        compile(text, "ui.icons.py", "exec")

    def test_bad_source_is_reported(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        result = subprocess.run([sys.executable, ui.icons.__file__, "--regenerate", "--source", str(tmp)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()