"""
Part 3 tests: navigation rail, page transitions, dialog / sheet / menu bases.

Runs offscreen. Motion is forced on or off per test with MD_REDUCED_MOTION so
both the animated and the reduced-motion paths are covered.
"""

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtGui import QColor

from main_patch import main_patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _testkit

_testkit.install_quiet_qt_handler()  # quiet Qt messages; imports also put src/ and src/ui on sys.path

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QMenu, QMessageBox, QWidget

from ui.toolkit import kit as motion
from ui.toolkit import kit as surfaces
from ui.toolkit import kit as theme
from ui.toolkit import kit as ui_kit
from ui.toolkit import surfaces as surfaces_module
from ui.toolkit.kit import ButtonEffects, NavItemDelegate, NavRailDelegate, NavRailList

app = None
_window = None
_patchers = []


def _wait(ms: int) -> None:
    QTest.qWait(ms)


def _animated():
    os.environ["MD_REDUCED_MOTION"] = "0"
    motion.reset_cache()


def _reduced():
    os.environ["MD_REDUCED_MOTION"] = "1"
    motion.reset_cache()


def setUpModule():
    global app, _window, _patchers
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet("light"))
    ui_kit.set_theme("light")
    ButtonEffects.install(app)
    surfaces.install_menu_style(app)
    _reduced()
    from ui import main

    _patchers = [
        patch("ui.queue_view.lists_history.save_history", return_value=True),
        main_patch("load_settings", return_value={}),
        main_patch("save_settings", return_value=True),
        main_patch("backup_config", return_value=None),
        patch("core.downloads.state_store.save_queue_state", return_value=True),
        patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
    ]
    for p in _patchers:
        p.start()
    _window = main.DownloaderWindow()
    _window.resize(1180, 760)
    _window.show()
    app.processEvents()


def tearDownModule():
    global _window
    if _window is not None:
        _window._force_exit = True
        for name in ("_scan_timer", "_clipboard_timer", "_watch_folder_timer", "_theme_sync_timer", "_autosave_timer"):
            timer = getattr(_window, name, None)
            if timer is not None:
                timer.stop()
        qm = getattr(_window, "queue_manager", None)
        if qm is not None:
            for name in ("_schedule_timer", "_wake_timer", "_stall_timer"):
                timer = getattr(qm, name, None)
                if timer is not None:
                    timer.stop()
        _window.close()
        _window.deleteLater()
        _window = None
    for p in _patchers:
        p.stop()
    _reduced()


# ---------------------------------------------------------------------------
# Navigation rail
# ---------------------------------------------------------------------------


def _colour_distance(pixel, hex_value: str) -> int:
    """Largest per-channel gap between a painted pixel and a palette colour."""
    from PySide6.QtGui import QColor

    want = QColor(hex_value)
    return max(abs(pixel.red() - want.red()), abs(pixel.green() - want.green()), abs(pixel.blue() - want.blue()))


