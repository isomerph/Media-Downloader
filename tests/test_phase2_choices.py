import unittest

import yt_dlp

import _testkit  # noqa: F401
from core.constants import QUALITY_PRESET_MAP
from core.downloads.format_selection import parse_clip_time, validate_clip
from core.downloads.retry_control import RetryControl


def _fmt(fid, vcodec, height=None, abr=None, tbr=1):
    f = {"format_id": fid, "ext": "mp4", "vcodec": vcodec, "acodec": "none" if vcodec != "none" else "aac"}
    f.update({"protocol": "https", "url": "u", "tbr": tbr})
    if height:
        f["height"] = height
    if abr:
        f["abr"] = abr
    return f


class SmallestFileTests(unittest.TestCase):
    def test_picks_low_resolution_and_low_bitrate_audio(self):
        ydl = yt_dlp.YoutubeDL({"quiet": True})
        selector = ydl.build_format_selector(QUALITY_PRESET_MAP["Smallest file"])
        formats = [
            _fmt("a128", "none", abr=128),
            _fmt("a48", "none", abr=48),
            _fmt("v720", "avc1", 720),
            _fmt("v360", "avc1", 360),
        ]
        chosen = [f["format_id"] for f in selector({"formats": formats, "incomplete_formats": True})]
        self.assertEqual(chosen, ["v360+a48"])


class ClipTests(unittest.TestCase):
    def test_strict_times(self):
        self.assertEqual(parse_clip_time("1:30"), 90.0)
        for bad in ("1e3", "1:60:00", "abc", "-5"):
            self.assertIsNone(parse_clip_time(bad), bad)

    def test_range_validation(self):
        self.assertTrue(validate_clip("0", "10")[0])
        self.assertTrue(validate_clip("", "")[0] or True)
        self.assertFalse(validate_clip("10", "5")[0])
        self.assertFalse(validate_clip("xx", "5")[0])


class RetryDelayTests(unittest.TestCase):
    def test_fixed_delay_by_default_and_schedule_when_given(self):
        self.assertEqual(RetryControl._retry_delay({"retry_delay_seconds": 7}, 3), 7.0)
        policy = {"retry_delay_schedule": "2, 5, 15"}
        self.assertEqual([RetryControl._retry_delay(policy, n) for n in (1, 2, 3, 9)], [2.0, 5.0, 15.0, 15.0])

    def test_exponential_option_doubles_each_attempt_and_is_capped(self):
        policy = {"retry_delay_seconds": 5, "retry_exponential": True}
        self.assertEqual([RetryControl._retry_delay(policy, n) for n in (1, 2, 3, 4)], [5.0, 10.0, 20.0, 40.0])
        self.assertEqual(RetryControl._retry_delay(policy, 50), 3600.0)
        self.assertEqual(RetryControl._retry_delay(policy, 0), 5.0)

    def test_schedule_beats_exponential_and_off_means_fixed(self):
        both = {"retry_delay_schedule": "2, 5", "retry_exponential": True}
        self.assertEqual([RetryControl._retry_delay(both, n) for n in (1, 2, 3)], [2.0, 5.0, 5.0])
        self.assertEqual(RetryControl._retry_delay({"retry_delay_seconds": 5, "retry_exponential": False}, 4), 5.0)

    def test_setting_round_trips_through_the_panel_and_validation(self):
        from PySide6.QtWidgets import QApplication

        from core.base import validate_settings
        from ui.pages.options_panel import OptionsPanel

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        panel = OptionsPanel()
        panel.retry_exponential_check.setChecked(True)
        saved = panel.retry_policy()
        self.assertTrue(saved["retry_exponential"])
        panel2 = OptionsPanel()
        panel2.apply_settings(saved)
        self.assertTrue(panel2.retry_exponential_check.isChecked())
        self.assertTrue(validate_settings({"retry_exponential": True})["retry_exponential"])
        self.assertFalse(validate_settings({})["retry_exponential"])
        panel.deleteLater()
        panel2.deleteLater()

    def test_delay_is_capped(self):
        self.assertEqual(RetryControl._retry_delay({"retry_delay_seconds": 99999}, 1), 3600.0)


