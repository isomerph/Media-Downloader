"""The hover tint on a button follows its rounded shape; the corners stay clear (no rectangular halo)."""

import unittest

from PySide6.QtWidgets import QApplication, QPushButton

import _testkit  # noqa: F401  (must be first)
from ui.toolkit.kit_base import StateLayerOverlay

app = QApplication.instance() or QApplication([])


class Shape(unittest.TestCase):
    def test_corners_are_transparent_while_hovered(self):
        button = QPushButton("Manage")
        button.setProperty("variant", "text")
        button.resize(120, 40)
        overlay = StateLayerOverlay(button)
        overlay._hover.jump(1.0)
        overlay.resize(120, 40)
        image = overlay.grab().toImage()
        self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
        self.assertEqual(image.pixelColor(119, 39).alpha(), 0)
        self.assertGreater(image.pixelColor(60, 20).alpha(), 0)


if __name__ == "__main__":
    unittest.main()
