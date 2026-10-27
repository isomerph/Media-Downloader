"""Phase 5 regression tests for bandwidth schedule, per-site limits,
completion action, folder names, and search URL support."""

import os
import sys
import unittest
from datetime import datetime, time
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _qt_test_setup  # noqa: F401 - silence cosmetic Qt font warning

from PySide6.QtWidgets import QApplication


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])


def tearDownModule():
    from PySide6.QtCore import QCoreApplication, QEvent
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    if app is not None:
        app.processEvents()


# =========================================================================
# Bandwidth schedule
# =========================================================================

class BandwidthScheduleTests(unittest.TestCase):
    def test_time_in_range_normal(self):
        from bandwidth_schedule import _time_in_range
        self.assertTrue(_time_in_range(time(12, 0), time(9, 0), time(17, 0)))
        self.assertFalse(_time_in_range(time(8, 0), time(9, 0), time(17, 0)))
        self.assertFalse(_time_in_range(time(18, 0), time(9, 0), time(17, 0)))

    def test_time_in_range_wraps_midnight(self):
        from bandwidth_schedule import _time_in_range
        # 22:00 to 06:00 next day
        self.assertTrue(_time_in_range(time(23, 0), time(22, 0), time(6, 0)))
        self.assertTrue(_time_in_range(time(3, 0), time(22, 0), time(6, 0)))
        self.assertFalse(_time_in_range(time(12, 0), time(22, 0), time(6, 0)))

    def test_current_schedule_returns_limit(self):
        from bandwidth_schedule import current_schedule
        schedules = [{"start": "09:00", "end": "17:00", "limit_kbps": 500}]
        now = datetime(2025, 1, 1, 12, 0)
        matched, limit = current_schedule(schedules, now=now)
        self.assertTrue(matched)
        self.assertEqual(limit, 500 * 1024)

    def test_current_schedule_returns_none_for_unlimited(self):
        from bandwidth_schedule import current_schedule
        schedules = [{"start": "00:00", "end": "23:59", "limit_kbps": 0}]
        matched, limit = current_schedule(
            schedules, now=datetime(2025, 1, 1, 12, 0),
        )
        self.assertTrue(matched)
        self.assertIsNone(limit)

    def test_no_matching_schedule_returns_false(self):
        from bandwidth_schedule import current_schedule
        schedules = [{"start": "09:00", "end": "17:00", "limit_kbps": 500}]
        matched, limit = current_schedule(
            schedules, now=datetime(2025, 1, 1, 20, 0),
        )
        self.assertFalse(matched)
        self.assertIsNone(limit)

    def test_invalid_entries_are_skipped(self):
        from bandwidth_schedule import current_schedule
        schedules = [
            {"start": "bad", "end": "17:00", "limit_kbps": 500},
            {"start": "12:00", "end": "13:00", "limit_kbps": 200},
        ]
        matched, limit = current_schedule(
            schedules, now=datetime(2025, 1, 1, 12, 30),
        )
        self.assertTrue(matched)
        self.assertEqual(limit, 200 * 1024)

    def test_empty_schedules(self):
        from bandwidth_schedule import current_schedule
        matched, limit = current_schedule([], now=datetime.now())
        self.assertFalse(matched)
        self.assertIsNone(limit)


class PerSiteLimitTests(unittest.TestCase):
    def test_exact_host_matches(self):
        from bandwidth_schedule import per_site_limit
        matched, limit = per_site_limit(
            "https://youtube.com/watch?v=x",
            {"youtube.com": 500},
        )
        self.assertTrue(matched)
        self.assertEqual(limit, 500 * 1024)

    def test_subdomain_matches(self):
        from bandwidth_schedule import per_site_limit
        matched, limit = per_site_limit(
            "https://m.youtube.com/watch?v=x",
            {"youtube.com": 500},
        )
        self.assertTrue(matched)
        self.assertEqual(limit, 500 * 1024)

    def test_unrelated_host_does_not_match(self):
        from bandwidth_schedule import per_site_limit
        matched, _limit = per_site_limit(
            "https://vimeo.com/x",
            {"youtube.com": 500},
        )
        self.assertFalse(matched)

    def test_none_value_means_no_override(self):
        """N1 fix: the dialog text says a blank Limit means 'inherit'.
        Blank was being stored as None and read back as 'unlimited'.
        None must now be treated as no match, not as unlimited."""
        from bandwidth_schedule import per_site_limit
        matched, limit = per_site_limit(
            "https://youtube.com/x",
            {"youtube.com": None},
        )
        self.assertFalse(matched)
        self.assertIsNone(limit)

    def test_zero_value_still_means_unlimited(self):
        """Companion: 0 = 'unlimited for this host' is preserved."""
        from bandwidth_schedule import per_site_limit
        matched, limit = per_site_limit(
            "https://youtube.com/x",
            {"youtube.com": 0},
        )
        self.assertTrue(matched)
        self.assertIsNone(limit)

    def test_none_on_specific_host_falls_through_to_less_specific_rule(self):
        """If the more specific host is None (an old-file artifact),
        the less specific rule still applies — the documented 'inherit'
        behaviour, not 'unlimited for the whole subtree'."""
        from bandwidth_schedule import per_site_limit
        matched, limit = per_site_limit(
            "https://music.youtube.com/x",
            {"music.youtube.com": None, "youtube.com": 500},
        )
        self.assertTrue(matched)
        self.assertEqual(limit, 500 * 1024)


