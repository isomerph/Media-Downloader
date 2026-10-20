"""
Unit tests for persistence.py's pure validate/migrate/normalize logic -
the functions most likely to silently regress and change on-disk
behavior for existing users' settings/queue-state/cookie-profile files.

File I/O (load_settings/save_settings/etc.) is exercised indirectly by
pointing the relevant constants.*_PATH at a temp directory rather than
mocked out entirely, so a real round-trip through disk is still covered.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import persistence
from persistence import (
    validate_settings, migrate_settings, migrate_queue_state, normalize_cookie_profile,
)


class ValidateSettingsTests(unittest.TestCase):
    def test_empty_input_gets_defaults(self):
        result = validate_settings({})
        self.assertEqual(result["media_type"], "video")
        self.assertEqual(result["container"], "Auto")
        self.assertEqual(result["max_concurrent_downloads"], 2)
        self.assertTrue(result["avoid_overwrite"])
        self.assertTrue(result["retry_network"])
        self.assertTrue(result["retry_fragments"])
        self.assertFalse(result["retry_postprocessing"])
        self.assertEqual(result["retry_delay_seconds"], 5)
        self.assertTrue(result["resume_partial_downloads"])

    def test_retry_policy_values_are_validated(self):
        result = validate_settings({
            "retry_http": False, "retry_delay_seconds": 12,
            "retry_delay_schedule": "2, 5, 15", "resume_partial_downloads": False,
        })
        self.assertFalse(result["retry_http"])
        self.assertEqual(result["retry_delay_seconds"], 12)
        self.assertEqual(result["retry_delay_schedule"], "2, 5, 15")
        self.assertFalse(result["resume_partial_downloads"])

    def test_valid_values_pass_through(self):
        result = validate_settings({"media_type": "audio", "mp3_quality": "320 kbps"})
        self.assertEqual(result["media_type"], "audio")
        self.assertEqual(result["mp3_quality"], "320 kbps")

    def test_invalid_enum_value_falls_back_to_default(self):
        result = validate_settings({"media_type": "not-a-real-type"})
        self.assertEqual(result["media_type"], "video")

    def test_out_of_range_concurrency_falls_back_to_default(self):
        result = validate_settings({"max_concurrent_downloads": 999})
        self.assertEqual(result["max_concurrent_downloads"], 2)

    def test_wrong_type_for_string_field_falls_back(self):
        result = validate_settings({"proxy": 12345})
        self.assertEqual(result["proxy"], "")

    def test_booleans_coerced(self):
        result = validate_settings({"dark_mode": "yes"})
        # bool("yes") is True in Python - confirms the coercion, not a
        # strict type check, which is the actual (lenient) behavior here.
        self.assertIs(result["dark_mode"], True)

    def test_schema_version_always_current(self):
        result = validate_settings({"schema_version": 0})
        self.assertEqual(result["schema_version"], persistence.SETTINGS_SCHEMA_VERSION)


class AudioSettingsTests(unittest.TestCase):
    def test_new_audio_formats_are_accepted(self):
        for fmt in ("Auto", "MP3", "M4A", "AAC", "Opus", "Vorbis", "FLAC", "WAV"):
            self.assertEqual(validate_settings({"audio_format": fmt})["audio_format"], fmt)

    def test_legacy_webm_migrates_to_opus(self):
        self.assertEqual(validate_settings({"audio_format": "WebM"})["audio_format"], "Opus")

    def test_unknown_audio_format_falls_back_to_mp3(self):
        self.assertEqual(validate_settings({"audio_format": "Wavpack"})["audio_format"], "MP3")

    def test_expanded_bitrates_accepted_including_auto(self):
        for b in ("Auto", "64 kbps", "96 kbps", "160 kbps", "320 kbps"):
            self.assertEqual(validate_settings({"mp3_quality": b})["mp3_quality"], b)

    def test_unknown_bitrate_falls_back_to_192(self):
        self.assertEqual(validate_settings({"mp3_quality": "1 Mbps"})["mp3_quality"], "192 kbps")


class SubtitleSettingsTests(unittest.TestCase):
    def test_multi_language_string_preserved(self):
        self.assertEqual(validate_settings({"sub_lang": "en,ur,ar"})["sub_lang"], "en,ur,ar")

    def test_blank_language_falls_back_to_english(self):
        self.assertEqual(validate_settings({"sub_lang": "   "})["sub_lang"], "en")

    def test_non_string_language_falls_back_to_english(self):
        self.assertEqual(validate_settings({"sub_lang": ["en"]})["sub_lang"], "en")


class MigrateSettingsTests(unittest.TestCase):
    def test_non_dict_input_returns_empty(self):
        self.assertEqual(migrate_settings("not a dict"), {})
        self.assertEqual(migrate_settings(None), {})

    def test_missing_schema_version_treated_as_zero_and_bumped(self):
        result = migrate_settings({"folder": "/tmp"})
        self.assertEqual(result["schema_version"], persistence.SETTINGS_SCHEMA_VERSION)

    def test_negative_schema_version_treated_as_zero(self):
        result = migrate_settings({"schema_version": -5})
        self.assertEqual(result["schema_version"], persistence.SETTINGS_SCHEMA_VERSION)

    def test_current_schema_version_left_alone(self):
        current = persistence.SETTINGS_SCHEMA_VERSION
        result = migrate_settings({"schema_version": current, "folder": "/tmp"})
        self.assertEqual(result["folder"], "/tmp")


class MigrateQueueStateTests(unittest.TestCase):
    def test_drops_items_missing_url(self):
        state = {"items": {"a": {"options": {}}}, "pending_ids": []}
        result = migrate_queue_state(state)
        self.assertEqual(result["items"], {})

    def test_drops_items_missing_options_key(self):
        state = {"items": {"a": {"url": "https://x.com"}}, "pending_ids": []}
        result = migrate_queue_state(state)
        self.assertEqual(result["items"], {})

    def test_keeps_well_formed_items(self):
        state = {
            "items": {"a": {
                "url": "https://x.com", "options": {"format": "best"},
                "video_id": "video-1", "download_settings": {"quality": "1080p"},
                "retry_policy": {"retry_timeout": False, "max_retries": 4},
            }},
            "pending_ids": ["a"],
        }
        result = migrate_queue_state(state)
        self.assertIn("a", result["items"])
        self.assertEqual(result["items"]["a"]["url"], "https://x.com")
        self.assertEqual(result["items"]["a"]["video_id"], "video-1")
        self.assertEqual(result["items"]["a"]["download_settings"]["quality"], "1080p")
        self.assertFalse(result["items"]["a"]["retry_policy"]["retry_timeout"])
        self.assertEqual(result["items"]["a"]["retry_policy"]["max_retries"], 4)
        self.assertEqual(result["pending_ids"], ["a"])

    def test_invalid_status_falls_back_to_queued(self):
        state = {"items": {"a": {"url": "https://x.com", "options": {}, "status": "Downloading Forever"}}}
        result = migrate_queue_state(state)
        self.assertEqual(result["items"]["a"]["status"], "Queued")

    def test_title_falls_back_to_url(self):
        state = {"items": {"a": {"url": "https://x.com", "options": {}}}}
        result = migrate_queue_state(state)
        self.assertEqual(result["items"]["a"]["title"], "https://x.com")

    def test_non_dict_items_field_becomes_empty(self):
        state = {"items": "not a dict"}
        result = migrate_queue_state(state)
        self.assertEqual(result["items"], {})

    def test_non_list_pending_ids_becomes_empty(self):
        state = {"items": {}, "pending_ids": "not a list"}
        result = migrate_queue_state(state)
        self.assertEqual(result["pending_ids"], [])

    def test_schema_version_stamped_to_current(self):
        result = migrate_queue_state({"items": {}})
        self.assertEqual(result["schema_version"], persistence.QUEUE_STATE_SCHEMA_VERSION)


class QueueStateDownloadMetadataTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._original_path = persistence.QUEUE_STATE_PATH
        persistence.QUEUE_STATE_PATH = Path(self._tmpdir.name) / "queue_state.json"

    def tearDown(self):
        persistence.QUEUE_STATE_PATH = self._original_path
        self._tmpdir.cleanup()

    def test_video_id_and_settings_survive_queue_state_round_trip(self):
        items = {
            "item-1": {
                "url": "https://example.test/video", "options": {"format": "best"},
                "title": "Example", "status": "Queued", "video_id": "video-1",
                "download_settings": {"quality": "1080p"},
                "retry_policy": {"retry_timeout": False, "max_retries": 4},
            },
        }

        self.assertTrue(persistence.save_queue_state(items, ["item-1"]))
        restored = persistence.load_queue_state()["items"]["item-1"]

        self.assertEqual(restored["video_id"], "video-1")
        self.assertEqual(restored["download_settings"]["quality"], "1080p")
        self.assertFalse(restored["retry_policy"]["retry_timeout"])
        self.assertEqual(restored["retry_policy"]["max_retries"], 4)

class PrivateQueueStateTests(unittest.TestCase):
    """R7: private items must never produce a persisted queue-state entry
    that can be restored as a public download (or, worse, as an empty-URL
    download that fails on the next launch)."""

    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._original_path = persistence.QUEUE_STATE_PATH
        persistence.QUEUE_STATE_PATH = Path(self._tmpdir.name) / "queue_state.json"

    def tearDown(self):
        persistence.QUEUE_STATE_PATH = self._original_path
        self._tmpdir.cleanup()

    def test_private_items_are_not_written_to_disk(self):
        items = {
            "item-private": {
                "url": "https://secret.test/v", "options": {"format": "best"},
                "title": "Secret Video", "status": "Queued", "private": True,
            },
            "item-public": {
                "url": "https://public.test/v", "options": {"format": "best"},
                "title": "Public Video", "status": "Queued", "private": False,
            },
        }
        self.assertTrue(persistence.save_queue_state(items, ["item-private", "item-public"]))

        raw = json.loads(persistence.QUEUE_STATE_PATH.read_text(encoding="utf-8"))
        # The private item leaves no trace - not as an entry, and not
        # even its URL/title as a string anywhere in the file.
        self.assertNotIn("item-private", raw["items"])
        text = persistence.QUEUE_STATE_PATH.read_text(encoding="utf-8")
        self.assertNotIn("secret.test", text)
        self.assertNotIn("Secret Video", text)
        # The public item is written normally, and the file records how
        # many private items were skipped so restore_state can report it.
        self.assertIn("item-public", raw["items"])
        self.assertEqual(raw["skipped_private"], 1)

    def test_private_entries_are_dropped_on_load(self):
        """A state file from an older version can still contain private
        entries - either H7-era redacted placeholders (empty url) or
        pre-H7 private rows that were never filtered on save. Both are
        dropped at load and counted, so they can never be restored."""
        old_state = {
            "schema_version": 1,
            "items": {
                "redacted": {
                    "url": "", "options": {}, "title": "",
                    "status": "Paused", "private": True,
                },
                "old-private": {
                    "url": "https://secret.test/v", "options": {"format": "best"},
                    "title": "Secret Video", "status": "Queued", "private": True,
                },
                "normal": {
                    "url": "https://public.test/v", "options": {"format": "best"},
                    "title": "Public Video", "status": "Queued",
                },
            },
            "pending_ids": ["redacted", "old-private", "normal"],
        }
        persistence.QUEUE_STATE_PATH.write_text(json.dumps(old_state), encoding="utf-8")

        loaded = persistence.load_queue_state()
        self.assertIsNotNone(loaded)
        self.assertNotIn("redacted", loaded["items"])
        self.assertNotIn("old-private", loaded["items"])
        self.assertIn("normal", loaded["items"])
        self.assertEqual(loaded["skipped_private"], 2)

    def test_skipped_private_carried_from_previous_save(self):
        """state["skipped_private"] written by a previous save passes
        through migrate_queue_state unchanged when there's nothing else
        to drop - the count is meant to be cumulative across the
        save->load round trip."""
        old_state = {
            "schema_version": 1,
            "items": {
                "normal": {
                    "url": "https://public.test/v", "options": {"format": "best"},
                    "title": "Public Video", "status": "Queued",
                },
            },
            "pending_ids": ["normal"],
            "skipped_private": 4,
        }
        persistence.QUEUE_STATE_PATH.write_text(json.dumps(old_state), encoding="utf-8")

        loaded = persistence.load_queue_state()
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded["skipped_private"], 4)

class QueueStateSecretFilteringTests(unittest.TestCase):
    """R2: proxy credentials, cookie paths, and similar secrets must
    never land in the plaintext queue-state file. The values are
    re-injected from the current session at restore time (see
    QueueManager.apply_session_options / main._current_session_options),
    not read back off disk."""

    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._original_path = persistence.QUEUE_STATE_PATH
        persistence.QUEUE_STATE_PATH = Path(self._tmpdir.name) / "queue_state.json"

    def tearDown(self):
        persistence.QUEUE_STATE_PATH = self._original_path
        self._tmpdir.cleanup()

    def test_secret_options_are_not_written_to_disk(self):
        items = {
            "item-1": {
                "url": "https://example.test/v",
                "options": {
                    "format": "best",
                    "proxy": "http://user:secretpw@proxy.test:8080",
                    "cookiefile": "/home/user/.secrets/cookies.txt",
                    "cookiesfrombrowser": ["firefox"],
                    "username": "someuser",
                    "password": "hunter2",
                    "videopassword": "vp-secret",
                    "twofactor": "2fa-secret",
                    "http_headers": {"Authorization": "Bearer very-secret-token"},
                },
                "title": "Example", "status": "Queued",
            },
        }
        self.assertTrue(persistence.save_queue_state(items, ["item-1"]))

        # Nothing sensitive survives, anywhere in the file, in any form.
        raw_text = persistence.QUEUE_STATE_PATH.read_text(encoding="utf-8")
        for secret in (
            "secretpw", "cookies.txt", "someuser", "hunter2",
            "vp-secret", "2fa-secret", "very-secret-token",
        ):
            self.assertNotIn(secret, raw_text)

        # The keys themselves are gone, not just their values.
        saved_options = json.loads(raw_text)["items"]["item-1"]["options"]
        for key in persistence._QUEUE_SECRET_OPTION_KEYS:
            self.assertNotIn(key, saved_options)
        # Non-secret options still round-trip.
        self.assertEqual(saved_options["format"], "best")

    def test_all_secret_keys_are_actually_filtered(self):
        """Every key in _QUEUE_SECRET_OPTION_KEYS should be dropped by
        the writer - guards against a future edit that adds a name to
        the set but forgets to wire it into the comprehension."""
        options = {key: "x" for key in persistence._QUEUE_SECRET_OPTION_KEYS}
        options["format"] = "best"
        items = {
            "item-1": {
                "url": "https://example.test/v",
                "options": options,
                "title": "Example", "status": "Queued",
            },
        }
        self.assertTrue(persistence.save_queue_state(items, ["item-1"]))
        saved = json.loads(
            persistence.QUEUE_STATE_PATH.read_text(encoding="utf-8")
        )["items"]["item-1"]["options"]
        for key in persistence._QUEUE_SECRET_OPTION_KEYS:
            self.assertNotIn(key, saved)

class UrlRulesPersistenceTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._original_path = persistence.URL_RULES_PATH
        persistence.URL_RULES_PATH = Path(self._tmpdir.name) / "url_rules.json"

    def tearDown(self):
        persistence.URL_RULES_PATH = self._original_path
        self._tmpdir.cleanup()

    def test_allowlist_and_blocklist_round_trip(self):
        self.assertTrue(persistence.save_url_rules({
            "allowlist": ["Example.com", "example.com"],
            "blocklist": ["Blocked.test"],
        }))

        self.assertEqual(persistence.load_url_rules(), {
            "allowlist": ["example.com"], "blocklist": ["blocked.test"],
        })


class NormalizeCookieProfileTests(unittest.TestCase):
    def test_valid_profile_normalized(self):
        result = normalize_cookie_profile({
            "id": "abc123", "name": "My Login", "source": "Cookies file...",
            "file_path": "/home/user/cookies.txt",
        })
        self.assertIsNotNone(result)
        self.assertEqual(result["id"], "abc123")
        self.assertEqual(result["file_path"], "/home/user/cookies.txt")
        self.assertEqual(result["browser"], "")

    def test_non_dict_returns_none(self):
        self.assertIsNone(normalize_cookie_profile("not a dict"))
        self.assertIsNone(normalize_cookie_profile(None))

    def test_missing_required_field_returns_none(self):
        self.assertIsNone(normalize_cookie_profile({"id": "abc", "name": "X"}))  # no source

    def test_wrong_type_required_field_returns_none(self):
        self.assertIsNone(normalize_cookie_profile({"id": 123, "name": "X", "source": "Chrome"}))

    def test_missing_optional_fields_default_to_empty_string(self):
        result = normalize_cookie_profile({"id": "abc", "name": "X", "source": "Chrome"})
        self.assertEqual(result["file_path"], "")
        self.assertEqual(result["browser"], "")
        self.assertEqual(result["browser_profile"], "")


class DownloadProfilesTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_path = persistence.DOWNLOAD_PROFILES_PATH
        persistence.DOWNLOAD_PROFILES_PATH = Path(self._tmpdir.name) / "download_profiles.json"

    def tearDown(self):
        persistence.DOWNLOAD_PROFILES_PATH = self._orig_path
        self._tmpdir.cleanup()

    def test_download_profile_round_trip(self):
        profile = {
            "id": "p1", "name": "Podcast", "settings": {"media_type": "audio", "audio_format": "Opus"},
            "destination": "/downloads/audio", "format": {"quality": "160 kbps", "selector": "bestaudio"},
        }
        self.assertTrue(persistence.save_download_profiles([profile]))
        loaded = persistence.load_download_profiles()
        self.assertEqual(loaded[0]["name"], "Podcast")
        self.assertEqual(loaded[0]["settings"]["audio_format"], "Opus")
        self.assertEqual(loaded[0]["destination"], "/downloads/audio")
        self.assertEqual(loaded[0]["format"]["selector"], "bestaudio")

    def test_malformed_entries_are_dropped(self):
        persistence.DOWNLOAD_PROFILES_PATH.write_text(
            json.dumps([None, {"id": "p1", "name": "Broken"}]), encoding="utf-8",
        )
        self.assertEqual(persistence.load_download_profiles(), [])


class SettingsRoundTripTests(unittest.TestCase):
    """Exercises load_settings/save_settings against a real temp file,
    rather than just the pure validate/migrate functions above."""

    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_config_path = persistence.CONFIG_PATH
        persistence.CONFIG_PATH = Path(self._tmpdir.name) / "settings.json"

    def tearDown(self):
        persistence.CONFIG_PATH = self._orig_config_path
        self._tmpdir.cleanup()

    def test_missing_file_returns_empty_dict(self):
        self.assertEqual(persistence.load_settings(), {})

    def test_round_trip_preserves_values(self):
        data = validate_settings({"media_type": "audio", "folder": "/x/y"})
        self.assertTrue(persistence.save_settings(data))
        loaded = persistence.load_settings()
        self.assertEqual(loaded["media_type"], "audio")
        self.assertEqual(loaded["folder"], "/x/y")

    def test_corrupt_json_falls_back_to_empty_dict(self):
        persistence.CONFIG_PATH.write_text("{not valid json", encoding="utf-8")
        self.assertEqual(persistence.load_settings(), {})

class MalformedStatsFileTests(unittest.TestCase):
    """Regression: a stats file with missing keys or wrong types must
    not raise inside update_stats. Before this guard, that exception
    propagated up through QueueManager._complete_download on the GUI
    thread and skipped _try_start_next, stalling the queue after the
    current download finished."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_path = persistence.STATS_PATH
        persistence.STATS_PATH = Path(self._tmp.name) / "stats.json"

    def tearDown(self):
        persistence.STATS_PATH = self._orig_path
        self._tmp.cleanup()

    def _write_stats(self, payload):
        persistence.STATS_PATH.write_text(
            json.dumps(payload), encoding="utf-8",
        )

    def test_empty_dict_does_not_raise(self):
        self._write_stats({})
        # Must not raise.
        persistence.update_stats(True, 100, 1.0, "YouTube", "mp4")
        saved = json.loads(persistence.STATS_PATH.read_text(encoding="utf-8"))
        self.assertEqual(saved["total_downloads"], 1)
        self.assertEqual(saved["successful"], 1)
        self.assertEqual(len(saved["history"]), 1)

    def test_missing_key_does_not_raise(self):
        self._write_stats({"history": []})
        persistence.update_stats(False, 0, 1.0, "YouTube", "mp4")
        saved = json.loads(persistence.STATS_PATH.read_text(encoding="utf-8"))
        self.assertEqual(saved["total_downloads"], 1)
        self.assertEqual(saved["failed"], 1)

    def test_history_not_a_list_is_coerced(self):
        self._write_stats({"total_downloads": 5, "history": "not-a-list"})
        persistence.update_stats(True, 100, 1.0, "YouTube", "mp4")
        saved = json.loads(persistence.STATS_PATH.read_text(encoding="utf-8"))
        # The bogus history string was discarded, and only the new
        # entry remains.
        self.assertEqual(saved["total_downloads"], 6)
        self.assertEqual(len(saved["history"]), 1)

    def test_wrong_type_counter_falls_back_to_default(self):
        self._write_stats({"total_downloads": "not-an-int"})
        persistence.update_stats(True, 0, 0, "", "")
        saved = json.loads(persistence.STATS_PATH.read_text(encoding="utf-8"))
        self.assertEqual(saved["total_downloads"], 1)

    def test_stray_non_dict_history_entries_dropped(self):
        self._write_stats({
            "total_downloads": 0,
            "history": [
                {"time": "2025-01-01T00:00:00", "success": True},
                "garbage",
                None,
                {"time": "2025-01-02T00:00:00", "success": False},
            ],
        })
        persistence.update_stats(True, 0, 0, "", "")
        saved = json.loads(persistence.STATS_PATH.read_text(encoding="utf-8"))
        # The two dict entries survive; "garbage" and None don't.
        self.assertEqual(len(saved["history"]), 3)
        for entry in saved["history"]:
            self.assertIsInstance(entry, dict)

if __name__ == "__main__":
    unittest.main()