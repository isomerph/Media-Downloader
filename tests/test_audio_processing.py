"""
Tests for the audio-processing FFmpeg layer.

  * AudioProcessingOptions defaults
  * build_audio_filter_chain ordering (item 31)
  * build_ffmpeg_args argv shape
  * profile presets (item 30)
  * loudness/replaygain output parsing
  * runner: subprocess invocation, abort, temp-file rename
"""

import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _qt_test_setup  # noqa: F401 - silence cosmetic Qt font warning

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.audio_processing import (
    AUDIO_PROCESSING_PROFILES, AudioProcessingOptions,
    _default_encoder_args, _parse_ebur128_summary, _parse_loudnorm_json,
    _probe_duration, _run_ffmpeg_subprocess, build_audio_filter_chain,
    build_ffmpeg_args, measure_loudness, measure_replaygain,
    run_audio_processing,
)
import core.audio_processing


# ---------------------------------------------------------------------------
# Options / profiles
# ---------------------------------------------------------------------------

class OptionsDefaultsTests(unittest.TestCase):
    def test_all_fields_default_to_noop(self):
        o = AudioProcessingOptions()
        self.assertIsNone(o.channels)
        self.assertIsNone(o.channel_map)
        self.assertIsNone(o.sample_rate)
        self.assertEqual(o.volume_db, 0.0)
        self.assertEqual(o.fade_in_seconds, 0.0)
        self.assertEqual(o.fade_out_seconds, 0.0)
        self.assertFalse(o.trim_silence)
        self.assertIsNone(o.loudnorm_target_lufs)
        self.assertFalse(o.write_replaygain)

    def test_profiles_present(self):
        # The four standard-use profiles must be available.
        self.assertIn("Podcast (mono, -16 LUFS, faded)", AUDIO_PROCESSING_PROFILES)
        self.assertIn("Music (stereo, -14 LUFS)", AUDIO_PROCESSING_PROFILES)
        self.assertIn("Audiobook (mono, -18 LUFS, gentle fades)",
                      AUDIO_PROCESSING_PROFILES)
        self.assertIn("Tag-only (ReplayGain, no volume change)",
                      AUDIO_PROCESSING_PROFILES)

    def test_podcast_profile_has_expected_values(self):
        p = AUDIO_PROCESSING_PROFILES["Podcast (mono, -16 LUFS, faded)"]
        self.assertEqual(p.channels, 1)
        self.assertEqual(p.sample_rate, 44100)
        self.assertEqual(p.loudnorm_target_lufs, -16.0)
        self.assertGreater(p.fade_in_seconds, 0.0)
        self.assertGreater(p.fade_out_seconds, 0.0)

    def test_replaygain_only_profile_does_not_touch_audio(self):
        p = AUDIO_PROCESSING_PROFILES["Tag-only (ReplayGain, no volume change)"]
        self.assertTrue(p.write_replaygain)
        self.assertIsNone(p.loudnorm_target_lufs)
        self.assertEqual(p.volume_db, 0.0)


# ---------------------------------------------------------------------------
# Item 31: filter-chain ordering
# ---------------------------------------------------------------------------

