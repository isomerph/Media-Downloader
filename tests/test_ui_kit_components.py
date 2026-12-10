"""
Tests for the Part 2 component kit: motion.py, kit_base.py, kit_widgets.py.

Most tests force reduced motion (MD_REDUCED_MOTION=1) so values change
instantly and results are deterministic. A few tests turn it off to prove the
animations really run.
"""

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["MD_REDUCED_MOTION"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _testkit

_testkit.install_quiet_qt_handler()  # quiet Qt messages; imports also put src/ and src/ui on sys.path

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QEnterEvent, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QToolButton, QWidget

import core.base
import ui.toolkit.kit
from ui.toolkit.kit import ChipGroup, ElevatedCard, FilterChip, Segmented, Skeleton, Switch, TextField, WavyProgress

_app = QApplication.instance() or QApplication([])
_app.setStyleSheet(ui.toolkit.kit.build_stylesheet("light"))
ui.toolkit.kit.set_theme("light")


def _reduced(on: bool):
    os.environ["MD_REDUCED_MOTION"] = "1" if on else "0"
    ui.toolkit.kit.reset_cache()


def _pump(ms: int = 0):
    QTest.qWait(ms)
    _app.processEvents()


class DesignTokenTests(unittest.TestCase):
    def test_pill_radii_are_below_half_of_a_normal_control_height(self):
        # Qt draws square corners if a radius exceeds half the height.
        self.assertLess(core.base.QSS_PILL["chip"], 11)
        for value in core.base.QSS_PILL.values():
            self.assertLessEqual(value, 18)

    def test_motion_is_zero_when_reduced(self):
        self.assertEqual(core.base.motion_ms("emphasized", reduced=True), 0)
        self.assertGreater(core.base.motion_ms("emphasized"), 0)

    def test_with_alpha_formats_rgba(self):
        self.assertEqual(core.base.with_alpha("#FF0000", 0.5), "rgba(255, 0, 0, 0.50)")
        with self.assertRaises(ValueError):
            core.base.with_alpha("red", 0.5)

    def test_elevation_is_clamped(self):
        self.assertEqual(core.base.elevation(-4), core.base.ELEVATION[0])
        self.assertEqual(core.base.elevation(99), core.base.ELEVATION[3])


class MotionTests(unittest.TestCase):
    def tearDown(self):
        _reduced(True)

    def test_reduced_motion_makes_tween_instant(self):
        _reduced(True)
        calls = []
        tween = ui.toolkit.kit.Tween(None, 0.0, lambda: calls.append(1))
        tween.to(1.0)
        self.assertEqual(tween.value, 1.0)
        self.assertTrue(calls)
        self.assertFalse(tween.running)

    def test_tween_animates_and_reaches_target_when_motion_is_on(self):
        _reduced(False)
        tween = ui.toolkit.kit.Tween(None, 0.0, None, "fast")
        tween.to(1.0)
        self.assertTrue(tween.running)
        self.assertEqual(tween.target, 1.0)
        _pump(220)
        self.assertAlmostEqual(tween.value, 1.0, places=2)

    def test_retarget_starts_from_current_value(self):
        _reduced(False)
        tween = ui.toolkit.kit.Tween(None, 0.0, None, "standard")
        tween.to(1.0)
        _pump(80)
        mid = tween.value
        self.assertGreater(mid, 0.0)
        self.assertLess(mid, 1.0)
        tween.to(0.0)
        # Immediately after retargeting the value has not jumped back to 0 or to 1.
        self.assertAlmostEqual(tween.value, mid, delta=0.25)

    def test_jump_does_not_animate(self):
        _reduced(False)
        tween = ui.toolkit.kit.Tween(None, 0.0)
        tween.jump(0.7)
        self.assertEqual(tween.value, 0.7)
        self.assertFalse(tween.running)

    def test_env_override_wins(self):
        os.environ["MD_REDUCED_MOTION"] = "1"
        self.assertTrue(ui.toolkit.kit.reduced())
        os.environ["MD_REDUCED_MOTION"] = "0"
        self.assertFalse(ui.toolkit.kit.reduced())


class ButtonEffectsTests(unittest.TestCase):
    def setUp(self):
        _reduced(True)
        self.host = QWidget()
        self.button = QPushButton("Go", self.host)
        self.button.resize(120, 40)
        self.host.resize(200, 80)

    def tearDown(self):
        self.host.close()

    def test_overlay_is_attached_on_show(self):
        ui.toolkit.kit.ButtonEffects.install(_app)
        self.host.show()
        _pump()
        overlays = self.button.findChildren(ui.toolkit.kit.StateLayerOverlay)
        self.assertEqual(len(overlays), 1)

    def test_overlay_attached_only_once(self):
        ui.toolkit.kit.ButtonEffects.install(_app)
        self.host.show()
        self.button.hide()
        self.button.show()
        _pump()
        self.assertEqual(len(self.button.findChildren(ui.toolkit.kit.StateLayerOverlay)), 1)

    def test_opt_out_property(self):
        ui.toolkit.kit.ButtonEffects.install(_app)
        self.button.setProperty("fx", False)
        self.host.show()
        _pump()
        self.assertEqual(self.button.findChildren(ui.toolkit.kit.StateLayerOverlay), [])

    def test_tool_buttons_get_overlay_and_tiny_ones_do_not(self):
        ui.toolkit.kit.ButtonEffects.install(_app)
        tool = QToolButton(self.host)
        tool.resize(40, 32)
        tiny = QToolButton(self.host)
        tiny.resize(12, 12)
        self.host.show()
        _pump()
        self.assertEqual(len(tool.findChildren(ui.toolkit.kit.StateLayerOverlay)), 1)
        self.assertEqual(tiny.findChildren(ui.toolkit.kit.StateLayerOverlay), [])

    def test_overlay_ignores_the_mouse_and_covers_the_button(self):
        ui.toolkit.kit.ButtonEffects.install(_app)
        self.host.show()
        _pump()
        overlay = self.button.findChild(ui.toolkit.kit.StateLayerOverlay)
        self.assertTrue(overlay.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertEqual(overlay.geometry(), self.button.rect())
        self.button.resize(150, 44)
        _pump()
        self.assertEqual(overlay.geometry(), self.button.rect())

    def test_clicks_still_reach_the_button(self):
        ui.toolkit.kit.ButtonEffects.install(_app)
        clicked = []
        self.button.clicked.connect(lambda: clicked.append(1))
        self.host.show()
        _pump()
        QTest.mouseClick(self.button, Qt.LeftButton)
        self.assertEqual(clicked, [1])

    def test_hover_and_press_drive_the_state_layers(self):
        ui.toolkit.kit.ButtonEffects.install(_app)
        self.host.show()
        _pump()
        overlay = self.button.findChild(ui.toolkit.kit.StateLayerOverlay)
        _app.sendEvent(self.button, QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
        self.assertEqual(overlay._hover.value, 1.0)
        _app.sendEvent(self.button, QEvent(QEvent.Leave))
        self.assertEqual(overlay._hover.value, 0.0)
        press = QMouseEvent(
            QEvent.MouseButtonPress, QPointF(10, 10), QPointF(10, 10), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier
        )
        _app.sendEvent(self.button, press)
        self.assertEqual(overlay._press.value, 1.0)

    def test_disabled_button_shows_no_state_layer(self):
        ui.toolkit.kit.ButtonEffects.install(_app)
        self.button.setEnabled(False)
        self.host.show()
        _pump()
        overlay = self.button.findChild(ui.toolkit.kit.StateLayerOverlay)
        _app.sendEvent(self.button, QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
        pixmap = overlay.grab()
        self.assertTrue(pixmap.toImage().pixelColor(5, 5).alpha() == 0)

    def test_ripple_starts_only_when_motion_is_on(self):
        ui.toolkit.kit.ButtonEffects.install(_app)
        self.host.show()
        _pump()
        overlay = self.button.findChild(ui.toolkit.kit.StateLayerOverlay)
        press = QMouseEvent(
            QEvent.MouseButtonPress, QPointF(10, 10), QPointF(10, 10), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier
        )
        _app.sendEvent(self.button, press)
        self.assertEqual(overlay._ripple_alpha.value, 0.0)  # reduced motion: no ripple
        _reduced(False)
        _app.sendEvent(self.button, press)
        self.assertEqual(overlay._ripple_alpha.value, 1.0)
        self.assertTrue(overlay._ripple_size.running)


class SegmentedTests(unittest.TestCase):
    def setUp(self):
        _reduced(True)
        self.seg = Segmented([("mp4", "MP4"), ("mkv", "MKV"), ("webm", "WebM")], value="mp4")
        self.seg.resize(self.seg.sizeHint())
        self.seg.show()
        self.changes = []
        self.seg.valueChanged.connect(self.changes.append)

    def tearDown(self):
        self.seg.close()

    def test_initial_value_and_default(self):
        self.assertEqual(self.seg.value(), "mp4")
        self.assertEqual(Segmented([("a", "A"), ("b", "B")]).value(), "a")
        self.assertIsNone(Segmented().value())

    def test_set_value_emits_once_and_ignores_unknown(self):
        self.seg.setValue("mkv")
        self.seg.setValue("mkv")
        self.seg.setValue("nope")
        self.assertEqual(self.changes, ["mkv"])
        self.assertEqual(self.seg.value(), "mkv")

    def test_set_value_without_emit(self):
        self.seg.setValue("webm", emit=False)
        self.assertEqual(self.seg.value(), "webm")
        self.assertEqual(self.changes, [])

    def test_click_selects_segment(self):
        seg_w = (self.seg.width() - 2) / 3
        QTest.mouseClick(self.seg, Qt.LeftButton, Qt.NoModifier, QPoint(int(1 + seg_w * 1.5), 20))
        self.assertEqual(self.seg.value(), "mkv")

    def test_disabled_segment_cannot_be_clicked_or_reached_by_keys(self):
        self.seg.setValueEnabled("mkv", False)
        seg_w = (self.seg.width() - 2) / 3
        QTest.mouseClick(self.seg, Qt.LeftButton, Qt.NoModifier, QPoint(int(1 + seg_w * 1.5), 20))
        self.assertEqual(self.seg.value(), "mp4")
        QTest.keyClick(self.seg, Qt.Key_Right)
        self.assertEqual(self.seg.value(), "webm")  # skips the disabled one
        self.assertFalse(self.seg.isValueEnabled("mkv"))

    def test_keyboard_navigation(self):
        QTest.keyClick(self.seg, Qt.Key_Right)
        self.assertEqual(self.seg.value(), "mkv")
        QTest.keyClick(self.seg, Qt.Key_End)
        self.assertEqual(self.seg.value(), "webm")
        QTest.keyClick(self.seg, Qt.Key_Left)
        self.assertEqual(self.seg.value(), "mkv")
        QTest.keyClick(self.seg, Qt.Key_Home)
        self.assertEqual(self.seg.value(), "mp4")
        QTest.keyClick(self.seg, Qt.Key_Left)  # already first: stays
        self.assertEqual(self.seg.value(), "mp4")

    def test_set_options_keeps_value_when_still_present(self):
        self.seg.setValue("mkv")
        self.seg.setOptions([("mkv", "MKV"), ("avi", "AVI")])
        self.assertEqual(self.seg.value(), "mkv")
        self.seg.setOptions([("avi", "AVI")])
        self.assertEqual(self.seg.value(), "avi")

    def test_size_grows_with_options_and_is_focusable(self):
        small = Segmented([("a", "A")]).sizeHint().width()
        self.assertGreater(self.seg.sizeHint().width(), small)
        self.assertEqual(self.seg.focusPolicy(), Qt.StrongFocus)

    def test_renders_in_both_themes(self):
        for name in ("light", "dark"):
            ui.toolkit.kit.set_theme(name)
            self.assertFalse(self.seg.grab().isNull())
        ui.toolkit.kit.set_theme("light")

    def test_highlight_slides_when_motion_is_on(self):
        _reduced(False)
        start = self.seg._x.value
        self.seg.setValue("webm")
        self.assertTrue(self.seg._x.running)
        _pump(450)
        self.assertGreater(self.seg._x.value, start)
        _reduced(True)


class ChipTests(unittest.TestCase):
    def setUp(self):
        _reduced(True)

    def test_chip_toggles_and_emits(self):
        chip = FilterChip("Subtitles")
        seen = []
        chip.toggled.connect(seen.append)
        chip.toggle()
        self.assertTrue(chip.isChecked())
        self.assertEqual(seen, [True])
        self.assertEqual(chip._check.value, 1.0)

    def test_chip_with_caption_is_taller(self):
        self.assertGreater(FilterChip("1080p", "~96 MB").sizeHint().height(), FilterChip("1080p").sizeHint().height())

    def test_exclusive_group_allows_one_and_never_empties(self):
        group = ChipGroup(exclusive=True)
        for value in ("a", "b", "c"):
            group.addChip(value, value.upper())
        picked = []
        group.valueChanged.connect(picked.append)
        group.chip("a").setChecked(True)
        group.chip("b").setChecked(True)
        self.assertEqual(group.values(), ["b"])
        self.assertEqual(picked, ["a", "b"])
        group.chip("b").setChecked(False)  # try to clear the only choice
        self.assertEqual(group.values(), ["b"])
        self.assertEqual(group.value(), "b")

    def test_multi_group_reports_all_selected_in_order(self):
        group = ChipGroup(exclusive=False)
        for value in ("x", "y", "z"):
            group.addChip(value, value)
        seen = []
        group.valuesChanged.connect(seen.append)
        group.chip("z").setChecked(True)
        group.chip("x").setChecked(True)
        self.assertEqual(group.values(), ["x", "z"])
        self.assertEqual(seen[-1], ["x", "z"])
        group.setValues(["y"])
        self.assertEqual(group.values(), ["y"])

    def test_clear_removes_chips(self):
        group = ChipGroup()
        group.addChip("a", "A")
        group.clear()
        self.assertEqual(group.values(), [])
        self.assertIsNone(group.chip("a"))

    def test_flow_layout_wraps_to_new_rows(self):
        group = ChipGroup(exclusive=False)
        for i in range(8):
            group.addChip(i, f"Option {i}")
        narrow = group.heightForWidth(220)
        wide = group.heightForWidth(2000)
        self.assertGreater(narrow, wide)
        group.resize(220, narrow)
        group.show()
        _pump()
        ys = {group.chip(i).y() for i in range(8)}
        self.assertGreater(len(ys), 1)
        group.close()

    def test_renders(self):
        chip = FilterChip("MP4", "most compatible")
        chip.setChecked(True)
        chip.resize(chip.sizeHint())
        self.assertFalse(chip.grab().isNull())


class SwitchTests(unittest.TestCase):
    def setUp(self):
        _reduced(True)

    def test_toggle_state_and_signal(self):
        switch = Switch()
        seen = []
        switch.toggled.connect(seen.append)
        QTest.mouseClick(switch, Qt.LeftButton)
        self.assertTrue(switch.isChecked())
        self.assertEqual(seen, [True])
        self.assertEqual(switch._pos.value, 1.0)
        QTest.keyClick(switch, Qt.Key_Space)
        self.assertFalse(switch.isChecked())

    def test_initial_checked(self):
        self.assertEqual(Switch(True)._pos.value, 1.0)
        self.assertTrue(Switch(True).isChecked())

    def test_size_and_render_both_states(self):
        for on in (True, False):
            switch = Switch(on)
            switch.resize(switch.sizeHint())
            self.assertEqual((switch.width(), switch.height()), (52, 32))
            self.assertFalse(switch.grab().isNull())

    def test_disabled_switch_ignores_clicks(self):
        switch = Switch()
        switch.setEnabled(False)
        QTest.mouseClick(switch, Qt.LeftButton)
        self.assertFalse(switch.isChecked())


class TextFieldTests(unittest.TestCase):
    def setUp(self):
        _reduced(True)

    def test_label_floats_with_text_and_focus(self):
        field = TextField("Folder")
        field.resize(300, field.sizeHint().height())
        field.show()
        self.assertFalse(field.floated())
        field.setText("abc")
        self.assertTrue(field.floated())
        field.setText("")
        self.assertFalse(field.floated())
        field.edit.setFocus()
        _pump()
        field.edit.clearFocus()
        field.close()

    def test_text_roundtrip_and_signal(self):
        field = TextField("Folder", text="hello")
        seen = []
        field.textChanged.connect(seen.append)
        field.setText("world")
        self.assertEqual(field.text(), "world")
        self.assertEqual(seen, ["world"])

    def test_error_and_helper_text_change_height(self):
        field = TextField("Link")
        base = field.sizeHint().height()
        field.set_helper("Helpful")
        self.assertGreater(field.sizeHint().height(), base)
        field.set_helper("")
        self.assertEqual(field.sizeHint().height(), base)
        field.set_error("Bad")
        self.assertEqual(field.error(), "Bad")
        self.assertGreater(field.sizeHint().height(), base)

    def test_return_pressed_is_forwarded(self):
        field = TextField("Q")
        seen = []
        field.returnPressed.connect(lambda: seen.append(1))
        field.edit.returnPressed.emit()
        self.assertEqual(seen, [1])

    def test_focus_proxy_and_accessible_name(self):
        field = TextField("Download folder")
        self.assertIs(field.focusProxy(), field.edit)
        self.assertEqual(field.edit.accessibleName(), "Download folder")

    def test_clearable_clear_button_empties_text(self):
        field = TextField("X", text="abc", clearable=True)
        field.resize(300, field.sizeHint().height())
        field.show()
        rect = field._clear_rect()
        QTest.mouseClick(field, Qt.LeftButton, Qt.NoModifier, QPoint(int(rect.center().x()), int(rect.center().y())))
        self.assertEqual(field.text(), "")
        field.close()

    def test_edit_keeps_clear_of_icon_and_clear_button(self):
        field = TextField("X", text="abc", icon="folder", clearable=True)
        field.resize(300, 56)
        field._place()
        geo = field.edit.geometry()
        self.assertGreaterEqual(geo.left(), 52)
        self.assertLessEqual(geo.right(), 300 - 40)

    def test_renders_error_state_in_both_themes(self):
        field = TextField("Link", text="x")
        field.set_error("Nope")
        field.resize(field.sizeHint())
        for name in ("light", "dark"):
            ui.toolkit.kit.set_theme(name)
            self.assertFalse(field.grab().isNull())
        ui.toolkit.kit.set_theme("light")


class WavyProgressTests(unittest.TestCase):
    def setUp(self):
        _reduced(True)

    def test_value_is_clamped(self):
        bar = WavyProgress()
        bar.setValue(150)
        self.assertEqual(bar.value(), 100.0)
        bar.setValue(-5)
        self.assertEqual(bar.value(), 0.0)

    def test_wave_flattens_at_100(self):
        bar = WavyProgress(40)
        bar.setValue(100)
        self.assertEqual(bar._amp.target, 0.0)
        bar.setValue(50)
        self.assertEqual(bar._amp.target, 1.0)

    def test_timer_runs_only_when_visible_animating_and_motion_on(self):
        _reduced(False)
        bar = WavyProgress(30)
        self.assertFalse(bar._timer.isActive())  # not visible yet
        bar.resize(200, 16)
        bar.show()
        self.assertTrue(bar._timer.isActive())
        bar.setValue(100)
        self.assertFalse(bar._timer.isActive())  # finished: no animation
        bar.setIndeterminate(True)
        self.assertTrue(bar._timer.isActive())
        bar.hide()
        self.assertFalse(bar._timer.isActive())
        bar.close()
        _reduced(True)

    def test_no_timer_with_reduced_motion(self):
        bar = WavyProgress(30)
        bar.show()
        self.assertFalse(bar._timer.isActive())
        bar.close()

    def test_all_states_render(self):
        for bar in (WavyProgress(0), WavyProgress(62), WavyProgress(100), WavyProgress(indeterminate=True)):
            bar.resize(220, 16)
            self.assertFalse(bar.grab().isNull())


class SkeletonAndCardTests(unittest.TestCase):
    def setUp(self):
        _reduced(True)

    def test_skeleton_size_and_render(self):
        sk = Skeleton(120, 18, 9)
        self.assertEqual((sk.width(), sk.height()), (120, 18))
        self.assertFalse(sk.grab().isNull())

    def test_skeleton_animates_only_while_visible_and_motion_on(self):
        _reduced(False)
        sk = Skeleton(100, 16)
        self.assertFalse(sk._timer.isActive())
        sk.show()
        self.assertTrue(sk._timer.isActive())
        sk.hide()
        self.assertFalse(sk._timer.isActive())
        sk.close()
        _reduced(True)

    def test_elevated_card_keeps_card_api_and_lifts_on_hover(self):
        card = ElevatedCard(interactive=True)
        self.assertTrue(card.property("card"))
        self.assertTrue(card.property("elevated"))
        self.assertIsNotNone(card.graphicsEffect())
        rest_blur = card.graphicsEffect().blurRadius()
        _app.sendEvent(card, QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
        self.assertGreater(card.graphicsEffect().blurRadius(), rest_blur)
        _app.sendEvent(card, QEvent(QEvent.Leave))
        self.assertEqual(card.graphicsEffect().blurRadius(), rest_blur)
        clicked = []
        card.clicked.connect(lambda: clicked.append(1))
        card.resize(100, 50)
        card.show()
        QTest.mouseClick(card, Qt.LeftButton)
        self.assertEqual(clicked, [1])
        card.close()

    def test_shadow_recolors_on_theme_change(self):
        card = ElevatedCard()
        before = card.graphicsEffect().color().alpha()
        ui.toolkit.kit.set_theme("dark")
        ui.toolkit.kit.set_theme("light")
        self.assertEqual(card.graphicsEffect().color().alpha(), before)


class ThemeIntegrationTests(unittest.TestCase):
    def test_new_palette_roles_exist_in_both_themes(self):
        from core.base import THEMES

        for name, palette in THEMES.items():
            for role in (
                "surface_container_lowest",
                "surface_container_low",
                "surface_container",
                "surface_container_high",
                "surface_container_highest",
                "outline",
                "outline_variant",
                "error",
                "inverse_surface",
                "shadow",
            ):
                self.assertIn(role, palette, f"{name}: {role}")

    def test_elevated_card_rule_in_stylesheet(self):
        self.assertIn('[elevated="true"]', ui.toolkit.kit.build_stylesheet("light"))


class TeardownRobustnessTests(unittest.TestCase):
    def test_overlay_filter_survives_missing_button(self):
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QPushButton

        from ui.toolkit.kit import StateLayerOverlay

        button = QPushButton("hello world")
        button.resize(200, 40)
        overlay = StateLayerOverlay(button)
        del overlay._button
        self.assertFalse(overlay.eventFilter(button, QEvent(QEvent.Enter)))

    def test_tween_tick_after_owner_gone(self):
        from PySide6.QtCore import QObject

        from ui.toolkit.kit import Tween

        owner = QObject()
        tween = Tween(owner, 0.0, lambda: None)
        tween._anim.valueChanged.emit(0.5)
        self.assertAlmostEqual(tween.value, 0.5)
        del tween, owner


class ShapeConsistencyTests(unittest.TestCase):
    """Compact density, the focus ring and the translucent window all produced uneven shapes."""

    def test_buttons_stay_tall_enough_for_pill_corners_in_compact_density(self):
        # Qt draws square corners when the radius is more than half the height.
        app = QApplication.instance()
        old = app.styleSheet()
        try:
            app.setStyleSheet(ui.toolkit.kit.apply_density(ui.toolkit.kit.build_stylesheet("dark"), "compact"))
            for kind in (QPushButton, QToolButton):
                button = kind()
                button.setText("Download again")
                button.ensurePolished()
                self.assertGreaterEqual(button.sizeHint().height(), 2 * core.base.QSS_PILL["button"])
        finally:
            app.setStyleSheet(old)

    def test_focus_ring_is_drawn_fully_inside_the_widget(self):
        from PySide6.QtGui import QColor

        seg = Segmented([("a", "Standard"), ("b", "Medium"), ("c", "High")], value="a")
        seg.show()
        seg.setFocus(Qt.TabFocusReason)
        QApplication.processEvents()
        image = seg.grab().toImage()
        accent = QColor(ui.toolkit.kit.pal()["accent"])
        mid = image.height() // 2
        ratio = image.devicePixelRatio()
        # The ring is two logical pixels wide: both of the outermost columns carry the accent colour.
        for x in (0, int(ratio), image.width() - 1, image.width() - int(ratio) - 1):
            got = QColor(image.pixel(x, mid))
            self.assertLess(
                abs(got.red() - accent.red()) + abs(got.green() - accent.green()) + abs(got.blue() - accent.blue()),
                90,
                x,
            )
        seg.close()

    def test_translucent_main_window_clears_what_it_painted_before(self):
        from ui import main as main_module

        self.assertIn(
            "CompositionMode_Source", __import__("inspect").getsource(main_module.DownloaderWindow.paintEvent)
        )


if __name__ == "__main__":
    unittest.main()
