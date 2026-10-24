"""Tests for verification history, automatic rules, re-verify, and reports."""

import subprocess
import csv
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # if UI-related
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _qt_test_setup  # noqa: F401 - silence cosmetic Qt font warning

from PySide6.QtWidgets import QApplication, QMessageBox

import media_tools
import persistence
from queue_manager import QueueManager

class VerificationRulesTests(unittest.TestCase):
    def test_settings_are_normalized(self):
        self.assertEqual(
            media_tools.verification_rules_from_settings({}),
            {"enabled": True, "max_size_mb": 0, "scope": "All media"},
        )
        rules = media_tools.verification_rules_from_settings(
            {"auto_verify_enabled": False, "auto_verify_max_size_mb": 50, "auto_verify_scope": "Audio only"},
        )
        self.assertEqual(rules, {"enabled": False, "max_size_mb": 50, "scope": "Audio only"})
        bad = media_tools.verification_rules_from_settings(
            {"auto_verify_max_size_mb": -4, "auto_verify_scope": "Everything"},
        )
        self.assertEqual(bad["max_size_mb"], 0)
        self.assertEqual(bad["scope"], "All media")

    def test_disabled_rule_skips_everything(self):
        allowed, reason = media_tools.should_auto_verify({"enabled": False}, "clip.mp4", 10)
        self.assertFalse(allowed)
        self.assertIn("turned off", reason)

    def test_scope_filters_by_extension(self):
        video_only = {"enabled": True, "scope": "Video only", "max_size_mb": 0}
        audio_only = {"enabled": True, "scope": "Audio only", "max_size_mb": 0}
        self.assertTrue(media_tools.should_auto_verify(video_only, "a.MKV")[0])
        self.assertFalse(media_tools.should_auto_verify(video_only, "a.mp3")[0])
        self.assertTrue(media_tools.should_auto_verify(audio_only, "a.flac")[0])
        self.assertFalse(media_tools.should_auto_verify(audio_only, "a.mp4")[0])
        self.assertTrue(media_tools.should_auto_verify({"enabled": True, "scope": "All media"}, "a.xyz")[0])

    def test_size_limit_uses_given_size_or_file_on_disk(self):
        rules = {"enabled": True, "scope": "All media", "max_size_mb": 1}
        self.assertTrue(media_tools.should_auto_verify(rules, "a.mp4", 1024 * 1024)[0])
        allowed, reason = media_tools.should_auto_verify(rules, "a.mp4", 1024 * 1024 + 1)
        self.assertFalse(allowed)
        self.assertIn("1 MB", reason)
        with tempfile.TemporaryDirectory() as directory:
            big = Path(directory) / "big.mp4"
            big.write_bytes(b"x" * (2 * 1024 * 1024))
            self.assertFalse(media_tools.should_auto_verify(rules, str(big))[0])
        # Unknown size (file missing, no size given) is allowed rather than guessed.
        self.assertTrue(media_tools.should_auto_verify(rules, "does-not-exist.mp4")[0])


