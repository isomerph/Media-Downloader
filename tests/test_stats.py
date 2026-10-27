"""Tests for stats_analytics aggregation and the StatisticsDashboard."""

import os
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _qt_test_setup  # noqa: F401 - silence cosmetic Qt font warning

from PySide6.QtWidgets import QApplication

import ui_kit
from stats_analytics import (
    auto_series, by_format, by_website, by_website_bytes, daily_series,
    entries_in_range, format_bytes_short, format_duration_short,
    format_speed_short, kpis, monthly_series, nice_ceiling, parse_time,
    weekly_series, website_stats,
)


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])


def _iso(days_ago: int, hour: int = 12) -> str:
    """Build an ISO timestamp N days ago, at hour:00 local time."""
    d = datetime.now() - timedelta(days=days_ago)
    return d.replace(hour=hour, minute=0, second=0, microsecond=0).isoformat()


def _entry(days_ago=0, success=True, size=1_000_000, website="YouTube",
           fmt="mp4", duration=10.0) -> dict:
    return {
        "time": _iso(days_ago), "success": success, "size": size,
        "website": website, "format": fmt, "duration": duration,
    }


class TimeParseTests(unittest.TestCase):
    def test_parses_iso(self):
        self.assertIsNotNone(parse_time({"time": "2025-01-15T12:00:00"}))

    def test_returns_none_on_missing(self):
        self.assertIsNone(parse_time({}))
        self.assertIsNone(parse_time({"time": None}))

    def test_returns_none_on_garbage(self):
        self.assertIsNone(parse_time({"time": "not a date"}))


class EntriesInRangeTests(unittest.TestCase):
    def test_filters_to_window(self):
        entries = [_entry(days_ago=1), _entry(days_ago=10), _entry(days_ago=100)]
        windowed = entries_in_range(entries, days=30)
        self.assertEqual(len(windowed), 2)

    def test_all_time_passes_everything(self):
        entries = [_entry(days_ago=1), _entry(days_ago=365)]
        self.assertEqual(len(entries_in_range(entries, days=None)), 2)

    def test_ignores_unparseable_times(self):
        entries = [_entry(days_ago=1), {"time": "garbage", "success": True}]
        self.assertEqual(len(entries_in_range(entries, days=30)), 1)


class KpiTests(unittest.TestCase):
    def test_empty_returns_zeros(self):
        k = kpis([])
        self.assertEqual(k["total"], 0)
        self.assertEqual(k["success_rate"], 0.0)
        self.assertEqual(k["avg_speed"], 0.0)

    def test_basic_aggregation(self):
        entries = [
            _entry(success=True, size=1_000_000, duration=10.0),
            _entry(success=True, size=2_000_000, duration=20.0),
            _entry(success=False, size=0, duration=0.0),
        ]
        k = kpis(entries)
        self.assertEqual(k["total"], 3)
        self.assertEqual(k["successful"], 2)
        self.assertEqual(k["failed"], 1)
        self.assertEqual(k["total_bytes"], 3_000_000)
        self.assertEqual(k["total_time"], 30.0)
        self.assertAlmostEqual(k["success_rate"], 66.666, places=2)
        self.assertAlmostEqual(k["avg_speed"], 100_000.0)
        self.assertAlmostEqual(k["avg_size"], 1_500_000.0)
        self.assertAlmostEqual(k["avg_duration"], 15.0)


