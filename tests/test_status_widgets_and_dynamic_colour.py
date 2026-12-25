"""Status chips, card progress, number formatting, dynamic colour and window-level effects."""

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

_testkit.install_quiet_qt_handler()  # quiet Qt messages; imports also put src/ and src/ui on sys.path

import unittest
from unittest.mock import patch

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from core.base import THEMES
from core.theme import dynamic_color as dc
from main_patch import main_patch
from ui.toolkit import kit as motion
from ui.toolkit import kit as theme
from ui.toolkit import kit as ui_kit
from ui.toolkit.kit import (
    CardProgress,
    CountUpLabel,
    StatusChip,
    format_number,
    parse_number,
    tone_colors,
    tone_for_status,
)

app = None


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet("light"))
    ui_kit.set_theme("light")
    motion.reset_cache()


def _motion(on):
    os.environ["MD_REDUCED_MOTION"] = "0" if on else "1"
    motion.reset_cache()


class ToneTests(unittest.TestCase):
    def test_mapping(self):
        for status, tone in (
            ("Downloading", "active"),
            ("Verifying", "active"),
            ("Done", "success"),
            ("Completed", "success"),
            ("Failed", "error"),
            ("Paused", "warning"),
            ("Canceled", "warning"),
            ("Queued", "neutral"),
            ("", "neutral"),
            (None, "neutral"),
        ):
            self.assertEqual(tone_for_status(status), tone, status)

    def test_colours_exist_in_both_themes(self):
        for theme_name in ("light", "dark"):
            ui_kit.set_theme(theme_name)
            for tone in ("active", "success", "error", "warning", "neutral", "bogus"):
                bg, fg = tone_colors(tone)
                self.assertTrue(bg.isValid() and fg.isValid())
        ui_kit.set_theme("light")