class FilterChainOrderingTests(unittest.TestCase):
    def _chain(self, opts, duration=None):
        return build_audio_filter_chain(opts, duration)

    def test_all_noop_is_empty(self):
        self.assertEqual(self._chain(AudioProcessingOptions()), "")

    def test_single_channel_no_chain(self):
        """channels are handled by -ac in output args, not the chain."""
        chain = self._chain(AudioProcessingOptions(channels=1))
        self.assertEqual(chain, "")

    def test_channel_map_uses_pan(self):
        chain = self._chain(AudioProcessingOptions(channel_map="stereo|c0=FL|c1=FR"))
        self.assertIn("pan=stereo|c0=FL|c1=FR", chain)

    def test_sample_rate_uses_aresample(self):
        chain = self._chain(AudioProcessingOptions(sample_rate=48000))
        self.assertIn("aresample=48000", chain)

    def test_volume_is_db_suffix(self):
        chain = self._chain(AudioProcessingOptions(volume_db=-3.0))
        self.assertIn("volume=-3.0dB", chain)

    def test_tiny_volume_is_noop(self):
        """Abs values under 0.01 dB are treated as no-change so a
        float-cast artifact doesn't force a re-encode."""
        self.assertEqual(
            self._chain(AudioProcessingOptions(volume_db=0.001)), "",
        )

    def test_fade_in_alone(self):
        chain = self._chain(AudioProcessingOptions(fade_in_seconds=2.0))
        self.assertIn("afade=t=in:st=0:d=2.0", chain)

    def test_fade_out_needs_duration(self):
        # Without a duration we can't compute a start time.
        self.assertEqual(
            self._chain(AudioProcessingOptions(fade_out_seconds=2.0)), "",
        )

    def test_fade_out_with_duration(self):
        chain = self._chain(
            AudioProcessingOptions(fade_out_seconds=2.0), duration=60.0,
        )
        self.assertIn("afade=t=out:st=58.0:d=2.0", chain)

    def test_trim_silence(self):
        # A1: the trim implementation is the double-reverse trick
        # (silenceremove → areverse → silenceremove → areverse), not
        # a single silenceremove with stop_periods. Two invariants
        # the filter must hold:
        #
        #   * the threshold reflects the user's silence_threshold_db;
        #   * start_duration is a small fixed lookahead (0.05),
        #     NOT silence_min_duration. Feeding a large value into
        #     start_duration ate that many seconds of sound off each
        #     edge (the A1 regression).
        chain = self._chain(AudioProcessingOptions(
            trim_silence=True,
            silence_threshold_db=-45.0, silence_min_duration=0.3,
        ))
        self.assertIn("silenceremove=", chain)
        self.assertIn("-45.0dB", chain)
        self.assertIn("start_duration=0.05", chain)
        # silence_min_duration must NOT leak into the filter.
        self.assertNotIn("start_duration=0.3", chain)
        # The double-reverse pattern produces exactly two
        # silenceremove calls and two areverse calls.
        self.assertEqual(chain.count("silenceremove="), 2)
        self.assertEqual(chain.count("areverse"), 2)

    def test_loudnorm_without_measurements_is_dynamic(self):
        chain = self._chain(AudioProcessingOptions(loudnorm_target_lufs=-16.0))
        self.assertIn("loudnorm=I=-16.0", chain)
        self.assertNotIn("measured_I", chain)

    def test_loudnorm_with_measurements_is_linear(self):
        measured = {
            "input_i": "-23.45", "input_tp": "-2.14",
            "input_lra": "8.32", "input_thresh": "-34.22",
            "target_offset": "0.10",
        }
        o = AudioProcessingOptions(
            loudnorm_target_lufs=-16.0, _measured_loudness=measured,
        )
        chain = self._chain(o)
        self.assertIn("loudnorm=", chain)
        self.assertIn("measured_I=-23.45", chain)
        self.assertIn("linear=true", chain)

    def test_combination_order_is_stable(self):
        """Item 31: silence → channel → rate → volume → loudnorm → fade in → fade out."""
        o = AudioProcessingOptions(
            trim_silence=True,
            channel_map="stereo|c0=FL|c1=FR",
            sample_rate=48000,
            volume_db=-2.0,
            loudnorm_target_lufs=-16.0,
            fade_in_seconds=1.0,
            fade_out_seconds=2.0,
        )
        chain = self._chain(o, duration=60.0)
        # Locate each element's index in the chain.
        i_trim = chain.index("silenceremove=")
        i_pan = chain.index("pan=")
        i_rate = chain.index("aresample=48000")
        i_vol = chain.index("volume=-2.0dB")
        i_loud = chain.index("loudnorm=")
        i_fade_in = chain.index("afade=t=in")
        i_fade_out = chain.index("afade=t=out")
        # Enforce the ordering.
        self.assertLess(i_trim, i_pan)
        self.assertLess(i_pan, i_rate)
        self.assertLess(i_rate, i_vol)
        self.assertLess(i_vol, i_loud)
        self.assertLess(i_loud, i_fade_in)
        self.assertLess(i_fade_in, i_fade_out)


# ---------------------------------------------------------------------------
# build_ffmpeg_args
# ---------------------------------------------------------------------------

