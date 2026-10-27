"""
Tests for the video-processing FFmpeg layer.

  * VideoProcessingOptions defaults
  * build_video_filter_chain ordering (item 32/34/36/37/41)
  * can_stream_copy logic (item 40)
  * estimate_output_size_mb (item 38)
  * build_encoder_args for software, hardware, two-pass (items 32/38/39)
  * build_ffmpeg_args argv shape
  * build_segment_pattern
  * runner: success, failure, in-place, split, abort
"""

import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _qt_test_setup  # noqa: F401 - silence cosmetic Qt font warning

import video_processing
from video_processing import (
    COMPRESSION_PRESETS, CODEC_DISPLAY, DEFAULT_PRESET_BY_ENCODER,
    DEINTERLACE_FILTERS, TONEMAP_METHODS,
    VideoProcessingOptions,
    build_encoder_args, build_ffmpeg_args, build_segment_pattern,
    build_video_filter_chain, can_stream_copy, detect_hardware_encoders,
    estimate_output_size_mb, probe_video_info, reset_hardware_encoder_cache,
    run_video_processing,
)


# ---------------------------------------------------------------------------
# Options / defaults
# ---------------------------------------------------------------------------

class OptionsDefaultsTests(unittest.TestCase):
    def test_all_noop(self):
        o = VideoProcessingOptions()
        self.assertEqual(o.video_codec, "copy")
        self.assertEqual(o.quality_mode, "crf")
        self.assertEqual(o.crf, 23)
        self.assertIsNone(o.target_width)
        self.assertIsNone(o.target_height)
        self.assertIsNone(o.target_fps)
        self.assertEqual(o.rotate, 0)
        self.assertFalse(o.flip_horizontal)
        self.assertFalse(o.flip_vertical)
        self.assertEqual(o.split_mode, "none")
        self.assertFalse(o.tonemap_hdr)
        self.assertFalse(o.deinterlace)
        self.assertIsNone(o.interpolate_to_fps)

    def test_compression_presets_present(self):
        self.assertIn("Balanced (H.264, CRF 23)", COMPRESSION_PRESETS)
        self.assertIn("Small file (H.264, CRF 28)", COMPRESSION_PRESETS)
        self.assertIn("Most compatible (H.264 MP4)", COMPRESSION_PRESETS)
        self.assertIn("Efficient (H.265, CRF 22)", COMPRESSION_PRESETS)

    def test_most_compatible_forces_yuv420p(self):
        preset = COMPRESSION_PRESETS["Most compatible (H.264 MP4)"]
        self.assertTrue(preset.get("force_yuv420p"))


# ---------------------------------------------------------------------------
# Filter chain — the ordering is the critical invariant
# ---------------------------------------------------------------------------

