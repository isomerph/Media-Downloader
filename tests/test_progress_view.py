"""Speed graph and connection map: data helpers, engine snapshot, widgets and queue-manager hookup."""

import os
import sys
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _testkit  # noqa: E402

_testkit.install_quiet_qt_handler()

from core.base import SynchronousScheduler  # noqa: E402
from core.downloads.progress_view import (  # noqa: E402
    MAX_SEGMENTS,
    SPEED_HISTORY_MAX,
    clean_segments,
    push_speed,
    segment_cells,
    segment_rows,
    speed_summary,
)
from core.downloads.queue_manager import QueueManager  # noqa: E402
from core.downloads.services import DirectDownloader, _Segment  # noqa: E402

NAN, INF = float("nan"), float("inf")


class SpeedHistoryTests(unittest.TestCase):
    def test_one_sample_a_second_and_a_cap(self):
        item = {}
        self.assertTrue(push_speed(item, 100.0, 10.0))
        self.assertFalse(push_speed(item, 200.0, 10.4))  # too soon
        self.assertTrue(push_speed(item, 200.0, 11.0))
        self.assertEqual(item["speed_history"], [100.0, 200.0])
        for i in range(SPEED_HISTORY_MAX + 30):
            push_speed(item, float(i), 20.0 + i)
        self.assertEqual(len(item["speed_history"]), SPEED_HISTORY_MAX)

    def test_junk_speeds_become_zero_not_errors(self):
        item = {}
        for i, junk in enumerate((None, NAN, INF, -5, "fast", True, [1], 3.5)):
            push_speed(item, junk, float(i))
        self.assertEqual(item["speed_history"], [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 3.5])

    def test_a_clock_that_goes_backwards_still_records(self):
        item = {"_speed_last": 100.0}
        self.assertTrue(push_speed(item, 1.0, 50.0))

    def test_summary(self):
        self.assertEqual(speed_summary([]), {"now": 0.0, "peak": 0.0, "average": 0.0, "seconds": 0})
        self.assertEqual(speed_summary([1, 5, 3, NAN, None, -1])["peak"], 5.0)
        self.assertEqual(speed_summary(None)["seconds"], 0)


class SegmentTests(unittest.TestCase):
    def test_cells_show_how_much_of_each_slice_is_done(self):
        cells = segment_cells([[0, 50, 100], [100, 100, 200]], 200, cells=4)
        self.assertEqual(cells, [1.0, 0.0, 0.0, 0.0])
        cells = segment_cells([[0, 25, 100]], 100, cells=4)
        self.assertEqual(cells, [1.0, 0.0, 0.0, 0.0])
        self.assertAlmostEqual(sum(segment_cells([[0, 30, 100]], 100, cells=10)), 3.0)

    def test_rows_and_states(self):
        rows = segment_rows([[0, 100, 100], [100, 150, 200], [200, 200, 300]], 300)
        self.assertEqual([r["state"] for r in rows], ["done", "active", "waiting"])
        self.assertEqual(rows[1]["done"], 0.5)

    def test_junk_segments_are_dropped_or_clamped(self):
        total = 1000
        junk = [
            [0, 10],
            "x",
            None,
            [NAN, 1, 2],
            [5, 3, 2],
            [-50, -10, 20],
            [900, 5000, 5000],
            [True, 1, 2],
            [0, 10, 10**30],
            [1, 2, "3"],
        ]
        for seg in clean_segments(junk, total):
            start, pos, end = seg
            self.assertTrue(0 <= start <= pos <= end <= total, seg)
        self.assertEqual(clean_segments("nope", total), [])
        self.assertEqual(clean_segments([[0, 1, 2]], 0), [])
        self.assertEqual(clean_segments([[0, 1, 2]], NAN), [])
        self.assertEqual(clean_segments([[0, 1, 2]], None), [])
        self.assertEqual(segment_cells(None, 100), [])
        self.assertEqual(segment_rows([[0, 1, 2]], None), [])

    def test_a_huge_list_is_capped(self):
        many = [[i, i, i + 1] for i in range(MAX_SEGMENTS * 3)]
        self.assertLessEqual(len(clean_segments(many, MAX_SEGMENTS * 4)), MAX_SEGMENTS)


class EngineSnapshotTests(unittest.TestCase):
    def test_progress_carries_the_segments(self):
        seen = []
        engine = DirectDownloader("http://127.0.0.1:1/x", ".", progress=seen.append)
        engine._segments = [_Segment(0, 50, 20), _Segment(50, 100, 50)]
        engine._report("downloading", time.monotonic(), 100)
        self.assertEqual(seen[-1]["segments"], [[0, 20, 50], [50, 50, 100]])


