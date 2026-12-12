"""Dates shown on screen follow the person's locale; stored values keep their fixed formats."""

import unittest
from datetime import datetime

import _testkit  # noqa: F401
from core.formatting import format_date_localized, format_timestamp_localized


class TimestampTests(unittest.TestCase):
    def test_nothing_for_missing_or_broken_values(self):
        for value in (0, None, -5, "abc", float("inf"), 10**30):
            self.assertEqual(format_timestamp_localized(value), "", repr(value))

    def test_date_matches_the_dates_shown_from_stored_text(self):
        stamp = datetime(2026, 3, 9, 14, 5).timestamp()
        self.assertEqual(format_timestamp_localized(stamp), format_date_localized("2026-03-09"))

    def test_time_is_added_on_request(self):
        stamp = datetime(2026, 3, 9, 14, 5).timestamp()
        self.assertTrue(format_timestamp_localized(stamp, with_time=True).endswith(" 14:05"))
        self.assertFalse(format_timestamp_localized(stamp).endswith("14:05"))


if __name__ == "__main__":
    unittest.main()