class NavRailTests(unittest.TestCase):
    def setUp(self):
        _reduced()
        ui_kit.set_theme("light")

    def test_main_window_uses_the_rail_and_fade_stack(self):
        self.assertIsInstance(_window.nav_list, NavRailList)
        self.assertIsInstance(_window._nav_delegate, NavRailDelegate)
        self.assertIsInstance(_window.pages, surfaces.FadeStack)
        self.assertEqual(_window.nav_list.count(), 7)
        _window._show_page("feeds")
        self.assertEqual(_window.topbar_context_label.text(), "Feeds")  # the top bar names the page
        _window._show_page("download")
        self.assertEqual(_window.topbar_context_label.text(), "Add")

    def test_old_nav_api_still_works(self):
        _window._show_page("history")
        self.assertEqual(_window.nav_list.currentRow(), _window._nav_rows["history"])
        self.assertEqual(_window.pages.currentIndex(), _window._nav_rows["history"])
        _window._show_page("download")
        self.assertEqual(_window.pages.currentIndex(), _window._nav_rows["download"])

    def test_every_row_has_an_icon_with_selected_variant(self):
        for row in range(_window.nav_list.count()):
            icon = _window.nav_list.item(row).icon()
            self.assertFalse(icon.isNull())
            normal = icon.pixmap(18, QIcon.Normal).toImage()
            selected = icon.pixmap(18, QIcon.Selected).toImage()
            self.assertNotEqual(normal, selected)

    def test_badge_api_unchanged(self):
        delegate = _window._nav_delegate
        queue_row = _window._nav_rows["queue"]
        delegate.set_badge(queue_row, 7)
        self.assertEqual(delegate.badge_count(queue_row), 7)
        delegate.set_badge(queue_row, 0)
        self.assertEqual(delegate.badge_count(queue_row), 0)

    def test_pill_jumps_when_motion_is_reduced(self):
        rail = _window.nav_list
        rail.setCurrentRow(3)
        self.assertEqual(rail.pill_position, 3.0)
        rail.setCurrentRow(0)
        self.assertEqual(rail.pill_position, 0.0)

    def test_pill_animates_when_motion_is_on(self):
        _animated()
        rail = _window.nav_list
        rail.setCurrentRow(0)
        _wait(600)
        rail.setCurrentRow(4)
        mid = rail.pill_position
        for _ in range(40):  # a slow machine may start the spring late; sample until it moves
            _wait(10)
            mid = rail.pill_position
            if mid > 0.0:
                break
        self.assertTrue(0.0 < mid < 4.5, mid)
        self.assertNotEqual(mid, 4.0)
        _wait(900)
        self.assertAlmostEqual(rail.pill_position, 4.0, places=2)
        rail.setCurrentRow(0)
        _wait(900)

    def test_pill_rect_follows_the_current_row(self):
        rail = _window.nav_list
        rail.setCurrentRow(2)
        rect = rail._pill_rect()
        row_rect = rail.visualRect(rail.model().index(2, 0))
        self.assertAlmostEqual(rect.center().y(), row_rect.center().y(), delta=1.0)
        self.assertGreater(rect.height(), 20)

    def test_rail_paints_the_pill_in_the_container_colour(self):
        _window._show_page("tools")
        app.processEvents()
        rail = _window.nav_list
        image = rail.grab().toImage()
        row = rail.visualRect(rail.model().index(_window._nav_rows["tools"], 0))
        probe = image.pixelColor(row.right() - 40, row.center().y())
        want = QColor(ui_kit.palette()["container"])  # the glass pill is a gradient, so allow a few shades of drift
        self.assertLessEqual(
            max(abs(probe.red() - want.red()), abs(probe.green() - want.green()), abs(probe.blue() - want.blue())), 24
        )
        other = rail.visualRect(rail.model().index(_window._nav_rows["download"], 0))
        idle = image.pixelColor(other.right() - 40, other.center().y())
        self.assertNotEqual(idle.name().upper(), ui_kit.palette()["container"].upper())
        _window._show_page("download")

    def test_dark_theme_pill_uses_the_dark_container(self):
        app.setStyleSheet(theme.build_stylesheet("dark"))
        ui_kit.set_theme("dark")
        try:
            _window._show_page("settings")
            app.processEvents()
            rail = _window.nav_list
            image = rail.grab().toImage()
            row = rail.visualRect(rail.model().index(_window._nav_rows["settings"], 0))
            probe = image.pixelColor(row.right() - 40, row.center().y())
            self.assertEqual(probe.name().upper(), ui_kit.palette()["container"].upper())
        finally:
            app.setStyleSheet(theme.build_stylesheet("light"))
            ui_kit.set_theme("light")
            _window._show_page("download")

    def test_delegate_works_on_a_plain_list_widget(self):
        from PySide6.QtWidgets import QListWidget, QListWidgetItem

        plain = QListWidget()
        plain.setItemDelegate(NavRailDelegate(plain))
        plain.addItem(QListWidgetItem("One"))
        plain.addItem(QListWidgetItem("Two"))
        plain.setCurrentRow(1)
        plain.resize(180, 120)
        plain.show()
        self.assertFalse(plain.grab().isNull())
        plain.close()

    def test_old_delegate_still_paints_a_badge(self):
        from PySide6.QtWidgets import QListWidget, QListWidgetItem

        plain = QListWidget()
        delegate = NavItemDelegate(plain)
        plain.setItemDelegate(delegate)
        plain.addItem(QListWidgetItem("Queue"))
        delegate.set_badge(0, 120)
        plain.resize(180, 60)
        plain.show()
        self.assertFalse(plain.grab().isNull())
        self.assertEqual(delegate.badge_count(0), 120)
        plain.close()

    def test_row_height_is_at_least_44(self):
        rail = _window.nav_list
        self.assertGreaterEqual(rail.sizeHintForRow(0), 44)


