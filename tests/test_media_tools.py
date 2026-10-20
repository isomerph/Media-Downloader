"""Focused tests for metadata, duplicate discovery, and media verification."""

import tempfile
import hashlib
import json
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch
import sys
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import media_tools

class _FakePopen:
    """Stand-in for subprocess.Popen for the verification tests. Provides
    just enough surface: communicate(timeout=...) that returns once and
    then behaves as a completed process, terminate/kill no-ops, and a
    configurable returncode."""

    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = ""):
        self.returncode = returncode
        self._stdout = stdout
        self._stderr = stderr
        self._communicate_calls = 0
        self.terminated = False

    def communicate(self, timeout=None):
        self._communicate_calls += 1
        # First call returns immediately (simulating ffmpeg finishing
        # fast); any subsequent call raises TimeoutExpired so the poll
        # loop's abort check actually runs.
        if self._communicate_calls == 1:
            return self._stdout, self._stderr
        import subprocess as _sp
        raise _sp.TimeoutExpired(cmd="ffmpeg", timeout=timeout or 0.25)

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.terminated = True

class MediaToolsTests(unittest.TestCase):
    FIXTURE_ROOT = Path(__file__).resolve().parent / ".test_media_tools_data"

    def setUp(self):
        self.FIXTURE_ROOT.mkdir(exist_ok=True)
        (self.FIXTURE_ROOT / "folder_a").mkdir(exist_ok=True)
        (self.FIXTURE_ROOT / "folder_b").mkdir(exist_ok=True)
        (self.FIXTURE_ROOT / "output").mkdir(exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.FIXTURE_ROOT, ignore_errors=True)

    def _write(self, relative_path: str, contents: bytes) -> Path:
        path = self.FIXTURE_ROOT / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
        return path

    def test_hashes_file_in_chunks(self):
        path = self._write("fingerprint.bin", b"same content")
        self.assertEqual(
            media_tools.sha256_file(str(path)),
            hashlib.sha256(b"same content").hexdigest(),
        )

    def test_finds_same_names_and_byte_identical_contents_separately(self):
        first = self._write("folder_a/track.mp3", b"audio one")
        same_name_different_content = self._write("folder_b/track.mp3", b"audio two")
        identical_content = self._write("folder_b/copy.bin", b"audio one")

        result = media_tools.find_duplicate_files(str(self.FIXTURE_ROOT))
        filename_group = next(group for group in result["groups"] if group["kind"] == "filename")
        content_group = next(group for group in result["groups"] if group["kind"] == "content")

        self.assertEqual(set(filename_group["files"]), {str(first), str(same_name_different_content)})
        self.assertEqual(set(content_group["files"]), {str(first), str(identical_content)})
        self.assertEqual(content_group["sha256"], hashlib.sha256(b"audio one").hexdigest())
        self.assertEqual(result["unreadable"], [])

    def test_metadata_template_expands_supported_values_and_preserves_unknown_tokens(self):
        source = self._write("folder_a/a song.mp4", b"media")

        values = media_tools.render_metadata_template(
            {"title": "{stem} ({index})", "comment": "File: {filename}"},
            str(source), 3,
        )

        self.assertEqual(values, {"title": "a song (3)", "comment": "File: a song.mp4"})
        # Unknown tokens are literal text now - the regex only
        # substitutes {stem}, {filename}, {index}. This is a deliberate
        # change from the old str.format_map approach, which treated
        # any brace sequence as a format field and raised.
        result = media_tools.render_metadata_template({"title": "{unknown}"}, str(source))
        self.assertEqual(result["title"], "{unknown}")
        
    def test_extracts_standard_metadata_fields_and_common_tag_aliases(self):
        values = media_tools.extract_standard_metadata({
            "format": {"tags": {
                "TITLE": "A song", "albumartist": "The Band", "date": "2025",
                "track": "3/12", "discnumber": "2", "publisher": "Label",
            }},
            "streams": [{
                "codec_type": "audio",
                "tags": {"composer": "A Composer", "comment": "A note"},
            }],
        })

        self.assertEqual(values["title"], "A song")
        self.assertEqual(values["album_artist"], "The Band")
        self.assertEqual(values["year"], "2025")
        self.assertEqual(values["track_number"], "3/12")
        self.assertEqual(values["disc_number"], "2")
        self.assertEqual(values["publisher"], "Label")
        self.assertEqual(values["composer"], "A Composer")
        self.assertEqual(values["comment"], "A note")

    def test_batch_metadata_creates_distinct_safe_copy_names(self):
        first = self._write("folder_a/song.mp4", b"one")
        second = self._write("folder_b/song.mp4", b"two")
        output = self.FIXTURE_ROOT / "output"
        calls = []

        def record_copy(source, destination, metadata, replace_existing=False,
                        preserve_metadata=True):
            calls.append((source, destination, metadata, replace_existing, preserve_metadata))
            return destination

        with patch("media_tools.write_metadata_copy", side_effect=record_copy):
            results = media_tools.write_metadata_copies(
                [str(first), str(second)], str(output), {"title": "{stem} {index}"},
            )

        self.assertEqual([result["status"] for result in results], ["written", "written"])
        self.assertNotEqual(calls[0][1], calls[1][1])
        self.assertEqual(calls[0][2]["title"], "song 1")
        self.assertEqual(calls[1][2]["title"], "song 2")
        self.assertFalse(calls[0][3])
        self.assertTrue(calls[0][4])

    def test_metadata_writer_defaults_to_no_overwrite_and_requires_copy_path(self):
        source = self._write("source.mp4", b"media")
        with patch("media_tools.find_ffmpeg", return_value="ffmpeg"), patch(
            "media_tools.subprocess.run", return_value=subprocess.CompletedProcess([], 0, "", ""),
        ) as run:
            media_tools.write_metadata_copy(
                str(source), str(self.FIXTURE_ROOT / "copy.mp4"), {"title": "Title"},
            )
        self.assertIn("-n", run.call_args.args[0])
        self.assertNotIn("-y", run.call_args.args[0])
        self.assertIn("-map_metadata", run.call_args.args[0])
        self.assertIn("0", run.call_args.args[0])

        with self.assertRaises(ValueError):
            media_tools.write_metadata_copy(str(source), str(source), {"title": "Title"})

    def test_metadata_writer_can_remove_existing_tags_and_write_empty_tag_set(self):
        source = self._write("source.mp4", b"media")
        destination = self.FIXTURE_ROOT / "cleared.mp4"
        with patch("media_tools.find_ffmpeg", return_value="ffmpeg"), patch(
            "media_tools.subprocess.run", return_value=subprocess.CompletedProcess([], 0, "", ""),
        ) as run:
            media_tools.write_metadata_copy(
                str(source), str(destination), {"title": ""},
                preserve_metadata=False,
            )

        command = run.call_args.args[0]
        self.assertEqual(command[command.index("-map_metadata") + 1], "-1")
        stream_map_index = command.index("-map_metadata:s")
        self.assertEqual(command[stream_map_index + 1], "-1")
        self.assertEqual(command[command.index("-map_chapters") + 1], "-1")
        self.assertNotIn("-metadata", command)

    def test_ffprobe_detection_reports_version_banner(self):
        with patch("media_tools.find_ffprobe", return_value="ffprobe"), patch(
            "media_tools.subprocess.run",
            return_value=subprocess.CompletedProcess(
                [], 0, "ffprobe version 7.1 Copyright (c) FFmpeg developers\nbuild info\n", "",
            ),
        ) as run:
            version = media_tools.ffprobe_version()

        self.assertEqual(version, "ffprobe version 7.1 Copyright (c) FFmpeg developers")
        self.assertEqual(run.call_args.args[0], ["ffprobe", "-version"])

    def test_probe_requests_streams_format_and_chapters(self):
        source = self._write("probe.mp4", b"media")
        probe_output = '{"format": {}, "streams": [], "chapters": []}'
        with patch("media_tools.find_ffprobe", return_value="ffprobe"), patch(
            "media_tools.subprocess.run",
            return_value=subprocess.CompletedProcess([], 0, probe_output, ""),
        ) as run:
            result = media_tools.probe_media_file(str(source))

        self.assertEqual(result, {"format": {}, "streams": [], "chapters": []})
        command = run.call_args.args[0]
        self.assertIn("-show_format", command)
        self.assertIn("-show_streams", command)
        self.assertIn("-show_chapters", command)
        self.assertEqual(run.call_args.kwargs["timeout"], 90)

    def test_probe_summary_includes_stream_container_hdr_chapter_and_metadata_details(self):
        summary = media_tools.summarize_probe({
            "format": {
                "filename": "movie.mkv",
                "format_long_name": "Matroska",
                "duration": "120.5",
                "size": "1048576",
                "bit_rate": "5000000",
                "tags": {"title": "Test movie"},
            },
            "streams": [
                {
                    "index": 0, "codec_type": "video", "codec_name": "hevc",
                    "profile": "Main 10", "width": 3840, "height": 2160,
                    "avg_frame_rate": "24000/1001", "pix_fmt": "yuv420p10le",
                    "color_space": "bt2020nc", "color_transfer": "smpte2084",
                    "color_primaries": "bt2020", "bits_per_raw_sample": "10",
                    "bit_rate": "4000000",
                    "side_data_list": [{
                        "side_data_type": "Mastering display metadata",
                        "max_luminance": 1000,
                    }],
                    "tags": {"language": "eng"},
                },
                {
                    "index": 1, "codec_type": "audio", "codec_name": "aac",
                    "channels": 6, "channel_layout": "5.1", "sample_rate": "48000",
                },
                {"index": 2, "codec_type": "subtitle", "codec_name": "ass"},
            ],
            "chapters": [{
                "start_time": "0.0", "end_time": "60.0",
                "tags": {"title": "Opening"},
            }],
        })

        for expected in (
            "Container information", "Matroska", "Duration: 2:00",
            "Overall bitrate: 5000 kb/s", "Video stream 0:", "hevc",
            "Resolution: 3840 x 2160", "FPS: 23.976", "Pixel format: yuv420p10le",
            "Color space: bt2020nc", "Color transfer: smpte2084",
            "Color primaries: bt2020", "Bit depth: 10", "HDR metadata:",
            "Mastering display metadata", "Audio stream 1:", "Audio channels: 6 channels (5.1)",
            "Sample rate: 48000 Hz", "Subtitle stream 2:", "Chapter 1:",
            "Opening", "Test movie",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, summary)

    def test_probe_json_export_writes_complete_json(self):
        destination = self.FIXTURE_ROOT / "probe.json"
        data = {"format": {"tags": {"title": "A film"}}, "streams": [], "chapters": []}

        result = media_tools.export_probe_json(data, str(destination))

        self.assertEqual(result, str(destination))
        self.assertEqual(json.loads(destination.read_text(encoding="utf-8")), data)

    def test_media_inspector_sections_cover_streams_metadata_chapters_and_color(self):
        data = {
            "format": {
                "filename": "inspector.mkv",
                "format_name": "matroska,webm",
                "duration": "3.0",
                "size": "2000",
                "tags": {"title": "Inspector sample"},
            },
            "streams": [
                {
                    "index": 0, "codec_type": "video", "codec_name": "hevc",
                    "width": 1920, "height": 1080, "pix_fmt": "yuv420p10le",
                    "color_transfer": "smpte2084",
                    "side_data_list": [{
                        "side_data_type": "Mastering display metadata",
                        "max_luminance": 1000,
                    }],
                    "tags": {"language": "und"},
                },
                {
                    "index": 1, "codec_type": "audio", "codec_name": "opus",
                    "channels": 2, "sample_rate": "48000",
                },
                {
                    "index": 2, "codec_type": "subtitle", "codec_name": "ass",
                    "tags": {"language": "eng"},
                },
            ],
            "chapters": [{
                "start_time": "0.0", "end_time": "3.0",
                "tags": {"title": "Start"},
            }],
        }

        sections = media_tools.build_media_inspector_sections(data)

        self.assertEqual(
            set(sections),
            {"Video", "Audio", "Subtitle", "Metadata", "Chapters", "Container", "HDR / Color", "Technical Summary"},
        )
        self.assertIn("hevc", sections["Video"])
        self.assertIn("opus", sections["Audio"])
        self.assertIn("eng", sections["Subtitle"])
        self.assertIn("Inspector sample", sections["Metadata"])
        self.assertIn("Start", sections["Chapters"])
        self.assertIn("matroska,webm", sections["Container"])
        self.assertIn("Mastering display metadata", sections["HDR / Color"])
        self.assertIn("smpte2084", sections["HDR / Color"])
        self.assertIn("Video stream 0:", sections["Technical Summary"])

    def test_media_report_export_contains_every_section(self):
        destination = self.FIXTURE_ROOT / "media-report.txt"
        sections = {"Video": "Codec: h264", "Chapters": "No chapters found."}

        result = media_tools.export_media_report(sections, str(destination))

        report = destination.read_text(encoding="utf-8")
        self.assertEqual(result, str(destination))
        self.assertIn("Video\n=====\nCodec: h264", report)
        self.assertIn("Chapters\n========\nNo chapters found.", report)

    def test_media_verification_decodes_and_records_local_fingerprint(self):
        source = self._write("finished.mp4", b"downloaded bytes")
        fake = _FakePopen(returncode=0, stdout="", stderr="")
        with patch("media_tools.find_ffmpeg", return_value="ffmpeg"), \
                patch("media_tools.subprocess.Popen", return_value=fake) as popen:
            result = media_tools.verify_media_file(str(source))

        self.assertTrue(result["ok"])
        self.assertTrue(result["available"])
        self.assertEqual(result["sha256"], hashlib.sha256(b"downloaded bytes").hexdigest())
        # verify_media_file now does two subprocess calls: ffmpeg (the
        # actual decode) and ffprobe (the container-duration truncation
        # check). Both go through subprocess.Popen, so
        # popen.call_args / call_args_list[-1] point at ffprobe - not
        # ffmpeg. Find the ffmpeg invocation by its distinctive
        # "-xerror" flag instead of assuming a call position.
        all_commands = [call.args[0] for call in popen.call_args_list]
        ffmpeg_commands = [cmd for cmd in all_commands if "-xerror" in cmd]
        self.assertTrue(
            ffmpeg_commands,
            f"no ffmpeg Popen call was recorded; got commands: {all_commands}",
        )
        self.assertIn("-xerror", ffmpeg_commands[0])

    def test_media_verification_reports_decoder_errors(self):
        source = self._write("broken.mp4", b"not really media")
        fake = _FakePopen(returncode=1, stdout="", stderr="invalid data")
        with patch("media_tools.find_ffmpeg", return_value="ffmpeg"), \
                patch("media_tools.subprocess.Popen", return_value=fake):
            result = media_tools.verify_media_file(str(source))

        self.assertFalse(result["ok"])
        self.assertTrue(result["available"])
        self.assertIn("invalid data", result["error"])

    def test_media_verification_honours_abort_event(self):
        """The whole point of the fix: setting the abort event before
        verification starts causes it to be killed and to return
        aborted=True rather than a decode error."""
        import threading as _threading
        source = self._write("big.mp4", b"a" * 1024)
        abort = _threading.Event()
        abort.set()  # pre-aborted
        fake = _FakePopen(returncode=0)
        with patch("media_tools.find_ffmpeg", return_value="ffmpeg"), \
                patch("media_tools.subprocess.Popen", return_value=fake):
            result = media_tools.verify_media_file(str(source), abort_event=abort)

        self.assertTrue(result.get("aborted"))
        self.assertFalse(result.get("ok"))
        self.assertTrue(fake.terminated)

