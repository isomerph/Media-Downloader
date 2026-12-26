"""F35: audio language choice, several audio tracks in one file, 8K in the quality list, HDR names."""

import base64
import json
import os
import subprocess
import tempfile
import unittest

import yt_dlp

import _testkit  # noqa: F401
from _testkit import FFMPEG
from core.base import VIDEO_QUALITY_PRESETS, validate_settings
from core.downloads.download_service import build_media_options
from core.downloads.format_choice import available_heights, height_caption
from core.downloads.format_selection import clean_audio_languages, hdr_label, video_format_selector
from core.downloads.queue_manager import SettingsPanel


def _fake_url(fmt):
    fmt.setdefault("url", "http://example.invalid/" + fmt["format_id"])
    fmt.setdefault("protocol", "https")
    return fmt


def _formats(*, languages=("en", "de", "fr"), with_hdr=True):
    formats = [
        {
            "format_id": "v-sdr",
            "vcodec": "avc1",
            "acodec": "none",
            "height": 1080,
            "ext": "mp4",
            "dynamic_range": "SDR",
        },
        {"format_id": "v-8k", "vcodec": "av01", "acodec": "none", "height": 4320, "ext": "mp4", "dynamic_range": "SDR"},
    ]
    if with_hdr:
        formats.append(
            {
                "format_id": "v-hdr",
                "vcodec": "vp09",
                "acodec": "none",
                "height": 2160,
                "ext": "webm",
                "dynamic_range": "HDR10",
            }
        )
    for lang in languages:
        formats.append(
            {
                "format_id": f"a-{lang}",
                "vcodec": "none",
                "acodec": "mp4a.40.2",
                "language": lang,
                "abr": 128,
                "ext": "m4a",
            }
        )
        formats.append(
            {
                "format_id": f"a-{lang}-hi",
                "vcodec": "none",
                "acodec": "mp4a.40.2",
                "language": f"{lang}-US",
                "abr": 256,
                "ext": "m4a",
            }
        )
    return [_fake_url(f) for f in formats]


def _selected(selector, formats, multi=False):
    ydl = yt_dlp.YoutubeDL({"format": selector, "allow_multiple_audio_streams": multi, "quiet": True, "logger": None})
    chosen = list(ydl.build_format_selector(selector)({"formats": formats, "incomplete_formats": False}))
    return [f["format_id"] for f in (chosen[0].get("requested_formats") or [chosen[0]])]


class SelectorTests(unittest.TestCase):
    def test_language_codes_are_cleaned(self):
        self.assertEqual(clean_audio_languages("en, de;fr, EN, pt-BR"), ["en", "de", "fr", "pt-BR"])
        self.assertEqual(clean_audio_languages("en]/best[height<=1,  x"), [])  # nothing that could add a clause
        self.assertEqual(clean_audio_languages(None), [])
        many = ",".join(a + b for a in "abcd" for b in "xyz")
        self.assertEqual(len(clean_audio_languages(many)), 8)

    def test_no_language_keeps_the_old_selector(self):
        self.assertEqual(video_format_selector("1080p"), "bestvideo[height<=1080]+bestaudio/best[height<=1080]")

    def test_one_language_picks_that_audio(self):
        selector = video_format_selector("Best", audio_languages=["de"])
        # yt-dlp ranks HDR above resolution, so the 2160p HDR10 stream beats the 8K SDR one
        self.assertEqual(_selected(selector, _formats()), ["v-hdr", "a-de-hi"])

    def test_several_languages_keep_one_track_each(self):
        selector = video_format_selector("2160p", audio_languages=["en", "fr"])
        self.assertEqual(_selected(selector, _formats(), multi=True), ["v-hdr", "a-en-hi", "a-fr-hi"])

    def test_a_missing_language_falls_back_to_normal_audio(self):
        selector = video_format_selector("1080p", audio_languages=["ja"])
        chosen = _selected(selector, _formats())
        self.assertEqual(chosen[0], "v-sdr")
        self.assertEqual(len(chosen), 2)

    def test_untagged_audio_still_downloads(self):
        formats = _formats(languages=()) + [
            _fake_url({"format_id": "a-plain", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 128, "ext": "m4a"})
        ]
        self.assertEqual(_selected(video_format_selector("1080p", audio_languages=["en"]), formats)[1], "a-plain")


