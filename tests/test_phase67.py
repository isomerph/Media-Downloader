"""Phase 6 & 7 regression tests: dependency hints, comprehensive
export/import, webhook plumbing."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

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
# Phase 6 item 1: dependency repair hints
# =========================================================================

class DependencyHintTests(unittest.TestCase):
    def test_hint_present_for_required_deps(self):
        from dialogs import _REPAIR_HINTS
        for name in ("yt-dlp", "ffmpeg", "FFmpeg test"):
            with self.subTest(name=name):
                self.assertIn(name, _REPAIR_HINTS)

    def test_hint_present_for_optional_deps(self):
        from dialogs import _REPAIR_HINTS
        for name in ("aria2c", "Deno"):
            with self.subTest(name=name):
                self.assertIn(name, _REPAIR_HINTS)

    def test_hints_mention_actionable_commands(self):
        """Each hint should tell the user what to do, not just what's
        wrong. Check for at least one actionable signal in the
        FFmpeg/yt-dlp hints."""
        from dialogs import _REPAIR_HINTS
        self.assertTrue(
            any(word in _REPAIR_HINTS["ffmpeg"]
                for word in ("install", "brew", "apt", "bin")),
        )
        self.assertTrue(
            any(word in _REPAIR_HINTS["yt-dlp"]
                for word in ("pip", "Update", "update")),
        )


# =========================================================================
# Phase 7 item 13: comprehensive export
# =========================================================================

class ComprehensiveExportTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "export.json"

    def test_export_scrubs_webhook_url_and_command(self):
        from comprehensive_export import export_all
        settings = {
            "webhook_url": "https://discord.com/api/webhooks/ID/TOKEN",
            "post_download_command": "rm -rf /",
            "proxy": "http://user:pw@proxy.test:8080",
            "user_agent": "CustomUA",
            "media_type": "video",
            "preferred_quality": "1080p",
        }
        ok, _msg = export_all(settings, str(self.path))
        self.assertTrue(ok)
        raw = self.path.read_text(encoding="utf-8")
        for secret in (
            "TOKEN", "rm -rf", "user:pw", "CustomUA",
        ):
            with self.subTest(secret=secret):
                self.assertNotIn(secret, raw)
        # Non-secret settings preserved.
        self.assertIn("1080p", raw)

    def test_export_scrubs_cookie_profile_file_paths(self):
        from comprehensive_export import _redact_cookie_profiles
        redacted = _redact_cookie_profiles([
            {"id": "p1", "name": "Test", "source": "Cookies file...",
             "file_path": "/home/alice/.secrets/secret.txt"},
        ])
        self.assertEqual(len(redacted), 1)
        self.assertNotIn("file_path", redacted[0])
        # Name and source preserved.
        self.assertEqual(redacted[0]["name"], "Test")

    def test_export_rejects_future_schema(self):
        from comprehensive_export import load_export_file
        self.path.write_text(
            json.dumps({"schema_version": 99, "settings": {}}),
            encoding="utf-8",
        )
        ok, message, payload = load_export_file(str(self.path))
        self.assertFalse(ok)
        self.assertIn("unsupported schema_version", message.lower())
        self.assertIsNone(payload)

    def test_export_rejects_malformed(self):
        from comprehensive_export import load_export_file
        self.path.write_text("{not valid json", encoding="utf-8")
        ok, _msg, payload = load_export_file(str(self.path))
        self.assertFalse(ok)
        self.assertIsNone(payload)

    def test_export_round_trip(self):
        from comprehensive_export import export_all, load_export_file
        settings = {"media_type": "video", "preferred_quality": "1080p"}
        ok, _msg = export_all(settings, str(self.path))
        self.assertTrue(ok)
        loaded_ok, _msg, payload = load_export_file(str(self.path))
        self.assertTrue(loaded_ok)
        self.assertEqual(payload["settings"]["media_type"], "video")
        self.assertEqual(payload["settings"]["preferred_quality"], "1080p")


# =========================================================================
# Phase 7 item 11: webhook event plumbing
# =========================================================================

class WebhookSignalTests(unittest.TestCase):
    def _manager(self):
        from queue_manager import QueueManager
        mgr = QueueManager()
        mgr.max_concurrent = 0
        mgr._start_worker = lambda iid: None
        return mgr

    def test_webhook_event_signal_exists(self):
        mgr = self._manager()
        # Can't emit directly from the test (we need a slot) but the
        # signal's presence is what matters.
        self.assertTrue(hasattr(mgr, "webhook_event"))

    def test_successful_download_emits_webhook(self):
        from unittest.mock import patch
        mgr = self._manager()
        # Disable auto-verification for this test. With the default
        # rules, _on_finished dispatches verification to the heavy
        # pool and returns immediately - the webhook only fires after
        # _on_verified calls back into _complete_download, which the
        # test doesn't wait for. Disabling verification makes
        # _on_finished go straight through to _complete_download
        # synchronously, which is what this test's contract
        # ("successful download emits per_download") actually exercises.
        #
        # This is a test-only change; the app's behavior (fire the
        # webhook only after verification succeeds) is correct: a
        # "success" webhook that precedes a "failed" one for the same
        # item would be misleading.
        mgr.verification_rules = {
            "enabled": False, "max_size_mb": 0, "scope": "All media",
        }
        events = []
        mgr.webhook_event.connect(lambda *args: events.append(args))
        item_id = mgr.enqueue(
            "https://x.test/v", {}, "Example", ".", auto_start=False,
        )
        item = mgr.queue_items[item_id]
        item["status"] = "Downloading"
        item["file_path"] = "/tmp/x.mp4"
        mgr.active_count = 1
        mgr.active_by_domain[item["domain"]] = 1
        if item_id in mgr.pending_ids:
            mgr.pending_ids.remove(item_id)
        mgr.notify_on_complete = True
        with patch("persistence.update_stats"):
            mgr._on_finished(item_id, True, "", False, 1.0)
        # Should contain per_download (success).
        self.assertTrue(
            any(e[0] == "per_download" and e[2] for e in events)
        )

    def test_private_item_skips_webhook(self):
        from unittest.mock import patch
        mgr = self._manager()
        # Same verification-disable as the previous test, for the same
        # reason: without it, _on_finished returns before
        # _complete_download runs, so the assertion "no per_download
        # event fired" passes for the wrong reason (nothing fired
        # yet) rather than the right one (private items never emit).
        # Disabling verification makes the test exercise the code
        # path it claims to test.
        mgr.verification_rules = {
            "enabled": False, "max_size_mb": 0, "scope": "All media",
        }
        events = []
        mgr.webhook_event.connect(lambda *args: events.append(args))
        item_id = mgr.enqueue(
            "https://x.test/v", {}, "Secret", ".",
            private=True, auto_start=False,
        )
        item = mgr.queue_items[item_id]
        item["status"] = "Downloading"
        item["file_path"] = "/tmp/x.mp4"
        mgr.active_count = 1
        mgr.active_by_domain[item["domain"]] = 1
        if item_id in mgr.pending_ids:
            mgr.pending_ids.remove(item_id)
        with patch("persistence.update_stats"):
            mgr._on_finished(item_id, True, "", False, 1.0)
        # No per_download for private items.
        self.assertFalse(
            any(e[0] == "per_download" for e in events)
        )


# =========================================================================
# Persistence of webhook settings
# =========================================================================

class WebhookSettingsTests(unittest.TestCase):
    def test_https_url_accepted(self):
        from persistence import validate_settings
        self.assertEqual(
            validate_settings({"webhook_url": "https://hooks.example.test/x"})[
                "webhook_url"
            ],
            "https://hooks.example.test/x",
        )

    def test_http_url_dropped(self):
        from persistence import validate_settings
        self.assertEqual(
            validate_settings({"webhook_url": "http://insecure.test/x"})[
                "webhook_url"
            ],
            "",
        )

    def test_events_round_trip(self):
        from persistence import validate_settings
        result = validate_settings({
            "webhook_events": ["per_download", "queue_complete"],
        })
        self.assertEqual(
            sorted(result["webhook_events"]),
            ["per_download", "queue_complete"],
        )

    def test_invalid_events_dropped(self):
        from persistence import validate_settings
        result = validate_settings({
            "webhook_events": ["per_download", "bogus_event"],
        })
        self.assertEqual(result["webhook_events"], ["per_download"])

# =========================================================================
# S1: built-in site profile default keeps the builtin: prefix
# =========================================================================

class BuiltInSiteProfileTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        import site_profiles, constants, persistence
        self._tmpdir = Path(self._tmp.name)
        self._orig_const = constants.SITE_PROFILES_PATH
        self._orig_sp = site_profiles.SITE_PROFILES_PATH
        self._orig_dp = persistence.DOWNLOAD_PROFILES_PATH
        constants.SITE_PROFILES_PATH = self._tmpdir / "sp.json"
        site_profiles.SITE_PROFILES_PATH = constants.SITE_PROFILES_PATH
        persistence.DOWNLOAD_PROFILES_PATH = self._tmpdir / "dp.json"
        self.addCleanup(setattr, constants, "SITE_PROFILES_PATH", self._orig_const)
        self.addCleanup(setattr, site_profiles, "SITE_PROFILES_PATH", self._orig_sp)
        self.addCleanup(setattr, persistence, "DOWNLOAD_PROFILES_PATH", self._orig_dp)

    def test_builtin_prefix_preserved(self):
        from site_profiles import set_site_profile, load_site_profiles, _resolve_profile
        self.assertTrue(set_site_profile("youtube.com", "builtin:archive"))
        self.assertEqual(load_site_profiles()["youtube.com"], "builtin:archive")
        profile = _resolve_profile("builtin:archive")
        self.assertIsNotNone(profile)
        self.assertIn("name", profile)

    def test_custom_id_strips_prefix(self):
        from site_profiles import set_site_profile, load_site_profiles, _resolve_profile
        from persistence import save_download_profiles
        save_download_profiles([{
            "id": "abc123", "name": "User Profile",
            "settings": {"media_type": "video"},
            "destination": "", "quick_preset": "", "format": {},
        }])
        # _set_site_default_for_selected strips "custom:" before calling.
        self.assertTrue(set_site_profile("vimeo.com", "abc123"))
        self.assertEqual(load_site_profiles()["vimeo.com"], "abc123")
        self.assertEqual(_resolve_profile("abc123")["id"], "abc123")


# =========================================================================
# X1: list_yt_dlp_extractors iterates every extractor
# =========================================================================

class ListExtractorsIterationTests(unittest.TestCase):
    def test_returns_every_extractor_from_gen_extractor_classes(self):
        from unittest.mock import patch
        import utils
        import yt_dlp.extractor as real_extractor
        utils._EXTRACTOR_CACHE = None

        class _FakeExtractor:
            WORKING = True
            def __init__(self, name, pattern):
                self.IE_NAME = name
                self.IE_DESC = f"desc {name}"
                self._VALID_URL = pattern

        fake_classes = [
            _FakeExtractor("YouTube", r"youtube\.com"),
            _FakeExtractor("Vimeo", r"vimeo\.com"),
            _FakeExtractor("Dailymotion", r"dailymotion\.com"),
            _FakeExtractor("Soundcloud", r"soundcloud\.com"),
        ]
        with patch.object(real_extractor, "gen_extractor_classes",
                          return_value=iter(fake_classes)):
            try:
                rows = utils.list_yt_dlp_extractors(force_refresh=True)
            finally:
                utils._EXTRACTOR_CACHE = None
        self.assertGreater(len(rows), 1, "X1 regression: only one extractor returned")
        self.assertEqual(
            {r["name"] for r in rows},
            {"YouTube", "Vimeo", "Dailymotion", "Soundcloud"},
        )
        names = [r["name"].lower() for r in rows]
        self.assertEqual(names, sorted(names))


# =========================================================================
# X2: cookie profile import preserves existing file_path
# =========================================================================

class CookieProfileImportMergeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        import persistence
        self._orig_cp = persistence.COOKIE_PROFILES_PATH
        persistence.COOKIE_PROFILES_PATH = Path(self._tmp.name) / "cp.json"
        self.addCleanup(setattr, persistence, "COOKIE_PROFILES_PATH", self._orig_cp)

    def test_existing_path_kept_new_profile_added_empty(self):
        from unittest.mock import patch
        import main as main_module
        from persistence import save_cookie_profiles, load_cookie_profiles
        save_cookie_profiles([
            {"id": "p1", "name": "Existing", "source": "Cookies file...",
             "file_path": "/local/path/to/cookies.txt"},
        ])

        class _FakeWindow:
            def __init__(self):
                self.settings = {}
                self.log_messages = []
            def log(self, msg):
                self.log_messages.append(msg)
            def _current_settings_dict(self):
                return {"media_type": "video"}
            def _apply_window_level_settings(self, s):
                self.settings = s
            def _refresh_download_profile_combo(self):
                pass
            def _schedule_scan(self):
                pass

        fake = _FakeWindow()
        payload = {
            "settings": {"media_type": "audio"},
            "download_profiles": [],
            "cookie_profiles": [
                {"id": "p1", "name": "Existing", "source": "Cookies file..."},
                {"id": "p2", "name": "New", "source": "Chrome", "browser": "chrome"},
            ],
            "url_rules": {"allowlist": [], "blocklist": []},
            "site_profiles": {},
            "ignored_urls": [],
        }
        with patch("persistence.save_download_profiles", return_value=True), \
             patch("persistence.save_url_rules", return_value=True), \
             patch("persistence.save_ignored_urls", return_value=True), \
             patch("site_profiles.save_site_profiles", return_value=True):
            main_module.DownloaderWindow._apply_export_payload(fake, payload)

        profiles = {p["id"]: p for p in load_cookie_profiles()}
        self.assertEqual(profiles["p1"]["file_path"], "/local/path/to/cookies.txt")
        self.assertEqual(profiles["p2"].get("file_path", ""), "")


# =========================================================================
# X3: scrub_settings_for_export removes secrets and local paths
# =========================================================================

class ScrubSettingsForExportTests(unittest.TestCase):
    def test_removes_secrets_and_local_paths(self):
        from persistence import scrub_settings_for_export
        source = {
            "media_type": "video", "preferred_quality": "1080p",
            "proxy": "http://user:pw@proxy.test:8080",
            "user_agent": "CustomUA",
            "cookie_file": "/home/alice/cookies.txt",
            "webhook_url": "https://hooks.test/secret",
            "post_download_command": "rm -rf /",
            "folder": "/home/alice/Downloads",
            "download_archive_path": "/home/alice/archive.txt",
            "source_address": "192.168.1.5",
            "panel": {
                "media_type": "video",
                "proxy": "http://user:pw@proxy.test:8080",
                "folder": "/home/alice/Downloads",
                "source_address": "192.168.1.5",
            },
        }
        result = scrub_settings_for_export(source)
        for key in ("proxy", "user_agent", "cookie_file", "webhook_url",
                    "post_download_command", "folder", "download_archive_path",
                    "source_address"):
            self.assertNotIn(key, result, key)
        for key in ("proxy", "folder", "source_address"):
            self.assertNotIn(key, result["panel"], key)
        self.assertEqual(result["media_type"], "video")
        self.assertEqual(result["panel"]["media_type"], "video")

    def test_does_not_mutate_original(self):
        from persistence import scrub_settings_for_export
        source = {"proxy": "http://x", "media_type": "video"}
        scrub_settings_for_export(source)
        self.assertEqual(source["proxy"], "http://x")


# =========================================================================
# Round 13: new built-in presets resolve through _resolve_profile
# =========================================================================

class NewBuiltinPresetResolutionTests(unittest.TestCase):
    def test_each_resolves_through_resolve_profile(self):
        from site_profiles import _resolve_profile
        for preset_id in ("music_mp3_320", "podcast_mono",
                          "archive_mp4", "phone_mp4_small"):
            with self.subTest(preset_id=preset_id):
                profile = _resolve_profile(f"builtin:{preset_id}")
                self.assertIsNotNone(profile)
                self.assertIn("settings", profile)

    def test_settings_validate(self):
        from constants import BUILTIN_DOWNLOAD_PROFILES
        from persistence import validate_settings
        for preset_id in ("music_mp3_320", "podcast_mono",
                          "archive_mp4", "phone_mp4_small"):
            with self.subTest(preset_id=preset_id):
                validated = validate_settings(BUILTIN_DOWNLOAD_PROFILES[preset_id]["settings"])
                self.assertIn(validated["media_type"], ("video", "audio"))


# =========================================================================
# Round 13: webhook delivery
# =========================================================================

class WebhookPostDeliveryTests(unittest.TestCase):
    def _make_window(self, settings):
        class _FakePanel:
            def proxy(self):
                return ""
        class _FakeWindow:
            def __init__(self):
                self.settings = settings
                self.options_panel = _FakePanel()
                self.log_messages = []
            def log(self, msg):
                self.log_messages.append(msg)
            # _on_webhook_event references self._post_webhook and
            # self._on_webhook_done. In production these are the real
            # DownloaderWindow methods. In these tests run_in_background
            # is patched, so neither is actually called — but Python
            # still has to *resolve* self._post_webhook to build the
            # run_in_background argument list, and self._on_webhook_done
            # to build the on_done lambda. Provide stand-ins so the
            # reference doesn't raise AttributeError.
            def _post_webhook(self, *args, **kwargs):
                return True, 200
            def _on_webhook_done(self, event_kind, result):
                pass
        return _FakeWindow()

    def test_event_filter_skips_unsubscribed(self):
        from unittest.mock import patch
        import main as main_module
        fake = self._make_window({
            "webhook_url": "https://hooks.test/x",
            "webhook_events": ["per_download"],
        })
        sent = []
        with patch("main.run_in_background",
                   side_effect=lambda *a, **kw: sent.append(a)):
            main_module.DownloaderWindow._on_webhook_event(
                fake, "queue_complete", "title", True)
        self.assertEqual(sent, [])

    def test_https_delivers_and_logs(self):
        from unittest.mock import patch
        import main as main_module
        fake = self._make_window({
            "webhook_url": "https://hooks.test/x",
            "webhook_events": ["per_download"],
        })
        captured = {}
        def fake_background(fn, *args, on_done=None, on_error=None, **kw):
            captured["fn"] = fn
            captured["args"] = args
            captured["on_done"] = on_done
        with patch("main.run_in_background", side_effect=fake_background):
            main_module.DownloaderWindow._on_webhook_event(
                fake, "per_download", "Test Title", True)
        url, payload = captured["args"]
        self.assertEqual(url, "https://hooks.test/x")
        self.assertEqual(payload["event"], "per_download")
        self.assertEqual(payload["title"], "Test Title")
        self.assertTrue(payload["success"])
        for key in ("timestamp", "app", "version"):
            self.assertIn(key, payload)

    def test_http_url_not_sent(self):
        from unittest.mock import patch
        import main as main_module
        fake = self._make_window({
            "webhook_url": "http://insecure.test/x",
            "webhook_events": ["per_download"],
        })
        sent = []
        with patch("main.run_in_background",
                   side_effect=lambda *a, **kw: sent.append(a)):
            main_module.DownloaderWindow._on_webhook_event(
                fake, "per_download", "Test Title", True)
        self.assertEqual(sent, [])

    def test_post_webhook_success(self):
        from unittest.mock import patch, MagicMock
        import main as main_module
        fake = self._make_window({"webhook_url": "https://hooks.test/x"})
        mock_resp = MagicMock()
        mock_resp.status = 200
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = lambda *a: False
        mock_opener = MagicMock()
        mock_opener.open.return_value = mock_resp
        with patch("utils.build_proxy_opener", return_value=mock_opener):
            ok, detail = main_module.DownloaderWindow._post_webhook(
                fake, "https://hooks.test/x",
                {"event": "per_download", "title": "T"})
        self.assertTrue(ok)
        self.assertEqual(detail, 200)
        req = mock_opener.open.call_args[0][0]
        self.assertEqual(req.method, "POST")

    def test_failure_is_logged_not_raised(self):
        import main as main_module
        class _W:
            log_messages = []
            def log(self, msg): self.log_messages.append(msg)
        fake = _W()
        main_module.DownloaderWindow._on_webhook_done(fake, "per_download",
                                                      (False, "HTTP 500"))
        self.assertTrue(any("failed" in m for m in fake.log_messages))
        self.assertTrue(any("HTTP 500" in m for m in fake.log_messages))

if __name__ == "__main__":
    unittest.main()