# =========================================================================
# Folder names for "By type"
# =========================================================================

class FolderNameTests(unittest.TestCase):
    def test_custom_video_folder(self):
        from utils import resolve_download_folder
        result = resolve_download_folder(
            Path("/d"), "By type (Videos/Audio)", "YouTube", "video",
            video_folder_name="Movies",
            audio_folder_name="Music",
        )
        self.assertEqual(result, Path("/d/Movies"))

    def test_custom_audio_folder(self):
        from utils import resolve_download_folder
        result = resolve_download_folder(
            Path("/d"), "By type (Videos/Audio)", "YouTube", "audio",
            video_folder_name="Movies",
            audio_folder_name="Music",
        )
        self.assertEqual(result, Path("/d/Music"))

    def test_default_names_still_work(self):
        from utils import resolve_download_folder
        result = resolve_download_folder(
            Path("/d"), "By type (Videos/Audio)", "YouTube", "video",
        )
        self.assertEqual(result, Path("/d/Videos"))

    def test_custom_names_are_sanitized(self):
        from utils import resolve_download_folder
        result = resolve_download_folder(
            Path("/d"), "By type (Videos/Audio)", "YouTube", "video",
            video_folder_name="../escape",
        )
        # Slashes are replaced with underscores.
        self.assertNotIn("..", str(result))
        self.assertNotIn("/escape", str(result))


# =========================================================================
# Search URL validation
# =========================================================================

class SearchUrlTests(unittest.TestCase):
    def test_ytsearch_accepted(self):
        from utils import validate_url
        for url in (
            "ytsearch10:cats",
            "ytsearch5:cats and dogs",
            "ytsearch1:hello world 123",
        ):
            with self.subTest(url=url):
                valid, result = validate_url(url)
                self.assertTrue(valid, url)
                self.assertEqual(result, url)

    def test_regular_urls_still_validate(self):
        from utils import validate_url
        self.assertTrue(validate_url("https://example.test/v")[0])
        self.assertFalse(validate_url("just some text")[0])

    def test_ytsearch_rejects_empty_query(self):
        from utils import validate_url
        self.assertFalse(validate_url("ytsearch10:")[0])


# =========================================================================
# Persistence round-trip for new settings
# =========================================================================