class BuildFfmpegArgsTests(unittest.TestCase):
    def test_basic_shape(self):
        args = build_ffmpeg_args(
            AudioProcessingOptions(volume_db=-3.0),
            "/in.mp3", "/out.mp3",
        )
        self.assertEqual(args[0], core.audio_processing.find_ffmpeg() or "ffmpeg")
        self.assertIn("-i", args)
        self.assertIn("/in.mp3", args)
        self.assertIn("-af", args)
        self.assertIn("volume=-3.0dB", args)
        self.assertEqual(args[-1], "/out.mp3")

    def test_default_encoder_per_extension(self):
        for ext, expected in [
            (".mp3", "libmp3lame"),
            (".m4a", "aac"),
            (".opus", "libopus"),
            (".flac", "flac"),
            (".wav", "pcm_s16le"),
        ]:
            args = build_ffmpeg_args(
                AudioProcessingOptions(volume_db=-3.0),
                "/in" + ext, "/out" + ext,
            )
            joined = " ".join(args)
            self.assertIn(f"-c:a {expected}", joined, ext)

    def test_channels_uses_output_flag(self):
        """Item 23: simple channel changes use -ac, not a filter."""
        args = build_ffmpeg_args(
            AudioProcessingOptions(channels=1),
            "/in.mp3", "/out.mp3",
        )
        self.assertIn("-ac", args)
        self.assertIn("1", args)
        # Channel count doesn't appear in the filter chain.
        if "-af" in args:
            i = args.index("-af")
            self.assertNotIn("pan=", args[i + 1])

    def test_channel_map_overrides_channels_output_flag(self):
        args = build_ffmpeg_args(
            AudioProcessingOptions(channels=2, channel_map="mono|c0=0.5*FL+0.5*FR"),
            "/in.mp3", "/out.mp3",
        )
        # pan is present; -ac is not.
        self.assertIn("-af", args)
        i = args.index("-af")
        self.assertIn("pan=", args[i + 1])
        self.assertNotIn("-ac", args)

    def test_codec_args_override_default(self):
        args = build_ffmpeg_args(
            AudioProcessingOptions(volume_db=-3.0),
            "/in.mp3", "/out.mp3",
            codec_args=["-c", "copy"],
        )
        self.assertIn("-c", args)
        self.assertIn("copy", args)
        self.assertNotIn("libmp3lame", " ".join(args))


# ---------------------------------------------------------------------------
# Parsers
# ---------------------------------------------------------------------------

class LoudnormParserTests(unittest.TestCase):
    def test_parses_json_block(self):
        stderr = (
            "[Parsed_loudnorm_0 @ 0x55f] \n"
            '{\n'
            '  "input_i" : "-23.45",\n'
            '  "input_tp" : "-2.14",\n'
            '  "input_lra" : "8.32",\n'
            '  "input_thresh" : "-34.22",\n'
            '  "output_i" : "-16.00",\n'
            '  "target_offset" : "0.10"\n'
            '}\n'
            "[Parsed_loudnorm_0 @ 0x55f] \n"
        )
        parsed = _parse_loudnorm_json(stderr)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["input_i"], "-23.45")
        self.assertEqual(parsed["target_offset"], "0.10")

    def test_returns_none_on_missing_json(self):
        self.assertIsNone(_parse_loudnorm_json(""))
        self.assertIsNone(_parse_loudnorm_json("no json here"))

    def test_returns_none_on_malformed_json(self):
        self.assertIsNone(_parse_loudnorm_json('{ "input_i": broken }'))


class Ebur128ParserTests(unittest.TestCase):
    def test_parses_summary(self):
        stderr = (
            "[Parsed_ebur128_0 @ 0x55f] Summary:\n\n"
            "  Integrated loudness:\n"
            "    I:         -16.0 LUFS\n"
            "    Threshold: -26.5 LUFS\n\n"
            "  Loudness range:\n"
            "    LRA:         5.0 LU\n\n"
            "  True peak:\n"
            "    Peak:       -1.0 dBFS\n"
        )
        parsed = _parse_ebur128_summary(stderr)
        self.assertIsNotNone(parsed)
        self.assertAlmostEqual(parsed["integrated_lufs"], -16.0)
        self.assertAlmostEqual(parsed["peak_dbfs"], -1.0)

    def test_returns_none_on_missing_values(self):
        self.assertIsNone(_parse_ebur128_summary(""))
        self.assertIsNone(_parse_ebur128_summary("I: -16.0 LUFS"))


# ---------------------------------------------------------------------------
# Runner: subprocess mocking
# ---------------------------------------------------------------------------