# ---------------------------------------------------------------------------
# Page transitions
# ---------------------------------------------------------------------------


class FadeStackTests(unittest.TestCase):
    def _stack(self):
        stack = surfaces.FadeStack()
        for text in ("one", "two", "three"):
            stack.addWidget(QLabel(text))
        stack.resize(300, 200)
        stack.show()
        app.processEvents()
        return stack

    def test_reduced_motion_switches_without_a_veil(self):
        _reduced()
        stack = self._stack()
        stack.setCurrentIndex(2)
        self.assertEqual(stack.currentIndex(), 2)
        self.assertFalse(stack.transitioning)
        stack.close()

    def test_animated_switch_shows_a_veil_then_removes_it(self):
        _animated()
        stack = self._stack()
        stack.setCurrentIndex(1)
        self.assertEqual(stack.currentIndex(), 1)
        self.assertTrue(stack.transitioning)
        _wait(450)
        self.assertFalse(stack.transitioning)
        self.assertEqual(stack.findChildren(surfaces._Veil), [])
        stack.close()
        _reduced()

    def test_veil_never_blocks_the_mouse(self):
        _animated()
        stack = self._stack()
        stack.setCurrentIndex(1)
        veil = stack._veil
        self.assertTrue(veil.testAttribute(Qt.WA_TransparentForMouseEvents))
        _wait(450)
        stack.close()
        _reduced()

    def test_switching_again_mid_transition_is_safe(self):
        _animated()
        stack = self._stack()
        for index in (1, 2, 0, 2, 1):
            stack.setCurrentIndex(index)
            _wait(30)
        self.assertEqual(stack.currentIndex(), 1)
        _wait(450)
        self.assertFalse(stack.transitioning)
        self.assertEqual(len(stack.findChildren(surfaces._Veil)), 0)
        stack.close()
        _reduced()

    def test_same_index_is_a_no_op(self):
        _animated()
        stack = self._stack()
        stack.setCurrentIndex(0)
        self.assertFalse(stack.transitioning)
        stack.close()
        _reduced()

    def test_set_current_widget_goes_through_the_fade(self):
        _animated()
        stack = self._stack()
        stack.setCurrentWidget(stack.widget(2))
        self.assertEqual(stack.currentIndex(), 2)
        self.assertTrue(stack.transitioning)
        _wait(450)
        stack.close()
        _reduced()

    def test_hidden_stack_switches_instantly(self):
        _animated()
        stack = surfaces.FadeStack()
        stack.addWidget(QLabel("a"))
        stack.addWidget(QLabel("b"))
        stack.setCurrentIndex(1)
        self.assertEqual(stack.currentIndex(), 1)
        self.assertFalse(stack.transitioning)
        _reduced()

    def test_real_window_page_change_runs_the_fade_and_lands_correctly(self):
        _animated()
        _window._show_page("settings")
        self.assertEqual(_window.pages.currentIndex(), _window._nav_rows["settings"])
        _wait(450)
        self.assertFalse(_window.pages.transitioning)
        _window._show_page("download")
        _wait(450)
        _reduced()


# ---------------------------------------------------------------------------
# Dialog base
# ---------------------------------------------------------------------------


