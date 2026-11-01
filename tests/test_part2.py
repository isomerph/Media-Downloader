"""PART 2 feature tests: CLI parsing, presets, RTL, rate-limiting
settings, diagnostic bundle, crash recovery sentinel."""
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _qt_test_setup  # noqa: F401 - silence cosmetic Qt font warning

class CliParserTests(unittest.TestCase):
    def test_url_repeatable(self):
        from core.cli import build_parser
        args = build_parser().parse_args(["--url", "a", "--url", "b"])
        self.assertEqual(args.url, ["a", "b"])

    def test_urls_file_adds_and_skips_comments(self):
        from core.cli import build_parser, urls_from_args
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "u.txt"
            f.write_text("# comment\nhttps://a.test/1\n\nhttps://a.test/2\n")
            args = build_parser().parse_args(
                ["--urls-file", str(f)]
            )
            self.assertEqual(urls_from_args(args),
                             ["https://a.test/1", "https://a.test/2"])

    def test_combined_sources(self):
        from core.cli import build_parser, urls_from_args
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "u.txt"
            f.write_text("https://b.test/1\n")
            args = build_parser().parse_args(
                ["--url", "https://a.test/1", "--urls-file", str(f)]
            )
            self.assertEqual(urls_from_args(args),
                             ["https://a.test/1", "https://b.test/1"])


class PresetTests(unittest.TestCase):
    def test_new_presets_present(self):
        from core.constants import BUILTIN_DOWNLOAD_PROFILES
        for key in ("music_mp3_320", "podcast_mono",
                    "archive_mp4", "phone_mp4_small"):
            self.assertIn(key, BUILTIN_DOWNLOAD_PROFILES, key)

    def test_every_preset_has_settings(self):
        from core.constants import BUILTIN_DOWNLOAD_PROFILES
        for key, prof in BUILTIN_DOWNLOAD_PROFILES.items():
            self.assertIsInstance(prof.get("settings"), dict, key)
            self.assertIsInstance(prof.get("name"), str, key)


class RateLimitSettingsTests(unittest.TestCase):
    def test_defaults_zero(self):
        from core.persistence import validate_settings
        s = validate_settings({})
        self.assertEqual(s["min_request_interval_ms"], 0)
        self.assertEqual(s["max_request_interval_ms"], 0)

    def test_round_trip(self):
        from core.persistence import validate_settings
        s = validate_settings({
            "min_request_interval_ms": 500,
            "max_request_interval_ms": 2000,
        })
        self.assertEqual(s["min_request_interval_ms"], 500)
        self.assertEqual(s["max_request_interval_ms"], 2000)


class RtlSettingTests(unittest.TestCase):
    def test_default_auto(self):
        from core.persistence import validate_settings
        self.assertEqual(
            validate_settings({})["ui_layout_direction"], "auto",
        )

    def test_accepts_each_mode(self):
        from core.persistence import validate_settings
        for mode in ("auto", "ltr", "rtl"):
            self.assertEqual(
                validate_settings({"ui_layout_direction": mode})[
                    "ui_layout_direction"
                ],
                mode,
            )


class DiagnosticBundleTests(unittest.TestCase):
    def test_bundle_contains_expected_files(self):
        from core.diagnostics_bundle import create_bundle
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / "b.zip"
            ok, msg = create_bundle(
                str(dest),
                {"media_type": "video", "proxy": "http://user:pw@h:1"},
                {"item1": {"status": "Done", "title": "secret", "url": "https://x"}},
            )
            self.assertTrue(ok, msg)
            with zipfile.ZipFile(dest) as zf:
                names = zf.namelist()
                self.assertIn("versions.txt", names)
                self.assertIn("settings.json", names)
                self.assertIn("queue_summary.txt", names)
                settings = json.loads(zf.read("settings.json"))
                self.assertNotIn("proxy", settings)
                queue = zf.read("queue_summary.txt").decode()
                self.assertNotIn("secret", queue)
                self.assertNotIn("https://x", queue)


class CrashSentinelTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig = None
        import core.constants
        import core.persistence
        self._orig = core.constants.APP_DATA_DIR
        core.constants.APP_DATA_DIR = Path(self._tmp.name)

    def tearDown(self):
        import core.constants
        core.constants.APP_DATA_DIR = self._orig
        self._tmp.cleanup()

    def test_no_sentinel_means_no_crash(self):
        from core.persistence import session_crashed_last_time
        self.assertIsNone(session_crashed_last_time())

    def test_mark_and_detect(self):
        from core.persistence import (
            mark_session_active, session_crashed_last_time,
        )
        mark_session_active()
        ts = session_crashed_last_time()
        self.assertIsNotNone(ts)
        self.assertGreater(ts, 0)

    def test_clean_clears_sentinel(self):
        from core.persistence import (
            mark_session_active, mark_session_clean, session_crashed_last_time,
        )
        mark_session_active()
        mark_session_clean()
        self.assertIsNone(session_crashed_last_time())

# =========================================================================
# M1: requirements file lists every runtime dependency
# =========================================================================

class RequirementsFileTests(unittest.TestCase):
    def test_requirements_contains_core_dependencies(self):
        req_path = Path(__file__).resolve().parent.parent / "requirements.txt"
        self.assertTrue(req_path.is_file(), "requirements.txt missing at repo root")
        text = req_path.read_text(encoding="utf-8").lower()
        for package in ("mutagen", "pyside6", "yt-dlp", "plyer"):
            with self.subTest(package=package):
                self.assertIn(package, text, f"{package} missing from requirements.txt")


# =========================================================================
# C1: main() builds the window before marking the session active
# =========================================================================

class CrashDialogOrderTests(unittest.TestCase):
    def test_window_constructed_before_mark_session_active(self):
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication
        import ui.main as main_module

        order = []

        class _FakeWindow:
            def __init__(self, *a, **kw):
                order.append("window")
            def show(self):
                pass
            def _handle_cli_args(self, args):
                pass

        class _FakeLock:
            def __init__(self, *a, **kw):
                pass
            def tryLock(self, timeout=0):
                return True

        class _FakeQApplication:
            def __init__(self, *a, **kw):
                pass
            def setApplicationName(self, *a, **kw):
                pass
            def setWindowIcon(self, *a, **kw):
                pass
            def processEvents(self):
                pass
            def exec(self):
                return 0

        with tempfile.TemporaryDirectory() as tmpdir:
            config_path = Path(tmpdir) / "settings.json"
            config_path.write_text("{}", encoding="utf-8")
            app_data = Path(tmpdir) / "appdata"
            app_data.mkdir()

            with patch.object(main_module, "DownloaderWindow", _FakeWindow), \
                 patch.object(main_module, "QApplication", _FakeQApplication), \
                 patch.object(main_module, "QLockFile", _FakeLock), \
                 patch("core.persistence.mark_session_active",
                       lambda: order.append("mark_session_active")), \
                 patch("core.persistence.mark_session_clean", lambda: None), \
                 patch("core.persistence.configure_logging"), \
                 patch("core.persistence.migrate_linux_legacy_data", return_value=[]), \
                 patch("core.persistence.load_settings",
                       return_value={"last_seen_version": "0.1.0"}), \
                 patch("core.persistence.save_settings", return_value=True), \
                 patch("core.persistence.validate_settings",
                       side_effect=lambda d, base=None: d), \
                 patch("core.constants.CONFIG_PATH", config_path), \
                 patch("core.constants.APP_DATA_DIR", app_data), \
                 patch.object(main_module, "_find_app_icon_path", return_value=None), \
                 patch("utils.apply_pending_app_update"), \
                 patch("utils.get_app_install_dir", return_value=str(app_data)):
                with patch("ui.onboarding.maybe_show_whats_new", return_value=None):
                    try:
                        main_module.main()
                    except SystemExit:
                        pass

        self.assertIn("window", order)
        self.assertIn("mark_session_active", order)
        self.assertLess(order.index("window"), order.index("mark_session_active"))


# =========================================================================
# C2: _cli_main resolves --profile-id / --profile correctly
# =========================================================================

class CliMainProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def _run_cli(self, argv):
        from unittest.mock import patch
        import ui.main as main_module
        from core.queue_manager import QueueManager
        captured = []

        # _cli_main re-imports DownloadJob locally (from download_job
        # import DownloadJob), so patching main_module.DownloadJob has
        # no effect. Spy on the one method every job funnels through
        # instead — DownloadJob.enqueue_with() ends with a single
        # queue_manager.enqueue(...) call, so this catches every CLI
        # job regardless of how the class was imported.
        def spy_enqueue(manager_self, url, options, title=None, folder=None, **kwargs):
            captured.append({
                "url": url,
                "options": dict(options),
                "title": title,
                "folder": folder,
                **kwargs,
            })
            return "captured-item"

        with patch.object(QueueManager, "enqueue", spy_enqueue), \
             patch("core.persistence.configure_logging"), \
             patch("core.persistence.load_settings", return_value={}), \
             patch("core.persistence.validate_settings",
                   side_effect=lambda d, base=None: d), \
             patch("core.persistence.load_download_profiles", return_value=[]), \
             patch.object(type(self.app), "exec", return_value=0):
            try:
                code = main_module._cli_main(argv)
            except SystemExit as e:
                code = e.code
        return captured, code

    def test_builtin_podcast_mp3_applied(self):
        jobs, _code = self._run_cli([
            "--cli", "--url", "https://x.test/v",
            "--profile-id", "builtin:podcast_mp3", "--folder", "/tmp"])
        self.assertEqual(len(jobs), 1)
        opts = jobs[0]["options"]
        self.assertEqual(opts.get("format"), "bestaudio/best")
        pp_keys = [pp.get("key") for pp in opts.get("postprocessors", [])]
        self.assertIn("FFmpegExtractAudio", pp_keys)
        self.assertIn("EmbedThumbnail", pp_keys)
        extract = next(pp for pp in opts["postprocessors"]
                       if pp.get("key") == "FFmpegExtractAudio")
        self.assertEqual(extract["preferredcodec"], "mp3")

    def test_builtin_profile_by_display_name(self):
        jobs, _code = self._run_cli([
            "--cli", "--url", "https://x.test/v",
            "--profile", "Podcast MP3", "--folder", "/tmp"])
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["options"].get("format"), "bestaudio/best")

    def test_unknown_profile_uses_defaults(self):
        jobs, _code = self._run_cli([
            "--cli", "--url", "https://x.test/v",
            "--profile-id", "unknown-xyz", "--folder", "/tmp"])
        self.assertEqual(len(jobs), 1)
        self.assertNotEqual(jobs[0]["options"].get("format"), "bestaudio/best")

    def test_dry_run_does_not_enqueue(self):
        jobs, code = self._run_cli([
            "--cli", "--url", "https://x.test/v", "--dry-run"])
        self.assertEqual(jobs, [])
        self.assertEqual(code, 0)

    def test_bad_url_returns_exit_code_2(self):
        _jobs, code = self._run_cli(["--cli", "--url", "not a url"])
        self.assertEqual(code, 2)

    def test_no_urls_returns_exit_code_2(self):
        _jobs, code = self._run_cli(["--cli"])
        self.assertEqual(code, 2)


# =========================================================================
# T1: What's New dialog
# =========================================================================

class WhatsNewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_shown_on_update_not_fresh_install(self):
        from unittest.mock import patch
        from ui.onboarding import maybe_show_whats_new
        # Fresh install: no last_seen_version
        self.assertIsNone(maybe_show_whats_new({"last_seen_version": ""}))
        # Same version: already seen
        import ui.onboarding
        self.assertIsNone(
            maybe_show_whats_new({"last_seen_version": ui.onboarding.__version__}))

    def test_version_without_notes_shows_nothing(self):
        from unittest.mock import patch
        import ui.onboarding
        # Pretend last version differs but current version has no notes.
        orig_notes = dict(ui.onboarding._WHATS_NEW_NOTES)
        ui.onboarding._WHATS_NEW_NOTES.clear()
        try:
            result = ui.onboarding.maybe_show_whats_new(
                {"last_seen_version": "0.0.1"})
            self.assertIsNone(result)
        finally:
            ui.onboarding._WHATS_NEW_NOTES.update(orig_notes)

    def test_version_with_notes_returns_version(self):
        from unittest.mock import patch
        import ui.onboarding
        orig_notes = dict(ui.onboarding._WHATS_NEW_NOTES)
        ui.onboarding._WHATS_NEW_NOTES[ui.onboarding.__version__] = "Test notes"
        try:
            with patch.object(ui.onboarding, "WhatsNewDialog") as dlg_cls:
                dlg_cls.return_value.exec.return_value = 0
                with patch.object(dlg_cls, "deleteLater"):
                    result = ui.onboarding.maybe_show_whats_new(
                        {"last_seen_version": "0.0.1"})
            self.assertEqual(result, ui.onboarding.__version__)
        finally:
            ui.onboarding._WHATS_NEW_NOTES.clear()
            ui.onboarding._WHATS_NEW_NOTES.update(orig_notes)