class TimeSeriesTests(unittest.TestCase):
    def test_daily_series_has_correct_bucket_count(self):
        series = daily_series([], days=7)
        self.assertEqual(len(series), 7)

    def test_daily_series_buckets_by_date(self):
        entries = [_entry(days_ago=0), _entry(days_ago=0), _entry(days_ago=2)]
        series = dict(daily_series(entries, days=5))
        today = datetime.now().date().isoformat()
        two_days_ago = (datetime.now().date() - timedelta(days=2)).isoformat()
        self.assertEqual(series[today]["count"], 2)
        self.assertEqual(series[today]["success"], 2)
        self.assertEqual(series[two_days_ago]["count"], 1)

    def test_daily_series_tracks_bytes_and_failures(self):
        entries = [
            _entry(days_ago=0, success=True, size=5_000_000),
            _entry(days_ago=0, success=False, size=0),
        ]
        series = dict(daily_series(entries, days=1))
        key = datetime.now().date().isoformat()
        self.assertEqual(series[key]["success"], 1)
        self.assertEqual(series[key]["failed"], 1)
        self.assertEqual(series[key]["bytes"], 5_000_000)

    def test_weekly_series_starting_monday(self):
        series = weekly_series([], weeks=4)
        for key, _ in series:
            # Every bucket key must be a Monday.
            d = datetime.fromisoformat(key).date()
            self.assertEqual(d.weekday(), 0)

    def test_monthly_series_length(self):
        series = monthly_series([], months=12)
        self.assertEqual(len(series), 12)

    def test_monthly_series_key_format(self):
        series = monthly_series([], months=3)
        for key, _ in series:
            self.assertEqual(len(key), 7)
            self.assertEqual(key[4], "-")

    def test_auto_series_picks_granularity_by_range(self):
        self.assertEqual(auto_series([], days=7)[0], "day")
        self.assertEqual(auto_series([], days=30)[0], "day")
        self.assertEqual(auto_series([], days=90)[0], "week")
        self.assertEqual(auto_series([], days=None)[0], "month")


class BreakdownTests(unittest.TestCase):
    def test_by_website_sorts_by_count(self):
        entries = [
            _entry(website="YouTube"), _entry(website="YouTube"),
            _entry(website="Vimeo"), _entry(website="Bitchute"),
            _entry(website="Bitchute"), _entry(website="Bitchute"),
        ]
        ordered = by_website(entries)
        self.assertEqual(ordered[0], ("Bitchute", 3))
        self.assertEqual(ordered[1], ("YouTube", 2))
        self.assertEqual(ordered[2], ("Vimeo", 1))

    def test_by_website_limit(self):
        entries = [_entry(website=f"site{i}") for i in range(20)]
        self.assertEqual(len(by_website(entries, limit=5)), 5)

    def test_by_format_only_counts_successful(self):
        entries = [
            _entry(success=True, fmt="mp4"), _entry(success=True, fmt="mp4"),
            _entry(success=False, fmt="mp4"), _entry(success=True, fmt="webm"),
        ]
        ordered = dict(by_format(entries))
        self.assertEqual(ordered["mp4"], 2)
        self.assertEqual(ordered["webm"], 1)

    def test_by_website_bytes_only_counts_successful(self):
        entries = [
            _entry(success=True, size=1_000_000, website="A"),
            _entry(success=False, size=999_999_999, website="A"),
            _entry(success=True, size=2_000_000, website="B"),
        ]
        ordered = dict(by_website_bytes(entries))
        self.assertEqual(ordered["A"], 1_000_000)
        self.assertEqual(ordered["B"], 2_000_000)

    def test_website_stats_averages(self):
        entries = [
            _entry(website="A", size=1_000_000, duration=10.0),
            _entry(website="A", size=3_000_000, duration=20.0),
            _entry(website="B", size=5_000_000, duration=10.0),
        ]
        rows = website_stats(entries)
        a = next(r for r in rows if r["website"] == "A")
        self.assertEqual(a["count"], 2)
        self.assertEqual(a["bytes"], 4_000_000)
        self.assertAlmostEqual(a["avg_size"], 2_000_000.0)
        self.assertAlmostEqual(a["avg_duration"], 15.0)
        self.assertAlmostEqual(a["avg_speed"], 4_000_000 / 30.0)


class FormattingTests(unittest.TestCase):
    def test_format_bytes_short(self):
        # The formatter uses 1024-based (binary) units to match
        # utils.format_size and the rest of the app. 2_000_000 bytes
        # is therefore "1.9 MB", not "2.0 MB".
        self.assertEqual(format_bytes_short(0), "0 B")
        self.assertEqual(format_bytes_short(500), "500 B")
        self.assertEqual(format_bytes_short(1_500), "1.5 KB")
        self.assertEqual(format_bytes_short(2_000_000), "1.9 MB")
        self.assertEqual(format_bytes_short(3_500_000_000), "3.3 GB")

    def test_format_speed_short(self):
        self.assertEqual(format_speed_short(0), "-")
        self.assertTrue(format_speed_short(1_000_000).endswith("/s"))

    def test_format_duration_short(self):
        self.assertEqual(format_duration_short(0), "-")
        self.assertEqual(format_duration_short(45), "45s")
        self.assertEqual(format_duration_short(125), "2m 5s")
        self.assertEqual(format_duration_short(3700), "1h 1m")

    def test_nice_ceiling(self):
        self.assertEqual(nice_ceiling(0), 1)
        self.assertEqual(nice_ceiling(1), 1)
        self.assertEqual(nice_ceiling(1.5), 2)
        self.assertEqual(nice_ceiling(7), 10)
        self.assertEqual(nice_ceiling(23), 50)
        self.assertEqual(nice_ceiling(101), 200)
        self.assertEqual(nice_ceiling(950), 1000)


