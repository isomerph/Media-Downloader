import unittest

import _testkit  # noqa: F401
from ui.toolkit.theme import apply_density, build_stylesheet


class NavDensityTests(unittest.TestCase):
    def _nav_block(self, qss):
        start = qss.index("#sidebar QListWidget#navList::item {")
        return qss[start : qss.index("}", start)]

    def test_nav_item_box_same_in_both_densities(self):
        qss = build_stylesheet("dark")
        self.assertEqual(self._nav_block(qss), self._nav_block(apply_density(qss, "compact")))

    def test_selected_nav_item_has_no_qss_background(self):
        qss = build_stylesheet("dark")
        i = qss.index("#sidebar QListWidget#navList::item:selected")
        self.assertIn("transparent", qss[i : qss.index("}", i)])


if __name__ == "__main__":
    unittest.main()