class NewSettingsRoundTripTests(unittest.TestCase):
    def test_bandwidth_schedules_roundtrip(self):
        from persistence import validate_settings
        result = validate_settings({
            "bandwidth_schedules": [
                {"start": "09:00", "end": "17:00", "limit_kbps": 500},
                {"start": "22:00", "end": "06:00", "limit_kbps": 5000},
            ],
        })
        self.assertEqual(len(result["bandwidth_schedules"]), 2)

    def test_invalid_schedules_dropped(self):
        from persistence import validate_settings
        result = validate_settings({
            "bandwidth_schedules": [
                {"start": "bad", "end": "17:00", "limit_kbps": 500},
                {"start": "09:00", "end": "17:00", "limit_kbps": -1},
                {"start": "10:00", "end": "11:00", "limit_kbps": 200},
            ],
        })
        self.assertEqual(len(result["bandwidth_schedules"]), 1)
        self.assertEqual(result["bandwidth_schedules"][0]["limit_kbps"], 200)

    def test_per_site_limits_roundtrip(self):
        from persistence import validate_settings
        result = validate_settings({
            "per_site_speed_limits": {
                "youtube.com": 500,
                "vimeo.com": None,
                "bad": "not a number",
            },
        })
        self.assertEqual(result["per_site_speed_limits"]["youtube.com"], 500)
        self.assertIsNone(result["per_site_speed_limits"]["vimeo.com"])
        self.assertNotIn("bad", result["per_site_speed_limits"])

    def test_completion_action_roundtrip(self):
        from persistence import validate_settings
        for action in ("none", "sleep", "shutdown"):
            with self.subTest(action=action):
                result = validate_settings({"completion_action": action})
                self.assertEqual(result["completion_action"], action)

    def test_completion_delay_clamped(self):
        from persistence import validate_settings
        self.assertEqual(
            validate_settings({"completion_action_delay_seconds": 5})[
                "completion_action_delay_seconds"
            ],
            60,  # out of range -> default
        )
        self.assertEqual(
            validate_settings({"completion_action_delay_seconds": 120})[
                "completion_action_delay_seconds"
            ],
            120,
        )

    def test_folder_names_roundtrip(self):
        from persistence import validate_settings
        result = validate_settings({
            "video_folder_name": "Movies",
            "audio_folder_name": "Music",
        })
        self.assertEqual(result["video_folder_name"], "Movies")
        self.assertEqual(result["audio_folder_name"], "Music")

    def test_blank_folder_names_fall_back(self):
        from persistence import validate_settings
        result = validate_settings({
            "video_folder_name": "",
            "audio_folder_name": "   ",
        })
        self.assertEqual(result["video_folder_name"], "Videos")
        self.assertEqual(result["audio_folder_name"], "Audio")

# =========================================================================
# Close-button behavior (three-state: tray_always / tray_if_active / quit)
# =========================================================================

class CloseBehaviorMigrationTests(unittest.TestCase):
    """Old settings files (boolean minimize_to_tray) migrate to the
    new close_behavior enum without changing the user's existing
    behavior."""

    def test_minimize_to_tray_true_migrates_to_tray_always(self):
        from persistence import validate_settings
        result = validate_settings({"minimize_to_tray": True})
        self.assertEqual(result["close_behavior"], "tray_always")
        # Legacy key kept in sync.
        self.assertTrue(result["minimize_to_tray"])

    def test_minimize_to_tray_false_migrates_to_quit(self):
        from persistence import validate_settings
        result = validate_settings({"minimize_to_tray": False})
        self.assertEqual(result["close_behavior"], "quit")
        self.assertFalse(result["minimize_to_tray"])

    def test_explicit_close_behavior_wins(self):
        from persistence import validate_settings
        result = validate_settings({
            "minimize_to_tray": True,  # contradicting old value
            "close_behavior": "quit",
        })
        self.assertEqual(result["close_behavior"], "quit")
        # Legacy key rewritten to match.
        self.assertFalse(result["minimize_to_tray"])

    def test_all_three_modes_round_trip(self):
        from persistence import validate_settings
        for mode in ("tray_always", "tray_if_active", "quit"):
            with self.subTest(mode=mode):
                result = validate_settings({"close_behavior": mode})
                self.assertEqual(result["close_behavior"], mode)
                # Legacy in sync: minimize_to_tray is True for anything
                # except "quit".
                self.assertEqual(
                    result["minimize_to_tray"],
                    mode != "quit",
                )

    def test_invalid_close_behavior_falls_back_to_legacy(self):
        """A hand-edited file with a garbage close_behavior must fall
        back to the minimize_to_tray value, not crash or produce an
        invalid enum."""
        from persistence import validate_settings
        result = validate_settings({
            "minimize_to_tray": True,
            "close_behavior": "tray_sometimes",
        })
        self.assertEqual(result["close_behavior"], "tray_always")


