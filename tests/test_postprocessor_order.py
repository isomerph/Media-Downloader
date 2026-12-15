"""D07: post-processing steps run in an order that does not lose earlier work."""

import unittest

from PySide6.QtWidgets import QApplication

import _testkit  # noqa: F401
from core.downloads.download_service import build_media_options
from ui.pages.options_panel import OptionsPanel


def keys(options):
    return [p["key"] for p in options.get("postprocessors", [])]


class OrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def panel(self):
        p = OptionsPanel()
        self.addCleanup(p.deleteLater)
        p.sponsorblock_check.setChecked(True)
        p.download_subs_check.setChecked(True)
        p.embed_metadata_check.setChecked(True)
        p.embed_thumb_in_file_check.setChecked(True)
        return p

    def test_video_cut_then_subtitles_then_metadata_then_thumbnail(self):
        p = self.panel()
        p.subtitle_delivery_combo.setCurrentIndex(p.subtitle_delivery_combo.findData("embed"))
        order = keys(build_media_options(p, "1080p"))
        for earlier, later in (
            ("SponsorBlock", "ModifyChapters"),
            ("ModifyChapters", "FFmpegEmbedSubtitle"),
            ("FFmpegEmbedSubtitle", "FFmpegMetadata"),
            ("FFmpegMetadata", "EmbedThumbnail"),
        ):
            self.assertIn(earlier, order)
            self.assertIn(later, order)
            self.assertLess(order.index(earlier), order.index(later), order)

    def test_the_thumbnail_is_always_last(self):
        order = keys(build_media_options(self.panel(), "1080p"))
        self.assertEqual(order[-1], "EmbedThumbnail")

    def test_audio_cut_comes_after_extraction_and_before_embedding(self):
        p = self.panel()
        p.audio_radio.setChecked(True)
        order = keys(build_media_options(p, "best"))
        if "FFmpegExtractAudio" in order:
            self.assertLess(order.index("FFmpegExtractAudio"), order.index("EmbedThumbnail"))
        self.assertNotIn("FFmpegEmbedSubtitle", order)  # audio containers have no subtitle track
        self.assertLess(order.index("ModifyChapters"), order.index("FFmpegMetadata"))


if __name__ == "__main__":
    unittest.main()