class ExpressiveDialogTests(unittest.TestCase):
    def setUp(self):
        _reduced()

    def test_frameless_translucent_and_titled(self):
        dialog = surfaces.ExpressiveDialog(None, "Rename file", width=400)
        self.assertTrue(dialog.windowFlags() & Qt.FramelessWindowHint)
        self.assertTrue(dialog.testAttribute(Qt.WA_TranslucentBackground))
        self.assertEqual(dialog.windowTitle(), "Rename file")
        self.assertEqual(dialog.title_label.text(), "Rename file")
        self.assertGreaterEqual(dialog.minimumWidth(), 400)

    def test_body_and_footer_hold_content(self):
        dialog = surfaces.ExpressiveDialog(None, "T")
        dialog.set_message("Are you sure?")
        ok = dialog.add_button("Delete", "danger", role="accept", default=True)
        cancel = dialog.add_button("Cancel", role="reject")
        self.assertTrue(ok.isDefault())
        self.assertEqual(ok.property("variant"), "danger")
        self.assertEqual(cancel.property("variant"), "text")
        self.assertEqual(dialog.footer_layout.count(), 3)  # stretch + two buttons

    def test_buttons_accept_and_reject(self):
        dialog = surfaces.ExpressiveDialog(None, "T")
        ok = dialog.add_button("OK", "accent", role="accept")
        dialog.show()
        ok.click()
        app.processEvents()
        self.assertEqual(dialog.result(), QDialog.Accepted)
        again = surfaces.ExpressiveDialog(None, "T")
        no = again.add_button("No", role="reject")
        again.show()
        no.click()
        app.processEvents()
        self.assertEqual(again.result(), QDialog.Rejected)

    def test_close_button_rejects(self):
        dialog = surfaces.ExpressiveDialog(None, "T")
        dialog.show()
        dialog.close_button.click()
        app.processEvents()
        self.assertEqual(dialog.result(), QDialog.Rejected)

    def test_not_closable_has_no_close_button(self):
        dialog = surfaces.ExpressiveDialog(None, "T", closable=False)
        self.assertIsNone(dialog.close_button)

    def test_escape_rejects(self):
        dialog = surfaces.ExpressiveDialog(None, "T")
        dialog.show()
        QTest.keyClick(dialog, Qt.Key_Escape)
        app.processEvents()
        self.assertEqual(dialog.result(), QDialog.Rejected)

    def test_on_click_callback_runs(self):
        dialog = surfaces.ExpressiveDialog(None, "T")
        hits = []
        button = dialog.add_button("Go", on_click=lambda: hits.append(1))
        button.click()
        self.assertEqual(hits, [1])

    def test_icon_header(self):
        dialog = surfaces.ExpressiveDialog(None, "T", icon="info")
        self.assertFalse(dialog._icon_label.isHidden())
        self.assertFalse(dialog._icon_label.pixmap().isNull())

    def test_surface_paints_in_both_themes(self):
        for name in ("light", "dark"):
            ui_kit.set_theme(name)
            dialog = surfaces.ExpressiveDialog(None, "Theme check")
            dialog.set_message("hello")
            dialog.add_button("OK", "accent", role="accept")
            dialog.show()
            app.processEvents()
            image = dialog.surface.grab().toImage()
            centre = image.pixelColor(image.width() // 2, image.height() // 2)
            self.assertLessEqual(
                _colour_distance(centre, ui_kit.palette()["surface_container_high"]), 24
            )  # glass gradient
            dialog.close()
        ui_kit.set_theme("light")

    def test_fade_in_and_out_when_motion_is_on(self):
        _animated()
        dialog = surfaces.ExpressiveDialog(None, "T")
        dialog.add_button("OK", role="accept")
        dialog.show()
        _wait(20)
        self.assertLess(dialog.windowOpacity(), 1.0)
        _wait(500)
        self.assertEqual(dialog.windowOpacity(), 1.0)
        dialog.accept()
        _wait(30)
        self.assertTrue(dialog.isVisible())
        _wait(250)
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QDialog.Accepted)
        _reduced()

    def test_double_accept_during_fade_out_is_safe(self):
        _animated()
        dialog = surfaces.ExpressiveDialog(None, "T")
        dialog.show()
        _wait(500)
        dialog.accept()
        dialog.accept()
        dialog.reject()
        _wait(300)
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QDialog.Accepted)
        _reduced()

    def test_confirm_returns_the_answer(self):
        from PySide6.QtCore import QTimer

        def press(role_text):
            for widget in app.topLevelWidgets():
                if isinstance(widget, surfaces.ExpressiveDialog) and widget.isVisible():
                    for button in widget.footer.findChildren(type(widget.close_button).__mro__[1]):
                        pass
                    from PySide6.QtWidgets import QPushButton

                    for button in widget.footer.findChildren(QPushButton):
                        if button.text() == role_text:
                            button.click()
                            return

        QTimer.singleShot(50, lambda: press("Delete"))
        self.assertTrue(surfaces.ExpressiveDialog.confirm(None, "Delete?", "Gone for good.", "Delete", "Keep", True))
        QTimer.singleShot(50, lambda: press("Keep"))
        self.assertFalse(surfaces.ExpressiveDialog.confirm(None, "Delete?", "Gone for good.", "Delete", "Keep", True))

    def test_centres_over_its_parent(self):
        dialog = surfaces.ExpressiveDialog(_window, "T")
        dialog.show()
        app.processEvents()
        parent_centre = _window.frameGeometry().center()
        self.assertAlmostEqual(dialog.frameGeometry().center().x(), parent_centre.x(), delta=3)
        self.assertAlmostEqual(dialog.frameGeometry().center().y(), parent_centre.y(), delta=3)
        dialog.close()