# =========================================================================
# T1: Portable mode
# =========================================================================

class PortableModeTests(unittest.TestCase):
    """Calls the real `core.constants._is_portable()` and
    `_resolve_app_data_dir()` instead of re-implementing their logic.

    Both functions determine `exe_dir` from sys.frozen + sys.executable
    when frozen, and from `Path(__file__).parent.parent` when not. To
    test both branches without writing into the real project root, the
    tests use the frozen branch with a temporary "executable" path."""

    def _patched_frozen(self, tmp_path):
        """Context manager: sets sys.frozen=True and
        sys.executable=<tmp>/myapp.exe for the duration."""
        from contextlib import ExitStack
        import sys
        stack = ExitStack()
        stack.enter_context(patch.object(sys, "frozen", True, create=True))
        stack.enter_context(patch.object(
            sys, "executable", str(tmp_path / "myapp.exe")))
        return stack

    def test_is_portable_true_when_flag_exists(self):
        import core.constants
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            (tmp_path / "portable.flag").write_text("", encoding="utf-8")
            with self._patched_frozen(tmp_path):
                self.assertTrue(core.constants._is_portable())

    def test_is_portable_false_when_flag_missing(self):
        import core.constants
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            with self._patched_frozen(tmp_path):
                self.assertFalse(core.constants._is_portable())

    def test_resolve_app_data_dir_portable_uses_data_subdir(self):
        import core.constants
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            (tmp_path / "portable.flag").write_text("", encoding="utf-8")
            with self._patched_frozen(tmp_path):
                result = core.constants._resolve_app_data_dir()
            self.assertEqual(result, tmp_path / "data")

    def test_resolve_app_data_dir_non_portable_ignores_data_subdir(self):
        """Without a flag, _resolve_app_data_dir must NOT pick the
        portable data/ subdir. On Linux it returns the XDG path; on
        other platforms it returns Path.home(). Either way it's not
        <exe_dir>/data."""
        import core.constants
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            with self._patched_frozen(tmp_path):
                result = core.constants._resolve_app_data_dir()
            self.assertNotEqual(result, tmp_path / "data")

    def test_linux_install_not_reported_portable(self):
        """Without a portable.flag, IS_PORTABLE must be False even on
        Linux (where APP_DATA_DIR = ~/.config/mdu is not Path.home())."""
        import core.constants
        import sys
        if sys.platform.startswith("linux"):
            self.assertFalse(core.constants.IS_PORTABLE)


# =========================================================================
# curl-cffi: pinned in requirements + surfaced in Diagnostics
# =========================================================================

class RequirementsCurlCffiTests(unittest.TestCase):
    def test_curl_cffi_pinned(self):
        """curl-cffi is yt-dlp's impersonation dependency. Without it,
        yt-dlp silently falls back to a non-impersonating HTTP client,
        and WAF-protected sites return 410/403 to the app while the
        CLI (which has curl-cffi) succeeds on the same URL."""
        req_path = Path(__file__).resolve().parent.parent / "requirements.txt"
        self.assertTrue(req_path.is_file(), "requirements.txt missing")
        text = req_path.read_text(encoding="utf-8").lower()
        self.assertTrue(
            "curl-cffi" in text or "curl_cffi" in text
            or "yt-dlp[curl-cffi]" in text,
            "curl-cffi not pinned in requirements.txt - yt-dlp will "
            "fall back to a non-impersonating HTTP client on WAF sites",
        )


