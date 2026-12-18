"""A missing colour-scheme module must surface as DynamicColorUnavailable (shown in the dialog), not crash silently."""

import sys
import unittest
from unittest import mock

import _testkit  # noqa: F401  (must be first)
from core.theme import dynamic_color as dc


class SchemeLoadFailure(unittest.TestCase):
    def test_missing_scheme_module_is_reported(self):
        with mock.patch.dict(sys.modules, {"materialyoucolor.scheme.scheme_tonal_spot": None}):
            with self.assertRaises(dc.DynamicColorUnavailable):
                dc._one("#2E7D32", True, "tonal_spot", 0.0)

    def test_green_seed_generates_green_accent(self):
        accent = dc._one("#2E7D32", True, "tonal_spot", 0.0)["accent"]
        r, g, b = (int(accent[i : i + 2], 16) for i in (1, 3, 5))
        self.assertGreater(g, r)


if __name__ == "__main__":
    unittest.main()