class FilterChainTests(unittest.TestCase):
    def _chain(self, **kw):
        return build_video_filter_chain(VideoProcessingOptions(**kw), {})

    def test_noop_is_empty(self):
        self.assertEqual(self._chain(), "")

    def test_deinterlace_alone(self):
        chain = self._chain(deinterlace=True)
        self.assertIn("yadif=", chain)

    def test_bwdif_option(self):
        chain = self._chain(deinterlace=True, deinterlace_filter="bwdif")
        self.assertIn("bwdif=", chain)

    def test_tonemap_zscale(self):
        chain = self._chain(tonemap_hdr=True, tonemap_method="zscale")
        self.assertIn("zscale=", chain)
        self.assertIn("tonemap=", chain)

    def test_tonemap_libplacebo(self):
        chain = self._chain(tonemap_hdr=True, tonemap_method="libplacebo")
        self.assertIn("libplacebo=", chain)

    def test_crop(self):
        chain = self._chain(crop_width=1920, crop_height=1080,
                            crop_x=0, crop_y=100)
        self.assertIn("crop=1920:1080:0:100", chain)

    def test_crop_requires_both_dimensions(self):
        chain = self._chain(crop_width=1920, crop_height=0)
        self.assertEqual(chain, "")

    def test_rotate_90_cw(self):
        chain = self._chain(rotate=90)
        self.assertIn("transpose=1", chain)

    def test_rotate_270_ccw(self):
        chain = self._chain(rotate=270)
        self.assertIn("transpose=2", chain)

    def test_rotate_180_double_transpose(self):
        chain = self._chain(rotate=180)
        self.assertIn("transpose=1,transpose=1", chain)

    def test_flip_h(self):
        self.assertIn("hflip", self._chain(flip_horizontal=True))

    def test_flip_v(self):
        self.assertIn("vflip", self._chain(flip_vertical=True))

    def test_scale_fit_both_dims(self):
        chain = self._chain(target_width=1920, target_height=1080,
                            scale_mode="fit")
        self.assertIn("scale=1920:1080", chain)
        self.assertIn("force_original_aspect_ratio=decrease", chain)
        self.assertIn("pad=1920:1080", chain)

    def test_scale_exact_both_dims(self):
        chain = self._chain(target_width=1920, target_height=1080,
                            scale_mode="exact")
        self.assertIn("scale=1920:1080", chain)
        self.assertNotIn("pad=", chain)

    def test_scale_width_only(self):
        chain = self._chain(target_width=1280)
        self.assertIn("scale=1280:-1", chain)

    def test_scale_height_only(self):
        chain = self._chain(target_height=720)
        self.assertIn("scale=-1:720", chain)

    def test_fps(self):
        self.assertIn("fps=30", self._chain(target_fps=30.0))

    def test_minterpolate_replaces_fps(self):
        """Item 41: when interpolation is set, it takes over fps."""
        chain = self._chain(target_fps=30.0, interpolate_to_fps=60.0)
        self.assertIn("minterpolate", chain)
        self.assertNotIn("fps=30", chain)
        # Interpolation target IS in the chain.
        self.assertIn("minterpolate=fps=60.0", chain)

    def test_combination_order(self):
        """Item 31 + 41: full chain must appear in exactly this order:
        deinterlace → tonemap → crop → rotate → flip → scale →
        interpolate/fps."""
        chain = self._chain(
            deinterlace=True,
            tonemap_hdr=True, tonemap_method="zscale",
            crop_width=1920, crop_height=1080,
            rotate=90,
            flip_horizontal=True,
            target_width=1280, target_height=720,
            interpolate_to_fps=60.0,
        )
        indices = {}
        for label, needle in (
            ("deint", "yadif"),
            ("tonemap", "zscale"),
            ("crop", "crop="),
            ("rotate", "transpose="),
            ("flip", "hflip"),
            # ",scale=" not "scale=" — the tonemap zscale filter
            # contains "scale=" as a substring (z-s-c-a-l-e-=), so a
            # bare "scale=" search matches the tonemap step, not the
            # actual scale filter. Prefixing with the comma that
            # separates filters makes the needle specific to the
            # scale= filter (which is always preceded by another
            # filter in this test — deinterlace is first).
            ("scale", ",scale="),
            ("interp", "minterpolate"),
        ):
            indices[label] = chain.find(needle)
            self.assertNotEqual(indices[label], -1, needle)
        self.assertLess(indices["deint"], indices["tonemap"])
        self.assertLess(indices["tonemap"], indices["crop"])
        self.assertLess(indices["crop"], indices["rotate"])
        self.assertLess(indices["rotate"], indices["flip"])
        self.assertLess(indices["flip"], indices["scale"])
        self.assertLess(indices["scale"], indices["interp"])

    def test_tonemap_skipped_on_untagged_source(self):
        """V3: a probed source with no HDR colour tags can't be
        tone-mapped - zscale fails at run time with "no packets".
        The filter chain must not include the tonemap step when the
        probe positively identified a non-HDR transfer.

        The `source_info` passed here is *populated* (has width and
        vcodec, as probe_video_info would produce) but the
        color_transfer is None - the "probed, untagged" case.
        Passing `{}` would mean "not probed" and would still emit
        the filter (that's what test_tonemap_zscale covers)."""
        from video_processing import VideoProcessingOptions, build_video_filter_chain
        opts = VideoProcessingOptions(tonemap_hdr=True, tonemap_method="zscale")
        chain = build_video_filter_chain(opts, {
            "width": 1920, "height": 1080, "vcodec": "h264",
            "color_transfer": None,
        })
        self.assertNotIn("tonemap=", chain)
        self.assertNotIn("libplacebo=", chain)

    def test_tonemap_runs_on_pq_source(self):
        from video_processing import VideoProcessingOptions, build_video_filter_chain
        opts = VideoProcessingOptions(tonemap_hdr=True, tonemap_method="zscale")
        chain = build_video_filter_chain(opts, {"color_transfer": "smpte2084"})
        self.assertIn("tonemap=", chain)
        self.assertIn("zscale=", chain)

    def test_tonemap_runs_on_hlg_source(self):
        from video_processing import VideoProcessingOptions, build_video_filter_chain
        opts = VideoProcessingOptions(tonemap_hdr=True, tonemap_method="zscale")
        chain = build_video_filter_chain(opts, {"color_transfer": "arib-std-b67"})
        self.assertIn("tonemap=", chain)