class CheckYtDlpCurlCffiTests(unittest.TestCase):
    def test_curl_cffi_field_present_in_diagnostics(self):
        from core.utils import check_yt_dlp
        ok, detail = check_yt_dlp()
        self.assertTrue(ok)
        self.assertIn("curl-cffi:", detail)

    def test_missing_curl_cffi_reported_as_not_installed(self):
        from unittest.mock import patch
        import builtins
        from core.utils import check_yt_dlp

        original_import = builtins.__import__
        def blocking_import(name, *args, **kwargs):
            if name == "curl_cffi":
                raise ImportError("simulated missing curl-cffi")
            return original_import(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=blocking_import):
            ok, detail = check_yt_dlp()
        self.assertTrue(ok)
        self.assertIn("curl-cffi: not installed", detail)


# =========================================================================
# Extend diagnostic bundle tests
# =========================================================================

class DiagnosticBundleExtendedTests(unittest.TestCase):
    def _build(self, settings, queue=None):
        from core.diagnostics_bundle import create_bundle
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / "b.zip"
            ok, msg = create_bundle(str(dest), settings, queue or {})
            self.assertTrue(ok, msg)
            import zipfile
            with zipfile.ZipFile(dest) as zf:
                return {n: zf.read(n) for n in zf.namelist()}

    def test_contains_exactly_five_documented_parts(self):
        parts = self._build({"media_type": "video"})
        expected_prefixes = {"versions.txt", "settings.json",
                             "queue_summary.txt", "cookie_profiles.txt"}
        # logs/ is a directory of files (0 or more).
        for name in expected_prefixes:
            self.assertIn(name, parts, name)
        self.assertTrue(all(
            name in expected_prefixes or name.startswith("logs/")
            for name in parts
        ), f"unexpected files in bundle: {set(parts) - expected_prefixes}")

    def test_no_urls_titles_or_paths_leak(self):
        parts = self._build(
            {"media_type": "video"},
            {"item1": {"status": "Done", "title": "SECRET VIDEO",
                       "url": "https://secret.test/v",
                       "file_path": "/home/user/secret.mp4"}})
        queue = parts["queue_summary.txt"].decode()
        for fragment in ("SECRET VIDEO", "secret.test", "/home/user/secret.mp4"):
            self.assertNotIn(fragment, queue)
        # Status and category do survive.
        self.assertIn("Done", queue)

    def test_private_item_shown_as_private_marker(self):
        parts = self._build(
            {"media_type": "video"},
            {"item1": {"status": "Downloading", "title": "Top Secret",
                       "url": "https://secret.test/v", "private": True}})
        queue = parts["queue_summary.txt"].decode()
        self.assertIn("<private>", queue)
        self.assertNotIn("Top Secret", queue)
        self.assertNotIn("secret.test", queue)

    def test_preview_matches_actual_contents(self):
        from core.diagnostics_bundle import describe_bundle_contents
        preview = describe_bundle_contents({"media_type": "video"}, {})
        # Preview describes all five categories.
        for section in ("versions.txt", "settings.json", "queue_summary.txt",
                        "cookie_profiles.txt", "logs/"):
            self.assertIn(section, preview)

# =========================================================================
# PART 2: mdu:// URL scheme parsing
# =========================================================================

# =========================================================================
# PART 2: error-help action buttons
# =========================================================================

