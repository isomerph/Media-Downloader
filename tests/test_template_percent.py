import unittest
from pathlib import Path

import yt_dlp

import _testkit  # noqa: F401
from core.downloads.download_service import output_template_in


class PercentTests(unittest.TestCase):
    def test_percent_in_folder_is_literal(self):
        for folder in ("/tmp/100% done", "/tmp/%(title)s", "/tmp/50%s"):
            template = output_template_in(Path(folder), "%(title)s.%(ext)s")
            ydl = yt_dlp.YoutubeDL({"outtmpl": template, "quiet": True})
            name = ydl.prepare_filename({"title": "T", "ext": "mp4", "id": "1"})
            self.assertEqual(Path(name), Path(folder) / "T.mp4")


if __name__ == "__main__":
    unittest.main()
