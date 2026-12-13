import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import _testkit  # noqa: F401
from core.downloads.explain import explain_item


def codes(item, **ctx):
    return [r["code"] for r in explain_item(item, ctx)]


class ExplainTests(unittest.TestCase):
    def test_queued_reasons(self):
        self.assertEqual(codes({"status": "Queued"}, queue_paused=True), ["queue_paused"])
        self.assertEqual(codes({"status": "Queued", "waiting_for": "disk space"}), ["low_disk"])
        self.assertEqual(codes({"status": "Queued"}, active_count=2, max_concurrent=2), ["concurrency_limit"])
        self.assertEqual(codes({"status": "Queued"}, domain_active=2, max_per_domain=2), ["domain_limit"])
        self.assertEqual(codes({"status": "Queued"}, active_count=1, max_concurrent=2), ["next_in_line"])

    def test_downloading_reasons(self):
        self.assertEqual(codes({"status": "Downloading", "speed": 10}), ["normal"])
        self.assertEqual(codes({"status": "Downloading"}, quiet_for=45, stall_timeout=90), ["no_data"])
        self.assertEqual(codes({"status": "Downloading"}, quiet_for=5), ["normal"])
        self.assertEqual(codes({"status": "Downloading", "speed": 950_000}, speed_limit=1_000_000), ["speed_limit"])
        self.assertEqual(codes({"status": "Downloading", "speed": 100_000}, speed_limit=1_000_000), ["normal"])

    def test_other_states_and_privacy(self):
        self.assertEqual(codes({"status": "Verifying"}), ["verifying"])
        self.assertEqual(codes({"status": "Paused"}), ["paused"])
        text = explain_item({"status": "Failed", "error_title": "Network Error", "retry_count": 3})[0]["text"]
        self.assertIn("Network Error", text)
        for reason in explain_item({"status": "Queued", "url": "https://secret.example/x?token=1", "title": "Secret"}):
            self.assertNotIn("secret", reason["text"].lower())


class ScopeTests(unittest.TestCase):
    def test_view_only_and_device_tokens_can_read_but_not_write_them(self):
        from core.net.pairing import device_allowed, read_only_allowed

        for check in (read_only_allowed, device_allowed):
            self.assertTrue(check("GET", "/downloads/abc/activity"))
            self.assertTrue(check("GET", "/downloads/abc/explain"))
            self.assertFalse(check("POST", "/downloads/abc/explain"))
            self.assertFalse(check("DELETE", "/downloads/abc/activity"))


class ActivityDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_dialog_lists_reasons_and_redacted_events(self):
        from ui.dialogs.activity_dialog import ActivityDialog, report_text

        events = [
            {"time": 0, "kind": "queued", "text": "Added to the queue"},
            {"time": 5, "kind": "failed", "text": "HTTP Error 503", "category": "network"},
            {"time": 6, "kind": "made-up", "text": ""},
        ]
        reasons = [{"code": "next_in_line", "text": "It starts as soon as a slot is free."}]
        text = report_text(reasons, events)
        self.assertIn("Right now", text)
        self.assertIn("[network]: HTTP Error 503", text)
        self.assertIn("Note", text)
        dialog = ActivityDialog(reasons, events)
        self.assertEqual(dialog.text.toPlainText(), text)
        self.assertTrue(dialog.text.isReadOnly())
        dialog.deleteLater()
        self.assertIn("Nothing has been recorded", report_text([], []))


class TimerStopRaceTests(unittest.TestCase):
    def test_two_threads_stopping_one_timer_do_not_raise(self):
        import threading

        from core.base import SynchronousScheduler
        from core.events import PeriodicTimer

        errors = []

        def stopper(timer):
            try:
                for _ in range(200):
                    timer.stop()
            except Exception as error:  # noqa: BLE001
                errors.append(error)

        for _ in range(20):
            timer = PeriodicTimer(0.001, lambda: None, SynchronousScheduler())
            timer.start()
            threads = [threading.Thread(target=stopper, args=(timer,)) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