class StatusChipTests(unittest.TestCase):
    def test_label_api_and_tone(self):
        chip = StatusChip("Done")
        self.addCleanup(chip.deleteLater)
        self.assertEqual(chip.text(), "Done")
        chip.setText("Failed")
        chip.set_tone("error")
        self.assertEqual((chip.text(), chip.tone()), ("Failed", "error"))
        self.assertGreater(chip.sizeHint().width(), 40)

    def test_renders_non_blank_in_both_themes(self):
        for name in ("light", "dark"):
            ui_kit.set_theme(name)
            chip = StatusChip("Downloading", "active")
            chip.resize(chip.sizeHint())
            image = chip.grab().toImage()
            self.assertGreater(image.width(), 0)
            colours = {image.pixelColor(x, image.height() // 2).rgba() for x in range(0, image.width(), 3)}
            self.assertGreater(len(colours), 1, name)
        ui_kit.set_theme("light")

    def test_empty_text_paints_nothing(self):
        chip = StatusChip("")
        chip.resize(60, 20)
        self.assertFalse(chip.grab().isNull())


class CardProgressTests(unittest.TestCase):
    def test_qprogressbar_api(self):
        bar = CardProgress()
        self.addCleanup(bar.deleteLater)
        bar.setRange(0, 100)
        bar.setTextVisible(False)
        bar.setValue(42)
        self.assertEqual(bar.value(), 42)
        self.assertEqual((bar.minimum(), bar.maximum()), (0, 100))
        bar.setValue(150)
        self.assertEqual(bar.value(), 100)
        self.assertEqual(bar.height(), 14)

    def test_flat_unless_waving(self):
        bar = CardProgress()
        self.addCleanup(bar.deleteLater)
        bar.set_waving(False)
        bar.setValue(30)
        self.assertEqual(bar._amp.target, 0.0)
        bar.set_waving(True)
        self.assertEqual(bar._amp.target, 1.0)


class NumberFormatTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_number("1,204"), ("", 1204.0, 0, ""))
        self.assertEqual(parse_number("3.4 GB"), ("", 3.4, 1, " GB"))
        self.assertEqual(parse_number("87%"), ("", 87.0, 0, "%"))
        self.assertEqual(parse_number("~12 MB/s"), ("~", 12.0, 0, " MB/s"))
        for bad in ("-", "", "n/a", None):
            self.assertIsNone(parse_number(bad))

    def test_format(self):
        self.assertEqual(format_number(1204.0, 0, True), "1,204")
        self.assertEqual(format_number(3.4, 1, False), "3.4")

    def test_reduced_motion_is_instant_and_exact(self):
        label = CountUpLabel("-")
        label.animate_to("1,204")
        self.assertEqual(label.text(), "1,204")
        label.animate_to("87%")
        self.assertEqual(label.text(), "87%")

    def test_counts_up_when_visible_and_lands_exactly(self):
        _motion(True)
        self.addCleanup(_motion, False)
        label = CountUpLabel("0")
        label.show()
        label.animate_to("1,000")
        QTest.qWait(60)
        mid = parse_number(label.text())
        self.assertIsNotNone(mid)
        self.assertLess(mid[1], 1000)
        QTest.qWait(700)
        self.assertEqual(label.text(), "1,000")
        label.close()

    def test_retarget_and_unit_change_do_not_glitch(self):
        _motion(True)
        self.addCleanup(_motion, False)
        label = CountUpLabel("5 MB")
        label.show()
        label.animate_to("2.0 GB")  # unit changed: no interpolation
        self.assertEqual(label.text(), "2.0 GB")
        label.animate_to("3.0 GB")
        label.animate_to("4.0 GB")  # retarget mid-flight
        label.finish_now()
        self.assertEqual(label.text(), "4.0 GB")
        label.animate_to("-")
        self.assertEqual(label.text(), "-")
        label.close()

    def test_hidden_label_skips_animation(self):
        _motion(True)
        self.addCleanup(_motion, False)
        label = CountUpLabel("1")
        label.animate_to("500")
        self.assertEqual(label.text(), "500")


class StatusWiringTests(unittest.TestCase):
    def test_queue_card_uses_new_widgets(self):
        from ui.queue_view.lists import QueueItemCard

        card = QueueItemCard("x")
        self.addCleanup(card.deleteLater)
        card.update_from_item({"status": "Downloading", "title": "T", "percentage": 42})
        self.assertIsInstance(card.status_chip, StatusChip)
        self.assertEqual(card.status_chip.tone(), "active")
        self.assertEqual(card.progress_bar.value(), 42)
        self.assertEqual(card.progress_bar._amp.target, 1.0)
        card.update_from_item({"status": "Paused", "title": "T", "percentage": 42})
        self.assertEqual(card.progress_bar._amp.target, 0.0)
        card.update_from_item({"status": "Done", "title": "T"})
        self.assertEqual(card.status_chip.tone(), "success")
        self.assertEqual(card.progress_bar.value(), 100)
        card.update_from_item({"status": "Failed", "title": "T", "error": "boom"})
        self.assertEqual(card.status_chip.tone(), "error")
        self.assertIn("Failed", card.status_chip.text())

    def test_kpi_card_counts(self):
        from ui.system.tools import KpiCard

        kpi = KpiCard("Downloads")
        self.addCleanup(kpi.deleteLater)
        kpi.set_value("1,204")
        self.assertEqual(kpi.value_label.text(), "1,204")
        kpi.set_value("-")
        self.assertEqual(kpi.value_label.text(), "-")


class DynamicColourTests(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(dc.normalize_hex("1a73e8"), "#1A73E8")
        self.assertEqual(dc.normalize_hex(" #1a73e8 "), "#1A73E8")
        for bad in ("", None, "red", "#12345", "#GGGGGG", 5):
            self.assertEqual(dc.normalize_hex(bad), dc.DEFAULT_SEED)
            self.assertIsNone(dc.normalize_hex(bad, None))

    def test_palettes_cover_themes_keys_except_semantics(self):
        p = dc.build_palettes("#1A73E8")
        for name in ("light", "dark"):
            missing = set(THEMES[name]) - set(p[name])
            self.assertEqual(missing, {"success", "warning"}, name)
            for value in p[name].values():
                self.assertRegex(value, r"^#[0-9A-F]{6}$")

    def test_every_variant_and_preset_is_readable(self):
        for _name, seed in dc.SEED_PRESETS:
            for variant, _label in dc.VARIANTS:
                p = dc.build_palettes(seed, variant)
                for theme_name in ("light", "dark"):
                    t = p[theme_name]
                    self.assertGreaterEqual(dc.contrast_ratio(t["accent_fg"], t["accent"]), 4.5, (seed, variant))
                    self.assertGreaterEqual(dc.contrast_ratio(t["fg"], t["bg"]), 7.0, (seed, variant))

    def test_high_contrast_is_not_lower(self):
        base = dc.build_palettes("#1A73E8", "tonal_spot", 0.0)["light"]
        high = dc.build_palettes("#1A73E8", "tonal_spot", 1.0)["light"]
        self.assertGreaterEqual(dc.contrast_ratio(high["fg"], high["bg"]), dc.contrast_ratio(base["fg"], base["bg"]))

    def test_light_and_dark_differ_and_seed_changes_result(self):
        a = dc.build_palettes("#1A73E8")
        b = dc.build_palettes("#C62828")
        self.assertNotEqual(a["light"]["bg"], a["dark"]["bg"])
        self.assertNotEqual(a["light"]["accent"], b["light"]["accent"])

    def test_overlay_keeps_semantic_and_extra_keys(self):
        base = {
            "light": {"success": "#111111", "warning": "#222222", "custom": "x", "accent": "#000000"},
            "dark": {"success": "#333333"},
        }
        out = dc.overlay(base, "#1A73E8")
        self.assertEqual(out["light"]["success"], "#111111")
        self.assertEqual(out["light"]["custom"], "x")
        self.assertNotEqual(out["light"]["accent"], "#000000")
        self.assertEqual(base["light"]["accent"], "#000000")  # input untouched

    def test_unavailable_library(self):
        with patch.object(dc, "available", return_value=False):
            with self.assertRaises(dc.DynamicColorUnavailable):
                dc.build_palettes("#1A73E8")

    def test_windows_accent_formats(self):
        # AccentColor is ABGR: 0xFFB16300 -> R=0x00 G=0x63 B=0xB1
        self.assertEqual(dc.windows_accent(lambda p, n: 0xFFB16300 if n == "AccentColor" else None), "#0063B1")
        # ColorizationColor is ARGB
        self.assertEqual(dc.windows_accent(lambda p, n: 0xC40063B1 if n == "ColorizationColor" else None), "#0063B1")
        self.assertIsNone(dc.windows_accent(lambda p, n: None))
        if sys.platform != "win32":
            self.assertIsNone(dc.windows_accent())  # not Windows here

    def test_wallpaper_path(self):
        self.assertEqual(dc.wallpaper_path(lambda p, n: "C:\\w.jpg"), "C:\\w.jpg")
        self.assertIsNone(dc.wallpaper_path(lambda p, n: ""))
        if sys.platform != "win32":
            self.assertIsNone(dc.wallpaper_path())

    def test_seed_from_pixels(self):
        grey = [(128, 128, 128)] * 50
        self.assertIsNone(dc.seed_from_pixels(grey))
        self.assertIsNone(dc.seed_from_pixels([]))
        self.assertIsNone(dc.seed_from_pixels([(0, 0, 0)] * 10 + [(255, 255, 255)] * 10))
        mostly_blue = [(30, 90, 220)] * 40 + [(220, 40, 30)] * 5 + grey
        seed = dc.seed_from_pixels(mostly_blue)
        r, g, b = (int(seed[i : i + 2], 16) for i in (1, 3, 5))
        self.assertGreater(b, r)

    def test_contrast_ratio(self):
        self.assertAlmostEqual(dc.contrast_ratio("#000000", "#FFFFFF"), 21.0, places=1)
        self.assertAlmostEqual(dc.contrast_ratio("#777777", "#777777"), 1.0, places=2)


class EffectTests(unittest.TestCase):
    def setUp(self):
        from ui.system import tools as appearance

        self.fx = appearance.WindowEffects
        self.calls = []
        self._saved = (self.fx.dwm_set, self.fx.extend, self.fx.build_getter)
        self.fx.dwm_set = staticmethod(lambda hwnd, attr, value: self.calls.append((attr, value)) or True)
        self.fx.extend = staticmethod(lambda hwnd, on: self.calls.append(("extend", on)) or True)
        self.addCleanup(
            lambda: [
                setattr(self.fx, n, v) for n, v in zip(("dwm_set", "extend", "build_getter"), self._saved, strict=False)
            ]
        )

    def build(self, n):
        self.fx.build_getter = staticmethod(lambda: n)

    def test_colorref_is_bgr(self):
        from ui.system import tools as appearance

        self.assertEqual(appearance.colorref("#112233"), 0x332211)
        self.assertEqual(appearance.colorref("junk"), 0)

    def test_support_matrix(self):
        self.build(0)
        self.assertFalse(any(self.fx.support().values()))
        self.build(19045)
        s = self.fx.support()
        self.assertTrue(s["titlebar"])
        self.assertFalse(s["backdrop"] or s["caption_colors"] or s["corners"])
        self.build(22000)
        s = self.fx.support()
        self.assertTrue(s["mica_legacy"] and s["caption_colors"] and s["corners"])
        self.assertFalse(s["backdrop"])
        self.build(22631)
        self.assertTrue(self.fx.support()["backdrop"])

    def test_material_on_new_build(self):
        from ui.system import tools as a

        self.build(22631)
        for material, value in (("mica", 2), ("mica_alt", 4), ("acrylic", 3), ("none", 1), ("bogus", 1)):
            self.calls.clear()
            self.assertTrue(self.fx.set_material(1, material))
            self.assertIn((a.DWMWA_SYSTEMBACKDROP_TYPE, value), self.calls)
            self.assertIn(("extend", material in ("mica", "mica_alt", "acrylic")), self.calls)

    def test_material_on_first_win11_build_uses_legacy_flag(self):
        from ui.system import tools as a

        self.build(22000)
        self.fx.set_material(1, "mica")
        self.assertIn((a.DWMWA_MICA_EFFECT, 1), self.calls)
        self.calls.clear()
        self.fx.set_material(1, "none")
        self.assertIn((a.DWMWA_MICA_EFFECT, 0), self.calls)

    def test_material_unsupported_does_nothing(self):
        self.build(19045)
        self.assertFalse(self.fx.set_material(1, "mica"))
        self.assertEqual(self.calls, [])
        self.assertFalse(self.fx.material_supported())

    def test_titlebar_sets_dark_and_colours_by_build(self):
        from ui.system import tools as a

        self.build(19045)
        self.assertTrue(self.fx.set_titlebar(1, True, "#101010", "#FFFFFF", "#202020"))
        self.assertEqual(self.calls, [(a.DWMWA_USE_IMMERSIVE_DARK_MODE, 1)])
        self.build(22631)
        self.calls.clear()
        self.fx.set_titlebar(1, False, "#101010", "#FFFFFF", "#202020")
        attrs = [c[0] for c in self.calls]
        for attr in (a.DWMWA_USE_IMMERSIVE_DARK_MODE, a.DWMWA_CAPTION_COLOR, a.DWMWA_TEXT_COLOR, a.DWMWA_BORDER_COLOR):
            self.assertIn(attr, attrs)
        self.calls.clear()
        self.fx.set_titlebar(1, True)  # no colours: back to system defaults
        self.assertIn((a.DWMWA_CAPTION_COLOR, 0xFFFFFFFF), self.calls)

    def test_old_dark_attribute_fallback(self):
        from ui.system import tools as a

        self.build(18000)
        results = iter([False, True])
        self.fx.dwm_set = staticmethod(lambda h, attr, v: (self.calls.append(attr), next(results))[1])
        self.assertTrue(self.fx.set_titlebar(1, True))
        self.assertEqual(self.calls, [a.DWMWA_USE_IMMERSIVE_DARK_MODE, a.DWMWA_USE_IMMERSIVE_DARK_MODE_OLD])

    def test_corners(self):
        from ui.system import tools as a

        self.build(22631)
        self.fx.set_corners(1, True)
        self.assertEqual(self.calls, [(a.DWMWA_WINDOW_CORNER_PREFERENCE, 2)])
        self.build(19045)
        self.calls.clear()
        self.assertFalse(self.fx.set_corners(1))
        self.assertEqual(self.calls, [])

    def test_real_calls_are_safe_off_windows(self):
        from ui.system import tools as a

        self.assertFalse(a._dwm_set(1, 20, 1))
        self.assertFalse(a._extend_frame(1, True))
        if sys.platform != "win32":
            self.assertEqual(a.windows_build(), 0)

    def test_overlay_qss(self):
        from ui.system import tools as a

        qss = a.mica_overlay(THEMES["light"], "mica")
        self.assertIn("QMainWindow", qss)
        self.assertIn("transparent", qss)
        self.assertIn("rgba(", qss)
        self.assertNotIn("QDialog", qss)


class DynamicColourWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QMessageBox

        from ui.toolkit import kit as surfaces
        from ui.toolkit.kit import ButtonEffects

        ButtonEffects.install(app)
        surfaces.install_menu_style(app)
        from ui import main

        cls.patchers = [
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            main_patch("load_settings", return_value={}),
            main_patch("save_settings", return_value=True),
            main_patch("backup_config", return_value=None),
            patch("core.downloads.state_store.save_queue_state", return_value=True),
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
        ]
        for p in cls.patchers:
            p.start()
        cls.win = main.DownloaderWindow()
        cls.win.resize(1100, 760)
        cls.win.show()
        app.processEvents()

    @classmethod
    def tearDownClass(cls):
        cls.win._force_exit = True
        for p in cls.patchers:
            p.stop()
        cls.win.close()

    def setUp(self):
        from ui.system import tools as appearance

        self.win.settings.update(appearance.DEFAULTS)
        self.win._apply_theme(False)
        self.fx = appearance.WindowEffects
        self._saved = (self.fx.dwm_set, self.fx.extend, self.fx.build_getter)
        self.calls = []
        self.fx.dwm_set = staticmethod(lambda h, a, v: self.calls.append((a, v)) or True)
        self.fx.extend = staticmethod(lambda h, on: self.calls.append(("extend", on)) or True)
        self.fx.build_getter = staticmethod(lambda: 22631)

    def tearDown(self):
        for n, v in zip(("dwm_set", "extend", "build_getter"), self._saved, strict=False):
            setattr(self.fx, n, v)
        from ui.system import tools as appearance

        self.win.settings.update(appearance.DEFAULTS)
        self.win._apply_theme(False)

    def test_default_is_untouched_builtin_palette(self):
        from ui.system import tools as appearance

        self.win._apply_theme(False)
        self.assertEqual(THEMES["light"], appearance._BASE_THEMES["light"])
        self.assertEqual(self.win.appearance.material(), "none")
        self.assertNotIn("window material", app.styleSheet())

    def test_colour_source_changes_palette_stylesheet_and_resets(self):
        w = self.win
        before = THEMES["light"]["accent"]
        w.settings.update({"accent_source": "color", "accent_color": "#C62828"})
        w._apply_theme(False)
        self.assertNotEqual(THEMES["light"]["accent"], before)
        self.assertEqual(ui_kit.palette()["accent"], THEMES["light"]["accent"])
        self.assertIn(THEMES["light"]["accent"].lower(), app.styleSheet().lower())
        self.assertEqual(THEMES["light"]["success"], "#146C2E")  # semantic colour kept
        w.settings["accent_source"] = "default"
        w._apply_theme(False)
        self.assertEqual(THEMES["light"]["accent"], before)

    def test_dark_mode_gets_dark_generated_palette(self):
        w = self.win
        w.settings.update({"accent_source": "color", "accent_color": "#1A73E8", "accent_variant": "vibrant"})
        w._apply_theme(True)
        self.assertEqual(ui_kit.palette()["bg"], THEMES["dark"]["bg"])
        self.assertNotEqual(THEMES["dark"]["bg"], THEMES["light"]["bg"])

    def test_invalid_settings_fall_back(self):
        w = self.win
        w.settings.update(
            {
                "accent_source": "nope",
                "accent_color": "junk",
                "accent_variant": "zzz",
                "accent_contrast": "abc",
                "window_material": "glass",
            }
        )
        a = w.appearance
        self.assertEqual(
            (
                a.get("accent_source"),
                a.get("accent_color"),
                a.get("accent_variant"),
                a.get("accent_contrast"),
                a.get("window_material"),
            ),
            ("default", dc.DEFAULT_SEED, "tonal_spot", 0.0, "none"),
        )
        w._apply_theme(False)  # must not raise

    def test_missing_library_is_reported_not_fatal(self):
        w = self.win
        w.settings["accent_source"] = "color"
        with patch.object(dc, "available", return_value=False):
            w._apply_theme(False)
        self.assertIn("materialyoucolor", w.appearance.unavailable_reason)
        w.settings["accent_source"] = "default"
        w._apply_theme(False)
        self.assertEqual(w.appearance.unavailable_reason, "")

    def test_material_applies_dwm_and_overlay_only_when_supported(self):
        from ui.toolkit import appearance as a

        w = self.win
        w.settings["window_material"] = "mica"
        w._apply_theme(False)
        self.assertEqual(w.appearance.material(), "mica")
        self.assertIn((a.DWMWA_SYSTEMBACKDROP_TYPE, 2), self.calls)
        self.assertIn("window material", app.styleSheet())
        self.assertTrue(w.testAttribute(a.Qt.WA_TranslucentBackground))
        self.fx.build_getter = staticmethod(lambda: 19045)
        w._apply_theme(False)
        self.assertEqual(w.appearance.material(), "none")
        self.assertNotIn("window material", app.styleSheet())
        self.assertFalse(w.testAttribute(a.Qt.WA_TranslucentBackground))

    def test_titlebar_follows_theme_and_switch(self):
        from ui.system import tools as a

        w = self.win
        w._apply_theme(True)
        self.assertIn((a.DWMWA_USE_IMMERSIVE_DARK_MODE, 1), self.calls)
        self.assertIn((a.DWMWA_CAPTION_COLOR, a.colorref(THEMES["dark"]["surface_container_low"])), self.calls)
        self.calls.clear()
        w.settings["fx_titlebar"] = False
        w._apply_theme(True)
        self.assertIn((a.DWMWA_CAPTION_COLOR, 0xFFFFFFFF), self.calls)

    def test_fade_veil_only_when_enabled_visible_and_motion_on(self):
        a = self.win.appearance
        self.assertIsNone(a.begin_fade())  # reduced motion
        os.environ["MD_REDUCED_MOTION"] = "0"
        motion.reset_cache()
        try:
            veil = a.begin_fade()
            self.assertIsNotNone(veil)
            veil.deleteLater()
            self.win.settings["fx_theme_fade"] = False
            self.assertIsNone(a.begin_fade())
        finally:
            os.environ["MD_REDUCED_MOTION"] = "1"
            motion.reset_cache()
        a.end_fade(None)  # harmless

    def test_apply_theme_with_fade_runs_and_cleans_up(self):
        os.environ["MD_REDUCED_MOTION"] = "0"
        motion.reset_cache()
        try:
            self.win._apply_theme(True)
            from ui.system.tools import _ThemeVeil

            self.assertTrue(self.win.findChildren(_ThemeVeil))
            from PySide6.QtTest import QTest

            # Poll instead of one fixed wait: on a loaded machine the fade
            # can take longer than 500 ms to finish and clean up.
            for _ in range(30):
                QTest.qWait(100)
                if not self.win.findChildren(_ThemeVeil):
                    break
            self.assertFalse(self.win.findChildren(_ThemeVeil))
        finally:
            os.environ["MD_REDUCED_MOTION"] = "1"
            motion.reset_cache()
            self.win._apply_theme(False)

    def test_dialog_previews_live_and_cancel_restores(self):
        from ui.system.tools import AppearanceDialog

        w = self.win
        before = dict(THEMES["light"])
        d = AppearanceDialog(w.appearance, w)
        self.addCleanup(d.deleteLater)
        d.presets.setValue("#C62828")
        d.flush_preview()
        self.assertEqual(w.settings["accent_source"], "color")
        self.assertEqual(w.settings["accent_color"], "#C62828")
        self.assertNotEqual(THEMES["light"]["accent"], before["accent"])
        d.hex_field.setText("#00796b")
        self.assertEqual(w.settings["accent_color"], "#00796B")
        d.hex_field.setText("zzz")
        self.assertEqual(w.settings["accent_color"], "#00796B")  # invalid text ignored
        d.flush_preview()
        d.variant.setValue("vibrant")
        d.contrast.setValue(1.0)
        d.switches["fx_theme_fade"].setChecked(False)
        d.flush_preview()
        self.assertEqual(
            (w.settings["accent_variant"], w.settings["accent_contrast"], w.settings["fx_theme_fade"]),
            ("vibrant", 1.0, False),
        )
        d.reject()
        self.assertEqual(w.settings["accent_source"], "default")
        self.assertTrue(w.settings["fx_theme_fade"])
        self.assertEqual(THEMES["light"], before)

    def test_preview_burst_is_merged_into_one_restyle(self):
        from ui.system.tools import AppearanceDialog

        d = AppearanceDialog(self.win.appearance, self.win)
        self.addCleanup(d.deleteLater)
        with patch.object(self.win, "_apply_theme") as apply:
            for variant in ("vibrant", "expressive", "neutral"):
                d.variant.setValue(variant)
            self.assertEqual(apply.call_count, 0)
            from PySide6.QtTest import QTest

            QTest.qWait(1000)
            self.assertEqual(apply.call_count, 1)
        d.reject()

    def test_change_repaints_instantly_without_restyling(self):
        from PySide6.QtWidgets import QApplication

        from ui.system.tools import AppearanceDialog

        d = AppearanceDialog(self.win.appearance, self.win)
        self.addCleanup(d.deleteLater)
        with (
            patch.object(QApplication.instance(), "setStyleSheet") as sheet,
            patch.object(self.win.appearance, "fast_preview") as fast,
        ):
            d.variant.setValue("vibrant")
            self.assertEqual(fast.call_count, 1)  # immediate
            self.assertEqual(sheet.call_count, 0)  # slow restyle is deferred
        d.reject()

    def test_unchanged_stylesheet_is_not_reapplied(self):
        from PySide6.QtWidgets import QApplication

        self.win._apply_theme(False)
        with patch.object(QApplication.instance(), "setStyleSheet") as sheet:
            self.win._apply_theme(False)
            self.assertEqual(sheet.call_count, 0)
            self.win.appearance.set("accent_source", "color")
            self.win.appearance.set("accent_color", "#1A73E8")
            self.win._apply_theme(False)
            self.assertEqual(sheet.call_count, 1)
        self.win.appearance.set("accent_source", "default")

    def test_dialog_save_keeps_and_reset_defaults(self):
        from ui.system.tools import DEFAULTS, AppearanceDialog

        w = self.win
        d = AppearanceDialog(w.appearance, w)
        self.addCleanup(d.deleteLater)
        d.source.setValue("color")
        d.material.setValue("mica")
        d.accept()
        self.assertEqual(w.settings["window_material"], "mica")
        d2 = AppearanceDialog(w.appearance, w)
        self.addCleanup(d2.deleteLater)
        d2._reset()
        d2.flush_preview()
        for key, value in DEFAULTS.items():
            self.assertEqual(w.settings[key], value, key)
        d2.accept()

    def test_dialog_disables_material_when_unsupported(self):
        from ui.system.tools import AppearanceDialog

        self.fx.build_getter = staticmethod(lambda: 19045)
        d = AppearanceDialog(self.win.appearance, self.win)
        self.addCleanup(d.deleteLater)
        self.assertFalse(d.material.isValueEnabled("mica"))
        self.assertIn("Windows 11", d.material_note.text())
        self.fx.build_getter = staticmethod(lambda: 22631)
        d._refresh_notes()
        self.assertTrue(d.material.isValueEnabled("mica"))

    def test_wallpaper_and_system_sources_fall_back_to_chosen_colour(self):
        w = self.win
        w.settings.update({"accent_source": "system", "accent_color": "#00796B"})
        # Pretend the OS offers neither colour (a real Windows machine does).
        with (
            patch.object(dc, "windows_accent", return_value=None),
            patch.object(dc, "wallpaper_path", return_value=None),
        ):
            self.assertEqual(w.appearance.current_seed(), "#00796B")
            w.settings["accent_source"] = "wallpaper"
            self.assertEqual(w.appearance.current_seed(), "#00796B")
        with patch.object(dc, "windows_accent", return_value="#123456"):
            w.settings["accent_source"] = "system"
            self.assertEqual(w.appearance.current_seed(), "#123456")

    def test_wallpaper_seed_from_image_file(self):
        import tempfile

        from PySide6.QtGui import QColor, QImage

        image = QImage(40, 40, QImage.Format_RGB32)
        image.fill(QColor(30, 90, 220))
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "w.png")
            image.save(path)
            with patch.object(dc, "wallpaper_path", return_value=path):
                seed = self.win.appearance.wallpaper_seed(force=True)
        self.assertIsNotNone(seed)
        self.assertGreater(int(seed[5:7], 16), int(seed[1:3], 16))

    def test_command_and_button_exist(self):
        ids = [c.id for c in self.win._build_commands()]
        self.assertIn("appearance", ids)
        self.assertTrue(hasattr(self.win, "effects_btn"))
        from ui.system.tools import AppearanceDialog

        with patch.object(AppearanceDialog, "exec", return_value=0) as run:
            self.win._open_appearance_dialog()
            run.assert_called_once()

    def test_persistence_validates_new_fields(self):
        from core import base as persistence

        out = persistence.validate_settings(
            {
                "accent_source": "system",
                "accent_color": "#abcdef",
                "accent_variant": "vibrant",
                "accent_contrast": 5,
                "window_material": "acrylic",
                "fx_titlebar": False,
            }
        )
        self.assertEqual(
            (
                out["accent_source"],
                out["accent_color"],
                out["accent_variant"],
                out["accent_contrast"],
                out["window_material"],
                out["fx_titlebar"],
            ),
            ("system", "#abcdef", "vibrant", 1.0, "acrylic", False),
        )
        bad = persistence.validate_settings(
            {
                "accent_source": "x",
                "accent_color": "red",
                "accent_contrast": "z",
                "window_material": "glass",
                "accent_variant": 3,
            }
        )
        self.assertEqual(
            (
                bad["accent_source"],
                bad["accent_color"],
                bad["accent_contrast"],
                bad["window_material"],
                bad["accent_variant"],
            ),
            ("default", "#6750A4", 0.0, "none", "tonal_spot"),
        )
        empty = persistence.validate_settings({})
        self.assertTrue(empty["fx_theme_fade"] and empty["fx_window_fade"] and empty["fx_titlebar"])


if __name__ == "__main__":
    unittest.main()


class PresetAndGlassTests(unittest.TestCase):
    def test_every_preset_has_every_theme_key_and_readable_text(self):
        from core.base import THEMES
        from core.theme import presets

        for ident, info in presets.PRESETS.items():
            palette = info["palette"]
            self.assertEqual(set(palette), set(THEMES[info["mode"]]), ident)
            self.assertGreaterEqual(presets.contrast(palette["fg"], palette["bg"]), 7, ident)
            self.assertGreaterEqual(presets.contrast(palette["accent_fg"], palette["accent"]), 3.9, ident)

    def test_apply_preset_only_changes_its_own_mode_and_ignores_unknown_ids(self):
        from core.base import THEMES
        from core.theme import presets

        out = presets.apply_preset(THEMES, "obsidian")
        self.assertEqual(out["dark"]["bg"], "#0D0F1A")
        self.assertEqual(out["light"], THEMES["light"])
        self.assertEqual(presets.apply_preset(THEMES, "nope"), THEMES)

    def test_settings_accept_presets_and_reject_junk(self):
        from core.base import validate_settings

        good = validate_settings(
            {
                "accent_source": "preset",
                "theme_preset": "stone",
                "glass_strength": "subtle",
                "reduce_transparency": True,
            }
        )
        self.assertEqual(
            (good["theme_preset"], good["glass_strength"], good["reduce_transparency"]), ("stone", "subtle", True)
        )
        bad = validate_settings({"theme_preset": "x", "glass_strength": "x"})
        self.assertEqual((bad["theme_preset"], bad["glass_strength"]), ("expressive", "bold"))

    def test_glass_paints_and_reduced_transparency_is_solid(self):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QImage, QPainter

        from core.theme import presets
        from ui.toolkit import glass

        pal = presets.PRESETS["expressive"]["palette"]

        def draw(solid):
            img = QImage(100, 60, QImage.Format_ARGB32)
            img.fill(0xFF00FF00)
            p = QPainter(img)
            glass.paint_glass(p, QRectF(5, 5, 90, 50), 12, pal, solid=solid)
            p.end()
            return img.pixelColor(50, 30)

        self.assertEqual(draw(True).alpha(), 255)
        self.assertNotEqual(draw(True).rgb(), draw(False).rgb())
        self.assertIn("#sidebar", glass.glass_qss(pal, True))


class GlassNavPillTests(unittest.TestCase):
    def test_pill_is_translucent_with_glass_and_solid_without(self):
        from PySide6.QtWidgets import QListWidgetItem

        from ui.toolkit import glass

        rail = ui_kit.NavRailList()
        rail.setItemDelegate(ui_kit.NavRailDelegate(rail))
        rail.setFrameShape(rail.Shape.NoFrame)
        for name in ("One", "Two", "Three"):
            rail.addItem(QListWidgetItem(name))
        rail.resize(200, 150)
        rail.setCurrentRow(1)
        rail.show()
        QApplication.processEvents()
        try:

            def pill_pixel():
                rail.viewport().update()
                image = rail.grab().toImage()
                rect = rail._pill_rect()
                return image.pixelColor(int(rect.left()) + 3, int(rect.center().y())).rgb()

            glass.set_reduce_transparency(False)
            with_glass = pill_pixel()
            glass.set_reduce_transparency(True)
            solid = pill_pixel()
            self.assertNotEqual(with_glass, solid)
        finally:
            glass.set_reduce_transparency(False)
            rail.close()


class GlassAddBoxStyleTests(unittest.TestCase):
    def test_add_box_is_glass_or_solid_and_cards_use_tonal_surfaces(self):
        from core.theme import presets
        from ui.toolkit import glass

        pal = presets.PRESETS["obsidian"]["palette"]
        try:
            glass.set_reduce_transparency(False)
            self.assertIn("border-radius: 24px", glass.glass_qss(pal, True))
            glass.set_reduce_transparency(True)
            solid = glass.glass_qss(pal, True)
            self.assertIn("QGroupBox#addBox", solid)
            self.assertNotIn("rgba", solid)
        finally:
            glass.set_reduce_transparency(False)
        css = ui_kit.build_stylesheet("dark")
        self.assertIn(THEMES["dark"]["surface_container"], css)


class GlassFloorAndOverlayStyleTests(unittest.TestCase):
    def test_floor_keeps_dialog_glass_opaque_enough(self):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QImage, QPainter

        from core.theme import presets
        from ui.toolkit import glass

        pal = presets.PRESETS["expressive"]["palette"]
        glass.set_strength("bold")

        def alpha_over_black(floor):
            img = QImage(80, 60, QImage.Format_ARGB32)
            img.fill(0x00000000)
            p = QPainter(img)
            glass.paint_glass(p, QRectF(2, 2, 76, 56), 10, pal, solid=False, floor=floor)
            p.end()
            return img.pixelColor(40, 40).alpha()

        self.assertGreater(alpha_over_black(0.9), alpha_over_black(0.0) + 40)

    def test_toasts_and_menus_get_glass_styles(self):
        from core.theme import presets
        from ui.toolkit import glass

        css = glass.glass_qss(presets.PRESETS["obsidian"]["palette"], True)
        self.assertIn('QFrame[toast="true"]', css)
        self.assertIn("QMenu", css)
        self.assertIn('[level="error"]', css)


class FlowLayoutTests(unittest.TestCase):
    def _host(self, width, count=6, item_width=100):
        from PySide6.QtWidgets import QPushButton, QWidget

        host = QWidget()
        flow = ui_kit.FlowLayout(host, h_spacing=10, v_spacing=6)
        flow.setContentsMargins(0, 0, 0, 0)
        buttons = []
        for i in range(count):
            b = QPushButton(f"b{i}")
            b.setFixedSize(item_width, 40)
            flow.addWidget(b)
            buttons.append(b)
        host.resize(width, 300)
        host.show()
        QApplication.processEvents()
        return host, flow, buttons

    def test_items_wrap_when_the_width_runs_out_and_never_overlap_or_clip(self):
        host, flow, buttons = self._host(350)  # three 100px buttons per row
        try:
            rows = {b.y() for b in buttons}
            self.assertEqual(len(rows), 2)
            for b in buttons:
                self.assertLessEqual(b.x() + b.width(), 350)
                self.assertEqual(b.width(), 100)
            self.assertEqual(
                flow.heightForWidth(350), 2 * buttons[0].height() + 6
            )  # buttons keep the style's own minimum height
        finally:
            host.close()

    def test_wide_host_keeps_one_row_and_hidden_items_take_no_room(self):
        host, flow, buttons = self._host(900)
        try:
            self.assertEqual(len({b.y() for b in buttons}), 1)
            buttons[1].hide()
            flow.invalidate()
            QApplication.processEvents()
            self.assertEqual(buttons[2].x(), 110)
        finally:
            host.close()

    def test_wrapped_text_gets_its_full_height(self):
        from PySide6.QtWidgets import QLabel, QWidget

        host = QWidget()
        flow = ui_kit.FlowLayout(host)
        label = QLabel("word " * 60)
        label.setWordWrap(True)
        label.setMaximumWidth(200)
        flow.addWidget(label)
        host.resize(400, 400)
        host.show()
        QApplication.processEvents()
        try:
            self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
        finally:
            host.close()


class PageTransitionTests(unittest.TestCase):
    """Switching pages must not leave the old page showing through the new one."""

    def _stack(self):
        from PySide6.QtWidgets import QLabel, QWidget

        stack = ui_kit.FadeStack()
        for name in ("old page", "new page"):
            page = QWidget()
            label = QLabel(name, page)
            label.move(20, 20)
            stack.addWidget(page)
        stack.resize(300, 200)
        stack.show()
        QApplication.processEvents()
        return stack

    def test_snapshot_of_the_old_page_is_transparent_not_the_default_light_window_colour(self):
        stack = self._stack()
        try:
            image = ui_kit.FadeStack._snapshot_of(stack.currentWidget()).toImage()
            self.assertEqual(image.pixelColor(image.width() - 3, image.height() - 3).alpha(), 0)
        finally:
            stack.close()

    def test_veil_covers_the_new_page_then_lifts_and_never_stays(self):
        stack = self._stack()
        try:
            stack.setCurrentIndex(1)
            veil = stack._veil
            if veil is None:  # reduced motion: the switch is instant, nothing to check
                self.assertEqual(stack.currentIndex(), 1)
                return
            veil.set_progress(0.1)
            early = stack.grab().toImage().pixelColor(150, 150)
            veil.set_progress(1.0)
            self.assertEqual(
                early.rgb() & 0xFFFFFF,
                __import__("PySide6.QtGui", fromlist=["QColor"]).QColor(ui_kit.palette()["bg"]).rgb() & 0xFFFFFF,
            )  # opaque cover, no pale ghost
            stack._expire(veil)
            self.assertFalse(stack.transitioning)
        finally:
            stack.close()