# ---------------------------------------------------------------------------
# Stream copy eligibility
# ---------------------------------------------------------------------------

class StreamCopyTests(unittest.TestCase):
    def test_noop_with_matching_source_is_stream_copy(self):
        opts = VideoProcessingOptions()  # video_codec="copy"
        info = {"vcodec": "h264"}
        self.assertTrue(can_stream_copy(opts, info))

    def test_copy_with_filter_is_not_stream_copy(self):
        """A filter forces re-encode even if codec is "copy"."""
        opts = VideoProcessingOptions(target_width=1280)
        info = {"vcodec": "h264"}
        self.assertFalse(can_stream_copy(opts, info))

    def test_matching_family_no_filters_is_stream_copy(self):
        """h264 chosen + h264 source + no filters + default CRF = copy."""
        opts = VideoProcessingOptions(video_codec="h264", crf=23)
        info = {"vcodec": "h264"}
        self.assertTrue(can_stream_copy(opts, info))

    def test_mismatched_codec_is_not_stream_copy(self):
        opts = VideoProcessingOptions(video_codec="h264")
        info = {"vcodec": "hevc"}
        self.assertFalse(can_stream_copy(opts, info))

    def test_bitrate_forces_re_encode(self):
        opts = VideoProcessingOptions(
            video_codec="h264", quality_mode="bitrate", bitrate_kbps=4000,
        )
        info = {"vcodec": "h264"}
        self.assertFalse(can_stream_copy(opts, info))

    def test_crf_change_forces_re_encode(self):
        opts = VideoProcessingOptions(video_codec="h264", crf=18)
        info = {"vcodec": "h264"}
        self.assertFalse(can_stream_copy(opts, info))

    def test_missing_source_info_is_not_stream_copy(self):
        self.assertFalse(can_stream_copy(VideoProcessingOptions(), {}))


# ---------------------------------------------------------------------------
# Encoder arg builder
# ---------------------------------------------------------------------------

class EncoderArgTests(unittest.TestCase):
    def test_copy_encoder(self):
        args = build_encoder_args(VideoProcessingOptions(video_codec="copy"), {})
        self.assertEqual(args, ["-c:v", "copy"])

    def test_libx264_crf(self):
        opts = VideoProcessingOptions(video_codec="h264", crf=18)
        args = build_encoder_args(opts, {})
        self.assertIn("-c:v", args)
        self.assertIn("libx264", args)
        self.assertIn("-crf", args)
        self.assertIn("18", args)

    def test_libx265_crf(self):
        opts = VideoProcessingOptions(video_codec="h265", crf=22)
        args = build_encoder_args(opts, {})
        self.assertIn("libx265", args)
        self.assertIn("-crf", args)

    def test_vp9_uses_zero_bitrate(self):
        opts = VideoProcessingOptions(video_codec="vp9", crf=32)
        args = build_encoder_args(opts, {})
        self.assertIn("libvpx-vp9", args)
        self.assertIn("-b:v", args)
        self.assertIn("0", args)

    def test_hardware_encoder_via_override(self):
        opts = VideoProcessingOptions(
            video_codec="h264", hardware_encoder="h264_nvenc",
        )
        args = build_encoder_args(opts, {})
        self.assertIn("h264_nvenc", args)
        # NVENC uses -cq, not -crf.
        self.assertIn("-cq", args)
        self.assertNotIn("-crf", args)

    def test_force_yuv420p(self):
        opts = VideoProcessingOptions(
            video_codec="h264", crf=23, force_yuv420p=True,
        )
        args = build_encoder_args(opts, {})
        self.assertIn("-pix_fmt", args)
        self.assertIn("yuv420p", args)

    def test_two_pass_uses_pass_flag(self):
        opts = VideoProcessingOptions(video_codec="h264", crf=23)
        args1 = build_encoder_args(opts, {}, pass_num=1)
        args2 = build_encoder_args(opts, {}, pass_num=2)
        self.assertIn("-pass", args1)
        self.assertIn("1", args1)
        self.assertIn("-pass", args2)
        self.assertIn("2", args2)

    def test_size_mode_computes_bitrate(self):
        opts = VideoProcessingOptions(
            video_codec="h264", quality_mode="size", target_size_mb=100.0,
        )
        info = {"duration": 600.0}  # 10 minutes
        args = build_encoder_args(opts, info)
        # 100 MB * 8 bits * 1024 KB / 600 s ≈ 1398 kbps. The exact
        # value doesn't matter; the -b:v flag being present does.
        self.assertIn("-b:v", args)
        # CRF must have been dropped in favour of bitrate.
        self.assertNotIn("-crf", args)

    def test_size_mode_does_not_emit_stray_crf_value(self):
        """V1: pass 1 and pass 2 argv must not contain the CRF
        *value* left behind when -crf is stripped. Previously the
        cleanup loop couldn't find -crf to remove its value, so
        ffmpeg treated "23" as an output file and failed."""
        opts = VideoProcessingOptions(
            video_codec="h264", quality_mode="size", target_size_mb=0.3,
        )
        info = {"duration": 4.0}
        for pass_num in (1, 2):
            args = build_encoder_args(opts, info, pass_num=pass_num)
            self.assertNotIn("-crf", args, f"pass {pass_num} still has -crf")
            # The CRF value would appear as a bare "23" if the
            # orphan bug were back. It should be gone entirely.
            self.assertNotIn("23", args, f"pass {pass_num} has stray CRF value")
            self.assertIn("-b:v", args, f"pass {pass_num} missing bitrate")