class QueueHookupTests(unittest.TestCase):
    def test_progress_builds_the_speed_history(self):
        manager = QueueManager(scheduler=SynchronousScheduler())
        item = {"title": "t", "percentage": 0, "status": "Downloading"}
        manager.queue_items["a"] = item
        manager._on_progress("a", 10.0, None, None, 500.0, 5)
        self.assertEqual(item["speed_history"], [500.0])


class WidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_widgets_draw_real_and_junk_data(self):
        from ui.queue_view.progress_graphs import SegmentMap, SpeedGraph

        graph, seg_map = SpeedGraph(), SegmentMap()
        graph.resize(300, 80)
        seg_map.resize(300, 60)
        for history in (None, [], [5], [1, 2, 3, 4], [NAN, INF, -1, "x", 5.0, 9.0], [0.0] * 120):
            graph.set_data(history)
            graph.grab()
        for segments, total in (
            (None, None),
            ([[0, 5, 10]], 10),
            ([[0, 5, 10]] * 40, 10),
            ([[0, 1, 2]], NAN),
            ([[i * 10, i * 10 + 5, i * 10 + 10] for i in range(8)], 80),
        ):
            seg_map.set_data(segments, total)
            seg_map.grab()
        self.assertLessEqual(seg_map.maximumHeight(), 18 + 10 * seg_map.MAX_ROWS)

    def test_the_description_is_readable_by_screen_readers(self):
        from ui.queue_view.progress_graphs import SpeedGraph

        graph = SpeedGraph()
        graph.set_data([1000.0, 2000.0, 3000.0])
        self.assertIn("3", graph.accessibleDescription())
        self.assertTrue(graph.accessibleName())


class TotalSpeedTests(unittest.TestCase):
    def test_it_adds_up_only_running_downloads_once_a_second(self):
        from core.downloads.progress_view import SPEED_HISTORY_MAX, TotalSpeed

        total = TotalSpeed()
        items = [
            {"status": "Downloading", "speed": 1000.0},
            {"status": "Downloading", "speed": 500},
            {"status": "Paused", "speed": 9999},
            {"status": "Downloading", "speed": None},
            {"status": "Downloading", "speed": NAN},
            {"status": "Downloading", "speed": -5},
        ]
        self.assertTrue(total.sample(items, 10.0))
        self.assertFalse(total.sample(items, 10.4))
        self.assertTrue(total.sample([], 11.0))
        self.assertEqual(total.history, [1500.0, 0.0])
        self.assertTrue(total.has_activity())
        for i in range(SPEED_HISTORY_MAX + 20):
            total.sample([], 20.0 + i)
        self.assertEqual(len(total.history), SPEED_HISTORY_MAX)
        self.assertFalse(total.has_activity())


class DetailPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_selected_download_shows_graph_and_map_only_when_it_has_data(self):
        from ui.queue_view.lists import QueueWidget

        manager = QueueManager(scheduler=SynchronousScheduler())
        widget = QueueWidget(manager, lambda: False)
        item_id = manager.enqueue("https://example.com/f", {}, "T", "/tmp", auto_start=False)
        item = manager.queue_items[item_id]
        widget.details_btn.setChecked(True)
        widget._refresh_detail(item_id)
        self.assertTrue(widget.detail_container.isVisibleTo(widget))
        self.assertFalse(widget.speed_graph.isVisibleTo(widget))
        self.assertFalse(widget.segment_map.isVisibleTo(widget))
        item.update(
            status="Downloading",
            speed_history=[1.0, 2.0, 3.0],
            segments=[[0, 10, 50], [50, 50, 100]],
            segments_total=100,
        )
        widget._refresh_detail(item_id)
        self.assertTrue(widget.speed_graph.isVisibleTo(widget))
        self.assertTrue(widget.segment_map.isVisibleTo(widget))
        item.update(status="Done")  # the graph stays for review; the map is for running downloads
        widget._refresh_detail(item_id)
        self.assertTrue(widget.speed_graph.isVisibleTo(widget))
        self.assertFalse(widget.segment_map.isVisibleTo(widget))
        item.update(status="Downloading", segments="junk", speed_history=["x", None])
        widget._refresh_detail(item_id)  # junk must not raise


if __name__ == "__main__":
    unittest.main()
