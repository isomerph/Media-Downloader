"""Logic that used to live in the UI and now sits in core, tested without Qt."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from core.net import link_router
from core.downloads import playlist_selection
from core.downloads import services
from core.theme import system_theme
from core.net import thumbnails  # noqa: E402


class CoreExtractedTests(unittest.TestCase):
    def test_core_modules_do_not_import_qt(self):
        for mod in (link_router, playlist_selection, services, system_theme, thumbnails):
            top_level = [ln for ln in Path(mod.__file__).read_text(encoding="utf-8").splitlines()
                         if ln.startswith(("import PySide6", "from PySide6"))]
            self.assertEqual(top_level, [], mod.__name__)

    def test_mdu_scheme_url(self):
        self.assertEqual(link_router.extract_mdu_scheme_url("mdu://add?url=https%3A%2F%2Fexample.com%2Fa"),
                         "https://example.com/a")
        self.assertIsNone(link_router.extract_mdu_scheme_url("https://example.com"))
        self.assertIsNone(link_router.extract_mdu_scheme_url("mdu://add?url=file%3A%2F%2F%2Fetc%2Fpasswd"))

    def test_clone_safe_options_drops_exec_steps(self):
        out = services.clone_safe_options({"postprocessors": [{"key": "Exec"}, {"key": "FFmpegMetadata"}],
                                           "evil_key": 1})
        self.assertEqual(out["postprocessors"], [{"key": "FFmpegMetadata"}])
        self.assertNotIn("evil_key", out)

    def test_playlist_entry_helpers(self):
        self.assertTrue(playlist_selection.playlist_entry_failed(None))
        self.assertTrue(playlist_selection.playlist_entry_failed({"status": "Private"}))
        self.assertFalse(playlist_selection.playlist_entry_failed({"title": "ok"}))
        self.assertEqual(playlist_selection.playlist_entry_date({"upload_date": "20240131"}), "20240131")
        self.assertEqual(playlist_selection.playlist_entry_date({"upload_date": "junk"}), "")

    def test_thumbnail_refuses_non_http(self):
        self.assertIsNone(thumbnails.fetch_thumbnail_bytes("file:///etc/passwd"))

    def test_system_theme_unknown_is_none(self):
        with patch("platform.system", return_value="Plan9"):
            self.assertIsNone(system_theme.system_prefers_dark())

    def test_describe_status_never_checked(self):
        self.assertIn("Not checked", services.describe_status({}))


if __name__ == "__main__":
    unittest.main()