class StatisticsDashboardTests(unittest.TestCase):
    def setUp(self):
        ui_kit.set_theme("light")

    def _make_dashboard(self, entries):
        from stats_dashboard import StatisticsDashboard
        stats = {"history": entries}
        with patch("stats_dashboard.load_stats", return_value=stats):
            dlg = StatisticsDashboard()
        return dlg

    def test_empty_history_renders_without_crashing(self):
        dlg = self._make_dashboard([])
        self.assertIn("0", dlg._kpi_total.value_label.text())
        dlg.close()
        dlg.deleteLater()

    def test_kpis_populated_from_history(self):
        entries = [_entry(success=True) for _ in range(5)]
        entries += [_entry(success=False) for _ in range(2)]
        dlg = self._make_dashboard(entries)
        self.assertIn("7", dlg._kpi_total.value_label.text())
        dlg.close()
        dlg.deleteLater()

    def test_range_change_recomputes(self):
        entries = [_entry(days_ago=1), _entry(days_ago=100)]
        # Keep load_stats patched for the whole test - _make_dashboard
        # only patches during __init__, so the second refresh() (fired
        # by _on_range_changed) would otherwise read the real stats
        # file and show 0.
        from stats_dashboard import StatisticsDashboard
        with patch("stats_dashboard.load_stats", return_value={"history": entries}):
            dlg = StatisticsDashboard()
            try:
                # Default range is 30 days -> only the recent entry counts.
                self.assertIn("1", dlg._kpi_total.value_label.text())
                dlg._range_buttons[3].setChecked(True)   # "All time"
                dlg._on_range_changed(None)
                self.assertIn("2", dlg._kpi_total.value_label.text())
            finally:
                dlg.close()
                dlg.deleteLater()

# =========================================================================
# PART 2: colour-blind-safe legend on StackedBarChart
# =========================================================================

class StackedBarChartLegendTests(unittest.TestCase):
    def test_legend_items_have_glyphs_and_roles(self):
        from stats_charts import StackedBarChart
        items = StackedBarChart._legend_items()
        self.assertEqual(len(items), 2)
        success_text, success_role = items[0]
        failed_text, failed_role = items[1]
        self.assertIn("Success", success_text)
        self.assertEqual(success_role, "success")
        self.assertIn("Failed", failed_text)
        self.assertEqual(failed_role, "danger")
        # Distinct glyphs so red/green isn't the only differentiator.
        self.assertTrue(any(c in success_text for c in "\u2713\u2714"))
        self.assertTrue(any(c in failed_text for c in "\u2717\u2718"))

    def test_paint_with_legend_does_not_raise(self):
        from stats_charts import StackedBarChart
        from PySide6.QtGui import QImage, QPainter
        import ui_kit
        ui_kit.set_theme("light")
        chart = StackedBarChart()
        chart.resize(400, 200)
        chart.set_data([("2025-01-01", {"success": 3, "failed": 1})])
        image = QImage(400, 200, QImage.Format_ARGB32)
        image.fill(0)
        painter = QPainter(image)
        chart._paint_chart(painter, ui_kit.palette())
        painter.end()
        # The top-right corner must have visible content (the legend).
        # Sample a wide band so small-font rendering differences between
        # Qt versions don't fail the test.
        found = any(
            image.pixelColor(x, y).alpha() > 0
            for x in range(250, 400, 4)
            for y in range(4, 14)
        )
        self.assertTrue(found, "legend not drawn in top-right of chart")

# =========================================================================
# B4: locale-aware number and date formatting
# =========================================================================

