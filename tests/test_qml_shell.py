"""Tests for the Qt Quick interface: bridges, QML loading, navigation, accessibility."""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
_SRC = os.path.join(os.path.dirname(__file__), "..", "src")
for _p in (os.path.join(_SRC, "ui"), _SRC):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from bridge.accessibility_bridge import AccessibilityBridge
from bridge.theme_bridge import ThemeBridge

APP = QApplication.instance() or QApplication([])


class AccessibilityBridgeTests(unittest.TestCase):
    def test_follows_os_by_default(self):
        b = AccessibilityBridge("auto", motion_probe=lambda: True, contrast_probe=lambda: False)
        self.assertTrue(b.reducedMotion)
        self.assertTrue(b.osReducedMotion)
        self.assertFalse(b.highContrast)

    def test_user_preference_overrides_without_touching_os_fact(self):
        b = AccessibilityBridge("auto", motion_probe=lambda: True, contrast_probe=lambda: False)
        seen = []
        b.changed.connect(lambda: seen.append(1))
        b.setMotionMode("off")
        self.assertFalse(b.reducedMotion)
        self.assertTrue(b.osReducedMotion)          # the OS setting is reported, never overwritten
        b.setMotionMode("on")
        self.assertTrue(b.reducedMotion)
        b.setMotionMode("bogus")
        self.assertEqual(b.motionMode, "on")
        self.assertEqual(len(seen), 2)

    def test_refresh_notices_os_change(self):
        state = {"m": False}
        b = AccessibilityBridge("auto", motion_probe=lambda: state["m"], contrast_probe=lambda: False)
        seen = []
        b.changed.connect(lambda: seen.append(1))
        b.refresh()
        self.assertEqual(seen, [])
        state["m"] = True
        b.refresh()
        self.assertTrue(b.reducedMotion)
        self.assertEqual(len(seen), 1)

    def test_real_detection_and_env_override(self):
        os.environ["MD_REDUCED_MOTION"] = "1"
        try:
            self.assertTrue(AccessibilityBridge("auto").reducedMotion)
        finally:
            del os.environ["MD_REDUCED_MOTION"]


class ThemeBridgeTests(unittest.TestCase):
    def test_palette_is_derived_from_seed(self):
        from bridge import palette
        b = ThemeBridge("dark")
        dark_bg = b.palette["background"]
        b.setTheme("light")
        self.assertNotEqual(b.palette["background"], dark_bg)
        self.assertFalse(b.dark)
        b.setTheme("dark")
        b.setContentSeed("#2E7D32")
        self.assertEqual(b.seedColor, "#2E7D32")
        self.assertNotEqual(b.palette["primary"], palette.derive_roles(palette.DEFAULT_SEED)["primary"])
        b.clearContentSeed()
        self.assertEqual(b.seedColor, palette.DEFAULT_SEED)
        b.setContentSeed("not a colour")          # ignored
        self.assertEqual(b.seedColor, palette.DEFAULT_SEED)

    def test_wavy_progress_defaults_off(self):
        b = ThemeBridge("dark")
        self.assertFalse(b.wavyProgress)
        b.setWavyProgress(True)
        self.assertTrue(b.wavyProgress)

    def test_profiles_control_effects(self):
        b = ThemeBridge("dark", "full")
        self.assertTrue(b.blurEnabled and b.shadowsEnabled and b.glowEnabled)
        b.setProfile("balanced")
        self.assertFalse(b.blurEnabled)
        self.assertTrue(b.shadowsEnabled)
        b.setProfile("reduced")
        self.assertFalse(b.shadowsEnabled or b.glowEnabled)
        b.setProfile("nope")
        self.assertEqual(b.profile, "reduced")

    def test_invalid_theme_and_tokens(self):
        b = ThemeBridge("purple")
        self.assertEqual(b.themeName, "dark")
        self.assertIn("xl", b.radius)
        self.assertIn("lg", b.spacing)


class QmlShellTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from bridge.qml_app import QmlApp
        cls.qml = QmlApp("dark", "balanced", "off", poll_accessibility_ms=0,
                         accessibility=AccessibilityBridge("off", motion_probe=lambda: False,
                                                           contrast_probe=lambda: False))
        cls.loaded = cls.qml.load()
        APP.processEvents()

    def test_loads_without_qml_warnings(self):
        self.assertTrue(self.loaded, "\n".join(self.qml.warnings))
        self.assertEqual(self.qml.warnings, [], "\n".join(self.qml.warnings))

    def _wait(self, ms=450):
        from PySide6.QtCore import QEventLoop, QTimer
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def test_navigation_between_five_pages(self):
        window = self.qml.window
        window.setProperty("pageIndex", 0)
        for index in range(5):
            window.setProperty("pageIndex", index)
            self._wait(400)
            page = window.findChild(QObject, f"page{index}")
            self.assertIsNotNone(page, f"page{index} missing")
            self.assertGreater(page.property("opacity"), 0.5)
            for other in range(5):
                if other != index:
                    self.assertLess(window.findChild(QObject, f"page{other}").property("opacity"), 0.5)

    def test_settings_controls_drive_bridges(self):
        from PySide6.QtCore import QMetaObject
        window = self.qml.window
        window.setProperty("pageIndex", 4)
        self._wait(100)
        self.qml.theme.setTheme("light")
        self._wait(60)
        self.assertFalse(self.qml.theme.dark)
        choice = window.findChild(QObject, "themeChoice")
        self.assertEqual(choice.property("current"), "light")     # QML follows Python state
        self.qml.theme.setTheme("dark")
        self.qml.accessibility.setMotionMode("on")
        self._wait(60)
        self.assertEqual(window.findChild(QObject, "motionChoice").property("current"), "on")
        self.qml.accessibility.setMotionMode("off")

    def test_nav_indicator_follows_selection_and_sheet_recolours(self):
        window = self.qml.window
        window.setProperty("pageIndex", 2)
        self._wait(900)
        nav = window.findChild(QObject, "nav")
        self.assertIsNotNone(nav)
        self.assertEqual(nav.property("currentIndex"), 2)
        self.assertEqual(window.property("pageIndex"), 2)
        base = self.qml.theme.seedColor
        window.setProperty("sheetOpen", True)
        self._wait(500)
        self.assertNotEqual(self.qml.theme.seedColor, base)        # artwork-style recolour while open
        self.assertTrue(window.findChild(QObject, "sheet").property("visible"))
        window.setProperty("sheetOpen", False)
        self._wait(500)
        self.assertEqual(self.qml.theme.seedColor, base)
        window.setProperty("pageIndex", 0)

    def test_wavy_toggle_and_toast_exist(self):
        window = self.qml.window
        self.assertIsNotNone(window.findChild(QObject, "toast"))
        self.assertIsNotNone(window.findChild(QObject, "themeToggle"))
        self.qml.theme.setWavyProgress(True)
        self._wait(60)
        self.qml.theme.setWavyProgress(False)

    def test_theme_singleton_tracks_reduced_motion(self):
        from PySide6.QtQml import QQmlComponent
        engine = self.qml.engine
        comp = QQmlComponent(engine)
        from PySide6.QtCore import QUrl
        comp.setData(b'import QtQuick\nimport "theme"\nItem { property int d: Theme.durMedium; property bool r: Theme.reducedMotion }',
                     QUrl.fromLocalFile(str(self.qml.qml_dir / "t.qml")))
        obj = comp.create()
        self.assertIsNotNone(obj, comp.errorString())
        self.qml.accessibility.setMotionMode("off")
        self.assertEqual(obj.property("d"), 240)
        self.qml.accessibility.setMotionMode("on")
        self.assertEqual(obj.property("d"), 0)
        self.assertTrue(obj.property("r"))
        self.qml.accessibility.setMotionMode("off")


class PreferencesTests(unittest.TestCase):
    def test_saved_preferences_defaults(self):
        from unittest import mock
        from bridge import qml_app
        with mock.patch("core.persistence.load_settings", return_value={"theme": "light", "qml_effects": "full"}):
            self.assertEqual(qml_app._saved_preferences(), ("light", "full", "auto"))
        with mock.patch("core.persistence.load_settings", side_effect=OSError):
            self.assertEqual(qml_app._saved_preferences(), ("dark", "balanced", "auto"))


class PaletteTests(unittest.TestCase):
    def test_roles_are_readable_for_any_seed(self):
        from bridge import palette
        for seed in ("#A8503F", "#E8A33D", "#2E7D32", "#1565C0", "#8E24AA"):
            for dark in (True, False):
                r = palette.derive_roles(seed, dark)
                self.assertGreaterEqual(palette.contrast_ratio(r["text"], r["background"]), 7, (seed, dark))
                self.assertGreaterEqual(palette.contrast_ratio(r["text_muted"], r["surface_container"]), 4.5, (seed, dark))
                self.assertGreaterEqual(palette.contrast_ratio(r["on_primary"], r["primary"]), 4.5, (seed, dark))
                self.assertGreaterEqual(palette.contrast_ratio(r["on_primary_container"], r["primary_container"]), 4.5, (seed, dark))

    def test_dark_surfaces_are_dark_and_tonal(self):
        from bridge import palette
        r = palette.derive_roles(dark=True)
        lum = lambda k: palette.relative_luminance(palette.hex_to_rgb(r[k]))
        self.assertLess(lum("background"), 0.02)
        self.assertLess(lum("background"), lum("surface_container"))
        self.assertLess(lum("surface_container"), lum("surface_highest"))

    def test_dominant_color(self):
        from bridge import palette
        px = [(10, 10, 10)] * 50 + [(240, 240, 240)] * 50 + [(200, 40, 40)] * 30 + [(40, 40, 200)] * 5
        c = palette.dominant_color(px)
        r, g, b = palette.hex_to_rgb(c)
        self.assertGreater(r, g)
        self.assertIsNone(palette.dominant_color([(10, 10, 10), (128, 128, 128)] * 20))


if __name__ == "__main__":
    unittest.main()
