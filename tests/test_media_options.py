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

    def sponsorblock_enabled(self):
        return False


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


if __name__ == "__main__":
    unittest.main()