class LocaleFormattingTests(unittest.TestCase):
    def test_count_localized_falls_back_when_qlocale_missing(self):
        from unittest.mock import patch
        import utils
        with patch("utils._qlocale", return_value=None):
            self.assertEqual(utils.format_count_localized(1234), "1,234")
            self.assertEqual(utils.format_count_localized(None), "Unknown")
            self.assertEqual(utils.format_count_localized("nope"), "nope")

    def test_count_localized_uses_qlocale_when_present(self):
        from unittest.mock import MagicMock, patch
        import utils
        fake_loc = MagicMock()
        fake_loc.toString.return_value = "1.234"
        with patch("utils._qlocale", return_value=fake_loc):
            self.assertEqual(utils.format_count_localized(1234), "1.234")
        fake_loc.toString.assert_called_with(1234)

    def test_date_localized_parses_history_format(self):
        from unittest.mock import patch
        import utils
        with patch("utils._qlocale", return_value=None):
            self.assertEqual(
                utils.format_date_localized("2025-01-15 14:30"),
                "2025-01-15 14:30",
            )

    def test_date_localized_handles_unparseable(self):
        from unittest.mock import patch
        import utils
        with patch("utils._qlocale", return_value=None):
            self.assertEqual(
                utils.format_date_localized("not a date"), "not a date")
            self.assertEqual(
                utils.format_date_localized(""), "Unknown")
            self.assertEqual(
                utils.format_date_localized(None), "Unknown")

    def test_kpi_total_uses_localized_count(self):
        from unittest.mock import patch, MagicMock
        from stats_dashboard import StatisticsDashboard
        import ui_kit
        ui_kit.set_theme("light")
        from datetime import datetime
        entries = [
            {"time": datetime.now().isoformat(),
             "success": True, "size": 1000, "website": "X",
             "format": "mp4", "duration": 1.0}
            for _ in range(12)
        ]
        with patch("stats_dashboard.load_stats",
                   return_value={"history": entries}):
            dlg = StatisticsDashboard()
        try:
            # en_US default would show "12"; some CI locales differ.
            # Assert on either the raw digit or the locale-formatted
            # variant - both are correct.
            self.assertIn("12", dlg._kpi_total.value_label.text())
        finally:
            dlg.close()
            dlg.deleteLater()

# =========================================================================
# 2.3: colour-blind-safe legends on BarChart and LineChart
# =========================================================================

class BarAndLineChartLegendTests(unittest.TestCase):
    def test_bar_chart_legend_identifies_bytes(self):
        from stats_charts import BarChart
        items = BarChart._legend_items()
        self.assertEqual(len(items), 1)
        text, role = items[0]
        self.assertEqual(role, "accent")
        # ▰ glyph distinguishes it visually from LineChart's ●
        self.assertTrue(text.startswith("\u25b0"), text)
        self.assertIn("Bytes", text)

    def test_line_chart_legend_identifies_downloads(self):
        from stats_charts import LineChart
        items = LineChart._legend_items()
        self.assertEqual(len(items), 1)
        text, role = items[0]
        self.assertEqual(role, "accent")
        # ● glyph matches the point dots the chart actually draws.
        self.assertTrue(text.startswith("\u25cf"), text)
        self.assertIn("Downloads", text)

    def test_legend_renders_without_raising(self):
        """Smoke test: painting a populated chart with a legend must
        not raise (e.g. no KeyError on a palette role)."""
        from stats_charts import BarChart, LineChart
        from PySide6.QtGui import QImage, QPainter
        import ui_kit
        ui_kit.set_theme("light")

        for chart_cls, series in (
            (BarChart, [("2025-01-01", 1000), ("2025-01-02", 2000)]),
            (LineChart, [("2025-01-01", 1), ("2025-01-02", 2)]),
        ):
            with self.subTest(chart=chart_cls.__name__):
                chart = chart_cls()
                chart.resize(400, 200)
                chart.set_data(series)
                image = QImage(400, 200, QImage.Format_ARGB32)
                image.fill(0)
                painter = QPainter(image)
                chart._paint_chart(painter, ui_kit.palette())
                painter.end()


class HorizontalBarListLegendTests(unittest.TestCase):
    def test_default_legend_is_empty(self):
        from stats_charts import HorizontalBarList
        self.assertEqual(HorizontalBarList()._legend_items(), [])

    def test_set_legend_stores_items(self):
        from stats_charts import HorizontalBarList
        w = HorizontalBarList()
        w.set_legend([("⬢ Bytes", "tertiary")])
        self.assertEqual(w._legend_items(), [("⬢ Bytes", "tertiary")])
        w.set_legend([])
        self.assertEqual(w._legend_items(), [])

if __name__ == "__main__":
    unittest.main()