# ---------------------------------------------------------------------------
# Bottom sheet
# ---------------------------------------------------------------------------


class BottomSheetTests(unittest.TestCase):
    def setUp(self):
        _reduced()
        self.host = QWidget()
        self.host.resize(800, 600)
        self.host.show()
        app.processEvents()

    def tearDown(self):
        self.host.close()

    def test_open_places_the_panel_at_the_bottom(self):
        sheet = surfaces.BottomSheet(self.host, "Options", max_width=500)
        sheet.body_layout.addWidget(QLabel("content"))
        sheet.open()
        app.processEvents()
        self.assertTrue(sheet.is_open)
        panel = sheet.panel.geometry()
        self.assertEqual(panel.bottom() + 1, self.host.height())
        self.assertEqual(panel.width(), 500)
        self.assertEqual(panel.left(), (800 - 500) // 2)

    def test_close_hides_and_signals(self):
        sheet = surfaces.BottomSheet(self.host, "Options")
        closed = []
        sheet.closed.connect(lambda: closed.append(1))
        sheet.open()
        sheet.close_sheet()
        app.processEvents()
        self.assertFalse(sheet.isVisible())
        self.assertEqual(closed, [1])

    def test_escape_closes(self):
        sheet = surfaces.BottomSheet(self.host, "Options")
        sheet.open()
        QTest.keyClick(sheet, Qt.Key_Escape)
        app.processEvents()
        self.assertFalse(sheet.isVisible())

    def test_click_on_scrim_closes_but_click_on_panel_does_not(self):
        sheet = surfaces.BottomSheet(self.host, "Options")
        sheet.open()
        app.processEvents()
        QTest.mouseClick(sheet, Qt.LeftButton, Qt.NoModifier, sheet.panel.geometry().center())
        app.processEvents()
        self.assertTrue(sheet.isVisible())
        QTest.mouseClick(
            sheet,
            Qt.LeftButton,
            Qt.NoModifier,
            sheet.rect().topLeft()
            + sheet.rect().center() * 0
            + __import__("PySide6.QtCore", fromlist=["QPoint"]).QPoint(10, 10),
        )
        app.processEvents()
        self.assertFalse(sheet.isVisible())

    def test_not_dismissable_ignores_escape_and_scrim(self):
        sheet = surfaces.BottomSheet(self.host, "Options", dismissable=False)
        sheet.open()
        QTest.keyClick(sheet, Qt.Key_Escape)
        app.processEvents()
        self.assertTrue(sheet.isVisible())

    def test_follows_host_resize(self):
        sheet = surfaces.BottomSheet(self.host, "Options", max_width=900)
        sheet.open()
        app.processEvents()
        self.host.resize(500, 500)
        app.processEvents()
        self.assertEqual(sheet.geometry(), self.host.rect())
        self.assertEqual(sheet.panel.geometry().bottom() + 1, 500)
        self.assertLessEqual(sheet.panel.width(), 500 - 24)

    def test_slide_animation_runs_when_motion_is_on(self):
        _animated()
        sheet = surfaces.BottomSheet(self.host, "Options")
        sheet.open()
        top_mid = sheet.panel.geometry().top()
        for _ in range(40):  # a slow machine may start the slide late; sample until it moves
            _wait(10)
            top_mid = sheet.panel.geometry().top()
            if top_mid > 0:
                break
        _wait(600)
        top_end = sheet.panel.geometry().top()
        self.assertGreater(top_mid, top_end)
        sheet.close_sheet()
        _wait(500)
        self.assertFalse(sheet.isVisible())
        _reduced()

    def test_reopen_after_close(self):
        sheet = surfaces.BottomSheet(self.host, "Options")
        for _ in range(3):
            sheet.open()
            app.processEvents()
            self.assertTrue(sheet.is_open)
            sheet.close_sheet()
            app.processEvents()
            self.assertFalse(sheet.isVisible())

    def test_paints_scrim_and_panel(self):
        sheet = surfaces.BottomSheet(self.host, "Options")
        sheet.open()
        app.processEvents()
        image = self.host.grab().toImage()
        scrim = image.pixelColor(10, 10)
        plain = QWidget()
        plain.resize(800, 600)
        self.assertLess(scrim.lightness(), 250)
        panel_pixel = image.pixelColor(400, 590)
        self.assertLessEqual(
            _colour_distance(panel_pixel, ui_kit.palette()["surface_container_low"]), 24
        )  # glass gradient


# ---------------------------------------------------------------------------
# Menus
# ---------------------------------------------------------------------------


class MenuStyleTests(unittest.TestCase):
    def test_new_menus_become_frameless_and_translucent(self):
        menu = QMenu()
        menu.addAction("One")
        menu.ensurePolished()
        self.assertTrue(menu.windowFlags() & Qt.FramelessWindowHint)
        self.assertTrue(menu.testAttribute(Qt.WA_TranslucentBackground))

    def test_menu_bar_menus_are_styled(self):
        menus = _window.menuBar().findChildren(QMenu)
        self.assertTrue(menus)
        for menu in menus:
            menu.ensurePolished()
            self.assertTrue(menu.testAttribute(Qt.WA_TranslucentBackground), menu.title())

    def test_install_is_idempotent(self):
        surfaces.install_menu_style(app)
        surfaces.install_menu_style(app)
        first = surfaces_module._menu_styler
        surfaces.install_menu_style(app)
        self.assertIs(first, surfaces_module._menu_styler)
        self.assertIsNotNone(first)

    def test_stylesheet_rounds_menus(self):
        self.assertIn("border-radius", theme.build_stylesheet("light").split("QMenu {")[1].split("}")[0])

    def test_menu_with_actions_still_triggers(self):
        menu = QMenu()
        hits = []
        menu.addAction("Go", lambda: hits.append(1))
        menu.actions()[0].trigger()
        self.assertEqual(hits, [1])


# ---------------------------------------------------------------------------
# Reduced motion applies everywhere
# ---------------------------------------------------------------------------


class ReducedMotionTests(unittest.TestCase):
    def test_nothing_animates_when_reduced(self):
        _reduced()
        stack = surfaces.FadeStack()
        stack.addWidget(QLabel("a"))
        stack.addWidget(QLabel("b"))
        stack.resize(200, 100)
        stack.show()
        stack.setCurrentIndex(1)
        self.assertFalse(stack.transitioning)
        stack.close()
        host = QWidget()
        host.resize(400, 300)
        host.show()
        sheet = surfaces.BottomSheet(host, "x")
        sheet.open()
        self.assertEqual(sheet._progress, 1.0)
        sheet.close_sheet()
        self.assertFalse(sheet.isVisible())
        host.close()


class FirstRunWizardTests(unittest.TestCase):
    def test_setup_check_rows(self):
        import tempfile

        from ui.dialogs.dialogs import setup_check_lines

        rows = setup_check_lines(tempfile.gettempdir(), "/usr/bin/ffmpeg")
        self.assertEqual([r[0] for r in rows], ["ok", "ok"])
        rows = setup_check_lines(os.path.join(tempfile.gettempdir(), "new", "sub"), None)
        self.assertEqual(rows[0][0], "ok")  # not created yet, but its parent is writable
        self.assertEqual(rows[1][0], "warn")
        self.assertEqual(setup_check_lines("", "x")[0][0], "warn")

    def test_wizard_has_tour_page_with_check(self):
        from ui.dialogs.dialogs import FirstRunWizard

        w = FirstRunWizard()
        self.addCleanup(w.deleteLater)
        self.assertEqual(w.pages.count(), w.TOTAL_STEPS)
        w.accept_check.setChecked(True)
        for _ in range(w.TOTAL_STEPS - 1):
            w._go_next()
        self.assertEqual(w.next_btn.text(), "Finish")
        self.assertIn("FFmpeg", w.setup_check_label.text())
        self.assertIn("folder", w.result_settings())


if __name__ == "__main__":
    unittest.main()