class VerificationHistoryRecordTests(unittest.TestCase):
    def test_passed_result_records_fingerprint_and_history(self):
        entry = {"title": "A"}
        record = media_tools.apply_verification_result(
            entry, {"available": True, "ok": True, "sha256": "aa"}, "2025-01-01 10:00",
        )
        self.assertEqual(record["status"], "passed")
        self.assertEqual(entry["verification_status"], "passed")
        self.assertEqual(entry["file_sha256"], "aa")
        self.assertIsNone(entry["verification_error"])
        self.assertEqual(entry["verification_checked_at"], "2025-01-01 10:00")
        self.assertEqual(len(entry["verification_history"]), 1)
        self.assertFalse(record["changed"])

    def test_failed_and_unavailable_statuses(self):
        failed = {}
        media_tools.apply_verification_result(failed, {"available": True, "ok": False, "error": "bad frame"})
        self.assertEqual(failed["verification_status"], "failed")
        self.assertEqual(failed["verification_error"], "bad frame")
        unavailable = {}
        media_tools.apply_verification_result(unavailable, {"available": False, "ok": False, "error": "no ffmpeg"})
        self.assertEqual(unavailable["verification_status"], "unavailable")

    def test_detects_changed_hash_between_checks(self):
        entry = {"file_sha256": "aa"}
        same = media_tools.apply_verification_result(entry, {"available": True, "ok": True, "sha256": "aa"})
        self.assertFalse(same["changed"])
        changed = media_tools.apply_verification_result(entry, {"available": True, "ok": True, "sha256": "bb"})
        self.assertTrue(changed["changed"])
        self.assertEqual(entry["file_sha256"], "bb")
        self.assertEqual(len(entry["verification_history"]), 2)

    def test_failed_check_keeps_last_known_fingerprint(self):
        entry = {"file_sha256": "aa"}
        media_tools.apply_verification_result(entry, {"available": True, "ok": False, "error": "x"})
        self.assertEqual(entry["file_sha256"], "aa")

    def test_history_is_capped(self):
        entry = {}
        for index in range(media_tools.VERIFICATION_HISTORY_LIMIT + 5):
            media_tools.apply_verification_result(
                entry, {"available": True, "ok": True, "sha256": str(index)}, f"t{index}",
            )
        self.assertEqual(len(entry["verification_history"]), media_tools.VERIFICATION_HISTORY_LIMIT)
        self.assertEqual(entry["verification_history"][-1]["checked_at"], f"t{media_tools.VERIFICATION_HISTORY_LIMIT + 4}")

    def test_seed_creates_first_record_once(self):
        entry = {"verification_status": "passed", "file_sha256": "aa", "date": "2025-02-02 09:00"}
        media_tools.seed_verification_history(entry)
        self.assertEqual(len(entry["verification_history"]), 1)
        self.assertEqual(entry["verification_history"][0]["checked_at"], "2025-02-02 09:00")
        media_tools.seed_verification_history(entry)
        self.assertEqual(len(entry["verification_history"]), 1)

    def test_seed_ignores_entries_without_status(self):
        entry = {"title": "old"}
        media_tools.seed_verification_history(entry)
        self.assertNotIn("verification_history", entry)


class VerificationReportTests(unittest.TestCase):
    def setUp(self):
        self.entries = [
            {"title": "Good", "file_path": "/d/good.mp4", "verification_status": "passed",
             "file_sha256": "aa", "verification_checked_at": "2025-01-01 10:00",
             "verification_history": [{"changed": False}, {"changed": True}]},
            {"title": "Bad", "file_path": "/d/bad.mp4", "verification_status": "failed",
             "verification_error": "decode error"},
            {"title": "Old entry"},
            {"title": "Skipped", "verification_status": "skipped"},
        ]
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_summary_counts(self):
        counts = media_tools.summarize_verification(self.entries)
        self.assertEqual(counts, {
            "total": 4, "passed": 1, "failed": 1, "unavailable": 0, "skipped": 1, "not_recorded": 1,
        })

    def test_csv_report(self):
        path = self.dir / "r.csv"
        media_tools.export_verification_report(self.entries, str(path))
        with open(path, encoding="utf-8", newline="") as report:
            rows = list(csv.DictReader(report))
        self.assertEqual([row["title"] for row in rows], ["Good", "Bad", "Old entry", "Skipped"])
        self.assertEqual(rows[0]["status"], "passed")
        self.assertEqual(rows[0]["sha256"], "aa")
        self.assertEqual(rows[0]["checks"], "2")
        self.assertEqual(rows[0]["hash_changed"], "True")
        self.assertEqual(rows[1]["error"], "decode error")
        self.assertEqual(rows[2]["status"], "not recorded")

    def test_json_report(self):
        path = self.dir / "r.json"
        media_tools.export_verification_report(self.entries, str(path))
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["summary"]["failed"], 1)
        self.assertEqual(len(data["entries"]), 4)
        self.assertIn("generated_at", data)

    def test_text_report(self):
        path = self.dir / "r.txt"
        media_tools.export_verification_report(self.entries, str(path))
        text = path.read_text(encoding="utf-8")
        self.assertIn("Files: 4 | Passed: 1 | Failed: 1", text)
        self.assertIn("Good [passed]", text)
        self.assertIn("SHA-256: aa", text)
        self.assertIn("WARNING: file contents changed between checks", text)
        self.assertIn("Error: decode error", text)