# ---------------------------------------------------------------------------
# Full argv
# ---------------------------------------------------------------------------

class BuildFfmpegArgsTests(unittest.TestCase):
    def test_basic_shape(self):
        opts = VideoProcessingOptions(target_width=1280, video_codec="h264")
        info = {"vcodec": "hevc", "duration": 60.0}
        args = build_ffmpeg_args(opts, "/in.mp4", "/out.mp4", info)
        self.assertEqual(args[0], video_processing.find_ffmpeg() or "ffmpeg")
        self.assertIn("-i", args)
        self.assertIn("/in.mp4", args)
        self.assertIn("-vf", args)
        self.assertIn("-c:v", args)
        self.assertIn("-c:a", args)
        self.assertIn("copy", args)  # audio copy
        self.assertEqual(args[-1], "/out.mp4")

    def test_two_pass_pass1_no_output(self):
        opts = VideoProcessingOptions(
            video_codec="h264", quality_mode="size", target_size_mb=100.0,
        )
        info = {"vcodec": "hevc", "duration": 60.0}
        args = build_ffmpeg_args(
            opts, "/in.mp4", "/out.mp4", info,
            pass_num=1, passlog_prefix="/tmp/plog",
        )
        self.assertIn("-an", args)
        self.assertIn("-f", args)
        self.assertIn("null", args)
        self.assertNotIn("/out.mp4", args)

    def test_split_mode_adds_segment_flags(self):
        opts = VideoProcessingOptions(
            video_codec="h264", split_mode="time", split_seconds=60,
        )
        info = {"vcodec": "hevc"}
        args = build_ffmpeg_args(
            opts, "/in.mp4", "/out_%03d.mp4", info,
        )
        self.assertIn("-f", args)
        self.assertIn("segment", args)
        self.assertIn("-reset_timestamps", args)
        self.assertIn("-segment_time", args)
        self.assertIn("60", args)

    def test_split_by_size_uses_fs(self):
        opts = VideoProcessingOptions(
            video_codec="h264", split_mode="size", split_size_mb=100,
        )
        info = {"vcodec": "hevc"}
        args = build_ffmpeg_args(
            opts, "/in.mp4", "/out_%03d.mp4", info,
        )
        self.assertIn("-fs", args)
        # 100 MB = 100 * 1024 * 1024
        self.assertIn(str(100 * 1024 * 1024), args)

    def test_stream_copy_skips_re_encode(self):
        """A no-op with a matching source produces -c:v copy."""
        opts = VideoProcessingOptions(video_codec="h264", crf=23)
        info = {"vcodec": "h264"}
        args = build_ffmpeg_args(opts, "/in.mp4", "/out.mp4", info)
        # Find the -c:v value.
        idx = args.index("-c:v")
        self.assertEqual(args[idx + 1], "copy")

    def test_faststart_flag(self):
        opts = VideoProcessingOptions(force_faststart=True, video_codec="h264")
        info = {"vcodec": "hevc", "duration": 60.0}
        args = build_ffmpeg_args(opts, "/in.mp4", "/out.mp4", info)
        self.assertIn("-movflags", args)
        self.assertIn("+faststart", args)


# ---------------------------------------------------------------------------
# Segment pattern
# ---------------------------------------------------------------------------