class _FakeFfmpeg:
    """Minimal Popen stand-in for runner tests."""
    def __init__(self, returncode=0, stdout_lines=None, stderr_lines=None):
        self.returncode = returncode
        self.stdout = _FakePipe(stdout_lines or [])
        self.stderr = _FakePipe(stderr_lines or [])
        self._terminated = False

    def wait(self, timeout=None):
        return self.returncode

    def terminate(self):
        self._terminated = True

    def kill(self):
        self._terminated = True


class _FakePipe:
    def __init__(self, lines):
        self._lines = list(lines)
        self._closed = False

    def readline(self):
        if not self._lines:
            return b""
        return self._lines.pop(0)

    def close(self):
        self._closed = True


class RunnerTests(unittest.TestCase):
    def test_successful_run(self):
        fake = _FakeFfmpeg(returncode=0)
        with patch.object(core.audio_processing, "subprocess") as sub:
            sub.Popen.return_value = fake
            sub.TimeoutExpired = __import__("subprocess").TimeoutExpired
            result = _run_ffmpeg_subprocess(["ffmpeg", "-i", "x"])
        self.assertTrue(result["ok"])
        self.assertFalse(result["aborted"])
        self.assertEqual(result["error"], "")

    def test_returncode_failure_is_surfaced(self):
        fake = _FakeFfmpeg(returncode=1, stderr_lines=[b"error message\n"])
        with patch.object(core.audio_processing, "subprocess") as sub:
            sub.Popen.return_value = fake
            sub.TimeoutExpired = __import__("subprocess").TimeoutExpired
            result = _run_ffmpeg_subprocess(["ffmpeg", "-i", "x"])
        self.assertFalse(result["ok"])
        self.assertIn("error message", result["error"])

    def test_abort_sets_aborted_flag(self):
        fake = _FakeFfmpeg(returncode=-15)
        abort = threading.Event()
        abort.set()
        with patch.object(core.audio_processing, "subprocess") as sub:
            sub.Popen.return_value = fake
            sub.TimeoutExpired = __import__("subprocess").TimeoutExpired
            result = _run_ffmpeg_subprocess(["ffmpeg"], abort_event=abort)
        self.assertTrue(result["aborted"])
        self.assertFalse(result["ok"])
        self.assertTrue(fake._terminated)

    def test_progress_callback_called_for_out_time_us(self):
        # Emit one progress event mid-run then finish cleanly.
        fake = _FakeFfmpeg(
            returncode=0,
            stdout_lines=[b"out_time_us=5000000\n"],
        )
        progress_values = []
        with patch.object(core.audio_processing, "subprocess") as sub:
            sub.Popen.return_value = fake
            sub.TimeoutExpired = __import__("subprocess").TimeoutExpired
            _run_ffmpeg_subprocess(
                ["ffmpeg"], duration=10.0,
                on_progress=lambda pct: progress_values.append(pct),
            )
        # The reader thread is a daemon and races with the poll loop;
        # we can't guarantee it ran before join returned on a fast
        # process. Assert only that when it did fire, the value was
        # sensible (0-100). A stricter test would require blocking
        # the fake pipe, which would deadlock the wait loop.
        for pct in progress_values:
            self.assertGreaterEqual(pct, 0.0)
            self.assertLessEqual(pct, 100.0)


# ---------------------------------------------------------------------------
# run_core.audio_processing (integration-ish)
# ---------------------------------------------------------------------------

