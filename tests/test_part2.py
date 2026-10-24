"""PART 2 feature tests: CLI parsing, presets, RTL, rate-limiting
settings, diagnostic bundle, crash recovery sentinel."""
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


class CliParserTests(unittest.TestCase):
    def test_url_repeatable(self):
        from cli import build_parser
        args = build_parser().parse_args(["--url", "a", "--url", "b"])
        self.assertEqual(args.url, ["a", "b"])

    def test_urls_file_adds_and_skips_comments(self):
        from cli import build_parser, urls_from_args
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "u.txt"
            f.write_text("# comment\nhttps://a.test/1\n\nhttps://a.test/2\n")
            args = build_parser().parse_args(
                ["--urls-file", str(f)]
            )
            self.assertEqual(urls_from_args(args),
                             ["https://a.test/1", "https://a.test/2"])

    def test_combined_sources(self):
        from cli import build_parser, urls_from_args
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
        from constants import BUILTIN_DOWNLOAD_PROFILES
        for key in ("music_mp3_320", "podcast_mono",
                    "archive_mp4", "phone_mp4_small"):
            self.assertIn(key, BUILTIN_DOWNLOAD_PROFILES, key)

    def test_every_preset_has_settings(self):
        from constants import BUILTIN_DOWNLOAD_PROFILES
        for key, prof in BUILTIN_DOWNLOAD_PROFILES.items():
            self.assertIsInstance(prof.get("settings"), dict, key)
            self.assertIsInstance(prof.get("name"), str, key)


class RateLimitSettingsTests(unittest.TestCase):
    def test_defaults_zero(self):
        from persistence import validate_settings
        s = validate_settings({})
        self.assertEqual(s["min_request_interval_ms"], 0)
        self.assertEqual(s["max_request_interval_ms"], 0)

    def test_round_trip(self):
        from persistence import validate_settings
        s = validate_settings({
            "min_request_interval_ms": 500,
            "max_request_interval_ms": 2000,
        })
        self.assertEqual(s["min_request_interval_ms"], 500)
        self.assertEqual(s["max_request_interval_ms"], 2000)


class RtlSettingTests(unittest.TestCase):
    def test_default_auto(self):
        from persistence import validate_settings
        self.assertEqual(
            validate_settings({})["ui_layout_direction"], "auto",
        )

    def test_accepts_each_mode(self):
        from persistence import validate_settings
        for mode in ("auto", "ltr", "rtl"):
            self.assertEqual(
                validate_settings({"ui_layout_direction": mode})[
                    "ui_layout_direction"
                ],
                mode,
            )


class DiagnosticBundleTests(unittest.TestCase):
    def test_bundle_contains_expected_files(self):
        from diagnostics_bundle import create_bundle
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
        import constants
        import persistence
        self._orig = constants.APP_DATA_DIR
        constants.APP_DATA_DIR = Path(self._tmp.name)

    def tearDown(self):
        import constants
        constants.APP_DATA_DIR = self._orig
        self._tmp.cleanup()

    def test_no_sentinel_means_no_crash(self):
        from persistence import session_crashed_last_time
        self.assertIsNone(session_crashed_last_time())

    def test_mark_and_detect(self):
        from persistence import (
            mark_session_active, session_crashed_last_time,
        )
        mark_session_active()
        ts = session_crashed_last_time()
        self.assertIsNotNone(ts)
        self.assertGreater(ts, 0)

    def test_clean_clears_sentinel(self):
        from persistence import (
            mark_session_active, mark_session_clean, session_crashed_last_time,
        )
        mark_session_active()
        mark_session_clean()
        self.assertIsNone(session_crashed_last_time())


if __name__ == "__main__":
    unittest.main()