"""History and queue state live in SQLite; old JSON files are imported once."""
import json
import shutil
import gc
import warnings
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from core import base


class Storage(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        for name, file in (("HISTORY_PATH", "h.json"), ("QUEUE_STATE_PATH", "q.json")):
            p = patch.object(base, name, self.dir / file)
            p.start()
            self.addCleanup(p.stop)

    def test_round_trip_keeps_order_and_content(self):
        rows = [{"id": str(i), "title": f"t{i}", "url": f"https://x/{i}", "status": "Completed"} for i in range(5)]
        self.assertTrue(base.save_history(rows))
        self.assertEqual(base.load_history(), rows)

    def test_more_than_the_old_thousand_entry_cap_survives(self):
        rows = [{"id": str(i), "title": "t"} for i in range(2500)]
        base.save_history(rows)
        self.assertEqual(len(base.load_history()), 2500)

    def test_limit_keeps_newest(self):
        with patch.object(base, "HISTORY_LIMIT_ROWS", 3):
            base.save_history([{"id": str(i)} for i in range(10)])
            self.assertEqual([e["id"] for e in base.load_history()], ["7", "8", "9"])
            base.append_history({"id": "10"})
            self.assertEqual([e["id"] for e in base.load_history()], ["8", "9", "10"])

    def test_legacy_json_is_imported_once_and_kept_as_backup(self):
        legacy = [{"id": "a", "title": "old"}, "junk", {"id": "b"}]
        (self.dir / "h.json").write_text(json.dumps(legacy), encoding="utf-8")
        self.assertEqual([e["id"] for e in base.load_history()], ["a", "b"])
        self.assertTrue((self.dir / "h.json.migrated").exists())
        self.assertFalse((self.dir / "h.json").exists())
        base.save_history([{"id": "z"}])
        (self.dir / "h.json").write_text(json.dumps(legacy), encoding="utf-8")   # a stale copy must not come back
        self.assertEqual([e["id"] for e in base.load_history()], ["z"])

    def test_deleting_everything_stays_empty(self):
        base.save_history([{"id": "a"}])
        base.save_history([])
        self.assertEqual(base.load_history(), [])

    def test_concurrent_appends_lose_nothing(self):
        results = []

        def work(n):
            for i in range(20):
                results.append(base.append_history({"id": f"{n}-{i}"}))
        threads = [threading.Thread(target=work, args=(n,)) for n in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertTrue(all(results))
        self.assertEqual(len(base.load_history()), 80)

    def test_concurrent_saves_and_appends_never_fail(self):
        results = []

        def appender():
            for i in range(25):
                results.append(base.append_history({"id": f"a{i}"}))

        def saver():
            for i in range(10):
                results.append(base.save_history([{"id": f"s{i}"}]))
        threads = [threading.Thread(target=appender) for _ in range(3)] + [threading.Thread(target=saver)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertTrue(all(results))

    def test_setup_reporting_locked_is_retried_not_lost(self):
        import sqlite3
        real, calls = base._init_connection, []

        def flaky(conn, write):
            calls.append(1)
            if len(calls) <= 3:
                raise sqlite3.OperationalError("database is locked")
            return real(conn, write)
        with patch.object(base, "_init_connection", flaky):
            self.assertTrue(base.append_history({"id": "x"}))
        self.assertGreater(len(calls), 3)
        self.assertEqual([e["id"] for e in base.load_history()], ["x"])

    def test_no_connection_is_left_open(self):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            base.save_history([{"id": "a"}])
            base.load_history()
            base.append_history({"id": "b"})
            base._store_queue_state({"schema_version": base.QUEUE_STATE_SCHEMA_VERSION, "items": {}, "pending": []})
            base.load_queue_state()
            (self.dir / "mdu.sqlite3").write_bytes(b"not a database" * 50)     # the open-then-fail path
            base.load_history()
            gc.collect()
        self.assertEqual([str(w.message) for w in caught if issubclass(w.category, ResourceWarning)], [])

    def test_queue_state_round_trip_and_clear(self):
        self.assertIsNone(base.load_queue_state())
        state = {"schema_version": base.QUEUE_STATE_SCHEMA_VERSION, "items": {"item1": {"url": "u", "options": {}}}, "pending": []}
        base._store_queue_state(state)
        loaded = base.load_queue_state()
        self.assertEqual(loaded["items"]["item1"]["url"], "u")
        base.clear_queue_state()
        self.assertIsNone(base.load_queue_state())

    def test_queue_state_legacy_json_import(self):
        state = {"schema_version": base.QUEUE_STATE_SCHEMA_VERSION, "items": {"item1": {"url": "u", "options": {}}}, "pending": []}
        (self.dir / "q.json").write_text(json.dumps(state), encoding="utf-8")
        self.assertEqual(base.load_queue_state()["items"]["item1"]["url"], "u")
        self.assertTrue((self.dir / "q.json.migrated").exists())

    def test_corrupt_database_does_not_crash(self):
        (self.dir / "mdu.sqlite3").write_bytes(b"not a database" * 50)
        self.assertEqual(base.load_history(), [])
        self.assertIsNone(base.load_queue_state())


class DatabaseRepairTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)
        patcher = patch.object(base, "HISTORY_PATH", self.tmp / "history.json")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_healthy_database_passes_and_missing_one_is_fine(self):
        self.assertTrue(base.check_database()["ok"])
        base.append_history({"id": "a", "date": "2026-01-01", "status": "done", "url": "u", "title": "t"})
        report = base.check_database()
        self.assertTrue(report["ok"])
        self.assertEqual(report["history_rows"], 1)

    def test_damaged_database_is_reported_and_rebuilt_keeping_readable_rows(self):
        for i in range(300):
            base.append_history({"id": str(i), "date": "2026-01-01", "status": "done", "url": f"u{i}", "title": "t" * 200})
        path = base._db_path()
        data = bytearray(path.read_bytes())
        data[len(data) // 2: len(data) // 2 + 4096] = b"\x00" * 4096        # wreck the middle of the file
        path.write_bytes(bytes(data))
        for side in ("-wal", "-shm"):
            Path(str(path) + side).unlink(missing_ok=True)
        self.assertFalse(base.check_database()["ok"])
        result = base.rebuild_database()
        self.assertTrue(result["ok"])
        self.assertTrue(Path(result["backup"]).exists())
        self.assertTrue(base.check_database()["ok"])
        self.assertEqual(len(base.load_history()), result["kept_history"])
        self.assertGreater(result["kept_history"], 0)


class DatabaseCliTests(unittest.TestCase):
    def test_db_check_and_rebuild_switches(self):
        import io
        from contextlib import redirect_stdout
        from core.integration import cli_main
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        with patch.object(base, "HISTORY_PATH", tmp / "history.json"):
            base.append_history({"id": "a", "date": "d", "status": "done", "url": "u", "title": "t"})
            for flag in ("--db-check", "--db-rebuild"):
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(cli_main([flag]), 0)
                self.assertTrue(out.getvalue().strip())
            self.assertEqual(len(base.load_history()), 1)


if __name__ == "__main__":
    unittest.main()