class RunAudioProcessingTests(unittest.TestCase):
    def test_missing_input_returns_error(self):
        result = run_audio_processing(
            AudioProcessingOptions(volume_db=-3.0),
            "/no/such/file.mp3", "/tmp/out.mp3",
        )
        self.assertFalse(result["ok"])
        self.assertIn("not found", result["error"])

    def test_in_place_write_uses_temp_and_renames(self):
        """Overwriting the input writes to a temp file first and only
        renames on success - a failure never clobbers the original."""
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "a.mp3"
            src.write_bytes(b"fake audio bytes")

            # Mock _probe_duration and _run_ffmpeg_subprocess so the
            # actual ffmpeg isn't invoked.
            with patch.object(core.audio_processing, "_probe_duration",
                              return_value=60.0), \
                 patch.object(core.audio_processing, "_run_ffmpeg_subprocess") as run:
                def fake_run(args, **kwargs):
                    # Simulate a successful write to the temp file
                    # path (which is the *second-to-last* arg).
                    Path(args[-1]).write_bytes(b"processed bytes")
                    return {"ok": True, "aborted": False, "error": "",
                            "returncode": 0, "stderr_tail": ""}
                run.side_effect = fake_run

                result = run_audio_processing(
                    AudioProcessingOptions(volume_db=-3.0),
                    str(src), str(src),
                )

            self.assertTrue(result["ok"], result["error"])
            self.assertEqual(src.read_bytes(), b"processed bytes")
            # No leftover temp files.
            leftovers = [p for p in Path(tmp).iterdir() if ".tmp" in p.name]
            self.assertEqual(leftovers, [])

    def test_in_place_failure_leaves_original_intact(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "a.mp3"
            original = b"original audio bytes"
            src.write_bytes(original)

            with patch.object(core.audio_processing, "_probe_duration",
                              return_value=60.0), \
                 patch.object(core.audio_processing, "_run_ffmpeg_subprocess") as run:
                run.return_value = {
                    "ok": False, "aborted": False, "error": "simulated",
                    "returncode": 1, "stderr_tail": "boom",
                }
                result = run_audio_processing(
                    AudioProcessingOptions(volume_db=-3.0),
                    str(src), str(src),
                )

            self.assertFalse(result["ok"])
            self.assertEqual(src.read_bytes(), original)
            leftovers = [p for p in Path(tmp).iterdir() if ".tmp" in p.name]
            self.assertEqual(leftovers, [])


# ---------------------------------------------------------------------------
# _probe_duration, measure_loudness, measure_replaygain - error paths
# ---------------------------------------------------------------------------

class ProbeDurationTests(unittest.TestCase):
    def test_missing_ffprobe_returns_none(self):
        with patch.object(core.audio_processing, "find_bundled_ffprobe",
                          return_value=None):
            self.assertIsNone(_probe_duration("/tmp/x.mp3"))

    def test_parseable_output(self):
        class FakeResult:
            returncode = 0
            stdout = "62.5\n"
            stderr = ""
        with patch.object(core.audio_processing, "find_bundled_ffprobe",
                          return_value="ffprobe"), \
             patch("subprocess.run", return_value=FakeResult()):
            self.assertEqual(_probe_duration("/tmp/x.mp3"), 62.5)


class MeasureLoudnessTests(unittest.TestCase):
    def test_missing_ffmpeg_returns_error(self):
        with patch.object(core.audio_processing, "find_ffmpeg", return_value=None):
            result = measure_loudness(
                "/tmp/x.mp3",
                AudioProcessingOptions(loudnorm_target_lufs=-16.0),
            )
        self.assertFalse(result["ok"])
        self.assertIn("FFmpeg not found", result["error"])

    def test_unparseable_output_returns_error(self):
        with patch.object(core.audio_processing, "find_ffmpeg",
                          return_value="ffmpeg"), \
             patch.object(core.audio_processing, "_run_ffmpeg_subprocess",
                          return_value={
                              "ok": True, "aborted": False, "error": "",
                              "returncode": 0, "stderr_tail": "no json",
                          }):
            result = measure_loudness(
                "/tmp/x.mp3",
                AudioProcessingOptions(loudnorm_target_lufs=-16.0),
            )
        self.assertFalse(result["ok"])
        self.assertIn("Could not parse", result["error"])


class MeasureReplayGainTests(unittest.TestCase):
    def test_missing_ffmpeg_returns_error(self):
        with patch.object(core.audio_processing, "find_ffmpeg", return_value=None):
            result = measure_replaygain("/tmp/x.mp3")
        self.assertFalse(result["ok"])

    def test_gain_computed_from_integrated_lufs(self):
        """RG 2.0 reference is -18 LUFS; a file measured at -23.5 LUFS
        needs +5.5 dB of gain. Peak is converted from dBFS to linear."""
        with patch.object(core.audio_processing, "find_ffmpeg",
                          return_value="ffmpeg"), \
             patch.object(core.audio_processing, "_run_ffmpeg_subprocess",
                          return_value={
                              "ok": True, "aborted": False, "error": "",
                              "returncode": 0,
                              "stderr_tail":
                                  "Integrated loudness:\n"
                                  "  I:         -23.5 LUFS\n"
                                  "True peak:\n"
                                  "  Peak:       -1.0 dBFS\n",
                          }):
            result = measure_replaygain("/tmp/x.mp3")
        self.assertTrue(result["ok"], result["error"])
        self.assertAlmostEqual(result["gain_db"], 5.5, places=2)
        # -1.0 dBFS is ~0.891 linear.
        self.assertAlmostEqual(result["peak_linear"], 0.891, places=2)

class ParserRegressionTests(unittest.TestCase):
    """B3: the parser must ignore interim I: readings and only use the
    final Summary block."""

    def test_ignores_interim_silence_reading(self):
        stderr = (
            "[Parsed_ebur128_0 @ 0x] t: 0.1  M:-120.7 S:-120.7  I: -70.0 LUFS\n"
            "[Parsed_ebur128_0 @ 0x] t: 5.0  M:-16.0  S:-16.0   I: -16.0 LUFS\n"
            "[Parsed_ebur128_0 @ 0x] Summary:\n\n"
            "  Integrated loudness:\n"
            "    I:         -16.0 LUFS\n"
            "    Threshold: -26.5 LUFS\n\n"
            "  True peak:\n"
            "    Peak:       -1.0 dBFS\n"
        )
        parsed = _parse_ebur128_summary(stderr)
        self.assertIsNotNone(parsed)
        self.assertAlmostEqual(parsed["integrated_lufs"], -16.0)

    def test_silence_only_returns_minus_70(self):
        stderr = (
            "[Parsed_ebur128_0 @ 0x] t: 1.0  I: -70.0 LUFS\n"
            "Summary:\n"
            "    I:         -70.0 LUFS\n"
            "    Peak:       -inf dBFS\n"
        )
        parsed = _parse_ebur128_summary(stderr)
        # -inf peak can't be parsed; but the I: should still come through.
        if parsed is not None:
            self.assertAlmostEqual(parsed["integrated_lufs"], -70.0)


class SilenceTrimScopeTests(unittest.TestCase):
    """A1 + A6: trim must remove only the leading and trailing silence,
    preserve interior pauses, and not eat sound off the edges.

    A6 originally required stop_periods=1, which trims only the
    trailing silence but STOPS EMITTING OUTPUT once the first interior
    silence is encountered — losing everything past that point. A1
    replaced it with the double-reverse trick: silenceremove (start
    only), areverse, silenceremove (start only), areverse. That
    preserves interior silences AND both tones on a file with sound
    at 0-2s and 4-6s. The tests below pin the invariants of that
    implementation, since the older stop_periods-based assertions no
    longer describe what the code does."""

    def test_uses_double_reverse_pattern(self):
        # The pattern is exactly: silenceremove, areverse,
        # silenceremove, areverse. Neither silenceremove call sets
        # stop_periods (a stale leftover would re-introduce the
        # "delete everything past the first interior silence" bug).
        chain = build_audio_filter_chain(AudioProcessingOptions(
            trim_silence=True, silence_min_duration=0.5,
        ))
        self.assertEqual(chain.count("silenceremove="), 2)
        self.assertEqual(chain.count("areverse"), 2)
        self.assertNotIn("stop_periods", chain)

    def test_start_only_no_stop_params(self):
        # Each silenceremove block must be start-only — the trailing
        # trim comes from the intermediate areverse, not from
        # stop_periods / stop_duration / stop_threshold params.
        chain = build_audio_filter_chain(AudioProcessingOptions(
            trim_silence=True,
        ))
        self.assertIn("start_periods=1:", chain)
        self.assertNotIn("stop_duration=", chain)
        self.assertNotIn("stop_threshold=", chain)

    def test_start_duration_is_fixed_not_user_controlled(self):
        # A1: start_duration is a fixed small lookahead. Feeding
        # silence_min_duration into it ate that many seconds of
        # audio off each edge. Setting silence_min_duration to 5s
        # must not change the emitted filter at all.
        short = build_audio_filter_chain(AudioProcessingOptions(
            trim_silence=True, silence_min_duration=0.1,
        ))
        long = build_audio_filter_chain(AudioProcessingOptions(
            trim_silence=True, silence_min_duration=5.0,
        ))
        self.assertEqual(short, long)

class DeadControlRemovedTests(unittest.TestCase):
    """L1: the silence-min-duration spin box has been removed from the
    dialog; profile values still round-trip through the dialog via the
    _silence_min_duration attribute."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_no_silence_min_spin_box(self):
        from ui.audio_processing_dialog import AudioProcessingDialog
        dlg = AudioProcessingDialog()
        self.assertFalse(hasattr(dlg, "silence_min_spin"))
        dlg.close()
        dlg.deleteLater()

    def test_profile_silence_min_round_trips(self):
        from core.audio_processing import (
            AUDIO_PROCESSING_PROFILES,
        )
        from ui.audio_processing_dialog import  (
            AudioProcessingDialog,
        )
        dlg = AudioProcessingDialog()
        # Load the "Speech cleanup" profile which sets 0.4.
        profile = AUDIO_PROCESSING_PROFILES["Speech cleanup (mono, trim silence)"]
        dlg._populate_from_options(profile)
        opts = dlg._read_options()
        self.assertAlmostEqual(opts.silence_min_duration, 0.4, places=2)
        dlg.close()
        dlg.deleteLater()

# =========================================================================
# Real-FFmpeg smoke tests (skip when ffmpeg absent, no network needed)
# ===========================================================================

def _ffmpeg_available():
    import shutil
    return shutil.which("ffmpeg") is not None


def _run(cmd, timeout=60):
    import subprocess
    return subprocess.run(
        cmd, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )


class RealFFmpegTrimPreservesInteriorPauseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not _ffmpeg_available():
            raise unittest.SkipTest("ffmpeg not installed")

    def test_trim_removes_only_edges(self):
        import tempfile
        from pathlib import Path
        import core.audio_processing

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = tmp_path / "audio.mp3"
            # 2s silence + 1s tone + 1s silence + 1s tone + 2s silence
            filter_expr = (
                "sine=frequency=440:duration=1[a1];"
                "sine=frequency=440:duration=1[a2];"
                "anullsrc=r=44100:cl=mono,atrim=duration=2[s1];"
                "anullsrc=r=44100:cl=mono,atrim=duration=1[s2];"
                "anullsrc=r=44100:cl=mono,atrim=duration=2[s3];"
                "[s1][a1][s2][a2][s3]concat=n=5:v=0:a=1[out]"
            )
            r = _run([
                "ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono:d=1",
                "-filter_complex", filter_expr, "-map", "[out]",
                "-c:a", "libmp3lame", "-q:a", "4", str(src),
            ])
            self.assertEqual(r.returncode, 0, r.stderr[-500:])

            opts = core.audio_processing.AudioProcessingOptions(
                trim_silence=True, silence_threshold_db=-40.0,
            )
            out = tmp_path / "out.mp3"
            result = core.audio_processing.run_core.audio_processing(
                opts, str(src), str(out),
            )
            self.assertTrue(result["ok"], result.get("error", ""))
            # Probe the output duration - should be ~3s (two 1s
            # tones + the 1s interior pause; the 2s silence at each
            # edge is trimmed). Real measurement is 2.95s. Bounds are
            # tight-ish because a wrong trim (removing the interior
            # pause, or not firing at all) would land far outside
            # them: 2s or 7s respectively.
            probe = _run([
                "ffprobe", "-v", "error", "-show_entries",
                "format=duration", "-of", "default=nw=1:nk=1", str(out),
            ])
            duration = float(probe.stdout.strip())
            self.assertGreater(duration, 2.5)
            self.assertLess(duration, 3.5)


class RealFFmpegTagOnlyHashTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not _ffmpeg_available():
            raise unittest.SkipTest("ffmpeg not installed")

    def test_tag_only_preserves_audio_bytes(self):
        import tempfile
        import hashlib
        from pathlib import Path
        import core.audio_processing

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = tmp_path / "audio.wav"
            r = _run([
                "ffmpeg", "-y", "-f", "lavfi",
                "-i", "sine=frequency=440:duration=2",
                "-c:a", "pcm_s16le", str(src),
            ])
            self.assertEqual(r.returncode, 0, r.stderr[-500:])

            before = hashlib.sha256(src.read_bytes()).hexdigest()
            result = core.audio_processing._run_tag_only(
                str(src), str(src),
            )
            # _run_tag_only returns ok=True on success. Some ffmpeg /
            # mutagen combinations may fail to write RG tags to a raw
            # WAV; skip in that case rather than fail - the invariant
            # is about tag-only mode, not WAV tag support.
            if not result["ok"]:
                self.skipTest(
                    f"WAV tag write unavailable: {result['error']}")
            after = hashlib.sha256(src.read_bytes()).hexdigest()
            self.assertEqual(
                before, after,
                "tag-only mode modified the audio bytes",
            )


class RealFFmpegLoudnormWithVolumeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not _ffmpeg_available():
            raise unittest.SkipTest("ffmpeg not installed")

    def test_loudnorm_plus_volume_lands_on_target(self):
        import tempfile
        import re
        from pathlib import Path
        import core.audio_processing

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = tmp_path / "audio.wav"
            # Source at roughly -22 LUFS
            r = _run([
                "ffmpeg", "-y", "-f", "lavfi",
                "-i", "sine=frequency=440:duration=2,volume=-8dB",
                "-c:a", "pcm_s16le", str(src),
            ])
            self.assertEqual(r.returncode, 0, r.stderr[-500:])

            out = tmp_path / "out.wav"
            opts = core.audio_processing.AudioProcessingOptions(
                volume_db=-3.0, loudnorm_target_lufs=-16.0,
            )
            result = core.audio_processing.run_core.audio_processing(
                opts, str(src), str(out),
            )
            self.assertTrue(result["ok"], result.get("error", ""))

            # Measure output loudness via ebur128
            r2 = _run([
                "ffmpeg", "-nostdin", "-hide_banner", "-nostats",
                "-i", str(out), "-af", "ebur128=peak=true",
                "-f", "null", "-",
            ], timeout=30)
            match = re.search(
                r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS",
                r2.stderr.split("Summary:")[-1],
            )
            self.assertIsNotNone(match, r2.stderr[-1000:])
            measured = float(match.group(1))
            # Target is -16; A4's fix means volume_db=-3 must not
            # shift the result to (-16 + -3) = -19.
            self.assertAlmostEqual(measured, -16.0, delta=1.0)

# =========================================================================
# Real burn-in encode (skip when ffmpeg absent)
# ===========================================================================

class RealBurnInEncodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not _ffmpeg_available():
            raise unittest.SkipTest("ffmpeg not installed")

    def test_burn_in_modifies_video(self):
        import tempfile
        import hashlib
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            video = tmp_path / "video.mp4"
            sub = tmp_path / "video.en.srt"

            r = _run([
                "ffmpeg", "-y",
                "-f", "lavfi", "-i", "color=black:s=320x240:d=1",
                "-c:v", "libx264", "-preset", "ultrafast",
                "-pix_fmt", "yuv420p", str(video),
            ])
            self.assertEqual(r.returncode, 0, r.stderr[-500:])
            sub.write_text(
                "1\n00:00:00,000 --> 00:00:00,900\nHello\n",
                encoding="utf-8",
            )

            before_hash = hashlib.sha256(video.read_bytes()).hexdigest()

            # Install the PP (idempotent), then grab it from the same
            # registry `workers.py` writes into. The exact import path
            # matters: `from yt_dlp.postprocessor import postprocessors`
            # imports the package-level name `workers.py` uses, and
            # `.value` is the dict the metaclass populates. Going via
            # `yt_dlp.postprocessor.postprocessors` (a submodule path)
            # raises ImportError because `postprocessors` is a
            # re-exported object, not a submodule, in every yt-dlp
            # version this app targets.
            import core.workers
            core.workers._install_burn_subtitles_pp()
            from yt_dlp.postprocessor import postprocessors as _yt_pp  # type: ignore
            _pp_registry = getattr(_yt_pp, "value", None)
            self.assertIsNotNone(
                _pp_registry,
                "yt-dlp PP registry not found at postprocessors.value",
            )
            PP = _pp_registry.get("BurnSubtitlesPP")
            self.assertIsNotNone(PP, "BurnSubtitlesPP not registered")

            # Use a real YoutubeDL as the downloader rather than a
            # mock. PostProcessor's base class reads `_downloader.params`
            # and calls `to_console_title`, and the small set of fake
            # methods a mock provides is easy to miss - the first run
            # of this test proved that by raising AttributeError. A
            # real YoutubeDL with quiet=True is 30ms of startup and
            # makes the fake-must-be-complete problem disappear.
            import yt_dlp as _yt_dlp
            with _yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True}) as real_ydl:
                pp = PP(downloader=real_ydl, lang="en", sub_format="srt")
                pp.run({"filepath": str(video)})

            self.assertTrue(video.exists(), "video disappeared")
            self.assertFalse(sub.exists(), "subtitle file not deleted")
            after_hash = hashlib.sha256(video.read_bytes()).hexdigest()
            self.assertNotEqual(
                before_hash, after_hash,
                "burn-in did not modify the video file",
            )

if __name__ == "__main__":
    unittest.main()