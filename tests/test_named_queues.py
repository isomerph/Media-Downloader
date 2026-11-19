"""Named queues: each has its own parallel limit, pause switch and weekly time window."""
import json
import shutil
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import _qt_test_setup
_qt_test_setup.install_quiet_qt_handler()   # quiet Qt messages; imports also put src/ and src/ui on sys.path
from PySide6.QtWidgets import QApplication, QDialog, QMenu
from core import base
from core.base import SynchronousScheduler
from core.queue_manager import QueueManager, queue_window_open


def at(day_name_index, hhmm):
    """A datetime on a known week: 2026-11-16 is a Monday."""
    hour, minute = map(int, hhmm.split(":"))
    return datetime(2026, 11, 16 + day_name_index, hour, minute)


class QueueWindowTimeTests(unittest.TestCase):
    def test_no_window_is_always_open(self):
        self.assertTrue(queue_window_open({}, at(2, "03:00")))
        self.assertTrue(queue_window_open({"days": "mon"}, at(3, "03:00")))

    def test_same_day_window(self):
        spec = {"start": "09:00", "end": "17:00", "days": "weekdays"}
        self.assertTrue(queue_window_open(spec, at(0, "09:00")))
        self.assertFalse(queue_window_open(spec, at(0, "17:00")))
        self.assertFalse(queue_window_open(spec, at(5, "12:00")))          # Saturday

    def test_window_across_midnight_belongs_to_the_day_it_starts(self):
        spec = {"start": "22:00", "end": "06:00", "days": "fri"}
        self.assertTrue(queue_window_open(spec, at(4, "23:30")))           # Friday night
        self.assertTrue(queue_window_open(spec, at(5, "05:59")))           # Saturday early morning
        self.assertFalse(queue_window_open(spec, at(5, "06:00")))
        self.assertFalse(queue_window_open(spec, at(4, "05:00")))          # Friday early morning: Thursday's window
        self.assertFalse(queue_window_open(spec, at(2, "23:30")))

    def test_only_a_start_runs_to_the_end_of_the_day(self):
        spec = {"start": "20:00"}
        self.assertTrue(queue_window_open(spec, at(1, "23:59")))
        self.assertFalse(queue_window_open(spec, at(1, "19:59")))


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        patcher = patch.object(base, "HISTORY_PATH", self.tmp / "history.json")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_bad_input_is_cleaned(self):
        clean = base.normalize_queue_settings({
            "  Night   downloads ": {"max_concurrent": "3", "paused": 1, "days": "Mon, Wed", "start": "22:00", "end": "25:99"},
            "x": "not a dict",
            "Big": {"max_concurrent": 999, "days": "someday"},
        })
        self.assertEqual(clean["Night downloads"], {"max_concurrent": 3, "paused": True, "days": "mon,wed", "start": "22:00", "end": ""})
        self.assertNotIn("x", clean)
        self.assertEqual(clean["Big"]["days"], "daily")
        self.assertLessEqual(clean["Big"]["max_concurrent"], base.MAX_CONCURRENT_DOWNLOADS_CAP)

    def test_settings_round_trip_through_the_database(self):
        self.assertEqual(base.load_queue_settings(), {})
        self.assertTrue(base.save_queue_settings({"Slow": {"max_concurrent": 1}}))
        self.assertEqual(base.load_queue_settings()["Slow"]["max_concurrent"], 1)


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        patcher = patch.object(base, "HISTORY_PATH", self.tmp / "history.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.m = QueueManager(scheduler=SynchronousScheduler())
        self.m.max_concurrent = 5
        self.m.max_concurrent_per_domain = 5
        self.started = []
        starter = patch.object(self.m, "_start_worker", lambda item_id: self.started.append(item_id))
        starter.start()
        self.addCleanup(starter.stop)

    def _add(self, n, queue=None):
        return self.m.enqueue(f"https://example.com/{n}", {}, f"t{n}", str(self.tmp), queue=queue)

    def test_paused_queue_holds_its_items_while_others_run(self):
        self.m.set_queue_settings({"Later": {"paused": True}})
        later, now = self._add(1, "Later"), self._add(2)
        self.assertEqual(self.started, [now])
        self.m.set_queue_settings({"Later": {"paused": False}})
        self.assertEqual(self.started, [now, later])

    def test_per_queue_limit(self):
        self.m.set_queue_settings({"Slow": {"max_concurrent": 1}})
        ids = [self._add(i, "Slow") for i in range(3)]
        other = self._add(9)
        self.assertEqual(self.started, [ids[0], other])
        self.assertEqual(self.m.queue_items[ids[1]]["status"], "Queued")

    def test_closed_window_holds_and_open_window_runs(self):
        with patch("core.queue_manager.queue_window_open", return_value=False):
            self.m.set_queue_settings({"Night": {"start": "22:00", "end": "06:00"}})
            item = self._add(1, "Night")
            self.assertEqual(self.started, [])
        with patch("core.queue_manager.queue_window_open", return_value=True):     # not the real clock
            self.m._try_start_next()
        self.assertEqual(self.started, [item])

    def test_move_an_item_to_another_queue_and_summary(self):
        self.m.set_queue_settings({"Later": {"paused": True}})
        item = self._add(1)
        self.assertEqual(self.started, [item])
        waiting = self._add(2, "Later")
        summary = {row["name"]: row for row in self.m.queue_summary()}
        self.assertEqual(summary["Later"]["queued"], 1)
        self.assertEqual(summary["Default"]["downloading"], 1)
        self.assertFalse(summary["Later"]["open"])
        self.assertTrue(self.m.set_item_queue(waiting, "Default"))
        self.assertEqual(self.started, [item, waiting])
        self.assertFalse(self.m.set_item_queue(item, "Later"))        # already downloading: stays put

    def test_queue_survives_save_and_restore(self):
        self.m.set_queue_settings({"Later": {"paused": True}})
        self._add(1, "Later")
        self.assertTrue(self.m.save_state())
        fresh = QueueManager(scheduler=SynchronousScheduler())
        with patch.object(fresh, "_start_worker", lambda item_id: None):
            fresh.restore_state(fresh.load_saved_state())
        self.assertEqual([i["queue"] for i in fresh.queue_items.values()], ["Later"])


class ApiTests(unittest.TestCase):
    def test_queues_can_be_read_and_replaced_and_downloads_carry_their_queue(self):
        from core import integration as integ
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        with patch.object(base, "HISTORY_PATH", tmp / "history.json"):
            manager = QueueManager(scheduler=SynchronousScheduler())
            added = []

            class Backend(integ.ApiBackend):
                version = "t"

                def manager(self):
                    return manager

                def add_urls(self, urls, folder, sha256="", queue=""):
                    added.append(queue)
                    return [manager.enqueue(u, {}, u, str(tmp), queue=queue) for u in urls]

            service = integ.ApiService(Backend(), "t" * 32)
            headers = {"host": "127.0.0.1:8765", "authorization": "Bearer " + "t" * 32}

            def call(method, path, body=None):
                status, payload = service.handle(method, path, headers, json.dumps(body).encode() if body is not None else b"")
                return status, payload

            with patch.object(manager, "_start_worker", lambda item_id: None):
                code, data = call("PUT", "/v1/queues", {"queues": {"Night": {"max_concurrent": 2, "days": "weekend"}}})
                self.assertEqual(code, 200)
                self.assertEqual({q["name"] for q in data["queues"]}, {"Default", "Night"})
                self.assertEqual(call("PUT", "/v1/queues", {"queues": "no"})[0], 400)
                code, data = call("POST", "/v1/downloads", {"url": "https://example.com/a", "queue": "Night"})
                self.assertEqual(code, 200)
                self.assertEqual(data["items"][0]["queue"], "Night")
                self.assertEqual(added, ["Night"])
                self.assertEqual(call("GET", "/v1/queues")[1]["queues"][1]["settings"]["max_concurrent"], 2)


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_dialog_edits_and_returns_clean_settings(self):
        from dialogs import QueuesDialog
        dialog = QueuesDialog({"Night": {"max_concurrent": 2, "paused": True, "days": "weekend", "start": "22:00", "end": "06:00"}})
        self.assertEqual(dialog.table.rowCount(), 2)                       # Default + Night
        self.assertEqual(dialog.table.item(0, 0).text(), "Default")
        dialog._add_row("Slow", {})
        dialog.table.item(2, 3).setText("garbage")                       # bad days fall back to daily
        dialog.table.cellWidget(2, 1).setValue(1)
        got = dialog.settings()
        self.assertEqual(got["Night"], {"max_concurrent": 2, "paused": True, "days": "weekend", "start": "22:00", "end": "06:00"})
        self.assertEqual(got["Slow"]["days"], "daily")
        self.assertEqual(got["Slow"]["max_concurrent"], 1)
        dialog.table.selectRow(1)
        dialog._remove_selected()
        self.assertNotIn("Night", dialog.settings())
        dialog.table.selectRow(0)
        dialog._remove_selected()
        self.assertEqual(dialog.table.item(0, 0).text(), "Default")       # the default queue cannot be removed

    def test_queues_button_saves_the_dialog_result(self):
        from lists import QueueWidget
        manager = QueueManager(scheduler=SynchronousScheduler())
        widget = QueueWidget(manager, lambda: False)
        with patch("dialogs.QueuesDialog.exec", return_value=QDialog.Accepted), \
                patch("dialogs.QueuesDialog.settings", return_value={"Later": {"paused": True}}), \
                patch("core.queue_manager.save_queue_settings", return_value=True):
            widget.queues_btn.click()
        self.assertTrue(manager.queue_settings["Later"]["paused"])

    def test_move_to_queue_menu_lists_queues_and_moves_the_item(self):
        from lists import QueueWidget
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        with patch.object(base, "HISTORY_PATH", tmp / "history.json"):
            manager = QueueManager(scheduler=SynchronousScheduler())
            manager.queue_settings = {"Later": {"paused": True}}
            with patch.object(manager, "_start_worker", lambda item_id: None):
                item_id = manager.enqueue("https://example.com/a", {}, "a", str(tmp), queue="Later")
                widget = QueueWidget(manager, lambda: False)
                menu = QMenu()
                widget._add_queue_menu(menu, item_id, manager.queue_items[item_id])
                submenu = menu.actions()[0].menu()
                labels = [a.text() for a in submenu.actions()]
                self.assertEqual(labels, ["Default", "\u2713 Later"])
                submenu.actions()[0].trigger()
                self.assertEqual(manager.queue_items[item_id]["queue"], "Default")


if __name__ == "__main__":
    unittest.main()
