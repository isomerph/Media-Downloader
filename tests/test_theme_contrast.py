"""U8/U13: every colour preset meets WCAG AA for text, and the interface does not grow new hard-coded colours."""

import re
import unittest
from pathlib import Path

import _testkit  # noqa: F401
from core.theme.presets import PRESETS, contrast

SURFACES = ("bg", "surface", "surface_container", "surface_container_high", "surface_dim")
TEXT = ("fg", "muted", "accent", "success", "warning", "error")
HEX = re.compile(r"#[0-9a-fA-F]{6}\b")
# Hard-coded colours already in the interface: status chips in the history card (checked against both
# themes by hand), a QR code, a theme-preview painter and fall-back defaults. New ones should come from
# the palette (ui_kit.palette()), so this number may go down but not up.
HEX_BASELINE = 47


class PresetContrastTests(unittest.TestCase):
    def test_text_and_status_colours_reach_aa_on_every_surface(self):
        failures = []
        for ident, preset in PRESETS.items():
            pal = preset["palette"]
            for surface in SURFACES:
                for name in TEXT:
                    ratio = contrast(pal[name], pal[surface])
                    if ratio < 4.5:
                        failures.append(f"{ident}: {name} on {surface} = {ratio:.2f}")
            if contrast(pal["accent_fg"], pal["accent"]) < 4.5:
                failures.append(f"{ident}: accent_fg on accent")
        self.assertEqual(failures, [])

    def test_sidebar_text_is_readable(self):
        from core.theme.presets import apply_preset

        for ident in PRESETS:
            for pal in apply_preset({"light": {}, "dark": {}}, ident).values():
                if pal.get("sidebar") and pal.get("fg"):
                    self.assertGreaterEqual(contrast(pal["fg"], pal["sidebar"]), 4.5, ident)


class HardCodedColourTests(unittest.TestCase):
    def test_no_new_hard_coded_colours_in_the_interface(self):
        root = Path(__file__).resolve().parent.parent / "src" / "ui"
        found = sum(len(HEX.findall(p.read_text(encoding="utf-8"))) for p in root.rglob("*.py"))
        self.assertLessEqual(found, HEX_BASELINE, "use ui_kit.palette() instead of a literal colour")


if __name__ == "__main__":
    unittest.main()