class ErrorBannerActionTests(unittest.TestCase):
    """Verifies the Part-2 action buttons added to the error banners:
    rate_limit → open network options, region → open network options,
    expired_url → re-check link, extraction → update yt-dlp,
    drm → open page in browser.

    These are all exercised through the real `_on_tab_check_complete`
    with a fake window shaped like DownloaderWindow, since constructing
    a real one is multi-second on Windows (see test_ui.py's
    _QuietWindow for the rationale).

    T3: _on_tab_check_complete reads `_checking_count`, `video_tabs`
    and `_url_cache` unconditionally, even on the failure path (it
    decrements the counter, looks up the tab, and caches the
    (possibly failed) result). The fake window must carry those three
    attributes or the tests error with AttributeError before the
    banner logic runs."""

    def _make_window(self):
        from unittest.mock import MagicMock

        class _AutoDict(dict):
            """Missing keys return a fresh MagicMock (and cache it) so
            `video_tabs.get(url)` returns truthy for any URL without
            pre-listing them. The production code only calls
            `.get(url)` then `.set_result(...)` on the result; a
            MagicMock satisfies both."""
            def get(self, key, default=None):
                if key not in self:
                    self[key] = MagicMock()
                return self[key]

        class _FakeWindow:
            def __init__(self):
                self._banners = {}
                self.log_messages = []
                self._open_advanced_calls = []
                self._recheck_calls = []
                self._check_ytdlp_update_calls = []
                self._open_url_calls = []
                # T3: attributes _on_tab_check_complete touches.
                self._checking_count = 1
                self._url_cache = {}
                self.video_tabs = _AutoDict()
            def log(self, msg):
                self.log_messages.append(msg)
            def _refresh_card_for_url(self, url):
                pass
            def _update_add_all_button(self):
                pass
            def _show_banner(self, banner_id, level, message,
                             action_text="", on_action=None):
                self._banners[banner_id] = {
                    "level": level,
                    "message": message,
                    "action_text": action_text,
                    "on_action": on_action,
                }
            def _dismiss_banner(self, banner_id):
                self._banners.pop(banner_id, None)
            def _open_advanced_options(self, category=""):
                self._open_advanced_calls.append(category)
            def _recheck_url(self, url):
                self._recheck_calls.append(url)
            def _check_ytdlp_update(self, silent=True):
                self._check_ytdlp_update_calls.append(silent)
            def _open_url_in_browser(self, url):
                self._open_url_calls.append(url)
            def _open_cookie_profiles_dialog(self):
                pass
            def _open_login_browser(self):
                pass
            def _open_supported_sites(self, host=""):
                pass
            def _retry_failed_checks(self):
                pass
            def _failed_check_urls(self):
                return set()
        return _FakeWindow()

    def _fire_failure(self, fake, error_text, url="https://x.test/v"):
        from ui.main import DownloaderWindow
        fake._failed_check_urls = set()
        DownloaderWindow._on_tab_check_complete(
            fake, url, {"valid": False, "error": error_text})

    def test_rate_limit_has_network_options_action(self):
        fake = self._make_window()
        self._fire_failure(fake, "HTTP Error 429: Too Many Requests")
        banner = fake._banners["rate_limit"]
        self.assertEqual(banner["action_text"], "Open network options")
        banner["on_action"]()
        self.assertEqual(fake._open_advanced_calls, ["Network"])

    def test_region_has_network_options_action(self):
        fake = self._make_window()
        self._fire_failure(fake, "This video is not available in your country")
        banner = fake._banners["region_blocked"]
        self.assertEqual(banner["action_text"], "Open network options")
        banner["on_action"]()
        self.assertEqual(fake._open_advanced_calls, ["Network"])

    def test_expired_url_has_recheck_action(self):
        fake = self._make_window()
        url = "https://x.test/expired"
        self._fire_failure(fake, "URL has expired", url=url)
        banner = fake._banners["expired_url"]
        self.assertEqual(banner["action_text"], "Re-check link")
        banner["on_action"]()
        self.assertEqual(fake._recheck_calls, [url])

    def test_extraction_has_update_ytdlp_action(self):
        fake = self._make_window()
        fake._check_ytdlp_update_calls = []
        fake._check_ytdlp_update = lambda silent=True: fake._check_ytdlp_update_calls.append(silent)
        self._fire_failure(fake, "Unable to extract video data")
        banner = fake._banners["extraction_failed"]
        self.assertEqual(banner["action_text"], "Update yt-dlp")
        banner["on_action"]()
        self.assertEqual(fake._check_ytdlp_update_calls, [False])

    def test_drm_has_open_browser_action(self):
        fake = self._make_window()
        fake._open_url_calls = []
        fake._open_url_in_browser = lambda url: fake._open_url_calls.append(url)
        self._fire_failure(fake, "This video is protected by DRM (widevine)")
        banner = fake._banners["drm_protected"]
        self.assertEqual(banner["action_text"], "Open page in browser")
        banner["on_action"]()
        self.assertEqual(fake._open_url_calls, ["https://x.test/v"])

    def test_login_banner_has_direct_login_action_when_webengine_available(self):
        """#9: the login banner offers the direct fix (open the in-app
        login browser) when QtWebEngine is present."""
        from unittest.mock import patch
        fake = self._make_window()
        fake._open_login_browser_calls = []
        fake._open_login_browser = lambda: fake._open_login_browser_calls.append(True)
        with patch("browser_login.webengine_available", return_value=True):
            self._fire_failure(fake, "ERROR: Sign in to view this video")
        banner = fake._banners["login_required"]
        self.assertEqual(banner["action_text"], "Log in & save cookies")
        banner["on_action"]()
        self.assertEqual(fake._open_login_browser_calls, [True])

    def test_login_banner_falls_back_to_manage_when_webengine_missing(self):
        from unittest.mock import patch
        fake = self._make_window()
        fake._open_cookie_profiles_calls = []
        fake._open_cookie_profiles_dialog = lambda: fake._open_cookie_profiles_calls.append(True)
        with patch("browser_login.webengine_available", return_value=False):
            self._fire_failure(fake, "ERROR: Sign in to view this video")
        banner = fake._banners["login_required"]
        self.assertEqual(banner["action_text"], "Manage cookie profiles")
        banner["on_action"]()
        self.assertEqual(fake._open_cookie_profiles_calls, [True])

    def test_age_restricted_banner_has_login_action(self):
        from unittest.mock import patch
        fake = self._make_window()
        fake._open_login_browser_calls = []
        fake._open_login_browser = lambda: fake._open_login_browser_calls.append(True)
        with patch("browser_login.webengine_available", return_value=True):
            self._fire_failure(fake, "Sign in to confirm your age")
        banner = fake._banners["age_restricted"]
        self.assertEqual(banner["action_text"], "Log in & save cookies")
        banner["on_action"]()
        self.assertEqual(fake._open_login_browser_calls, [True])

