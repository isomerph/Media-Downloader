"""P3 #47: presets set parallel downloads and speed limit together."""

import unittest

import _testkit  # noqa: F401
from core.downloads.bandwidth_profiles import profile_values, validate_table


class PresetTests(unittest.TestCase):
    def test_the_table_is_valid(self):
        self.assertEqual(validate_table(), [])
        self.assertEqual(profile_values("nope"), None)
        self.assertEqual(profile_values("Full speed"), (4, "Unlimited"))


if __name__ == "__main__":
    unittest.main()