class ProbeNonNumericTests(unittest.TestCase):
    def test_summarize_probe_tolerates_non_numeric_size(self):
        text = media_tools.summarize_probe({
            "format": {"size": "N/A", "duration": "3", "filename": "x"},
            "streams": [], "chapters": [],
        })
        self.assertIn("Size: Unknown", text)

class SubprocessUtf8DecodeTests(unittest.TestCase):
    def test_probe_media_file_uses_utf8_encoding(self):
        """A subprocess call without explicit encoding uses the OS code
        page on Windows (cp1252/cp1251/cp1256), which either garbles
        non-Western output or raises UnicodeDecodeError on it. Probe
        output routinely contains Cyrillic/Arabic/Urdu tags."""
        captured = {}

        def fake_run(cmd, **kwargs):
            captured.update(kwargs)
            class R:
                returncode = 0
                stdout = '{"format": {}, "streams": [], "chapters": []}'
                stderr = ""
            return R()

        with patch("media_tools.find_ffprobe", return_value="ffprobe"), \
             patch("media_tools.subprocess.run", side_effect=fake_run):
            media_tools.probe_media_file("fake.mp4")

        self.assertEqual(captured.get("encoding"), "utf-8")
        self.assertEqual(captured.get("errors"), "replace")

class MediaInspectorBadPathTests(unittest.TestCase):
    """L12: a bad path must not leave a permanent fake "Reading media
    streams..." tab. Before the fix, MediaInspectorDialog._run added
    the tab *before* super()._run() validated the path; on failure the
    tab survived the warning and copy/export stayed disabled with no
    way to recover except typing a valid path."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_bad_path_leaves_no_loading_tab(self):
        from media_tools import MediaInspectorDialog
        dlg = MediaInspectorDialog()
        try:
            dlg.path_edit.setText(str(Path(tempfile.gettempdir()) / "does-not-exist.mp4"))
            with patch("media_tools.QMessageBox.warning") as warn, \
                 patch("media_tools.run_in_background") as dispatch:
                dlg._run()
            warn.assert_called_once()
            dispatch.assert_not_called()
            self.assertEqual(dlg.tabs.count(), 0)
            self.assertFalse(dlg.copy_button.isEnabled())
            self.assertFalse(dlg.export_button.isEnabled())
        finally:
            dlg.close()
            dlg.deleteLater()

    def test_valid_path_adds_loading_tab(self):
        from media_tools import MediaInspectorDialog
        dlg = MediaInspectorDialog()
        try:
            with tempfile.NamedTemporaryFile(suffix=".mp4") as tmp:
                dlg.path_edit.setText(tmp.name)
                with patch("media_tools.run_in_background") as dispatch:
                    dlg._run()
                dispatch.assert_called_once()
                self.assertEqual(dlg.tabs.count(), 1)
                self.assertEqual(dlg.tabs.tabText(0), "Technical Summary")
        finally:
            dlg.close()
            dlg.deleteLater()

if __name__ == "__main__":
    unittest.main()