class VerificationSettingsTests(unittest.TestCase):
    def test_defaults(self):
        settings = persistence.validate_settings({})
        self.assertTrue(settings["auto_verify_enabled"])
        self.assertEqual(settings["auto_verify_max_size_mb"], 0)
        self.assertEqual(settings["auto_verify_scope"], "All media")

    def test_valid_values_pass_through(self):
        settings = persistence.validate_settings({
            "auto_verify_enabled": False, "auto_verify_max_size_mb": 500, "auto_verify_scope": "Video only",
        })
        self.assertFalse(settings["auto_verify_enabled"])
        self.assertEqual(settings["auto_verify_max_size_mb"], 500)
        self.assertEqual(settings["auto_verify_scope"], "Video only")

    def test_invalid_values_fall_back(self):
        settings = persistence.validate_settings({
            "auto_verify_max_size_mb": True, "auto_verify_scope": "Nope",
        })
        self.assertEqual(settings["auto_verify_max_size_mb"], 0)
        self.assertEqual(settings["auto_verify_scope"], "All media")
        self.assertEqual(persistence.validate_settings({"auto_verify_max_size_mb": -1})["auto_verify_max_size_mb"], 0)
        self.assertEqual(persistence.validate_settings({"auto_verify_max_size_mb": 10 ** 9})["auto_verify_max_size_mb"], 0)


class QueueVerificationRulesTests(unittest.TestCase):
    FIXTURE_ROOT = Path(__file__).resolve().parent / ".test_verification_rules_data"

    def setUp(self):
        self.FIXTURE_ROOT.mkdir(exist_ok=True)
        self.media_file = self.FIXTURE_ROOT / "finished.mp4"
        self.media_file.write_bytes(b"x" * 2048)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.FIXTURE_ROOT, ignore_errors=True)

    def _finish(self, manager):
        item_id = manager.enqueue("https://example.test/v", {}, "Example", str(self.FIXTURE_ROOT))
        item = manager.queue_items[item_id]
        item["status"] = "Downloading"
        manager.active_count = 1
        manager.active_by_domain[item["domain"]] = 1
        manager._on_file_ready(item_id, str(self.media_file))
        history = []
        manager.history_entry.connect(history.append)
        calls = []
        with patch("queue_manager.run_in_background", side_effect=lambda *a, **k: calls.append(a)), \
                patch("persistence.update_stats"):
            manager._on_finished(item_id, True, "", False, 1.0)
        return item, history, calls

    def test_rule_skip_completes_without_running_verification(self):
        manager = QueueManager()
        manager.max_concurrent = 0
        manager.verification_rules = {"enabled": True, "scope": "Audio only", "max_size_mb": 0}
        item, history, calls = self._finish(manager)

        self.assertEqual(calls, [])
        self.assertEqual(item["status"], "Done")
        self.assertEqual(item["verification_status"], "skipped")
        self.assertIn("only audio", item["verification_error"])
        self.assertEqual(history[0]["verification_status"], "skipped")

    def test_disabled_rule_skips(self):
        manager = QueueManager()
        manager.max_concurrent = 0
        manager.verification_rules = {"enabled": False, "scope": "All media", "max_size_mb": 0}
        item, _history, calls = self._finish(manager)
        self.assertEqual(calls, [])
        self.assertEqual(item["verification_status"], "skipped")

    def test_default_rules_still_verify(self):
        manager = QueueManager()
        manager.max_concurrent = 0
        item, _history, calls = self._finish(manager)
        self.assertEqual(len(calls), 1)
        self.assertEqual(item["status"], "Verifying")

    def test_provider_overrides_stored_rules_and_failures_fall_back(self):
        manager = QueueManager()
        manager.verification_rules_provider = lambda: {"enabled": False, "scope": "All media", "max_size_mb": 0}
        self.assertFalse(manager._current_verification_rules()["enabled"])

        def broken():
            raise RuntimeError("settings unavailable")
        manager.verification_rules_provider = broken
        self.assertTrue(manager._current_verification_rules()["enabled"])


class HistoryVerificationUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.media_file = Path(self._tmp.name) / "movie.mp4"
        self.media_file.write_bytes(b"movie bytes")
        patcher_load = patch("history_widget.load_history", return_value=[])
        patcher_save = patch("history_widget.save_history", return_value=True)
        patcher_load.start()
        self.save_mock = patcher_save.start()
        self.addCleanup(patch.stopall)
        self.addCleanup(self._tmp.cleanup)
        from history_widget import HistoryWidget
        self.widget = HistoryWidget()

    def _add_completed(self, **extra):
        entry = {
            "title": "Movie", "website": "Example", "size": "1 MB", "format": "mp4",
            "status": "Completed", "folder": self._tmp.name, "file_path": str(self.media_file),
            "url": "https://example.test/movie",
        }
        entry.update(extra)
        self.widget.add_entry(entry)
        return self.widget.history[-1]

    def test_new_entry_gets_first_history_record_and_verified_column(self):
        entry = self._add_completed(verification_status="passed", file_sha256="aa")
        self.assertEqual(len(entry["verification_history"]), 1)
        item = self.widget.tree.topLevelItem(0)
        self.assertEqual(self.widget.tree.headerItem().text(6), "Verified")
        self.assertIn("Verified", item.text(6))

    def test_entry_without_verification_shows_dash(self):
        self._add_completed()
        self.assertEqual(self.widget.tree.topLevelItem(0).text(6), "\u2014")

    def test_reverify_selected_updates_entry_history_and_saves(self):
        entry = self._add_completed(verification_status="passed", file_sha256="aa")
        self.widget.tree.topLevelItem(0).setSelected(True)
        fake_result = {"available": True, "ok": True, "sha256": "bb", "size": 11}

        def run_now(fn, *args, on_done=None, on_error=None, **kwargs):
            on_done(fn(*args))

        with patch("history_widget.run_in_background", side_effect=run_now), \
                patch("media_tools.verify_media_file", return_value=fake_result), \
                patch.object(QMessageBox, "exec", return_value=0) as summary:
            self.widget._reverify_selected()

        self.assertEqual(entry["file_sha256"], "bb")
        self.assertEqual(len(entry["verification_history"]), 2)
        self.assertTrue(entry["verification_history"][-1]["changed"])
        self.assertEqual(self.widget._reverifying_ids, set())
        self.assertTrue(self.save_mock.called)
        summary.assert_called_once()

    def test_reverify_reports_missing_files_without_running(self):
        self._add_completed(file_path=str(Path(self._tmp.name) / "gone.mp4"))
        self.widget.tree.topLevelItem(0).setSelected(True)
        with patch("history_widget.run_in_background") as run, \
                patch.object(QMessageBox, "warning") as warning:
            self.widget._reverify_selected()
        run.assert_not_called()
        warning.assert_called_once()

    def test_reverify_requires_a_selection(self):
        self._add_completed()
        with patch("history_widget.run_in_background") as run, \
                patch.object(QMessageBox, "information") as info:
            self.widget._reverify_selected()
        run.assert_not_called()
        info.assert_called_once()

    def test_verification_history_dialog_lists_checks_newest_first(self):
        from history_widget import VerificationHistoryDialog
        entry = {
            "title": "Movie", "file_path": "/d/movie.mp4", "file_sha256": "ab" * 32,
            "verification_history": [
                {"checked_at": "2025-01-01 10:00", "status": "passed", "sha256": "aa" * 32, "error": None, "changed": False},
                {"checked_at": "2025-01-02 10:00", "status": "failed", "sha256": None, "error": "bad", "changed": False},
                {"checked_at": "2025-01-03 10:00", "status": "passed", "sha256": "bb" * 32, "error": None, "changed": True},
            ],
        }
        dialog = VerificationHistoryDialog(entry)
        tree = dialog.tree
        self.assertEqual(tree.topLevelItemCount(), 3)
        self.assertEqual(tree.topLevelItem(0).text(0), "2025-01-03 10:00")
        self.assertIn("changed", tree.topLevelItem(0).text(3))
        self.assertEqual(tree.topLevelItem(1).text(3), "bad")
        self.assertTrue(dialog.copy_sha_btn.isEnabled())

    def test_verification_history_dialog_handles_no_records(self):
        from history_widget import VerificationHistoryDialog
        dialog = VerificationHistoryDialog({"title": "Old"})
        self.assertEqual(dialog.tree.topLevelItemCount(), 1)
        self.assertFalse(dialog.copy_sha_btn.isEnabled())

    def test_export_report_writes_selected_completed_entries(self):
        self._add_completed(verification_status="passed", file_sha256="aa")
        self.widget.add_entry({"title": "Broken", "status": "Failed", "url": "https://example.test/x"})
        destination = Path(self._tmp.name) / "report.csv"
        with patch("history_widget.QFileDialog.getSaveFileName", return_value=(str(destination), "CSV (*.csv)")), \
                patch.object(QMessageBox, "information") as info:
            self.widget._export_verification_report()
        with open(destination, encoding="utf-8", newline="") as report:
            rows = list(csv.DictReader(report))
        self.assertEqual([row["title"] for row in rows], ["Movie"])
        self.assertEqual(rows[0]["status"], "passed")
        info.assert_called_once()

    def test_export_report_adds_extension_from_chosen_filter(self):
        self._add_completed(verification_status="passed", file_sha256="aa")
        base = Path(self._tmp.name) / "report"
        with patch("history_widget.QFileDialog.getSaveFileName", return_value=(str(base), "JSON (*.json)")), \
                patch.object(QMessageBox, "information"):
            self.widget._export_verification_report()
        self.assertTrue(base.with_suffix(".json").exists())

    def test_export_report_with_nothing_completed_does_not_prompt(self):
        self.widget.add_entry({"title": "Broken", "status": "Failed"})
        with patch("history_widget.QFileDialog.getSaveFileName") as dialog, \
                patch.object(QMessageBox, "information") as info:
            self.widget._export_verification_report()
        dialog.assert_not_called()
        info.assert_called_once()


class OptionsPanelVerificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_rules_round_trip_through_the_options_panel(self):
        from options_panel import OptionsPanel
        panel = OptionsPanel()
        defaults = panel.current_settings_dict()
        self.assertTrue(defaults["auto_verify_enabled"])
        self.assertEqual(defaults["auto_verify_scope"], "All media")
        self.assertEqual(defaults["auto_verify_max_size_mb"], 0)

        panel.apply_settings({
            "auto_verify_enabled": False, "auto_verify_scope": "Audio only", "auto_verify_max_size_mb": 250,
        })
        current = panel.current_settings_dict()
        self.assertFalse(current["auto_verify_enabled"])
        self.assertEqual(current["auto_verify_scope"], "Audio only")
        self.assertEqual(current["auto_verify_max_size_mb"], 250)
        self.assertFalse(panel.auto_verify_scope_combo.isEnabled())
        self.assertEqual(
            media_tools.verification_rules_from_settings(current),
            {"enabled": False, "max_size_mb": 250, "scope": "Audio only"},
        )

class VerificationFailureNotRetriedTests(unittest.TestCase):
    """Regression (M2): a verification failure used to be categorized
    by categorize_error(error_message), which inspected the raw ffmpeg
    decode error text. A "timeout" or "connection reset" substring
    inside it - both of which can appear in ffmpeg's output for a
    truncated or corrupt stream - would flag the failure as retryable
    and the queue would re-download the same URL, burning every
    configured retry attempt on a file whose decode had already failed
    one pass.

    Verification failures are now tagged with an explicit "verification"
    category that is defined as non-retryable (see
    constants.ERROR_CATEGORIES), and the queue_manager side supplies
    that category via a category_override kwarg to _complete_download.
    These tests exercise the QueueManager wiring: the item's stored
    error_category is "verification", not whatever the decode error
    text would otherwise have matched, and no auto-retry timer is
    scheduled."""

    def _setup_verifying_item(self):
        """Manager with one item in the "Verifying" state, a fake final
        path, and a registered abort event. Mirrors
        test_queue_manager.VerificationAbortTests._setup_verifying_item
        - kept as a separate helper rather than shared because the two
        test modules are independent and neither should have to import
        the other."""
        manager = QueueManager()
        manager.max_concurrent = 0
        item_id = manager.enqueue(
            "https://example.test/v", {}, "Example", ".", auto_start=False,
        )
        item = manager.queue_items[item_id]
        item["status"] = "Verifying"
        item["verification_status"] = "running"
        item["file_path"] = "/tmp/fake-verify.mp4"
        manager.active_count = 0
        if item_id in manager.pending_ids:
            manager.pending_ids.remove(item_id)
        manager._verification_aborts[item_id] = threading.Event()
        return manager, item_id

    def test_verification_failure_is_categorized_as_verification(self):
        manager, item_id = self._setup_verifying_item()
        item = manager.queue_items[item_id]
        with patch("persistence.update_stats"):
            manager._on_verified(
                item_id, 5.0,
                {"available": True, "ok": False,
                 "error": "Invalid data found when processing input"},
            )
        self.assertEqual(item["status"], "Failed")
        self.assertEqual(item["error_category"], "verification")
        self.assertEqual(item["error_title"], "Verification Failed")

    def test_override_wins_over_a_retryable_looking_decode_error(self):
        """The regression's exact shape: a decode error whose text
        contains a substring the pattern matcher would flag as
        transient. Without the override this would be categorized as
        "network" (retryable=True). With it, it must be "verification"
        (retryable=False)."""
        manager, item_id = self._setup_verifying_item()
        item = manager.queue_items[item_id]
        with patch("persistence.update_stats"):
            manager._on_verified(
                item_id, 5.0,
                {"available": True, "ok": False,
                 "error": "Connection reset by peer while decoding"},
            )
        self.assertEqual(item["error_category"], "verification")

    def test_override_wins_over_a_timeout_looking_decode_error(self):
        manager, item_id = self._setup_verifying_item()
        item = manager.queue_items[item_id]
        with patch("persistence.update_stats"):
            manager._on_verified(
                item_id, 5.0,
                {"available": True, "ok": False,
                 "error": "timeout waiting for the next segment"},
            )
        self.assertEqual(item["error_category"], "verification")

    def test_verification_failure_does_not_schedule_an_auto_retry(self):
        """End-to-end: the retry timer is the concrete thing that would
        re-download the file.

        T3: this test previously patched QTimer.singleShot, but
        _complete_download's retry path (via _schedule_retry) uses
        timer.start() on a QTimer instance, not QTimer.singleShot.
        Patching singleShot therefore observed nothing and the test
        passed trivially even when a retry WAS scheduled.

        Assert directly on manager._retry_timers, which is the
        registry _schedule_retry populates - the authoritative
        "is a retry queued for this item" signal."""
        manager, item_id = self._setup_verifying_item()
        with patch("persistence.update_stats"):
            manager._on_verified(
                item_id, 5.0,
                {"available": True, "ok": False,
                 "error": "timeout waiting for the next segment"},
            )
        self.assertNotIn(
            item_id, manager._retry_timers,
            "verification failure scheduled an auto-retry; the "
            "category_override is not being honoured",
        )

    def test_manual_retry_still_works_after_verification_failure(self):
        """The fix is specifically about *auto*-retry. Manual retry from
        the queue goes through retry_item, which doesn't consult the
        retryable flag - a user who sees "Verification Failed" and
        clicks Retry must still get a fresh attempt."""
        manager, item_id = self._setup_verifying_item()
        manager._start_worker = lambda iid: None  # type: ignore[method-assign]
        with patch("persistence.update_stats"):
            manager._on_verified(
                item_id, 5.0,
                {"available": True, "ok": False,
                 "error": "Invalid data found when processing input"},
            )
        item = manager.queue_items[item_id]
        self.assertEqual(item["status"], "Failed")
        self.assertEqual(item["error_category"], "verification")
        # retry_item re-enqueues a fresh copy and returns its id; it
        # doesn't consult error_category at all, which is what we want.
        new_id = manager.retry_item(item_id)
        self.assertIsNotNone(new_id)
        self.assertIn(new_id, manager.queue_items)