class HasUnfinishedWorkTests(unittest.TestCase):
    """has_unfinished_work is the predicate that drives the
    "tray_if_active" close behavior. It must count every non-terminal
    state, including Paused, because losing a paused queue on quit
    would be worse than hiding."""

    def _manager(self):
        from queue_manager import QueueManager
        mgr = QueueManager()
        mgr.max_concurrent = 0
        mgr._start_worker = lambda iid: None
        return mgr

    def test_empty_queue_is_finished(self):
        mgr = self._manager()
        self.assertFalse(mgr.has_unfinished_work())

    def test_queued_item_is_unfinished(self):
        mgr = self._manager()
        mgr.enqueue("https://x.test/v", {}, "Example", ".", auto_start=False)
        self.assertTrue(mgr.has_unfinished_work())

    def test_downloading_item_is_unfinished(self):
        mgr = self._manager()
        iid = mgr.enqueue("https://x.test/v", {}, "E", ".", auto_start=False)
        mgr.queue_items[iid]["status"] = "Downloading"
        self.assertTrue(mgr.has_unfinished_work())

    def test_verifying_item_is_unfinished(self):
        mgr = self._manager()
        iid = mgr.enqueue("https://x.test/v", {}, "E", ".", auto_start=False)
        mgr.queue_items[iid]["status"] = "Verifying"
        self.assertTrue(mgr.has_unfinished_work())

    def test_paused_item_is_unfinished(self):
        mgr = self._manager()
        iid = mgr.enqueue("https://x.test/v", {}, "E", ".", auto_start=False)
        mgr.queue_items[iid]["status"] = "Paused"
        self.assertTrue(mgr.has_unfinished_work())

    def test_done_and_canceled_are_finished(self):
        mgr = self._manager()
        a = mgr.enqueue("https://x.test/a", {}, "A", ".", auto_start=False)
        b = mgr.enqueue("https://x.test/b", {}, "B", ".", auto_start=False)
        mgr.queue_items[a]["status"] = "Done"
        mgr.queue_items[b]["status"] = "Canceled"
        self.assertFalse(mgr.has_unfinished_work())

    def test_failed_with_retry_pending_is_unfinished(self):
        mgr = self._manager()
        iid = mgr.enqueue("https://x.test/v", {}, "E", ".", auto_start=False)
        mgr.queue_items[iid]["status"] = "Failed"
        mgr._schedule_retry(iid, 60.0)
        self.assertTrue(mgr.has_unfinished_work())
        mgr._cancel_retry_timer(iid)

    def test_failed_without_retry_is_finished(self):
        mgr = self._manager()
        iid = mgr.enqueue("https://x.test/v", {}, "E", ".", auto_start=False)
        mgr.queue_items[iid]["status"] = "Failed"
        self.assertFalse(mgr.has_unfinished_work())

