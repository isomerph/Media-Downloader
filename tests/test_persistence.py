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
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from core import persistence
from core.persistence import (
    validate_settings, migrate_settings, migrate_queue_state, normalize_cookie_profile,
    _json_safe_options, _history_safe_options,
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

    def test_private_item_title_and_path_never_appear_in_file(self):
        """2.7: strengthen the private-item audit. The previous test
        already checks that the item id is absent from the state dict,
        but a private item's title, url, file_path and folder are the
        more damaging leaks - a grep over the plaintext file must not
        find any of them."""
        items = {
            "item-private": {
                "url": "https://secret-host.test/private/video",
                "options": {"format": "best"},
                "title": "Very Confidential Title",
                "status": "Queued",
                "private": True,
                "file_path": "/home/user/secret-location/private.mp4",
                "folder": "/home/user/secret-location",
            },
            "item-public": {
                "url": "https://public.test/v",
                "options": {"format": "best"},
                "title": "Public Video",
                "status": "Queued",
                "private": False,
            },
        }
        self.assertTrue(
            persistence.save_queue_state(
                items, ["item-private", "item-public"]))
        text = persistence.QUEUE_STATE_PATH.read_text(encoding="utf-8")
        for fragment in (
            "secret-host.test",
            "Very Confidential Title",
            "secret-location",
            "private.mp4",
        ):
            self.assertNotIn(
                fragment, text,
                f"private fragment leaked to queue-state file: {fragment!r}")
        # Public item is intact.
        self.assertIn("Public Video", text)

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

# ===========================================================================
# New tests for recently-added persistence logic
# ===========================================================================

class JsonSafeOptionsTests(unittest.TestCase):
    """Tests for the queue-state JSON serializer that converts sets to
    sorted lists and clip_range lambdas back into plain data."""

    def test_converts_sets_to_sorted_lists(self):
        result = _json_safe_options({
            "sponsorblock_remove": {"sponsor", "intro", "outro"},
        })
        self.assertEqual(result["sponsorblock_remove"], ["intro", "outro", "sponsor"])

    def test_converts_postprocessor_sets(self):
        result = _json_safe_options({
            "postprocessors": [
                {"key": "SponsorBlock", "categories": {"sponsor", "intro"}},
            ],
        })
        self.assertEqual(
            result["postprocessors"][0]["categories"], ["intro", "sponsor"],
        )

    def test_handles_download_ranges_lambda(self):
        result = _json_safe_options({
            "download_ranges": lambda info, ydl: [
                {"start_time": 10.0, "end_time": 30.0}
            ],
        })
        self.assertEqual(result["clip_range"], {"start_time": 10.0, "end_time": 30.0})

    def test_infinity_end_becomes_none(self):
        result = _json_safe_options({
            "download_ranges": lambda info, ydl: [
                {"start_time": 10.0, "end_time": float("inf")}
            ],
        })
        self.assertIsNone(result["clip_range"]["end_time"])

    def test_plain_values_pass_through(self):
        result = _json_safe_options({
            "format": "bestvideo+bestaudio/best",
            "noplaylist": True,
            "retries": 0,
        })
        self.assertEqual(result["format"], "bestvideo+bestaudio/best")
        self.assertTrue(result["noplaylist"])
        self.assertEqual(result["retries"], 0)


class HistorySafeOptionsTests(unittest.TestCase):
    """Tests for the whitelist-based filter applied to a history entry's
    download_options. Credentials and session-sensitive options must be
    dropped; format/postprocessor metadata must be preserved."""

    def test_only_keeps_whitelisted_keys(self):
        result = _history_safe_options({
            "format": "bestvideo+bestaudio/best",
            "proxy": "http://user:pass@host",       # NOT in whitelist
            "user_agent": "CustomUA",                # NOT in whitelist
            "cookiefile": "/secrets/cookies.txt",   # NOT in whitelist
            "merge_output_format": "mkv",
            "noplaylist": True,
        })
        self.assertEqual(result["format"], "bestvideo+bestaudio/best")
        self.assertEqual(result["merge_output_format"], "mkv")
        self.assertTrue(result["noplaylist"])
        self.assertNotIn("proxy", result)
        self.assertNotIn("user_agent", result)
        self.assertNotIn("cookiefile", result)

    def test_preserves_postprocessors(self):
        result = _history_safe_options({
            "postprocessors": [
                {"key": "EmbedThumbnail"},
                {"key": "FFmpegMetadata", "add_chapters": True},
            ],
        })
        self.assertEqual(len(result["postprocessors"]), 2)

    def test_preserves_subtitle_and_sponsorblock_fields(self):
        result = _history_safe_options({
            "writesubtitles": True,
            "subtitleslangs": ["en", "es"],
            "sponsorblock_remove": {"sponsor", "intro"},
        })
        self.assertTrue(result["writesubtitles"])
        self.assertEqual(result["subtitleslangs"], ["en", "es"])
        # Set is serialized to a sorted list.
        self.assertEqual(result["sponsorblock_remove"], ["intro", "sponsor"])

    def test_creates_clip_range_from_download_ranges(self):
        result = _history_safe_options({
            "download_ranges": lambda info, ydl: [
                {"start_time": 5.0, "end_time": 15.0}
            ],
        })
        self.assertEqual(result["clip_range"], {"start_time": 5.0, "end_time": 15.0})


class DownloadProfileLegacyPresetTests(unittest.TestCase):
    """Tests for the "4K HDR" → "4K" preset rename migration. A profile
    saved under the old name must still resolve to the same selector."""

    def test_legacy_preset_aliases_to_new(self):
        from core.constants import normalize_quality_preset
        self.assertEqual(normalize_quality_preset("4K HDR"), "4K")

    def test_unknown_preset_passes_through(self):
        from core.constants import normalize_quality_preset
        self.assertEqual(normalize_quality_preset("1080p H.264"), "1080p H.264")
        self.assertEqual(normalize_quality_preset(""), "")

    def test_profile_with_legacy_preset_still_resolves(self):
        """A saved download profile with quick_preset="4K HDR" should be
        applied by _apply_download_profile to the "4K" preset (which has
        a valid selector), not silently fall back to "Recommended"."""
        from core.constants import normalize_quality_preset, QUALITY_PRESET_MAP
        # The exact flow from main.py:_apply_download_profile:
        quick_preset = normalize_quality_preset("4K HDR")
        self.assertEqual(quick_preset, "4K")
        self.assertIn(quick_preset, QUALITY_PRESET_MAP)
        self.assertEqual(
            QUALITY_PRESET_MAP[quick_preset],
            "bestvideo[height<=2160]+bestaudio/best[height<=2160]",
        )


class DownloadProfileNormalizationTests(unittest.TestCase):
    """Tests for normalize_download_profile, which validates every entry
    loaded from the on-disk profile file."""

    def test_valid_profile_normalized(self):
        from core.persistence import normalize_download_profile
        result = normalize_download_profile({
            "id": "p1", "name": "Podcast",
            "settings": {"media_type": "audio"},
            "destination": "/downloads/audio",
            "quick_preset": "Audio only",
            "format": {"quality": "160 kbps"},
        })
        self.assertIsNotNone(result)
        self.assertEqual(result["id"], "p1")
        self.assertEqual(result["name"], "Podcast")
        self.assertEqual(result["destination"], "/downloads/audio")
        self.assertEqual(result["quick_preset"], "Audio only")
        self.assertEqual(result["format"]["quality"], "160 kbps")
        # Schema version is stamped onto every profile.
        self.assertIn("schema_version", result)

    def test_non_dict_returns_none(self):
        from core.persistence import normalize_download_profile
        self.assertIsNone(normalize_download_profile("not a dict"))
        self.assertIsNone(normalize_download_profile(None))

    def test_missing_required_fields_returns_none(self):
        from core.persistence import normalize_download_profile
        # Missing id
        self.assertIsNone(normalize_download_profile({"name": "X", "settings": {}}))
        # Missing name
        self.assertIsNone(normalize_download_profile({"id": "p1", "settings": {}}))
        # Missing settings
        self.assertIsNone(normalize_download_profile({"id": "p1", "name": "X"}))

    def test_format_fields_default_to_empty_string(self):
        from core.persistence import normalize_download_profile
        result = normalize_download_profile({
            "id": "p1", "name": "X", "settings": {},
        })
        for key in ("quality", "height", "bitrate", "vbr", "selector",
                    "fps", "vcodec", "acodec", "format_id"):
            self.assertEqual(result["format"][key], "")

# ===========================================================================
# T7 gap: config backup/restore atomicity
# ===========================================================================

class ConfigBackupAtomicityTests(unittest.TestCase):
    """backup_config and restore_config_backup must be atomic: a crash
    mid-copy must never leave a torn backup (or a torn restored config).
    Both use the tmp-then-replace dance so a failure leaves the
    previous file intact."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_config = persistence.CONFIG_PATH
        self._orig_backup = persistence.CONFIG_BACKUP_PATH
        persistence.CONFIG_PATH = Path(self._tmp.name) / "config.json"
        persistence.CONFIG_BACKUP_PATH = Path(self._tmp.name) / "config.backup.json"

    def tearDown(self):
        persistence.CONFIG_PATH = self._orig_config
        persistence.CONFIG_BACKUP_PATH = self._orig_backup
        self._tmp.cleanup()

    def test_backup_no_source_returns_false(self):
        self.assertFalse(persistence.backup_config())

    def test_backup_creates_backup_file(self):
        persistence.CONFIG_PATH.write_text('{"a": 1}', encoding="utf-8")
        self.assertTrue(persistence.backup_config())
        self.assertEqual(
            persistence.CONFIG_BACKUP_PATH.read_text(encoding="utf-8"),
            '{"a": 1}',
        )

    def test_backup_failure_does_not_touch_existing_backup(self):
        """A failed copy must leave the previous backup intact - a
        half-written backup would be worse than no backup at all."""
        persistence.CONFIG_BACKUP_PATH.write_text('{"old": true}', encoding="utf-8")
        persistence.CONFIG_PATH.write_text('{"new": true}', encoding="utf-8")

        with patch("persistence.shutil.copy2", side_effect=OSError("disk full")):
            self.assertFalse(persistence.backup_config())

        self.assertEqual(
            persistence.CONFIG_BACKUP_PATH.read_text(encoding="utf-8"),
            '{"old": true}',
        )

    def test_backup_cleans_up_tmp_on_failure(self):
        persistence.CONFIG_PATH.write_text('{"a": 1}', encoding="utf-8")
        with patch("persistence.shutil.copy2", side_effect=OSError("disk full")):
            persistence.backup_config()
        tmp = persistence.CONFIG_BACKUP_PATH.with_name(
            persistence.CONFIG_BACKUP_PATH.name + ".tmp"
        )
        self.assertFalse(tmp.exists())

    def test_restore_no_backup_returns_false(self):
        self.assertFalse(persistence.restore_config_backup())

    def test_restore_replaces_config(self):
        persistence.CONFIG_BACKUP_PATH.write_text('{"restored": true}', encoding="utf-8")
        persistence.CONFIG_PATH.write_text('{"current": true}', encoding="utf-8")
        self.assertTrue(persistence.restore_config_backup())
        self.assertEqual(
            persistence.CONFIG_PATH.read_text(encoding="utf-8"),
            '{"restored": true}',
        )

    def test_restore_failure_leaves_config_intact(self):
        """A failed restore must leave the current config in place -
        the user's settings survive a failed rollback attempt."""
        persistence.CONFIG_BACKUP_PATH.write_text('{"restored": true}', encoding="utf-8")
        persistence.CONFIG_PATH.write_text('{"current": true}', encoding="utf-8")

        with patch("persistence.shutil.copy2", side_effect=OSError("disk full")):
            self.assertFalse(persistence.restore_config_backup())

        self.assertEqual(
            persistence.CONFIG_PATH.read_text(encoding="utf-8"),
            '{"current": true}',
        )

# ===========================================================================
# Items 8, 9, 10: new settings round-trip
# ===========================================================================

class NewSettingsValidationTests(unittest.TestCase):
    """Defaults and clamping for the settings added by items 8-10."""

    def test_stall_timeout_defaults_to_90(self):
        from core.persistence import validate_settings
        self.assertEqual(
            validate_settings({})["stall_timeout_seconds"], 90,
        )

    def test_stall_timeout_clamped(self):
        from core.persistence import validate_settings
        self.assertEqual(
            validate_settings({"stall_timeout_seconds": 10})[
                "stall_timeout_seconds"
            ],
            90,  # falls back to default; below the min
        )
        self.assertEqual(
            validate_settings({"stall_timeout_seconds": 1000})[
                "stall_timeout_seconds"
            ],
            90,
        )

    def test_retry_stalled_defaults_true(self):
        from core.persistence import validate_settings
        self.assertTrue(validate_settings({})["retry_stalled"])

    def test_retry_stalled_false_accepted(self):
        from core.persistence import validate_settings
        self.assertFalse(
            validate_settings({"retry_stalled": False})["retry_stalled"],
        )

    def test_network_controls_default_empty(self):
        from core.persistence import validate_settings
        result = validate_settings({})
        self.assertEqual(result["referer"], "")
        self.assertEqual(result["custom_headers"], "")
        self.assertEqual(result["force_ip_mode"], "auto")
        self.assertEqual(result["source_address"], "")

    def test_network_controls_round_trip(self):
        from core.persistence import validate_settings
        result = validate_settings({
            "referer": "https://example.test/",
            "custom_headers": "Accept-Language: en-US",
            "force_ip_mode": "ipv6",
            "source_address": "::1",
        })
        self.assertEqual(result["referer"], "https://example.test/")
        self.assertEqual(result["custom_headers"], "Accept-Language: en-US")
        self.assertEqual(result["force_ip_mode"], "ipv6")
        self.assertEqual(result["source_address"], "::1")

    def test_invalid_force_ip_mode_falls_back_to_auto(self):
        from core.persistence import validate_settings
        self.assertEqual(
            validate_settings({"force_ip_mode": "ipv7"})["force_ip_mode"],
            "auto",
        )

    def test_concurrent_fragment_defaults_to_4(self):
        from core.persistence import validate_settings
        self.assertEqual(
            validate_settings({})["concurrent_fragment_downloads"], 4,
        )

    def test_concurrent_fragment_round_trips(self):
        from core.persistence import validate_settings
        self.assertEqual(
            validate_settings({"concurrent_fragment_downloads": 8})[
                "concurrent_fragment_downloads"
            ],
            8,
        )


class RefererSecretFilterTests(unittest.TestCase):
    """Item 9: the Referer is treated as credential-bearing for the
    _scrub_download_settings filter, because referer URLs sometimes
    carry user/session tokens in the path/query."""

    def test_referer_removed_from_download_settings(self):
        from core.persistence import _scrub_download_settings
        settings = {
            "panel": {
                "referer": "https://example.test/u/SESSION_ID/page",
                "media_type": "video",
            },
        }
        scrubbed = _scrub_download_settings(settings)
        self.assertNotIn("referer", scrubbed["panel"])
        self.assertEqual(scrubbed["panel"]["media_type"], "video")

    def test_custom_headers_removed_from_download_settings(self):
        from core.persistence import _scrub_download_settings
        settings = {
            "panel": {
                "custom_headers": "Authorization: Bearer secret",
                "media_type": "video",
            },
        }
        scrubbed = _scrub_download_settings(settings)
        self.assertNotIn("custom_headers", scrubbed["panel"])

# ===========================================================================
# T1: download archive round-trip
# ===========================================================================

class DownloadArchivePersistenceTests(unittest.TestCase):
    def test_defaults_off(self):
        from core.persistence import validate_settings
        result = validate_settings({})
        self.assertFalse(result["download_archive_enabled"])
        self.assertEqual(result["download_archive_path"], "")

    def test_enabled_and_path_round_trip(self):
        from core.persistence import validate_settings
        result = validate_settings({
            "download_archive_enabled": True,
            "download_archive_path": "/home/user/.ytdlp_gui_archive.txt",
        })
        self.assertTrue(result["download_archive_enabled"])
        self.assertEqual(
            result["download_archive_path"],
            "/home/user/.ytdlp_gui_archive.txt",
        )

    def test_path_accepts_empty(self):
        from core.persistence import validate_settings
        result = validate_settings({
            "download_archive_enabled": True,
            "download_archive_path": "",
        })
        self.assertTrue(result["download_archive_enabled"])
        self.assertEqual(result["download_archive_path"], "")

# ===========================================================================
# Item 13: font-scale validation
# ===========================================================================

class FontScaleValidationTests(unittest.TestCase):
    def test_default_is_100(self):
        from core.persistence import validate_settings
        self.assertEqual(validate_settings({})["ui_font_scale"], 100)

    def test_all_four_valid_values_accepted(self):
        from core.persistence import validate_settings
        for pct in (90, 100, 115, 130):
            with self.subTest(pct=pct):
                self.assertEqual(
                    validate_settings({"ui_font_scale": pct})["ui_font_scale"],
                    pct,
                )

    def test_out_of_whitelist_falls_back(self):
        """A value inside _int_field's min/max (90..130) but not one of
        the four offered by the combo must fall back to 100."""
        from core.persistence import validate_settings
        for bad in (95, 105, 110, 120, 125):
            with self.subTest(bad=bad):
                self.assertEqual(
                    validate_settings({"ui_font_scale": bad})["ui_font_scale"],
                    100,
                )

    def test_out_of_range_falls_back(self):
        from core.persistence import validate_settings
        for bad in (50, 200, -10, 0):
            with self.subTest(bad=bad):
                self.assertEqual(
                    validate_settings({"ui_font_scale": bad})["ui_font_scale"],
                    100,
                )

    def test_string_value_falls_back(self):
        """_int_field rejects non-int; the combo always writes ints,
        so a string in the file is a hand-edit and 100 is the right
        fallback."""
        from core.persistence import validate_settings
        self.assertEqual(
            validate_settings({"ui_font_scale": "115"})["ui_font_scale"],
            100,
        )

# ===========================================================================
# Items 19-22: new metadata settings
# ===========================================================================

class MediaInfoSettingsValidationTests(unittest.TestCase):
    def test_thumbnail_format_default(self):
        from core.persistence import validate_settings
        self.assertEqual(
            validate_settings({})["thumbnail_format"], "Original",
        )

    def test_thumbnail_format_accepts_valid(self):
        from core.persistence import validate_settings
        for fmt in ("Original", "JPG", "PNG"):
            with self.subTest(fmt=fmt):
                self.assertEqual(
                    validate_settings({"thumbnail_format": fmt})["thumbnail_format"],
                    fmt,
                )

    def test_thumbnail_format_rejects_invalid(self):
        from core.persistence import validate_settings
        self.assertEqual(
            validate_settings({"thumbnail_format": "webp"})["thumbnail_format"],
            "Original",
        )

    def test_subtitle_delivery_default(self):
        from core.persistence import validate_settings
        self.assertEqual(
            validate_settings({})["subtitle_delivery_mode"], "sidecar",
        )

    def test_subtitle_delivery_accepts_valid(self):
        from core.persistence import validate_settings
        for mode in ("sidecar", "embed", "burn_in"):
            with self.subTest(mode=mode):
                self.assertEqual(
                    validate_settings({"subtitle_delivery_mode": mode})[
                        "subtitle_delivery_mode"
                    ],
                    mode,
                )

    def test_old_embed_subs_true_migrates_to_embed(self):
        """Backward compat: a pre-update settings file has only
        "embed_subs": True. It must load as "embed" so existing users
        don't lose their embed preference."""
        from core.persistence import validate_settings
        self.assertEqual(
            validate_settings({"embed_subs": True})["subtitle_delivery_mode"],
            "embed",
        )

    def test_old_embed_subs_false_migrates_to_sidecar(self):
        from core.persistence import validate_settings
        self.assertEqual(
            validate_settings({"embed_subs": False})["subtitle_delivery_mode"],
            "sidecar",
        )

    def test_explicit_mode_overrides_old_bool(self):
        """When both are present, the new enum wins."""
        from core.persistence import validate_settings
        self.assertEqual(
            validate_settings({
                "embed_subs": True,
                "subtitle_delivery_mode": "burn_in",
            })["subtitle_delivery_mode"],
            "burn_in",
        )

    def test_comments_default_off(self):
        from core.persistence import validate_settings
        self.assertFalse(validate_settings({})["save_comments"])

    def test_write_infojson_default_off(self):
        from core.persistence import validate_settings
        self.assertFalse(validate_settings({})["write_infojson"])

    def test_write_description_default_off(self):
        from core.persistence import validate_settings
        self.assertFalse(validate_settings({})["write_description"])

    def test_metadata_settings_round_trip(self):
        from core.persistence import validate_settings
        result = validate_settings({
            "thumbnail_format": "PNG",
            "subtitle_delivery_mode": "burn_in",
            "save_comments": True,
            "write_infojson": True,
            "write_description": True,
        })
        self.assertEqual(result["thumbnail_format"], "PNG")
        self.assertEqual(result["subtitle_delivery_mode"], "burn_in")
        self.assertTrue(result["save_comments"])
        self.assertTrue(result["write_infojson"])
        self.assertTrue(result["write_description"])

class CategorizationAndAuxSettingsTests(unittest.TestCase):
    def test_categorization_defaults(self):
        from core.persistence import validate_settings
        result = validate_settings({})
        self.assertFalse(result["categorize_enabled"])
        self.assertEqual(result["category_folder_music"], "Music")
        self.assertEqual(result["category_folder_podcast"], "Podcasts")
        self.assertEqual(result["category_folder_tutorial"], "Tutorials")
        self.assertEqual(result["category_folder_other"], "Other")

    def test_categorization_round_trip(self):
        from core.persistence import validate_settings
        result = validate_settings({
            "categorize_enabled": True,
            "category_folder_music": "Tunes",
            "category_folder_podcast": "Shows",
        })
        self.assertTrue(result["categorize_enabled"])
        self.assertEqual(result["category_folder_music"], "Tunes")
        self.assertEqual(result["category_folder_podcast"], "Shows")

    def test_aux_subfolders_default_off(self):
        from core.persistence import validate_settings
        result = validate_settings({})
        for key in ("subtitle", "thumbnail", "infojson", "description"):
            self.assertFalse(result[f"aux_subfolder_{key}"])

    def test_aux_subfolders_round_trip(self):
        from core.persistence import validate_settings
        result = validate_settings({
            "aux_subfolder_subtitle": True,
            "aux_subfolder_thumbnail": True,
            "aux_subfolder_infojson": False,
            "aux_subfolder_description": False,
        })
        self.assertTrue(result["aux_subfolder_subtitle"])
        self.assertTrue(result["aux_subfolder_thumbnail"])
        self.assertFalse(result["aux_subfolder_infojson"])

# =========================================================================
# C4: Linux migration
# =========================================================================

class MigrateLinuxLegacyDataTests(unittest.TestCase):
    def setUp(self):
        import sys
        if not sys.platform.startswith("linux"):
            self.skipTest("Linux-only migration")
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        tmpdir = Path(self._tmp.name)
        self._fake_home = tmpdir / "home"
        self._new_dir = tmpdir / "config"
        self._fake_home.mkdir()
        self._new_dir.mkdir()

        from core import constants
        self._orig_app_data = constants.APP_DATA_DIR
        self._orig_portable = constants.IS_PORTABLE
        constants.APP_DATA_DIR = self._new_dir
        constants.IS_PORTABLE = False
        self._home_patcher = patch("pathlib.Path.home", return_value=self._fake_home)
        self._home_patcher.start()
        self.addCleanup(self._home_patcher.stop)
        self.addCleanup(setattr, constants, "APP_DATA_DIR", self._orig_app_data)
        self.addCleanup(setattr, constants, "IS_PORTABLE", self._orig_portable)

    def test_copies_old_files_to_new_dir(self):
        (self._fake_home / ".ytdlp_gui_settings.json").write_text(
            '{"media_type": "video"}', encoding="utf-8")
        (self._fake_home / ".ytdlp_gui_history.json").write_text("[]", encoding="utf-8")
        from core.persistence import migrate_linux_legacy_data
        migrated = migrate_linux_legacy_data()
        self.assertEqual(len(migrated), 2)
        self.assertTrue((self._new_dir / ".ytdlp_gui_settings.json").exists())
        self.assertTrue((self._new_dir / ".ytdlp_gui_history.json").exists())

    def test_does_not_overwrite_existing_new_files(self):
        # T5: `migrate_linux_legacy_data` returns [] when
        # `.ytdlp_gui_settings.json` already exists in the new dir
        # (see test_does_nothing_when_new_settings_exists), so this
        # test must pre-create a NON-settings file to let migration
        # proceed. The old version pre-created the settings file and
        # expected the history file to be copied - which contradicted
        # both the code and the sibling test.
        (self._fake_home / ".ytdlp_gui_settings.json").write_text(
            '{"old": true}', encoding="utf-8")
        (self._fake_home / ".ytdlp_gui_history.json").write_text(
            '["old-home-history"]', encoding="utf-8")
        # New dir already has a history file: it must not be overwritten.
        (self._new_dir / ".ytdlp_gui_history.json").write_text(
            '["existing-new-history"]', encoding="utf-8")

        from core.persistence import migrate_linux_legacy_data
        migrated = migrate_linux_legacy_data()

        # Only the settings file was copied (history already existed).
        self.assertEqual(migrated, [".ytdlp_gui_settings.json"])
        self.assertEqual(
            (self._new_dir / ".ytdlp_gui_settings.json").read_text(encoding="utf-8"),
            '{"old": true}')
        # Existing new-dir history is preserved verbatim.
        self.assertEqual(
            (self._new_dir / ".ytdlp_gui_history.json").read_text(encoding="utf-8"),
            '["existing-new-history"]')

    def test_second_run_returns_empty(self):
        (self._fake_home / ".ytdlp_gui_settings.json").write_text(
            '{"a": 1}', encoding="utf-8")
        from core.persistence import migrate_linux_legacy_data
        self.assertGreater(len(migrate_linux_legacy_data()), 0)
        self.assertEqual(migrate_linux_legacy_data(), [])

    def test_does_nothing_when_new_settings_exists(self):
        (self._fake_home / ".ytdlp_gui_settings.json").write_text(
            '{"a": 1}', encoding="utf-8")
        (self._new_dir / ".ytdlp_gui_settings.json").write_text(
            '{"b": 2}', encoding="utf-8")
        from core.persistence import migrate_linux_legacy_data
        self.assertEqual(migrate_linux_legacy_data(), [])

    def test_does_nothing_when_portable(self):
        from core import constants
        (self._fake_home / ".ytdlp_gui_settings.json").write_text(
            '{"a": 1}', encoding="utf-8")
        constants.IS_PORTABLE = True
        try:
            from core.persistence import migrate_linux_legacy_data
            self.assertEqual(migrate_linux_legacy_data(), [])
        finally:
            constants.IS_PORTABLE = False


# =========================================================================
# Round 13: layout direction invalid falls back to auto
# =========================================================================

class LayoutDirectionValidationTests(unittest.TestCase):
    def test_invalid_falls_back_to_auto(self):
        from core.persistence import validate_settings
        self.assertEqual(
            validate_settings({"ui_layout_direction": "diagonal"})["ui_layout_direction"],
            "auto")

    def test_missing_defaults_to_auto(self):
        from core.persistence import validate_settings
        self.assertEqual(validate_settings({})["ui_layout_direction"], "auto")


# =========================================================================
# Round 13: request pacing validation
# =========================================================================

class RequestPacingValidationTests(unittest.TestCase):
    def test_defaults_zero(self):
        from core.persistence import validate_settings
        s = validate_settings({})
        self.assertEqual(s["min_request_interval_ms"], 0)
        self.assertEqual(s["max_request_interval_ms"], 0)

    def test_bounds_accept_full_range(self):
        from core.persistence import validate_settings
        s = validate_settings({
            "min_request_interval_ms": 60000,
            "max_request_interval_ms": 60000,
        })
        self.assertEqual(s["min_request_interval_ms"], 60000)
        self.assertEqual(s["max_request_interval_ms"], 60000)

    def test_out_of_range_falls_back(self):
        from core.persistence import validate_settings
        s = validate_settings({
            "min_request_interval_ms": -1,
            "max_request_interval_ms": 100000,
        })
        self.assertEqual(s["min_request_interval_ms"], 0)
        self.assertEqual(s["max_request_interval_ms"], 0)

class PerSiteRequestDelaySettingsTests(unittest.TestCase):
    def test_default_empty(self):
        from core.persistence import validate_settings
        self.assertEqual(validate_settings({})["per_site_request_delay_ms"], {})

    def test_roundtrip(self):
        from core.persistence import validate_settings
        result = validate_settings({"per_site_request_delay_ms": {
            "youtube.com": 200, "vimeo.com": 0,
        }})
        self.assertEqual(result["per_site_request_delay_ms"], {
            "youtube.com": 200, "vimeo.com": 0,
        })

    def test_invalid_values_dropped(self):
        from core.persistence import validate_settings
        result = validate_settings({"per_site_request_delay_ms": {
            "good.test": 100,
            "negative.test": -1,
            "notint.test": "abc",
            "": 50,
            "none.test": None,
        }})
        self.assertEqual(result["per_site_request_delay_ms"], {"good.test": 100})

    def test_hosts_lowercased_and_www_stripped(self):
        from core.persistence import validate_settings
        result = validate_settings({"per_site_request_delay_ms": {
            "WWW.YouTube.Com": 300,
        }})
        self.assertEqual(result["per_site_request_delay_ms"], {"youtube.com": 300})

if __name__ == "__main__":
    unittest.main()