class SegmentPatternTests(unittest.TestCase):
    def test_adds_pattern_to_plain_path(self):
        self.assertEqual(
            build_segment_pattern("video.mp4"),
            "video_%03d.mp4",
        )

    def test_preserves_absolute_path(self):
        # Build the expected value with pathlib so it uses the
        # platform's native separator. build_segment_pattern goes
        # through Path.with_name(), which normalises "/" to "\" on
        # Windows. Hardcoding "/" in the expected value fails on
        # Windows for that reason alone — the pattern logic itself
        # is correct on both platforms.
        expected = str(Path("/home/user/videos") / "clip_%03d.mkv")
        result = build_segment_pattern("/home/user/videos/clip.mkv")
        self.assertEqual(result, expected)

    def test_keeps_existing_pattern(self):
        result = build_segment_pattern("video_%04d.mp4")
        self.assertEqual(result, "video_%04d.mp4")


# ---------------------------------------------------------------------------
# Output-size estimate
# ---------------------------------------------------------------------------

class EstimateOutputSizeTests(unittest.TestCase):
    def test_size_mode_returns_target(self):
        opts = VideoProcessingOptions(
            quality_mode="size", target_size_mb=100.0,
        )
        size = estimate_output_size_mb(opts, {"duration": 60.0})
        self.assertEqual(size, 100.0)

    def test_bitrate_mode_uses_formula(self):
        opts = VideoProcessingOptions(
            quality_mode="bitrate", bitrate_kbps=4000,
        )
        size = estimate_output_size_mb(opts, {"duration": 60.0})
        # Formula: bitrate_kbps * 1000 bits/s/kbps * duration_seconds
        #          / 8 bits/byte / 1024 B/KB / 1024 KB/MB
        # = 4000 * 1000 * 60 / (8 * 1024 * 1024) ≈ 28.61 MB
        #
        # The "k" in kbps is 1000 (SI convention for bit rates), not
        # 1024. The "MB" in the output label is 1024*1024 bytes,
        # matching what every file manager shows.
        self.assertIsNotNone(size)
        self.assertAlmostEqual(
            size, 4000 * 1000 * 60 / (8 * 1024 * 1024), places=2,
        )

    def test_crf_mode_returns_estimate(self):
        opts = VideoProcessingOptions(crf=23)
        size = estimate_output_size_mb(
            opts, {"duration": 60.0, "bitrate_kbps": 4000, "height": 1080},
        )
        self.assertIsNotNone(size)
        self.assertGreater(size, 0)

    def test_no_duration_returns_none(self):
        opts = VideoProcessingOptions(quality_mode="size", target_size_mb=100.0)
        self.assertIsNone(estimate_output_size_mb(opts, {}))


# ---------------------------------------------------------------------------
# Hardware encoder detection (mocked)
# ---------------------------------------------------------------------------

class HardwareEncoderDetectionTests(unittest.TestCase):
    def setUp(self):
        reset_hardware_encoder_cache()

    def tearDown(self):
        reset_hardware_encoder_cache()

    def test_missing_ffmpeg_returns_empty(self):
        with patch.object(video_processing, "find_ffmpeg", return_value=None):
            self.assertEqual(detect_hardware_encoders(), {})

    def test_parses_encoder_list(self):
        class FakeResult:
            returncode = 0
            stdout = (
                "Encoders:\n"
                " V..... libx264              H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10\n"
                " V....D h264_nvenc           NVIDIA NVENC H.264 encoder\n"
                " V....D hevc_nvenc           NVIDIA NVENC hevc encoder\n"
            )
            stderr = ""
        with patch.object(video_processing, "find_ffmpeg",
                          return_value="ffmpeg"), \
             patch.object(video_processing.subprocess, "run",
                          return_value=FakeResult()):
            encoders = detect_hardware_encoders()
        self.assertIn("h264_nvenc", encoders)
        self.assertIn("hevc_nvenc", encoders)
        self.assertNotIn("libx264", encoders)  # not in the HW list

    def test_cache_hit_returns_same_dict(self):
        with patch.object(video_processing, "find_ffmpeg", return_value=None):
            first = detect_hardware_encoders()
            second = detect_hardware_encoders()
        self.assertIs(first, second)

    def test_pick_encoder_skips_nonfunctional_hardware(self):
        """V5: an encoder compiled into ffmpeg but non-functional
        (no GPU) must be skipped in favour of software."""
        import video_processing
        video_processing.reset_hardware_encoder_cache()
        try:
            opts = VideoProcessingOptions(
                video_codec="h264", use_hardware_encoder=True,
            )
            info = {"vcodec": "h264"}
            with patch.object(video_processing, "detect_hardware_encoders",
                              return_value={"h264_nvenc": True}), \
                 patch.object(video_processing, "find_ffmpeg",
                              return_value="ffmpeg"), \
                 patch.object(video_processing, "_verify_hw_encoder",
                              return_value=False):
                encoder, is_hw = video_processing._pick_encoder(opts, info)
            self.assertEqual(encoder, "libx264")
            self.assertFalse(is_hw)
        finally:
            video_processing.reset_hardware_encoder_cache()

    def test_pick_encoder_uses_functional_hardware(self):
        import video_processing
        video_processing.reset_hardware_encoder_cache()
        try:
            opts = VideoProcessingOptions(
                video_codec="h264", use_hardware_encoder=True,
            )
            info = {"vcodec": "h264"}
            with patch.object(video_processing, "detect_hardware_encoders",
                              return_value={"h264_nvenc": True}), \
                 patch.object(video_processing, "find_ffmpeg",
                              return_value="ffmpeg"), \
                 patch.object(video_processing, "_verify_hw_encoder",
                              return_value=True):
                encoder, is_hw = video_processing._pick_encoder(opts, info)
            self.assertEqual(encoder, "h264_nvenc")
            self.assertTrue(is_hw)
        finally:
            video_processing.reset_hardware_encoder_cache()

# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

class RunnerTests(unittest.TestCase):
    def test_missing_input_returns_error(self):
        result = run_video_processing(
            VideoProcessingOptions(target_width=1280),
            "/no/such/file.mp4", "/tmp/out.mp4",
        )
        self.assertFalse(result["ok"])
        self.assertIn("not found", result["error"])

    def test_in_place_writes_temp_and_renames(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "video.mp4"
            src.write_bytes(b"fake original bytes")

            with patch.object(video_processing, "probe_video_info",
                              return_value={"vcodec": "h264", "duration": 60.0}), \
                 patch.object(video_processing, "_run_ffmpeg_subprocess") as run:
                def fake_run(args, **kwargs):
                    # Write to the last positional arg (the temp path).
                    Path(args[-1]).write_bytes(b"processed bytes")
                    return {"ok": True, "aborted": False, "error": "",
                            "returncode": 0, "stderr_tail": ""}
                run.side_effect = fake_run

                result = run_video_processing(
                    VideoProcessingOptions(target_width=1280),
                    str(src), str(src),
                )

            self.assertTrue(result["ok"], result["error"])
            self.assertEqual(src.read_bytes(), b"processed bytes")
            # No leftover .tmp files.
            leftovers = [p for p in Path(tmp).iterdir() if ".tmp" in p.name]
            self.assertEqual(leftovers, [])

    def test_in_place_failure_leaves_original_intact(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "video.mp4"
            original = b"original bytes"
            src.write_bytes(original)

            with patch.object(video_processing, "probe_video_info",
                              return_value={"vcodec": "h264", "duration": 60.0}), \
                 patch.object(video_processing, "_run_ffmpeg_subprocess") as run:
                run.return_value = {
                    "ok": False, "aborted": False, "error": "simulated",
                    "returncode": 1, "stderr_tail": "boom",
                }
                result = run_video_processing(
                    VideoProcessingOptions(target_width=1280),
                    str(src), str(src),
                )

            self.assertFalse(result["ok"])
            self.assertEqual(src.read_bytes(), original)
            leftovers = [p for p in Path(tmp).iterdir() if ".tmp" in p.name]
            self.assertEqual(leftovers, [])

    def test_abort_returns_aborted_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "video.mp4"
            src.write_bytes(b"bytes")
            abort = threading.Event()
            abort.set()

            with patch.object(video_processing, "probe_video_info",
                              return_value={"vcodec": "h264", "duration": 60.0}), \
                 patch.object(video_processing, "_run_ffmpeg_subprocess") as run:
                run.return_value = {
                    "ok": False, "aborted": True, "error": "Canceled",
                    "returncode": -15, "stderr_tail": "",
                }
                result = run_video_processing(
                    VideoProcessingOptions(target_width=1280),
                    str(src), str(Path(tmp) / "out.mp4"),
                    abort_event=abort,
                )

            self.assertTrue(result["aborted"])

    def test_two_pass_size_mode_runs_two_invocations(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "video.mp4"
            src.write_bytes(b"bytes")
            out = Path(tmp) / "out.mp4"

            calls = []
            def fake_run(args, **kwargs):
                calls.append(args)
                # Simulate success on both passes; pass 2 writes the
                # final output.
                if str(out) in args:
                    out.write_bytes(b"result bytes")
                return {"ok": True, "aborted": False, "error": "",
                        "returncode": 0, "stderr_tail": ""}

            with patch.object(video_processing, "probe_video_info",
                              return_value={"vcodec": "h264", "duration": 60.0}), \
                 patch.object(video_processing, "_run_ffmpeg_subprocess",
                              side_effect=fake_run):
                result = run_video_processing(
                    VideoProcessingOptions(
                        video_codec="h264",
                        quality_mode="size", target_size_mb=100.0,
                    ),
                    str(src), str(out),
                )

            self.assertTrue(result["ok"], result["error"])
            self.assertGreaterEqual(len(calls), 2)
            # Pass 1 has -an + null output; pass 2 has the real output.
            self.assertTrue(any(
                "-an" in c and "null" in c for c in calls
            ))
            self.assertTrue(any(str(out) in c for c in calls))

    def test_split_mode_produces_pattern(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "video.mp4"
            src.write_bytes(b"bytes")
            out = Path(tmp) / "out.mp4"

            calls = []
            def fake_run(args, **kwargs):
                calls.append(args)
                # Emulate the segment muxer: write two segment files.
                (Path(tmp) / "out_000.mp4").write_bytes(b"seg1")
                (Path(tmp) / "out_001.mp4").write_bytes(b"seg2")
                return {"ok": True, "aborted": False, "error": "",
                        "returncode": 0, "stderr_tail": ""}

            with patch.object(video_processing, "probe_video_info",
                              return_value={"vcodec": "h264", "duration": 120.0}), \
                 patch.object(video_processing, "_run_ffmpeg_subprocess",
                              side_effect=fake_run):
                result = run_video_processing(
                    VideoProcessingOptions(
                        video_codec="h264",
                        split_mode="time", split_seconds=60,
                    ),
                    str(src), str(out),
                )

            self.assertTrue(result["ok"], result["error"])
            # The single invocation must have used a segment pattern,
            # not the plain "out.mp4".
            self.assertIn("%03d", calls[0][-1])
            # outputs is the discovered list.
            self.assertEqual(len(result["outputs"]), 2)
            self.assertTrue(all("out_00" in p for p in result["outputs"]))

    def test_webm_output_with_h264_switches_to_mkv(self):
        """V2: a .webm source + h264 codec would fail (WebM only
        holds VP8/VP9/AV1). The runner should rewrite the output to
        .mkv and note it, leaving the source untouched."""
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "video.webm"
            src.write_bytes(b"webm bytes")

            with patch.object(video_processing, "probe_video_info",
                              return_value={"vcodec": "vp9", "duration": 60.0}), \
                 patch.object(video_processing, "_run_ffmpeg_subprocess") as run:
                def fake_run(args, **kwargs):
                    # Write to whatever the runner asked for
                    Path(args[-1]).write_bytes(b"encoded")
                    return {"ok": True, "aborted": False, "error": "",
                            "returncode": 0, "stderr_tail": ""}
                run.side_effect = fake_run

                result = run_video_processing(
                    VideoProcessingOptions(video_codec="h264"),
                    str(src), str(src),
                )

            self.assertTrue(result["ok"], result.get("error", ""))
            self.assertTrue((Path(tmp) / "video.mkv").exists())
            self.assertTrue((Path(tmp) / "video.webm").exists(),
                            "source .webm was modified in place")
            self.assertTrue(any("mkv" in n.lower() for n in result["notes"]))

    def test_webm_output_with_vp9_is_unchanged(self):
        """VP9 into .webm is a valid combination - no rename."""
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "video.webm"
            src.write_bytes(b"webm bytes")
            with patch.object(video_processing, "probe_video_info",
                              return_value={"vcodec": "vp9", "duration": 60.0}), \
                 patch.object(video_processing, "_run_ffmpeg_subprocess") as run:
                run.return_value = {"ok": True, "aborted": False,
                                    "error": "", "returncode": 0,
                                    "stderr_tail": ""}
                result = run_video_processing(
                    VideoProcessingOptions(video_codec="vp9"),
                    str(src), str(src),
                )
            self.assertEqual(Path(result["output_path"]).suffix, ".webm")

# ---------------------------------------------------------------------------
# Probe
# ---------------------------------------------------------------------------

class ProbeVideoInfoTests(unittest.TestCase):
    def test_missing_ffprobe_returns_empty(self):
        with patch.object(video_processing, "find_bundled_ffprobe",
                          return_value=None):
            self.assertEqual(probe_video_info("/tmp/x.mp4"), {})

    def test_parses_streams(self):
        import json
        fake_json = {
            "format": {"duration": "60.0", "bit_rate": "4000000"},
            "streams": [
                {"codec_type": "video", "width": 1920, "height": 1080,
                 "codec_name": "h264", "pix_fmt": "yuv420p",
                 "color_transfer": "bt709", "field_order": "progressive",
                 "avg_frame_rate": "30/1"},
                {"codec_type": "audio", "codec_name": "aac"},
            ],
        }
        class FakeResult:
            returncode = 0
            stdout = json.dumps(fake_json)
            stderr = ""
        with patch.object(video_processing, "find_bundled_ffprobe",
                          return_value="ffprobe"), \
             patch.object(video_processing.subprocess, "run",
                          return_value=FakeResult()):
            info = probe_video_info("/tmp/x.mp4")
        self.assertEqual(info["width"], 1920)
        self.assertEqual(info["height"], 1080)
        self.assertEqual(info["vcodec"], "h264")
        self.assertEqual(info["fps"], 30.0)
        self.assertEqual(info["duration"], 60.0)
        self.assertEqual(info["bitrate_kbps"], 4000)
        self.assertTrue(info["has_audio"])

    def test_malformed_json_returns_empty(self):
        class FakeResult:
            returncode = 0
            stdout = "not json"
            stderr = ""
        with patch.object(video_processing, "find_bundled_ffprobe",
                          return_value="ffprobe"), \
             patch.object(video_processing.subprocess, "run",
                          return_value=FakeResult()):
            self.assertEqual(probe_video_info("/tmp/x.mp4"), {})

class StreamCopyForCompatibilityPresetTests(unittest.TestCase):
    """A8: 'Most compatible' preset on a source that already meets the
    preset's goal (h264 + yuv420p) must stream-copy, not re-encode."""

    def test_h264_yuv420p_source_stream_copies_despite_crf_20(self):
        preset = COMPRESSION_PRESETS["Most compatible (H.264 MP4)"]
        opts = VideoProcessingOptions(
            video_codec=preset["video_codec"],
            quality_mode=preset["quality_mode"],
            crf=preset["crf"],
            force_yuv420p=preset.get("force_yuv420p", False),
        )
        info = {"vcodec": "h264", "pix_fmt": "yuv420p"}
        self.assertTrue(can_stream_copy(opts, info))

    def test_h264_non_yuv420p_source_still_re_encodes(self):
        preset = COMPRESSION_PRESETS["Most compatible (H.264 MP4)"]
        opts = VideoProcessingOptions(
            video_codec=preset["video_codec"],
            quality_mode=preset["quality_mode"],
            crf=preset["crf"],
            force_yuv420p=preset.get("force_yuv420p", False),
        )
        info = {"vcodec": "h264", "pix_fmt": "yuv420p10le"}
        self.assertFalse(can_stream_copy(opts, info))

    def test_non_default_crf_without_compat_preset_re_encodes(self):
        opts = VideoProcessingOptions(video_codec="h264", crf=18)
        info = {"vcodec": "h264", "pix_fmt": "yuv420p"}
        self.assertFalse(can_stream_copy(opts, info))

# =========================================================================
# Output-name de-duplication for _process_sequential
# =========================================================================

class UniqueOutputPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def _make_dialog(self, out_folder):
        from video_processing import VideoProcessingDialog
        dlg = VideoProcessingDialog()
        dlg._current_out = out_folder
        dlg._used_output_names = set()
        return dlg

    def test_same_name_inputs_get_distinct_outputs(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            try:
                first = dlg._unique_output_path("/a/song.mp4")
                second = dlg._unique_output_path("/b/song.mp4")
                third = dlg._unique_output_path("/c/song.mp4")
            finally:
                dlg.close()
                dlg.deleteLater()
        self.assertEqual(Path(first).name, "song.mp4")
        self.assertEqual(Path(second).name, "song_1.mp4")
        self.assertEqual(Path(third).name, "song_2.mp4")

    def test_in_place_input_has_no_folder(self):
        """Without an output folder (in-place), the path is the input
        unchanged - dedup only matters when outputs collide in a
        shared folder."""
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog("")
            try:
                result = dlg._unique_output_path("/a/song.mp4")
            finally:
                dlg.close()
                dlg.deleteLater()
        self.assertEqual(result, "/a/song.mp4")

if __name__ == "__main__":
    unittest.main()