class BandwidthScheduleDialogSaveTests(unittest.TestCase):
    """N1 fix: blank Limit rows must not be stored; 0 must be stored as 0."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def _make_dialog_with_row(self, host: str, limit_text: str):
        from dialogs import BandwidthScheduleDialog
        from PySide6.QtWidgets import QTableWidgetItem
        dlg = BandwidthScheduleDialog([], {})
        dlg.site_table.setRowCount(1)
        dlg.site_table.setItem(0, 0, QTableWidgetItem(host))
        dlg.site_table.setItem(0, 1, QTableWidgetItem(limit_text))
        return dlg

    def test_blank_limit_row_is_not_stored(self):
        dlg = self._make_dialog_with_row("youtube.com", "")
        dlg._save()
        self.assertEqual(dlg.result_per_site_limits(), {})
        dlg.deleteLater()

    def test_zero_limit_row_is_stored_as_zero(self):
        dlg = self._make_dialog_with_row("youtube.com", "0")
        dlg._save()
        self.assertEqual(dlg.result_per_site_limits(), {"youtube.com": 0})
        dlg.deleteLater()

    def test_positive_limit_row_is_stored(self):
        dlg = self._make_dialog_with_row("youtube.com", "500")
        dlg._save()
        self.assertEqual(dlg.result_per_site_limits(), {"youtube.com": 500})
        dlg.deleteLater()

    def test_existing_none_row_is_dropped_on_next_save(self):
        """Old files with a None placeholder get cleaned up the next
        time the user opens and saves the dialog."""
        from dialogs import BandwidthScheduleDialog
        dlg = BandwidthScheduleDialog([], {"youtube.com": None})
        dlg._save()
        self.assertEqual(dlg.result_per_site_limits(), {})
        dlg.deleteLater()

class SpeedLimitSnapshotAtStartTests(unittest.TestCase):
    """S3: the speed limit is read at worker-start time, so a schedule
    window opening mid-download does not affect a running download.
    This is intentional — see bandwidth_schedule.BandwidthScheduleDialog
    intro text and queue_manager.set_speed_limit_provider docstring."""

    def test_start_worker_reads_limit_once_from_provider(self):
        from queue_manager import QueueManager
        from unittest.mock import patch
        mgr = QueueManager()
        mgr.max_concurrent = 0

        calls = []
        mgr.speed_limit_provider = lambda url: (calls.append(url), 1024 * 1024)[1]

        item_id = mgr.enqueue(
            "https://x.test/v", {"format": "best"}, "Example", ".",
            auto_start=False,
        )
        # Stub the actual yt-dlp worker construction - we only care
        # that the provider is consulted once, at start time.
        with patch("queue_manager.DownloadWorker") as worker_cls, \
             patch.object(mgr, "_download_pool"):
            mgr._start_worker(item_id)

        # Provider was consulted exactly once, with the item's URL.
        self.assertEqual(calls, ["https://x.test/v"])
        # And the resolved limit landed on the options passed to the worker.
        worker_cls.assert_called_once()
        passed_options = worker_cls.call_args[0][2]
        self.assertEqual(passed_options.get("ratelimit"), 1024 * 1024)

class PerSiteRequestDelayReaderTests(unittest.TestCase):
    def test_exact_match(self):
        from bandwidth_schedule import per_site_request_delay
        matched, delay = per_site_request_delay(
            "https://youtube.com/watch?v=x", {"youtube.com": 250},
        )
        self.assertTrue(matched)
        self.assertEqual(delay, 250)

    def test_suffix_match(self):
        from bandwidth_schedule import per_site_request_delay
        matched, delay = per_site_request_delay(
            "https://m.youtube.com/watch?v=x", {"youtube.com": 250},
        )
        self.assertTrue(matched)
        self.assertEqual(delay, 250)

    def test_zero_means_no_delay(self):
        from bandwidth_schedule import per_site_request_delay
        matched, delay = per_site_request_delay(
            "https://youtube.com/x", {"youtube.com": 0},
        )
        self.assertTrue(matched)
        self.assertEqual(delay, 0)

    def test_none_value_does_not_match(self):
        from bandwidth_schedule import per_site_request_delay
        matched, delay = per_site_request_delay(
            "https://youtube.com/x", {"youtube.com": None},
        )
        self.assertFalse(matched)
        self.assertIsNone(delay)

    def test_no_entry_no_match(self):
        from bandwidth_schedule import per_site_request_delay
        matched, delay = per_site_request_delay(
            "https://vimeo.com/x", {"youtube.com": 200},
        )
        self.assertFalse(matched)
        self.assertIsNone(delay)

class BandwidthDialogRequestDelayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_request_delay_round_trips(self):
        from dialogs import BandwidthScheduleDialog
        from PySide6.QtWidgets import QTableWidgetItem
        dlg = BandwidthScheduleDialog(
            [], {}, per_site_request_delays={"youtube.com": 300},
        )
        try:
            self.assertEqual(dlg._per_site_request_delays, {"youtube.com": 300})
            # Table shows the host and its delay.
            self.assertEqual(dlg.site_table.rowCount(), 1)
            self.assertEqual(dlg.site_table.item(0, 0).text(), "youtube.com")
            self.assertEqual(dlg.site_table.item(0, 2).text(), "300")
            # Save and re-read.
            dlg._save()
            self.assertEqual(dlg.result_per_site_request_delay(), {"youtube.com": 300})
        finally:
            dlg.deleteLater()

    def test_speed_and_delay_round_trip_together(self):
        from dialogs import BandwidthScheduleDialog
        dlg = BandwidthScheduleDialog(
            [], {"youtube.com": 500},
            per_site_request_delays={"youtube.com": 200},
        )
        try:
            self.assertEqual(dlg.site_table.rowCount(), 1)
            dlg._save()
            self.assertEqual(dlg.result_per_site_limits(), {"youtube.com": 500})
            self.assertEqual(
                dlg.result_per_site_request_delay(), {"youtube.com": 200})
        finally:
            dlg.deleteLater()

    def test_blank_delay_cell_does_not_store(self):
        from dialogs import BandwidthScheduleDialog
        from PySide6.QtWidgets import QTableWidgetItem
        dlg = BandwidthScheduleDialog([], {"youtube.com": 500})
        try:
            dlg._save()
            self.assertEqual(dlg.result_per_site_request_delay(), {})
        finally:
            dlg.deleteLater()

if __name__ == "__main__":
    unittest.main()