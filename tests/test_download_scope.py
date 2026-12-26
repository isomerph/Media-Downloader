"""F34: subtitles-only and thumbnail-only downloads never fetch the media and say what they saved."""

import base64
import os
import tempfile
import unittest

import yt_dlp

import _testkit  # noqa: F401
from core.base import SynchronousScheduler, validate_settings
from core.downloads.download_service import build_media_options
from core.downloads.queue_manager import QueueManager, SettingsPanel
from core.downloads.workers import _SavedFilesReporter


def _panel(**settings):
    return SettingsPanel(settings)


def _data_uri(mime, payload):
    return f"data:{mime};base64," + base64.b64encode(payload).decode()


class ScopeOptionTests(unittest.TestCase):
    def test_setting_is_checked_and_defaults_to_media(self):
        self.assertEqual(validate_settings({})["download_scope"], "media")
        self.assertEqual(validate_settings({"download_scope": "bogus"})["download_scope"], "media")
        self.assertEqual(validate_settings({"download_scope": "subtitles"})["download_scope"], "subtitles")

    def test_media_scope_is_unchanged(self):
        options = build_media_options(_panel(), "720p")
        self.assertNotIn("skip_download", options)
        self.assertIn("format", options)

    def test_subtitles_only_skips_the_media_and_all_embed_steps(self):
        options = build_media_options(
            _panel(
                download_scope="subtitles",
                sub_lang="en, de",
                sub_format="VTT",
                embed_metadata=True,
                embed_thumb_in_file=True,
                sponsorblock_enabled=True,
                subtitle_delivery_mode="embed",
            ),
            "720p",
        )
        self.assertTrue(options["skip_download"])
        self.assertTrue(options["writesubtitles"])
        self.assertEqual(options["subtitleslangs"], ["en", "de"])
        self.assertEqual(options["subtitlesformat"], "vtt")
        self.assertNotIn("writethumbnail", options)
        for key in ("format", "embedsubtitles", "sponsorblock_remove", "merge_output_format"):
            self.assertNotIn(key, options)
        keys = [pp["key"] for pp in options["postprocessors"]]
        self.assertEqual(keys, ["FFmpegSubtitlesConvertor"])

    def test_subtitles_only_works_with_the_subtitle_box_off_and_asks_for_auto_captions(self):
        options = build_media_options(_panel(download_scope="subtitles", download_subs=False), "Best")
        self.assertTrue(options["writesubtitles"])
        self.assertTrue(options["writeautomaticsub"])
        off = build_media_options(_panel(download_scope="subtitles", include_auto_captions=False), "Best")
        self.assertNotIn("writeautomaticsub", off)

    def test_thumbnail_only_keeps_the_picture_and_its_converter(self):
        options = build_media_options(
            _panel(download_scope="thumbnail", thumbnail_format="PNG", download_subs=True, embed_chapters=True),
            "Best",
        )
        self.assertTrue(options["skip_download"])
        self.assertTrue(options["writethumbnail"])
        for key in ("writesubtitles", "subtitleslangs", "format"):
            self.assertNotIn(key, options)
        self.assertEqual(options["postprocessors"], [{"key": "FFmpegThumbnailsConvertor", "format": "png"}])

    def test_audio_mode_also_never_fetches_audio(self):
        options = build_media_options(_panel(download_scope="thumbnail", media_type="audio"), "Best")
        self.assertTrue(options["skip_download"])
        self.assertNotIn("format", options)
        self.assertNotIn("audioformat", options)


class RealYtDlpTests(unittest.TestCase):
    """Runs yt-dlp itself on an in-memory page (data: links), so no network is needed."""

    def _run(self, options, info):
        with tempfile.TemporaryDirectory() as out:
            full = {"outtmpl": os.path.join(out, "%(title)s.%(ext)s"), "quiet": True, "no_warnings": True, **options}
            ydl = yt_dlp.YoutubeDL(full)
            reporter = _SavedFilesReporter()
            ydl.add_post_processor(reporter, when="before_dl")
            ydl.process_ie_result(info, download=True)
            return sorted(os.listdir(out)), [os.path.basename(p) for p in reporter.paths if os.path.isfile(p)]

    def _info(self):
        return {
            "id": "x1",
            "title": "Clip",
            "ext": "mp4",
            "extractor": "t",
            "extractor_key": "T",
            "webpage_url": "http://example.invalid/x1",
            "formats": [{"format_id": "a", "url": "http://example.invalid/x1.mp4", "ext": "mp4"}],
            "subtitles": {"en": [{"ext": "vtt", "url": _data_uri("text/vtt", b"WEBVTT\n")}]},
            "thumbnails": [{"id": "0", "url": _data_uri("image/jpeg", b"\xff\xd8\xff")}],
        }

    def test_subtitles_only_writes_just_the_subtitle(self):
        options = build_media_options(_panel(download_scope="subtitles", sub_lang="en", sub_format="Original"), "Best")
        options.pop("postprocessors", None)  # the converter needs ffmpeg; the options test covers it
        on_disk, reported = self._run(options, self._info())
        self.assertEqual(on_disk, ["Clip.en.vtt"])
        self.assertEqual(reported, ["Clip.en.vtt"])

    def test_thumbnail_only_writes_just_the_picture(self):
        options = build_media_options(_panel(download_scope="thumbnail"), "Best")
        on_disk, reported = self._run(options, self._info())
        self.assertEqual(on_disk, ["Clip.jpg"])
        self.assertEqual(reported, ["Clip.jpg"])

    def test_no_matching_subtitle_leaves_nothing_behind(self):
        options = build_media_options(_panel(download_scope="subtitles", sub_lang="fr", sub_format="Original"), "Best")
        options.pop("postprocessors", None)
        on_disk, reported = self._run(options, self._info())
        self.assertEqual((on_disk, reported), ([], []))


class CompletionTests(unittest.TestCase):
    def _finish(self, options, saved):
        manager = QueueManager(scheduler=SynchronousScheduler())
        item = {
            "title": "Clip",
            "url": "http://example.invalid/x1",
            "status": "Downloading",
            "private": False,
            "options": options,
            "saved_files": saved,
            "file_path": saved[0] if saved else None,
        }
        manager.queue_items["i1"] = item
        history = []
        manager.history_entry.connect(history.append)
        manager._completion._on_finished("i1", True, "", False, 1.0)
        return item, history

    def test_saved_subtitles_complete_and_are_listed_in_history(self):
        item, history = self._finish(
            {"skip_download": True, "writesubtitles": True}, ["/x/Clip.en.vtt", "/x/Clip.de.vtt"]
        )
        self.assertEqual(item["status"], "Done")
        self.assertEqual(item["verification_status"], "skipped")
        self.assertEqual(history[0]["saved_files"], ["/x/Clip.en.vtt", "/x/Clip.de.vtt"])
        self.assertEqual(history[0]["format"], "Subtitles")

    def test_thumbnail_label(self):
        _item, history = self._finish({"skip_download": True, "writethumbnail": True}, ["/x/Clip.jpg"])
        self.assertEqual(history[0]["format"], "Thumbnail")

    def test_nothing_saved_is_a_failure_not_a_silent_success(self):
        item, history = self._finish({"skip_download": True, "writesubtitles": True}, [])
        self.assertEqual(item["status"], "Failed")
        self.assertIn("no subtitles", str(item).lower())
        self.assertEqual([entry["status"] for entry in history], ["Failed"])
        self.assertEqual(history[0].get("saved_files", []), [])


if __name__ == "__main__":
    unittest.main()
