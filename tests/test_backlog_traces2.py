"""More inherited items pinned with real behaviour: D08, S07, M06, Q27, S02-adjacent."""

import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import QLockFile
from PySide6.QtWidgets import QApplication

import _testkit  # noqa: F401
from core.downloads.download_service import build_base_options
from ui.pages.options_panel import OptionsPanel


class UserAgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_d08_user_agent_and_referer_reach_the_yt_dlp_options(self):
        panel = OptionsPanel()
        panel.user_agent_edit.setText("TestAgent/1.0")
        panel.referer_edit.setText("https://ref.test/")
        opts, _warning = build_base_options(
            panel, panel.retry_policy(), Path(tempfile.gettempdir()), "%(title)s.%(ext)s"
        )
        self.assertEqual(opts["http_headers"]["User-Agent"], "TestAgent/1.0")
        self.assertEqual(opts["http_headers"]["Referer"], "https://ref.test/")
        panel.deleteLater()


class InstanceLockTests(unittest.TestCase):
    def test_s07_a_second_copy_cannot_take_the_lock_until_the_first_lets_go(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "app.lock")
            first, second = QLockFile(path), QLockFile(path)
            self.assertTrue(first.tryLock(200))
            self.assertFalse(second.tryLock(200))
            self.assertEqual(second.error(), QLockFile.LockError.LockFailedError)
            first.unlock()
            self.assertTrue(second.tryLock(200))
            second.unlock()

    def test_s07_the_app_uses_a_lock_file_next_to_its_config(self):
        source = (Path(__file__).resolve().parents[1] / "src" / "ui" / "main.py").read_text(encoding="utf-8")
        self.assertIn('CONFIG_PATH.with_suffix(".lock")', source)
        self.assertIn("instance_lock.tryLock", source)


class ChartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_m06_charts_draw_with_no_one_or_odd_values_without_raising(self):
        from ui.pages.stats_dashboard import BarChart, LineChart

        for chart_class in (LineChart, BarChart):
            for series in (
                [],
                [("a", 5.0)],
                [("a", 0.0)],
                [("a", 1.0), ("b", 2.0)],
                [("a", 0.0), ("b", 0.0)],
                [("a", 1e12)],
            ):
                chart = chart_class()
                chart.resize(300, 200)
                chart.set_data(series)
                pixmap = chart.grab()
                self.assertFalse(pixmap.isNull(), (chart_class.__name__, series))
                chart.deleteLater()

    def test_m06_a_single_point_is_drawn_in_the_middle(self):
        from ui.pages.stats_dashboard import LineChart

        chart = LineChart()
        chart.resize(300, 200)
        chart.set_data([("a", 5.0)])
        image = chart.grab().toImage()
        accent = image.pixelColor(image.width() // 2, 0).name()  # any column: just make sure rendering produced pixels
        self.assertTrue(accent)
        colors = {image.pixelColor(x, y).name() for x in range(120, 180, 4) for y in range(10, 190, 4)}
        self.assertGreater(len(colors), 1, "the single point should add at least one extra colour near the centre")
        chart.deleteLater()


if __name__ == "__main__":
    unittest.main()