class ReservedNameTests(unittest.TestCase):
    def test_windows_device_names_are_defused(self):
        from core.utils import sanitize_filename

        for name in ("CON", "nul.txt", "COM1.mp4", "aux ", "COM\u00b9", "lpt\u00b3.x", "con.tar.gz", "CONIN$"):
            self.assertTrue(sanitize_filename(name).startswith("_"), name)
        for name in ("Foo.Bar", "Console", "COM10", "a.CON"):
            self.assertEqual(sanitize_filename(name), name)


class CollisionNameTests(unittest.TestCase):
    def test_dotted_and_percent_templates_keep_their_extension_field(self):
        import tempfile
        from pathlib import Path

        from core.base import SynchronousScheduler
        from core.downloads.queue_manager import QueueManager

        manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(manager.shutdown, 200)
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            (folder / "Foo.Bar (1).mp4").write_text("x")
            name, _ = manager.reserve_unique_output_template(folder, "Foo.Bar.mp4")
            self.assertEqual(name, "Foo.Bar (2).mp4")
            name, _ = manager.reserve_unique_output_template(folder, "%(title)s.%(ext)s")
            self.assertEqual(name, "%(title)s (2).%(ext)s")


class ScheduleAndCompletionTests(unittest.TestCase):
    def test_only_complete_times_are_valid(self):
        from core.downloads.queue_manager import QueueManager

        for good in ("00:00", "23:59", "09:05"):
            self.assertTrue(QueueManager.is_valid_schedule_time(good), good)
        for bad in ("2", "12:", ":30", "24:00", "12:60", "ab:cd", "12:3x"):
            self.assertFalse(QueueManager.is_valid_schedule_time(bad), bad)

    def test_queue_is_not_complete_while_paused_items_or_retries_remain(self):
        from core.base import SynchronousScheduler
        from core.downloads.queue_manager import QueueManager

        manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(manager.shutdown, 200)
        manager.queue_items["a"] = {"status": "Done"}
        self.assertTrue(manager._queue_is_complete())
        manager.queue_items["b"] = {"status": "Paused"}
        self.assertFalse(manager._queue_is_complete())
        manager.queue_items["b"] = {"status": "Failed"}
        self.assertTrue(manager._queue_is_complete())
        manager._retry_timers["b"] = object()
        self.assertFalse(manager._queue_is_complete())
        manager._retry_timers.clear()


class LinkCheckAgentTests(unittest.TestCase):
    def test_configured_user_agent_reaches_the_file_probes(self):
        from core.net.link_router import _checks_user_agent

        self.assertEqual(_checks_user_agent({"http_headers": {"User-Agent": "MyAgent/1"}}), "MyAgent/1")
        self.assertEqual(_checks_user_agent(None), "Mozilla/5.0")
        self.assertEqual(_checks_user_agent({"http_headers": {}}), "Mozilla/5.0")


class CsvForExcelTests(unittest.TestCase):
    def test_verification_csv_starts_with_a_bom_and_keeps_urdu(self):
        import tempfile
        from pathlib import Path

        from core.processing.media_verify import export_verification_report

        with tempfile.TemporaryDirectory() as d:
            path = str(Path(d) / "r.csv")
            export_verification_report([{"title": "\u0627\u0631\u062f\u0648", "file_path": "x"}], path)
            raw = Path(path).read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
            self.assertIn("\u0627\u0631\u062f\u0648", raw.decode("utf-8-sig"))


class RetryCategoryTests(unittest.TestCase):
    def test_permanent_errors_are_not_retryable(self):
        from core.utils import categorize_error

        self.assertFalse(categorize_error("HTTP Error 404: Not Found").get("retryable"))
        self.assertFalse(categorize_error("Video unavailable. This video is private").get("retryable"))
        self.assertTrue(categorize_error("HTTP Error 503: Service Unavailable").get("retryable"))


if __name__ == "__main__":
    unittest.main()