class PanelTests(unittest.TestCase):
    def test_options_carry_the_language_and_allow_several_tracks(self):
        one = build_media_options(SettingsPanel({"audio_language": "de"}), "Best")
        self.assertIn("[language^=de]", one["format"])
        self.assertNotIn("allow_multiple_audio_streams", one)
        many = build_media_options(SettingsPanel({"audio_language": "en, de"}), "Best")
        self.assertTrue(many["allow_multiple_audio_streams"])
        keys = [pp["key"] for pp in many["postprocessors"]]
        self.assertIn("FFmpegMetadata", keys)  # writes the per-track language tags

    def test_audio_only_mode_prefers_the_language(self):
        options = build_media_options(SettingsPanel({"media_type": "audio", "audio_language": "fr"}), "Best")
        self.assertTrue(options["format"].startswith("bestaudio[language^=fr]/bestaudio"))

    def test_setting_is_kept_and_defaults_empty(self):
        self.assertEqual(validate_settings({})["audio_language"], "")
        self.assertEqual(validate_settings({"audio_language": "en, de"})["audio_language"], "en, de")


class QualityListTests(unittest.TestCase):
    def test_8k_is_offered_and_named(self):
        self.assertIn("4320p", VIDEO_QUALITY_PRESETS)
        self.assertEqual(height_caption(4320), "8K")
        self.assertEqual(available_heights(_formats())[0], 4320)
        self.assertIn("height<=4320", video_format_selector("4320p"))

    def test_hdr_is_named_as_the_site_reports_it(self):
        names = {f["format_id"]: hdr_label(f) for f in _formats()}
        self.assertEqual((names["v-hdr"], names["v-sdr"], names["a-en"]), ("HDR10", "", ""))
        self.assertEqual(hdr_label({"dynamic_range": "DV"}), "Dolby Vision")
        self.assertEqual(hdr_label({"dynamic_range": "HDR10+"}), "HDR10+")
        self.assertEqual(hdr_label({"format_note": "2160p HDR"}), "HDR")


class RealMergeTests(unittest.TestCase):
    """Real ffmpeg: the merged file keeps every wanted track and tags each with its language."""

    def test_two_languages_end_up_as_two_tagged_audio_tracks(self):
        with tempfile.TemporaryDirectory() as tmp:

            def run(*args):
                subprocess.run([FFMPEG, "-v", "error", "-y", *args], check=True)

            run(
                "-f",
                "lavfi",
                "-i",
                "color=c=red:s=64x64:d=1:r=10",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-f",
                "mp4",
                "-movflags",
                "frag_keyframe+empty_moov",
                os.path.join(tmp, "v.mp4"),
            )
            for lang, hz in (("en", 440), ("de", 660)):
                run(
                    "-f",
                    "lavfi",
                    "-i",
                    f"sine=frequency={hz}:d=1",
                    "-c:a",
                    "aac",
                    "-f",
                    "mp4",
                    os.path.join(tmp, f"{lang}.m4a"),
                )

            def uri(name):
                with open(os.path.join(tmp, name), "rb") as handle:
                    return "data:application/octet-stream;base64," + base64.b64encode(handle.read()).decode()

            info = {
                "id": "x",
                "title": "Clip",
                "ext": "mp4",
                "extractor": "t",
                "extractor_key": "T",
                "webpage_url": "http://example.invalid/x",
                "formats": [
                    {
                        "format_id": "v",
                        "url": uri("v.mp4"),
                        "ext": "mp4",
                        "vcodec": "avc1",
                        "acodec": "none",
                        "height": 64,
                        "protocol": "https",
                    },
                    {
                        "format_id": "a-en",
                        "url": uri("en.m4a"),
                        "ext": "m4a",
                        "vcodec": "none",
                        "acodec": "mp4a.40.2",
                        "language": "en",
                        "protocol": "https",
                    },
                    {
                        "format_id": "a-de",
                        "url": uri("de.m4a"),
                        "ext": "m4a",
                        "vcodec": "none",
                        "acodec": "mp4a.40.2",
                        "language": "de",
                        "protocol": "https",
                    },
                ],
            }
            out = os.path.join(tmp, "out")
            os.makedirs(out)
            options = build_media_options(SettingsPanel({"audio_language": "en, de", "container": "MKV"}), "Best")
            options.update({"outtmpl": os.path.join(out, "%(title)s.%(ext)s"), "quiet": True, "no_warnings": True})
            options["postprocessors"] = [pp for pp in options["postprocessors"] if pp["key"] == "FFmpegMetadata"]
            options.pop("merge_output_format", None)
            options["merge_output_format"] = "mkv"
            with yt_dlp.YoutubeDL(options) as ydl:
                ydl.process_ie_result(info, download=True)
            (name,) = os.listdir(out)
            probe = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "stream=codec_type:stream_tags=language",
                    "-of",
                    "json",
                    os.path.join(out, name),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            streams = json.loads(probe.stdout)["streams"]
            audio = [s for s in streams if s["codec_type"] == "audio"]
            self.assertEqual(len(audio), 2)
            self.assertEqual(sorted(s.get("tags", {}).get("language") for s in audio), ["deu", "eng"])


if __name__ == "__main__":
    unittest.main()