class MduSchemeParsingTests(unittest.TestCase):
    def test_extracts_url_parameter(self):
        from ui.main import _extract_mdu_scheme_url
        self.assertEqual(
            _extract_mdu_scheme_url("mdu://add?url=https://x.test/v"),
            "https://x.test/v",
        )

    def test_accepts_bare_form(self):
        from ui.main import _extract_mdu_scheme_url
        self.assertEqual(
            _extract_mdu_scheme_url("mdu://?url=https://x.test/v"),
            "https://x.test/v",
        )

    def test_case_insensitive_scheme(self):
        from ui.main import _extract_mdu_scheme_url
        self.assertEqual(
            _extract_mdu_scheme_url("MDU://add?url=https://x.test/v"),
            "https://x.test/v",
        )

    def test_accepts_short_u_param(self):
        from ui.main import _extract_mdu_scheme_url
        self.assertEqual(
            _extract_mdu_scheme_url("mdu://add?u=https://x.test/v"),
            "https://x.test/v",
        )

    def test_returns_none_for_non_mdu(self):
        from ui.main import _extract_mdu_scheme_url
        self.assertIsNone(_extract_mdu_scheme_url("https://x.test/v"))
        self.assertIsNone(_extract_mdu_scheme_url(""))
        self.assertIsNone(_extract_mdu_scheme_url(None))
        self.assertIsNone(_extract_mdu_scheme_url(42))

    def test_returns_none_for_missing_url_param(self):
        from ui.main import _extract_mdu_scheme_url
        self.assertIsNone(_extract_mdu_scheme_url("mdu://add"))
        self.assertIsNone(_extract_mdu_scheme_url("mdu://add?foo=bar"))

    def test_rejects_invalid_payload(self):
        from ui.main import _extract_mdu_scheme_url
        # parse_qs unquotes "+" to space; "not a url" fails validate_url.
        self.assertIsNone(_extract_mdu_scheme_url("mdu://add?url=not+a+url"))

if __name__ == "__main__":
    unittest.main()