"""Dialogs taller than the screen are shrunk and moved inside the usable area."""

import unittest

from PySide6.QtWidgets import QApplication, QDialog

import _testkit  # noqa: F401
from ui.toolkit.screen_fit import MARGIN, fit_to_screen

app = QApplication.instance() or QApplication([])


class ScreenFitTests(unittest.TestCase):
    def test_oversized_dialog_is_shrunk_and_moved_inside(self):
        dialog = QDialog()
        area = dialog.screen().availableGeometry()
        dialog.resize(area.width() + 400, area.height() + 400)
        dialog.move(area.right() - 50, area.bottom() - 50)
        dialog.show()
        self.assertTrue(fit_to_screen(dialog))
        frame = dialog.frameGeometry()
        self.assertLessEqual(frame.width(), area.width() - 2 * MARGIN + 1)
        self.assertLessEqual(frame.height(), area.height() - 2 * MARGIN + 1)
        self.assertTrue(area.contains(frame.topLeft()))
        self.assertTrue(area.contains(frame.bottomRight()))
        dialog.close()

    def test_a_dialog_that_fits_is_left_alone(self):
        dialog = QDialog()
        dialog.resize(300, 200)
        area = dialog.screen().availableGeometry()
        dialog.move(area.left() + 100, area.top() + 100)
        dialog.show()
        self.assertFalse(fit_to_screen(dialog))
        dialog.close()


if __name__ == "__main__":
    unittest.main()
