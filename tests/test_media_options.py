import unittest

import _testkit  # noqa: F401
from core.downloads.download_service import build_media_options


class Panel:
    """Every accessor answers "off"/blank unless the test turns it on."""

    def __init__(self, **on):
        self._on = on

    def __getattr__(self, name):
        if name in self._on:
            value = self._on[name]
            return lambda *a, **k: value
        return lambda *a, **k: ""

    def media_type(self):
        return "video"


def _pp(options, key):
    return [p for p in options.get("postprocessors", []) if p["key"] == key]


class MediaOptionTests(unittest.TestCase):
    def build(self, **on):
        return build_media_options(Panel(**on), "720p")

    def test_embedded_thumbnail_keeps_the_sidecar_when_both_are_wanted(self):
        both = self.build(download_thumb=True, embed_thumb_in_file=True)
        self.assertTrue(both["writethumbnail"])
        self.assertTrue(_pp(both, "EmbedThumbnail")[0]["already_have_thumbnail"])
        embed_only = self.build(embed_thumb_in_file=True)
        self.assertFalse(_pp(embed_only, "EmbedThumbnail")[0]["already_have_thumbnail"])

    def test_metadata_and_chapters_are_independent(self):
        chapters_only = _pp(self.build(embed_chapters=True), "FFmpegMetadata")[0]
        self.assertEqual((bool(chapters_only["add_metadata"]), bool(chapters_only["add_chapters"])), (False, True))
        meta_only = _pp(self.build(embed_metadata=True), "FFmpegMetadata")[0]
        self.assertEqual((bool(meta_only["add_metadata"]), bool(meta_only["add_chapters"])), (True, False))
        self.assertEqual(_pp(self.build(), "FFmpegMetadata"), [])

    def test_bad_clip_range_is_not_half_applied(self):
        bad = self.build(clip_enabled=True, clip_start="xx", clip_end="5")
        self.assertNotIn("download_ranges", bad)
        good = self.build(clip_enabled=True, clip_start="0:05", clip_end="0:10")
        self.assertEqual(good["download_ranges"](None, None), [{"start_time": 5.0, "end_time": 10.0}])


class OrderAndHeaderTests(unittest.TestCase):
    def test_cutting_precedes_every_embed_step(self):
        options = build_media_options(
            Panel(
                sponsorblock_enabled=True,
                sponsorblock_categories=["sponsor"],
                embed_metadata=True,
                embed_thumb_in_file=True,
            ),
            "720p",
        )
        keys = [p["key"] for p in options["postprocessors"]]
        self.assertLess(keys.index("ModifyChapters"), keys.index("FFmpegMetadata"))
        self.assertLess(keys.index("ModifyChapters"), keys.index("EmbedThumbnail"))
        self.assertLess(keys.index("SponsorBlock"), keys.index("ModifyChapters"))

    def test_subtitle_convert_then_embed_keeps_the_sidecar(self):
        options = build_media_options(
            Panel(
                download_subs=True,
                sub_langs_entered=True,
                sub_langs=["en"],
                sub_format="SRT",
                subtitle_delivery_mode="embed",
            ),
            "720p",
        )
        steps = [p for p in options["postprocessors"] if p["key"] != "FFmpegVideoRemuxer"]
        self.assertEqual([p["key"] for p in steps], ["FFmpegSubtitlesConvertor", "FFmpegEmbedSubtitle"])
        self.assertTrue(steps[1]["already_have_subtitle"])

    def test_user_agent_reaches_the_request_headers_yt_dlp_sends(self):
        import yt_dlp

        ydl = yt_dlp.YoutubeDL({"http_headers": {"User-Agent": "MyAgent/1"}, "quiet": True})
        self.assertEqual(ydl._calc_headers({"url": "https://example.org/v"}).get("User-Agent"), "MyAgent/1")


if __name__ == "__main__":
    unittest.main()