class _ProgressFakePopen:
    """Minimal Popen stand-in for verify_media_file tests.

    Returns the configured stdout/stderr on the first communicate()
    call, then raises TimeoutExpired on subsequent calls - same shape
    as the real poll loop's interaction with a long-running subprocess
    (the loop calls communicate(0.25) repeatedly until it returns)."""

    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = ""):
        self.returncode = returncode
        self._stdout = stdout
        self._stderr = stderr
        self._communicate_calls = 0
        self.terminated = False

    def communicate(self, timeout=None):
        self._communicate_calls += 1
        if self._communicate_calls == 1:
            return self._stdout, self._stderr
        raise subprocess.TimeoutExpired(cmd="ffmpeg", timeout=timeout or 0.25)

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.terminated = True


class VerificationTruncationTests(unittest.TestCase):
    """M3: verify_media_file must reject a file that was truncated at a
    packet boundary. Such a file decodes cleanly up to the cut and
    exits 0, so the return-code check alone lets it through.

    The check works by comparing what ffmpeg reports as the decoded
    position (`-progress pipe:1`, parsed by _parse_decoded_duration_us)
    against the container's declared duration (ffprobe, via
    _probe_container_duration). Both are best-effort: when either side
    is unavailable the check is skipped and the previous "decode
    succeeded = pass" behaviour applies."""

    FIXTURE_ROOT = Path(__file__).resolve().parent / ".test_truncation_data"

    def setUp(self):
        self.FIXTURE_ROOT.mkdir(exist_ok=True)
        self.media_file = self.FIXTURE_ROOT / "truncated.mp4"
        self.media_file.write_bytes(b"x" * 4096)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.FIXTURE_ROOT, ignore_errors=True)

    @staticmethod
    def _progress_output(final_seconds: float) -> str:
        """Build a plausible -progress stdout payload whose final
        out_time_us corresponds to `final_seconds`."""
        us = int(final_seconds * 1_000_000)
        return (
            "frame=1\n"
            "fps=0.00\n"
            f"out_time_us={us // 2}\n"
            "out_time_ms={}\n".format(us // 2)
            + "progress=continue\n"
            + "frame=2\n"
            f"out_time_us={us}\n"
            f"out_time_ms={us}\n"
            + "progress=end\n"
        )

    def test_truncated_file_is_rejected(self):
        """Container says 60s; decode stopped at 5s. Well past the
        tolerance, so this is the exact regression M3 describes: a
        file missing 92% of its content used to pass verification."""
        fake = _ProgressFakePopen(
            returncode=0, stdout=self._progress_output(5.0),
        )
        with patch("media_tools.find_ffmpeg", return_value="ffmpeg"), \
             patch("media_tools.subprocess.Popen", return_value=fake), \
             patch("media_tools._probe_container_duration", return_value=60.0):
            result = media_tools.verify_media_file(str(self.media_file))

        self.assertTrue(result["available"])
        self.assertFalse(result["ok"])
        self.assertIn("truncat", result["error"].lower())
        self.assertIn("5.0s", result["error"])
        self.assertIn("60.0s", result["error"])

    def test_intact_file_passes(self):
        """Decode reached the container duration. Tolerance of 2% of
        60s = 1.2s, so 60.0 vs 60.0 is comfortably a pass."""
        fake = _ProgressFakePopen(
            returncode=0, stdout=self._progress_output(60.0),
        )
        with patch("media_tools.find_ffmpeg", return_value="ffmpeg"), \
             patch("media_tools.subprocess.Popen", return_value=fake), \
             patch("media_tools._probe_container_duration", return_value=60.0):
            result = media_tools.verify_media_file(str(self.media_file))

        self.assertTrue(result["ok"])
        self.assertTrue(result["available"])
        self.assertIn("sha256", result)

    def test_decode_just_inside_tolerance_passes(self):
        """Container 60s, decoded 59.0s: 1s short, tolerance is
        max(1.0, 1.2) = 1.2s, so this is inside."""
        fake = _ProgressFakePopen(
            returncode=0, stdout=self._progress_output(59.0),
        )
        with patch("media_tools.find_ffmpeg", return_value="ffmpeg"), \
             patch("media_tools.subprocess.Popen", return_value=fake), \
             patch("media_tools._probe_container_duration", return_value=60.0):
            result = media_tools.verify_media_file(str(self.media_file))

        self.assertTrue(result["ok"])

    def test_decode_just_outside_tolerance_fails(self):
        """Same setup, decoded 58.5s: 1.5s short, past 1.2s tolerance."""
        fake = _ProgressFakePopen(
            returncode=0, stdout=self._progress_output(58.5),
        )
        with patch("media_tools.find_ffmpeg", return_value="ffmpeg"), \
             patch("media_tools.subprocess.Popen", return_value=fake), \
             patch("media_tools._probe_container_duration", return_value=60.0):
            result = media_tools.verify_media_file(str(self.media_file))

        self.assertFalse(result["ok"])

    def test_missing_container_duration_skips_the_check(self):
        """_probe_container_duration returning None (no ffprobe, or a
        file whose container doesn't declare a duration) means the
        truncation check can't run - verification falls back to the
        plain decode-succeeded result and passes."""
        fake = _ProgressFakePopen(
            returncode=0, stdout=self._progress_output(5.0),
        )
        with patch("media_tools.find_ffmpeg", return_value="ffmpeg"), \
             patch("media_tools.subprocess.Popen", return_value=fake), \
             patch("media_tools._probe_container_duration", return_value=None):
            result = media_tools.verify_media_file(str(self.media_file))

        self.assertTrue(result["ok"])

    def test_missing_progress_output_skips_the_check(self):
        """Some builds of ffmpeg might not emit progress; the file
        still decodes to completion and exits 0, so the check can't
        run and the plain decode-succeeded result applies."""
        fake = _ProgressFakePopen(returncode=0, stdout="")
        with patch("media_tools.find_ffmpeg", return_value="ffmpeg"), \
             patch("media_tools.subprocess.Popen", return_value=fake), \
             patch("media_tools._probe_container_duration", return_value=60.0):
            result = media_tools.verify_media_file(str(self.media_file))

        self.assertTrue(result["ok"])


class ParseDecodedDurationTests(unittest.TestCase):
    """Direct tests for the -progress parser, since its tolerances
    aren't obvious from the caller."""

    def test_extracts_last_out_time_us(self):
        stdout = (
            "out_time_us=1000000\nprogress=continue\n"
            "out_time_us=2500000\nprogress=continue\n"
            "out_time_us=5000000\nprogress=end\n"
        )
        self.assertEqual(media_tools._parse_decoded_duration_us(stdout), 5.0)

    def test_returns_none_when_no_progress_lines(self):
        self.assertIsNone(media_tools._parse_decoded_duration_us(""))
        self.assertIsNone(media_tools._parse_decoded_duration_us("frame=1\nprogress=end\n"))

    def test_returns_none_for_zero_or_negative(self):
        self.assertIsNone(media_tools._parse_decoded_duration_us("out_time_us=0\n"))
        self.assertIsNone(media_tools._parse_decoded_duration_us("out_time_us=-5\n"))

    def test_ignores_malformed_values(self):
        stdout = "out_time_us=not-a-number\nout_time_us=7500000\n"
        self.assertEqual(media_tools._parse_decoded_duration_us(stdout), 7.5)

if __name__ == "__main__":
    unittest.main()