import unittest
from unittest.mock import patch

import _testkit  # noqa: F401
from core.downloads import format_selection


class FakeYdl:
    result = None

    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, url, download=False):
        return FakeYdl.result


def check(result, url="https://8.8.8.8/watch?v=1"):
    FakeYdl.result = result
    with patch.object(format_selection.yt_dlp, "YoutubeDL", FakeYdl):
        return format_selection.check_link_status(url)


class InspectionTests(unittest.TestCase):
    def test_nothing_extracted_is_a_clean_failure(self):
        out = check(None)
        self.assertFalse(out["valid"])

    def test_playlist_with_unavailable_entries_does_not_crash(self):
        out = check(
            {"_type": "playlist", "id": "PL1", "title": "P", "entries": [None, {"id": "1", "title": "A"}, None]}
        )
        self.assertTrue(out.get("valid"), out)
        self.assertEqual(out.get("playlist_count"), 1)

    def test_empty_playlist_is_handled(self):
        out = check({"_type": "playlist", "id": "PL1", "title": "P", "entries": None})
        self.assertIn("valid", out)


if __name__ == "__main__":
    unittest.main()
