"""Durability: what the saved files look like after a crash, a full disk, corruption or an old version.

The promise (docs/THREAT_MODEL.md, "The queue and history"): a failed or interrupted save never replaces a good file
with a bad one, a damaged file is set aside rather than deleted, and an old or future format loads without raising.
"""

import errno
import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _testkit  # noqa: F401  (puts src/ on sys.path)
from core import base


class Isolated(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        for name, file in (
            ("HISTORY_PATH", "h.json"),
            ("QUEUE_STATE_PATH", "q.json"),
            ("CONFIG_PATH", "config.json"),
            ("CONFIG_BACKUP_PATH", "config.json.bak"),
        ):
            p = patch.object(base, name, self.dir / file)
            p.start()
            self.addCleanup(p.stop)

    def leftovers(self):
        return sorted(p.name for p in self.dir.iterdir() if p.name.endswith(".tmp"))


class AtomicWriteTests(Isolated):
    def setUp(self):
        super().setUp()
        self.path = self.dir / "data.json"
        self.assertTrue(base._atomic_write_json(self.path, {"v": 1}))

    def read(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def test_a_full_disk_while_writing_keeps_the_old_file(self):
        with patch("core.base.os.fsync", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            self.assertFalse(base._atomic_write_json(self.path, {"v": 2}))
        self.assertEqual(self.read(), {"v": 1})
        self.assertEqual(self.leftovers(), [])

    def test_a_failure_at_the_final_swap_keeps_the_old_file(self):
        with patch("core.base.os.replace", side_effect=OSError(errno.EACCES, "denied")):
            self.assertFalse(base._atomic_write_json(self.path, {"v": 2}))
        self.assertEqual(self.read(), {"v": 1})
        self.assertEqual(self.leftovers(), [])

    def test_data_that_cannot_be_saved_keeps_the_old_file(self):
        self.assertFalse(base._atomic_write_json(self.path, {"v": object()}))
        self.assertEqual(self.read(), {"v": 1})
        self.assertEqual(self.leftovers(), [])

    def test_a_crash_in_the_middle_leaves_a_stale_temp_that_the_next_save_replaces(self):
        stale = self.dir / f"data.json.{__import__('os').getpid()}.tmp"
        stale.write_text('{"v": 99, "half', encoding="utf-8")  # what a crash leaves behind
        self.assertEqual(self.read(), {"v": 1})
        self.assertTrue(base._atomic_write_json(self.path, {"v": 3}))
        self.assertEqual(self.read(), {"v": 3})
        self.assertEqual(self.leftovers(), [])

    def test_the_previous_version_is_kept_as_a_backup(self):
        self.assertTrue(base._atomic_write_json(self.path, {"v": 2}))
        self.assertEqual(json.loads((self.dir / "data.json.bak").read_text(encoding="utf-8")), {"v": 1})

    def test_an_unwritable_folder_reports_failure(self):
        blocker = self.dir / "file"
        blocker.write_text("x", encoding="utf-8")
        self.assertFalse(base._atomic_write_json(blocker / "sub" / "data.json", {"v": 1}))


class SettingsFileTests(Isolated):
    def test_a_missing_or_damaged_file_gives_defaults_not_an_error(self):
        self.assertEqual(base.load_settings(), {})
        for text in ("", "{", '{"folder": "/x"', "null", "[1, 2]", '"text"', "\x00\x00\x00"):
            base.CONFIG_PATH.write_text(text, encoding="utf-8")
            self.assertEqual(base.load_settings(), {}, repr(text))

    def test_a_damaged_file_can_be_restored_from_the_backup(self):
        base.save_settings({"folder": "/a"})
        base.save_settings({"folder": "/b"})  # the first one is now the backup
        base.CONFIG_PATH.write_text('{"folder": "/b"', encoding="utf-8")  # a torn write
        self.assertTrue(base.restore_config_backup())
        self.assertEqual(base.load_settings().get("folder"), "/a")

    def test_restore_without_a_backup_changes_nothing(self):
        base.CONFIG_PATH.write_text('{"folder": "/keep"}', encoding="utf-8")
        self.assertFalse(base.restore_config_backup())
        self.assertEqual(json.loads(base.CONFIG_PATH.read_text(encoding="utf-8")), {"folder": "/keep"})

    def test_a_failed_save_leaves_the_settings_that_were_there(self):
        base.save_settings({"folder": "/a"})
        with patch("core.base.os.replace", side_effect=OSError(errno.ENOSPC, "full")):
            base.save_settings({"folder": "/b"})
        self.assertEqual(base.load_settings().get("folder"), "/a")

    def test_old_and_future_versions_load(self):
        for version in (None, 0, 1, 2, 99, -1, "x"):
            raw = {"folder": "/x"} if version is None else {"folder": "/x", "schema_version": version}
            base.CONFIG_PATH.write_text(json.dumps(raw), encoding="utf-8")
            loaded = base.load_settings()
            self.assertEqual(loaded.get("folder"), "/x", version)

    def test_wrong_types_fall_back_to_defaults(self):
        defaults = base.validate_settings({})
        base.CONFIG_PATH.write_text(
            json.dumps({"max_retries": "many", "folder": 5, "api_port": [1], "media_type": "film"}), encoding="utf-8"
        )
        loaded = base.load_settings()
        for key in ("max_retries", "api_port", "media_type"):
            self.assertEqual(loaded[key], defaults[key], key)


class QueueStateTests(Isolated):
    ITEM = {"status": "Queued", "url": "https://x/1", "title": "One", "options": {}, "folder": "/d", "website": "x"}

    def test_a_saved_queue_comes_back(self):
        self.assertTrue(base.save_queue_state({"a": dict(self.ITEM)}, ["a"]))
        state = base.load_queue_state()
        self.assertEqual(list(state["items"]), ["a"])
        self.assertEqual(state["pending_ids"], ["a"])

    def test_no_state_is_none_not_an_error(self):
        self.assertIsNone(base.load_queue_state())

    def test_finished_items_are_not_restored_and_unrestorable_ones_are_dropped_quietly(self):
        base.save_queue_state({"a": dict(self.ITEM), "b": {**self.ITEM, "status": "Done"}}, ["a"])
        self.assertEqual(list(base.load_queue_state()["items"]), ["a"])
        migrated = base.migrate_queue_state({"items": {"x": "junk", "y": 5, "z": dict(self.ITEM)}})
        self.assertEqual(list(migrated["items"]), ["z"])

    def test_old_future_and_broken_versions_migrate_without_raising(self):
        for version in (None, 0, 1, 7, -3, "x", 1.5, [1]):
            state = {"items": {"a": dict(self.ITEM)}, "pending_ids": ["a"]}
            if version is not None:
                state["schema_version"] = version
            migrated = base.migrate_queue_state(state)
            self.assertIn("items", migrated, version)
        for bad in ({"items": None}, {"items": []}, {"items": "x"}, {}):
            self.assertEqual(base.migrate_queue_state(dict(bad)).get("items", {}), {})

    def test_a_pending_list_that_names_missing_items_is_cleaned(self):
        migrated = base.migrate_queue_state({"items": {"a": dict(self.ITEM)}, "pending_ids": ["a", "ghost", 5, None]})
        self.assertEqual(migrated["pending_ids"], ["a"])

    def test_a_failed_save_keeps_the_previous_queue(self):
        base.save_queue_state({"a": dict(self.ITEM)}, ["a"])
        with patch("core.base.db_session", side_effect=sqlite3.OperationalError("database or disk is full")):
            self.assertFalse(base.save_queue_state({"b": dict(self.ITEM)}, ["b"]))
        self.assertEqual(list(base.load_queue_state()["items"]), ["a"])

    def test_private_items_are_never_written(self):
        base.save_queue_state({"a": {**self.ITEM, "private": True}, "b": dict(self.ITEM)}, ["a", "b"])
        state = base.load_queue_state()
        self.assertEqual(list(state["items"]), ["b"])
        self.assertEqual(state["skipped_private"], 1)


class DatabaseDamageTests(Isolated):
    def test_garbage_in_place_of_the_database_gives_empty_history_and_no_crash(self):
        base.save_history([{"id": "a", "title": "kept"}])
        db = base._db_path()
        base._SCHEMA_READY.discard(str(db))
        base._SCHEMA_READY.clear()
        db.write_bytes(b"this is not a database" * 200)
        for suffix in ("-wal", "-shm"):
            (db.with_name(db.name + suffix)).unlink(missing_ok=True)
        self.assertEqual(base.load_history(), [])
        self.assertIsNone(base.load_queue_state())

    def test_rebuild_sets_the_damaged_file_aside_and_keeps_what_it_can_read(self):
        base.save_history([{"id": "a", "title": "one"}, {"id": "b", "title": "two"}])
        base.save_queue_state({"q": dict(QueueStateTests.ITEM)}, ["q"])
        result = base.rebuild_database()
        self.assertTrue(result["ok"], result)
        self.assertEqual([e["id"] for e in base.load_history()], ["a", "b"])
        self.assertEqual(list(base.load_queue_state()["items"]), ["q"])
        self.assertTrue(Path(result["backup"]).exists() or result["backup"] == "")

    def test_rebuilding_a_truly_broken_file_keeps_it_as_a_corrupt_copy(self):
        base.save_history([{"id": "a"}])
        db = base._db_path()
        base._SCHEMA_READY.clear()
        db.write_bytes(b"\x00" * 5000)
        for suffix in ("-wal", "-shm"):
            db.with_name(db.name + suffix).unlink(missing_ok=True)
        result = base.rebuild_database()
        self.assertTrue(result["ok"], result)
        self.assertTrue(any(".corrupt-" in p.name for p in self.dir.iterdir()))
        self.assertEqual(base.load_history(), [])  # nothing readable survived, but the app starts


def test_export_payload_carries_subscriptions_and_site_rules():
    from core.system import comprehensive_export as ce

    raw = {
        "schema_version": 1,
        "subscriptions": [{"id": "a"}],
        "site_rules": [{"host": "x.org"}],
        "queue_settings": {"Night": {"max_concurrent": 1}},
    }
    import json
    import os
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "e.json")
        with open(path, "w") as f:
            json.dump(raw, f)
        ok, _, payload = ce.load_export_file(path)
    assert ok and payload["subscriptions"] == [{"id": "a"}] and payload["site_rules"] == [{"host": "x.org"}]
    assert "Subscriptions: 1" in ce.describe_payload(payload)
    assert payload["queue_settings"] == {"Night": {"max_concurrent": 1}} and "Queues: 1" in ce.describe_payload(payload)


if __name__ == "__main__":
    unittest.main()
