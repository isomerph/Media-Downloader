"""
Unit tests for the Qt-free logic in utils.py - URL validation/normalization,
filename sanitizing, version parsing, quality picking, and size estimation.
Run with: python -m unittest discover -s tests
"""
import tempfile
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from utils import (
    validate_url, normalize_url, sanitize_filename, parse_version,
    pick_quality_for_target, estimate_video_size, estimate_playlist_total_size,
    categorize_error, clean_error_text, format_size,
    parse_language_list, format_language_list, source_audio_family,
    build_audio_postprocessor, format_bytes_progress,
    video_format_selector, available_fps_values, available_vcodec_labels,
    available_acodec_labels, build_format_explorer_rows, format_selector_for_row,
    extract_urls_from_text, normalize_host_rule, url_matches_host_rules,
    detect_url_type, expand_url_redirect,
    run_diagnostic_checks,parse_speed,
)
import constants
import utils

class ValidateUrlTests(unittest.TestCase):
    def test_accepts_full_url(self):
        ok, result = validate_url("https://youtube.com/watch?v=abc")
        self.assertTrue(ok)
        self.assertEqual(result, "https://youtube.com/watch?v=abc")

    def test_adds_scheme_to_bare_domain(self):
        ok, result = validate_url("youtube.com/watch?v=abc")
        self.assertTrue(ok)
        self.assertTrue(result.startswith("https://"))

    def test_accepts_localhost(self):
        ok, _ = validate_url("localhost:8080/video")
        self.assertTrue(ok)

    def test_accepts_ipv4_host(self):
        ok, _ = validate_url("192.168.1.5/video.mp4")
        self.assertTrue(ok)

    def test_rejects_empty(self):
        ok, msg = validate_url("   ")
        self.assertFalse(ok)
        self.assertEqual(msg, "Empty URL")

    def test_rejects_whitespace_inside(self):
        ok, _ = validate_url("https://example.com/not a url")
        self.assertFalse(ok)

    def test_rejects_plain_text(self):
        ok, _ = validate_url("not a url, just some text")
        self.assertFalse(ok)

    def test_rejects_single_word_host(self):
        ok, _ = validate_url("justaword")
        self.assertFalse(ok)


class NormalizeUrlTests(unittest.TestCase):
    def test_strips_utm_params(self):
        result = normalize_url("https://example.com/x?utm_source=twitter&v=1")
        self.assertIn("v=1", result)
        self.assertNotIn("utm_source", result)

    def test_strips_fbclid_and_gclid(self):
        result = normalize_url("https://example.com/x?fbclid=abc&gclid=def&id=5")
        self.assertNotIn("fbclid", result)
        self.assertNotIn("gclid", result)
        self.assertIn("id=5", result)

    def test_leaves_url_without_tracking_params_unchanged_in_content(self):
        result = normalize_url("https://example.com/watch?v=abc")
        self.assertIn("v=abc", result)

    def test_falls_back_to_original_on_bad_input(self):
        # normalize_url must never raise, even on garbage input.
        self.assertEqual(normalize_url(""), "")


class UrlDiscoveryTests(unittest.TestCase):
    def test_extracts_embedded_urls_and_deduplicates_tracking_variants(self):
        urls = extract_urls_from_text(
            "See https://example.com/watch?v=1&utm_source=mail). "
            "Again https://example.com/watch?v=1&utm_source=mail"
        )
        self.assertEqual(urls, ["https://example.com/watch?v=1&utm_source=mail"])

    def test_host_rules_match_subdomains_and_blocklist_takes_precedence(self):
        self.assertEqual(normalize_host_rule("*.Example.com"), "example.com")
        self.assertTrue(url_matches_host_rules("https://video.example.com/a", ["example.com"], []))
        self.assertFalse(url_matches_host_rules(
            "https://video.example.com/a", ["example.com"], ["video.example.com"],
        ))
        self.assertFalse(url_matches_host_rules("https://outside.test/a", ["example.com"], []))

    def test_detects_video_playlist_channel_and_livestream(self):
        self.assertEqual(detect_url_type("https://youtube.com/watch?v=abc"), "video")
        self.assertEqual(detect_url_type("https://youtube.com/playlist?list=abc"), "playlist")
        self.assertEqual(detect_url_type("https://youtube.com/@creator"), "channel")
        self.assertEqual(detect_url_type("https://youtube.com/live/abc"), "livestream")
        self.assertEqual(detect_url_type("https://example.test/watch", {"is_live": True}), "livestream")

    def test_expands_http_redirect_for_preview(self):
        response = MagicMock()
        response.__enter__.return_value.geturl.return_value = "https://media.example/video"
        with patch("utils.build_proxy_opener") as opener_factory:
            opener_factory.return_value.open.return_value = response
            expanded = expand_url_redirect("https://short.example/abc")
        self.assertEqual(expanded, "https://media.example/video")

class DiagnosticsTests(unittest.TestCase):
    def test_runs_selected_check_and_marks_others_not_run(self):
        with patch("utils.socket.getaddrinfo", return_value=[(
            2, 1, 6, "", ("203.0.113.8", 443),
        )]):
            results = run_diagnostic_checks(".", selected_tests=["DNS test"])

        dns = next(result for result in results if result["name"] == "DNS test")
        internet = next(result for result in results if result["name"] == "Internet test")
        self.assertTrue(dns["ok"])
        self.assertTrue(internet["skipped"])


class SanitizeFilenameTests(unittest.TestCase):
    def test_replaces_invalid_characters(self):
        self.assertEqual(sanitize_filename('a<b>c:d"e/f\\g|h?i*j'), "a_b_c_d_e_f_g_h_i_j")

    def test_strips_leading_trailing_dots_and_spaces(self):
        self.assertEqual(sanitize_filename("  My Video.  "), "My Video")

    def test_truncates_long_names(self):
        self.assertEqual(len(sanitize_filename("x" * 500)), 200)

    def test_empty_becomes_untitled(self):
        self.assertEqual(sanitize_filename(""), "untitled")
        self.assertEqual(sanitize_filename("   ..."), "untitled")


class ParseVersionTests(unittest.TestCase):
    def test_basic(self):
        # The return tuple is now (major, minor, patch, rank, ordinal):
        # rank 4 = "final release", ordinal 0 = no prerelease number.
        # Compare the core prefix so a future addition of more fields
        # doesn't require touching this test.
        self.assertEqual(parse_version("1.2.3")[:3], (1, 2, 3))

    def test_strips_leading_v(self):
        self.assertEqual(parse_version("v2.0.0"), parse_version("2.0.0"))

    def test_prerelease_sorts_below_final(self):
        # "-beta1" is now parsed as a prerelease, so 1.2.3-beta1 sorts
        # *below* the final 1.2.3. This is what makes the update check
        # see a beta-to-final upgrade as an upgrade.
        self.assertLess(parse_version("1.2.3-alpha1"), parse_version("1.2.3-beta1"))
        self.assertLess(parse_version("1.2.3-beta1"), parse_version("1.2.3-beta2"))
        self.assertLess(parse_version("1.2.3-beta1"), parse_version("1.2.3-rc1"))
        self.assertLess(parse_version("1.2.3-rc1"), parse_version("1.2.3"))

    def test_ordering(self):
        self.assertLess(parse_version("1.9.0"), parse_version("1.10.0"))

    def test_empty_string_sorts_below_any_real_version(self):
        # "" parses to (0, 4, 0) - it "is a final 0.0.0". Whatever the
        # exact tuple, it must sort below any real version.
        self.assertLess(parse_version(""), parse_version("0.0.1"))

class PickQualityForTargetTests(unittest.TestCase):
    def setUp(self):
        self.values = ["Best", "1080p", "720p", "480p", "360p"]

    def test_target_best_returns_best(self):
        self.assertEqual(pick_quality_for_target(self.values, "Best"), "Best")

    def test_exact_match(self):
        self.assertEqual(pick_quality_for_target(self.values, "720p"), "720p")

    def test_falls_back_to_highest_available_at_or_below_target(self):
        # "1440p" is a valid preset but not in our available list - should
        # pick the highest available quality that's still at or below it.
        self.assertEqual(pick_quality_for_target(self.values, "1440p"), "1080p")

    def test_target_above_all_available_returns_highest_available(self):
        # "2160p" is a valid preset but not in our available list - should
        # fall back to the highest quality actually available (1080p).
        self.assertEqual(pick_quality_for_target(self.values, "2160p"), "1080p")

    def test_target_below_all_available_picks_lowest_available(self):
        values = ["Best", "1080p", "720p", "480p"]
        self.assertEqual(pick_quality_for_target(values, "360p"), "480p")

    def test_unrecognized_target_falls_back_to_best(self):
        self.assertEqual(pick_quality_for_target(self.values, "garbage"), "Best")


class EstimateVideoSizeTests(unittest.TestCase):
    def test_combines_separate_video_and_audio_streams(self):
        formats = [
            {"vcodec": "avc1", "acodec": "none", "height": 1080, "filesize": 1000},
            {"vcodec": "none", "acodec": "opus", "filesize": 100},
        ]
        self.assertEqual(estimate_video_size(formats, "Best"), 1100)

    def test_prefers_larger_of_combined_vs_split(self):
        formats = [
            {"vcodec": "avc1", "acodec": "none", "height": 1080, "filesize": 500},
            {"vcodec": "none", "acodec": "opus", "filesize": 50},
            {"vcodec": "avc1", "acodec": "aac", "height": 1080, "filesize": 900},
        ]
        self.assertEqual(estimate_video_size(formats, "Best"), 900)

    def test_filters_by_target_height(self):
        formats = [
            {"vcodec": "avc1", "acodec": "none", "height": 1080, "filesize": 1000},
            {"vcodec": "avc1", "acodec": "none", "height": 480, "filesize": 300},
            {"vcodec": "none", "acodec": "opus", "filesize": 50},
        ]
        self.assertEqual(estimate_video_size(formats, "480p"), 350)

    def test_no_formats_returns_none(self):
        self.assertIsNone(estimate_video_size([], "Best"))

    def test_uses_filesize_approx_fallback(self):
        formats = [{"vcodec": "avc1", "acodec": "aac", "height": 720, "filesize_approx": 42}]
        self.assertEqual(estimate_video_size(formats, "Best"), 42)


class EstimatePlaylistTotalSizeTests(unittest.TestCase):
    def test_multiplies_per_video_estimate(self):
        formats = [{"vcodec": "avc1", "acodec": "aac", "height": 720, "filesize": 100}]
        self.assertEqual(estimate_playlist_total_size(formats, "Best", 10), 1000)

    def test_zero_count_returns_none(self):
        formats = [{"vcodec": "avc1", "acodec": "aac", "height": 720, "filesize": 100}]
        self.assertIsNone(estimate_playlist_total_size(formats, "Best", 0))

    def test_unknown_size_returns_none(self):
        self.assertIsNone(estimate_playlist_total_size([], "Best", 10))


class CategorizeErrorTests(unittest.TestCase):
    def test_matches_network_category(self):
        info = categorize_error("Connection timeout while fetching video")
        self.assertEqual(info["category"], "timeout")
        self.assertTrue(info["retryable"])

    def test_distinguishes_retryable_error_types(self):
        cases = {
            "HTTP Error 503: Service Unavailable": "http",
            "Fragment 12 failed to download": "fragment",
            "Postprocessing: ffmpeg exited with code 1": "postprocessing",
            "Unable to extract video data": "extraction",
            "Connection reset by peer": "network",
        }
        for message, category in cases.items():
            with self.subTest(message=message):
                self.assertEqual(categorize_error(message)["category"], category)

    def test_fragment_errors_are_classified_and_retryable(self):
        """Regression: real yt-dlp fragment messages embed the fragment
        index ("fragment 12 not found, unable to continue",
        "unable to download fragment 5"). The old literal patterns
        never matched those, so every DASH/HLS fragment failure was
        classified as "unknown" (retryable=False) and the queue
        silently stopped auto-retrying them."""
        messages = [
            "fragment 12 not found, unable to continue",
            "Fragment 12 failed to download",
            "unable to download fragment 5",
            "Failed to download fragment 7",
            "fragment not found",
            "fragment download failed",
        ]
        for message in messages:
            with self.subTest(message=message):
                info = categorize_error(message)
                self.assertEqual(
                    info["category"], "fragment",
                    f"{message!r} was classified as {info['category']!r}, not 'fragment'",
                )
                self.assertTrue(
                    info["retryable"],
                    f"{message!r} was classified as non-retryable; the "
                    "whole point of the fragment rule is that these are "
                    "transient and should auto-retry.",
                )

    def test_fragment_rule_does_not_swallow_other_categories(self):
        """Guard against the regex version matching too broadly - e.g.
        a message that merely contains the word "fragment" but is
        really about something else."""
        # A 403 on a fragment URL is still a 403 first: the http 4xx
        # rule is checked before... wait, fragment is checked before
        # http. So this specific case is genuinely ambiguous. Test the
        # cases that should NOT be fragment.
        for message, expected in [
            ("HTTP Error 404: Not Found", "http"),
            ("Unable to extract video data", "extraction"),
            ("Connection reset by peer", "network"),
        ]:
            with self.subTest(message=message):
                self.assertEqual(categorize_error(message)["category"], expected)

    def test_matches_login_category(self):
        info = categorize_error("ERROR: Private video. Sign in if you've been granted access")
        self.assertEqual(info["category"], "login")
        self.assertFalse(info["retryable"])

    def test_unmatched_falls_back_to_unknown(self):
        info = categorize_error("some completely novel error text")
        self.assertEqual(info["category"], "unknown")


class CleanErrorTextTests(unittest.TestCase):
    def test_strips_ansi_codes(self):
        self.assertEqual(clean_error_text("\x1b[31mERROR\x1b[0m: bad"), "ERROR: bad")

    def test_strips_surrounding_whitespace(self):
        self.assertEqual(clean_error_text("  oops  \n"), "oops")


class FormatSizeTests(unittest.TestCase):
    def test_none_returns_placeholder(self):
        self.assertEqual(format_size(None), "Unknown")

    def test_bytes_scale_up(self):
        self.assertIn("MB", format_size(5 * 1024 * 1024))

    def test_zero_returns_placeholder(self):
        self.assertEqual(format_size(0), "Unknown")


class ParseLanguageListTests(unittest.TestCase):
    def test_splits_on_commas_semicolons_and_spaces(self):
        self.assertEqual(parse_language_list("en, es;fr  ur"), ["en", "es", "fr", "ur"])

    def test_drops_blanks_and_duplicates_keeping_order(self):
        self.assertEqual(parse_language_list(",en,,es, en ,"), ["en", "es"])

    def test_empty_and_none_give_empty_list(self):
        self.assertEqual(parse_language_list(""), [])
        self.assertEqual(parse_language_list(None), [])

    def test_yt_dlp_patterns_pass_through(self):
        self.assertEqual(parse_language_list("en.*,-live_chat"), ["en.*", "-live_chat"])

    def test_region_codes_keep_their_case(self):
        self.assertEqual(parse_language_list("pt-BR,zh-Hans"), ["pt-BR", "zh-Hans"])

    def test_round_trip_through_format(self):
        codes = ["en", "ur", "pt-BR"]
        self.assertEqual(parse_language_list(format_language_list(codes)), codes)


class SourceAudioFamilyTests(unittest.TestCase):
    def test_from_acodec(self):
        self.assertEqual(source_audio_family({"acodec": "mp4a.40.2"}), "aac")
        self.assertEqual(source_audio_family({"acodec": "opus"}), "opus")
        self.assertEqual(source_audio_family({"acodec": "vorbis"}), "vorbis")
        self.assertEqual(source_audio_family({"acodec": "flac"}), "flac")
        self.assertEqual(source_audio_family({"acodec": "mp3"}), "mp3")

    def test_falls_back_to_extension(self):
        self.assertEqual(source_audio_family({"acodec": "none", "ext": "m4a"}), "aac")
        self.assertEqual(source_audio_family({"ext": "ogg"}), "vorbis")

    def test_webm_without_codec_stays_unknown(self):
        # .webm audio can be Opus or Vorbis - guessing would risk skipping a needed re-encode.
        self.assertIsNone(source_audio_family({"ext": "webm"}))

    def test_missing_format_is_none(self):
        self.assertIsNone(source_audio_family(None))
        self.assertIsNone(source_audio_family({}))


class BuildAudioPostprocessorTests(unittest.TestCase):
    def test_auto_means_no_conversion(self):
        self.assertIsNone(build_audio_postprocessor("Auto", "192 kbps", {"acodec": "opus"}))

    def test_unknown_format_means_no_conversion(self):
        self.assertIsNone(build_audio_postprocessor("Nonsense", "192 kbps"))

    def test_mp3_gets_codec_and_bitrate(self):
        pp = build_audio_postprocessor("MP3", "320 kbps", {"acodec": "opus"})
        self.assertEqual(pp, {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "320"})

    def test_auto_bitrate_passes_no_quality(self):
        pp = build_audio_postprocessor("MP3", "Auto", {"acodec": "opus"})
        self.assertNotIn("preferredquality", pp)

    def test_same_family_source_is_copied_not_reencoded(self):
        # Opus source -> Opus target: forcing a bitrate would re-encode lossy audio for nothing.
        pp = build_audio_postprocessor("Opus", "160 kbps", {"acodec": "opus", "ext": "webm"})
        self.assertEqual(pp["preferredcodec"], "opus")
        self.assertNotIn("preferredquality", pp)

    def test_m4a_and_aac_share_a_family(self):
        pp = build_audio_postprocessor("M4A", "128 kbps", {"acodec": "mp4a.40.2"})
        self.assertNotIn("preferredquality", pp)

    def test_different_family_applies_bitrate(self):
        pp = build_audio_postprocessor("AAC", "128 kbps", {"acodec": "opus"})
        self.assertEqual(pp["preferredquality"], "128")

    def test_unknown_source_applies_bitrate(self):
        pp = build_audio_postprocessor("Vorbis", "192 kbps", None)
        self.assertEqual(pp["preferredquality"], "192")

    def test_lossless_formats_never_get_a_bitrate(self):
        for fmt in ("FLAC", "WAV"):
            pp = build_audio_postprocessor(fmt, "320 kbps", {"acodec": "opus"})
            self.assertNotIn("preferredquality", pp)
            self.assertEqual(pp["preferredcodec"], fmt.lower())


class FormatBytesProgressTests(unittest.TestCase):
    def test_downloaded_over_total(self):
        self.assertEqual(format_bytes_progress(1024 * 1024, 2 * 1024 * 1024), "1.0 MB / 2.0 MB")

    def test_unknown_total_shows_just_downloaded(self):
        self.assertEqual(format_bytes_progress(1024 * 1024, None), "1.0 MB")

    def test_nothing_downloaded_yet_is_empty(self):
        self.assertEqual(format_bytes_progress(0, 1000), "")
        self.assertEqual(format_bytes_progress(None, None), "")


class ConstantsConsistencyTests(unittest.TestCase):
    """Catches the easy mistake of adding an option in one list and
    forgetting its companion entry in a related mapping."""

    def test_every_language_has_a_display_name(self):
        missing = [c for c in constants.COMMON_LANGUAGES if c not in constants.LANGUAGE_NAMES]
        self.assertEqual(missing, [])

    def test_language_list_has_no_duplicates(self):
        self.assertEqual(len(constants.COMMON_LANGUAGES), len(set(constants.COMMON_LANGUAGES)))

    def test_urdu_is_available(self):
        self.assertIn("ur", constants.COMMON_LANGUAGES)

    def test_every_convertible_audio_format_has_codec_and_family(self):
        for fmt in constants.AUDIO_FORMAT_OPTIONS:
            if fmt == "Auto":
                continue
            self.assertIn(fmt, constants.AUDIO_FORMAT_CODEC)
            self.assertIn(fmt, constants.AUDIO_FORMAT_FAMILY)

    def test_bitrate_formats_are_real_formats(self):
        self.assertTrue(constants.AUDIO_FORMATS_WITH_BITRATE <= set(constants.AUDIO_FORMAT_OPTIONS))

    def test_bitrate_list_starts_with_auto(self):
        self.assertEqual(constants.AUDIO_BITRATES[0], "Auto")


class VideoFormatSelectorFilterTests(unittest.TestCase):
    def test_best_with_no_filters(self):
        self.assertEqual(video_format_selector("Best"), "bestvideo+bestaudio/best")

    def test_height_only_unchanged_from_before(self):
        self.assertEqual(
            video_format_selector("1080p"),
            "bestvideo[height<=1080]+bestaudio/best[height<=1080]",
        )

    def test_fps_clause_added(self):
        sel = video_format_selector("1080p", fps=60)
        self.assertIn("[fps<=?60]", sel)
        self.assertIn("[height<=1080]", sel)

    def test_all_filters_combined(self):
        sel = video_format_selector("1080p", fps=60, vcodec_label="H.264", acodec_label="AAC")
        self.assertEqual(
            sel,
            "bestvideo[height<=1080][fps<=?60][vcodec^=avc1]+bestaudio[acodec^=mp4a]/best[height<=1080]",
        )

    def test_vcodec_clause_uses_prefix_match(self):
        sel = video_format_selector("Best", vcodec_label="H.264")
        self.assertIn("[vcodec^=avc1]", sel)

    def test_unrecognized_vcodec_label_ignored(self):
        self.assertEqual(video_format_selector("Best", vcodec_label="Nonsense"), "bestvideo+bestaudio/best")

    def test_acodec_clause_applies_to_bestaudio_side_only(self):
        sel = video_format_selector("Best", acodec_label="Opus")
        self.assertIn("bestaudio[acodec^=opus]", sel)
        self.assertNotIn("best[acodec", sel)  # not applied to the combined fallback

    def test_garbage_quality_falls_back_like_before(self):
        self.assertEqual(video_format_selector("garbage"), "bestvideo+bestaudio/best")


_SAMPLE_FORMATS = [
    {"format_id": "137", "vcodec": "avc1.640028", "acodec": "none", "height": 1080, "fps": 30,
     "tbr": 4800, "filesize": 420_000_000, "ext": "mp4"},
    {"format_id": "299", "vcodec": "avc1.64002A", "acodec": "none", "height": 1080, "fps": 60,
     "tbr": 6200, "filesize": 650_000_000, "ext": "mp4"},
    {"format_id": "248", "vcodec": "vp09.00.40.08", "acodec": "none", "height": 1080, "fps": 60,
     "tbr": 5100, "filesize": 510_000_000, "ext": "webm", "dynamic_range": "HDR10"},
    {"format_id": "18", "vcodec": "avc1.42001E", "acodec": "mp4a.40.2", "height": 360, "fps": 30,
     "tbr": 500, "filesize": 50_000_000, "ext": "mp4"},
    {"format_id": "140", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 128,
     "filesize": 120_000_000, "ext": "m4a"},
    {"format_id": "251", "vcodec": "none", "acodec": "opus", "abr": 160,
     "filesize": 105_000_000, "ext": "webm"},
    {"format_id": "sb0", "vcodec": "none", "acodec": "none"},
]


class AvailableValueHelperTests(unittest.TestCase):
    def test_fps_values_sorted_descending_and_deduped(self):
        self.assertEqual(available_fps_values(_SAMPLE_FORMATS), [60, 30])

    def test_vcodec_labels_in_fixed_order_not_discovery_order(self):
        # H.264 appears after VP9 in _SAMPLE_FORMATS but must still list first
        # (VCODEC_LABELS order), so the combo doesn't reorder every video.
        self.assertEqual(available_vcodec_labels(_SAMPLE_FORMATS), ["H.264", "VP9"])

    def test_acodec_labels_present(self):
        self.assertEqual(available_acodec_labels(_SAMPLE_FORMATS), ["AAC", "Opus"])

    def test_no_formats_gives_empty_lists(self):
        self.assertEqual(available_fps_values([]), [])
        self.assertEqual(available_vcodec_labels([]), [])
        self.assertEqual(available_acodec_labels([]), [])


class BuildFormatExplorerRowsTests(unittest.TestCase):
    def setUp(self):
        self.rows = build_format_explorer_rows(_SAMPLE_FORMATS)

    def test_storyboard_only_entries_excluded(self):
        self.assertTrue(all(r["format_id"] != "sb0" for r in self.rows))

    def test_row_count_matches_real_formats(self):
        self.assertEqual(len(self.rows), 6)

    def test_combined_format_correctly_typed(self):
        row = next(r for r in self.rows if r["format_id"] == "18")
        self.assertEqual(row["type"], "video_audio")
        self.assertFalse(row["needs_audio"])
        self.assertEqual(row["vcodec"], "H.264")
        self.assertEqual(row["acodec"], "AAC")

    def test_video_only_format_needs_audio(self):
        row = next(r for r in self.rows if r["format_id"] == "137")
        self.assertEqual(row["type"], "video")
        self.assertTrue(row["needs_audio"])
        self.assertEqual(row["acodec"], "—")

    def test_audio_only_format(self):
        row = next(r for r in self.rows if r["format_id"] == "140")
        self.assertEqual(row["type"], "audio")
        self.assertFalse(row["needs_audio"])
        self.assertEqual(row["resolution"], "—")
        self.assertEqual(row["vcodec"], "—")

    def test_hdr_flag_detected(self):
        row = next(r for r in self.rows if r["format_id"] == "248")
        self.assertTrue(row["hdr"])
        row2 = next(r for r in self.rows if r["format_id"] == "137")
        self.assertFalse(row2["hdr"])

    def test_sorted_best_first_within_video_type(self):
        video_rows = [r["format_id"] for r in self.rows if r["type"] == "video"]
        # Both 299 and 248 are 1080p/60fps; 137 is 1080p/30fps - lower fps sorts after.
        self.assertEqual(set(video_rows[:2]), {"299", "248"})
        self.assertEqual(video_rows[2], "137")

    def test_combined_rows_sort_before_video_only_rows(self):
        # type order is video_audio, video, audio - 18 (combined) is only
        # 360p, but must still list before the 1080p video-only rows.
        types_in_order = [r["type"] for r in self.rows]
        self.assertEqual(types_in_order[0], "video_audio")


class FormatSelectorForRowTests(unittest.TestCase):
    def test_video_only_row_appends_bestaudio(self):
        row = {"format_id": "137", "needs_audio": True}
        self.assertEqual(format_selector_for_row(row), "137+bestaudio/best")

    def test_combined_row_used_as_is(self):
        row = {"format_id": "18", "needs_audio": False}
        self.assertEqual(format_selector_for_row(row), "18")

    def test_audio_only_row_used_as_is(self):
        row = {"format_id": "140", "needs_audio": False}
        self.assertEqual(format_selector_for_row(row), "140")


class CodecConstantsConsistencyTests(unittest.TestCase):
    def test_every_vcodec_label_has_a_selector_prefix(self):
        for label in constants.VCODEC_LABELS:
            self.assertIn(label, constants.VCODEC_SELECTOR_PREFIX)

    def test_every_acodec_label_has_a_selector_prefix(self):
        for label in constants.ACODEC_LABELS:
            self.assertIn(label, constants.ACODEC_SELECTOR_PREFIX)

class ProxyOpenerTests(unittest.TestCase):
    """Every network fetch the app makes on the user's behalf must go
    through build_proxy_opener() so a configured proxy isn't silently
    bypassed. Patching build_proxy_opener and asserting the argument it
    was called with is enough to catch a future fetch site that forgets
    to pass the proxy through."""

    def test_empty_proxy_returns_an_opener(self):
        from utils import build_proxy_opener
        opener = build_proxy_opener("")
        self.assertIsNotNone(opener)  # plain build_opener()

    def test_nonempty_proxy_is_used(self):
        from utils import build_proxy_opener
        with patch("utils.urllib.request.build_opener") as build:
            build.return_value = object()
            build_proxy_opener("http://p.example:8080")
            args, _kwargs = build.call_args
            handler, = args
            self.assertIsInstance(handler, __import__("urllib.request", fromlist=["ProxyHandler"]).ProxyHandler)

    def test_preview_url_passes_proxy_to_expand_url_redirect(self):
        from utils import preview_url
        with patch("utils.expand_url_redirect", return_value="https://x.test/r") as expand:
            preview_url("https://short.test/a", proxy="http://p.example:8080")
        _, kwargs = expand.call_args
        self.assertEqual(kwargs.get("proxy"), "http://p.example:8080")

    def test_expand_url_redirect_rejects_non_http_scheme(self):
        from utils import expand_url_redirect
        # validate_url would return False for "file://..." anyway, but
        # the scheme check makes it explicit and future-proof.
        self.assertEqual(expand_url_redirect("file:///etc/passwd"), "file:///etc/passwd")

    def test_is_http_url_accepts_only_http_and_https(self):
        from utils import _is_http_url
        for url in ("https://a.test/x", "http://a.test/x"):
            self.assertTrue(_is_http_url(url), url)
        for url in ("file:///x", "ftp://a.test/x", "javascript:alert(1)",
                    "data:text/plain,hi", "", None, 42):
            self.assertFalse(_is_http_url(url), repr(url))

    def test_check_app_update_uses_proxy_opener(self):
        from utils import check_app_update
        with patch("utils.build_proxy_opener") as build, \
                patch("utils._is_trusted_release_host", return_value=True), \
                patch.object(build.return_value, "open", side_effect=RuntimeError("no net")):
            result = check_app_update("0.1", "Stable", proxy="http://p.example:8080")
        build.assert_called_once_with("http://p.example:8080")
        self.assertEqual(result["status"], "error")

class ParseSpeedTests(unittest.TestCase):
    """R4: the custom speed field used to do float(text) * 1024, so any
    value carrying a K/M/G suffix raised ValueError and the caller
    silently fell back to "no limit". parse_speed is the parser that
    replaced it."""

    def test_bare_number_is_kilobytes_per_second(self):
        # The field's documented default unit; matches the old
        # spinbox's behaviour so an existing user's saved "500"
        # keeps its meaning.
        self.assertEqual(parse_speed("500"), 500 * 1024)

    def test_single_letter_suffixes(self):
        self.assertEqual(parse_speed("500K"), 500 * 1024)
        self.assertEqual(parse_speed("1M"), 1024 ** 2)
        self.assertEqual(parse_speed("2G"), 2 * 1024 ** 3)

    def test_full_suffixes_are_equivalent(self):
        self.assertEqual(parse_speed("500KB"), parse_speed("500K"))
        self.assertEqual(parse_speed("1MB"), parse_speed("1M"))
        self.assertEqual(parse_speed("2GB"), parse_speed("2G"))

    def test_fractional_values(self):
        # The reported case: "1.5M" must not be rejected.
        self.assertEqual(parse_speed("1.5M"), int(1.5 * 1024 ** 2))
        self.assertEqual(parse_speed("0.5M"), int(0.5 * 1024 ** 2))

    def test_comma_as_decimal_separator(self):
        self.assertEqual(parse_speed("1,5M"), int(1.5 * 1024 ** 2))

    def test_case_insensitive_suffix(self):
        self.assertEqual(parse_speed("1m"), parse_speed("1M"))
        self.assertEqual(parse_speed("500k"), parse_speed("500K"))

    def test_whitespace_and_slash_suffix_tolerated(self):
        self.assertEqual(parse_speed(" 1.5 M "), parse_speed("1.5M"))
        self.assertEqual(parse_speed("1.5M/s"), parse_speed("1.5M"))
        self.assertEqual(parse_speed("1.5MB/sec"), parse_speed("1.5M"))

    def test_explicit_bytes(self):
        # "512B" is the escape hatch for sub-KB/s caps.
        self.assertEqual(parse_speed("512B"), 512)

    def test_blank_and_whitespace_return_none(self):
        self.assertIsNone(parse_speed(""))
        self.assertIsNone(parse_speed("   "))

    def test_garbage_returns_none(self):
        for text in ("banana", "1.5X", "fast", "1..5M", "--"):
            with self.subTest(text=text):
                self.assertIsNone(parse_speed(text))

    def test_zero_and_negative_return_none(self):
        self.assertIsNone(parse_speed("0"))
        self.assertIsNone(parse_speed("0K"))
        # The regex itself doesn't match a leading "-", so this goes
        # through the "no match" path rather than the value check.
        self.assertIsNone(parse_speed("-5M"))

    def test_non_string_returns_none(self):
        self.assertIsNone(parse_speed(None))
        self.assertIsNone(parse_speed(500))

class AppInstallDirTests(unittest.TestCase):
    """M6(a): get_app_install_dir() must return the executable's own
    directory in a frozen build, not _MEIPASS. A one-file PyInstaller
    build's _MEIPASS is a temp directory that gets wiped on exit, so
    writing an update there silently did nothing."""

    def test_frozen_one_file_build_returns_exe_dir(self):
        fake_exe = "/opt/myapp/bin/myapp"
        with patch("sys.frozen", True, create=True), \
             patch("sys._MEIPASS", "/tmp/_MEI12345", create=True), \
             patch("sys.executable", fake_exe):
            # get_app_install_dir runs sys.executable through
            # os.path.abspath + dirname, which normalizes the path
            # according to the current platform's rules. Computing the
            # expected value the same way keeps the test
            # platform-correct: on Linux it is "/opt/myapp/bin", on
            # Windows it is "C:\\opt\\myapp\\bin" (abspath prepends the
            # current drive letter to a drive-less absolute path).
            expected = os.path.dirname(os.path.abspath(fake_exe))
            self.assertEqual(utils.get_app_install_dir(), expected)

    def test_source_run_returns_project_dir(self):
        # Not frozen: sys.executable is a real Python interpreter and
        # the "install dir" is wherever this file lives.
        with patch("sys.frozen", False, create=True):
            result = utils.get_app_install_dir()
        self.assertEqual(
            result,
            str(Path(utils.__file__).resolve().parent),
        )

    def test_get_base_path_still_returns_meipass_when_present(self):
        """The two functions must diverge in a frozen one-file build:
        base_path is where bundled binaries were extracted, install
        dir is where the user's exe lives. If a future refactor
        collapses them into one, this test fails."""
        with patch("sys.frozen", True, create=True), \
             patch("sys._MEIPASS", "/tmp/_MEI45678", create=True), \
             patch("sys.executable", "/opt/myapp/myapp"):
            self.assertEqual(utils.get_base_path(), "/tmp/_MEI45678")
            expected = os.path.dirname(os.path.abspath("/opt/myapp/myapp"))
            self.assertEqual(utils.get_app_install_dir(), expected)


class PickReleaseAssetTests(unittest.TestCase):
    """M6(b): the update path used to pick the first `.zip` in the
    release's asset list. A repo publishing one bundle per platform
    could hand a Mac user the Windows installer if GitHub returned
    it first."""

    @staticmethod
    def _assets(*names):
        return [
            {"name": name, "browser_download_url": f"https://example.test/{name}"}
            for name in names
        ]

    def test_prefers_current_platform_asset(self):
        assets = self._assets(
            "myapp-1.2.3-windows-x64.zip",
            "myapp-1.2.3-macos-arm64.zip",
            "myapp-1.2.3-linux-x64.zip",
        )
        chosen = utils._pick_release_asset(assets, tag="darwin")
        self.assertEqual(chosen["name"], "myapp-1.2.3-macos-arm64.zip")

    def test_skips_other_platforms_entirely(self):
        """Even if no asset matches our platform, we must not fall
        back to a different platform's build."""
        assets = self._assets(
            "myapp-1.2.3-windows-x64.zip",
            "myapp-1.2.3-linux-x64.zip",
        )
        chosen = utils._pick_release_asset(assets, tag="darwin")
        self.assertIsNone(chosen)

    def test_falls_back_to_generic_when_no_platform_match(self):
        assets = self._assets(
            "myapp-1.2.3-windows-x64.zip",
            "myapp-1.2.3.zip",
        )
        chosen = utils._pick_release_asset(assets, tag="darwin")
        self.assertEqual(chosen["name"], "myapp-1.2.3.zip")

    def test_returns_none_when_no_zips(self):
        assets = [
            {"name": "myapp-1.2.3.tar.gz", "browser_download_url": "..."},
        ]
        self.assertIsNone(utils._pick_release_asset(assets, tag="darwin"))

    def test_ignores_non_dict_entries(self):
        assets = [
            "not a dict",
            None,
            {"name": "myapp-1.2.3-macos.zip", "browser_download_url": "..."},
        ]
        chosen = utils._pick_release_asset(assets, tag="darwin")
        self.assertEqual(chosen["name"], "myapp-1.2.3-macos.zip")

    def test_case_insensitive_match(self):
        assets = self._assets("MyApp-1.2.3-WINDOWS-X64.ZIP")
        chosen = utils._pick_release_asset(assets, tag="windows")
        self.assertEqual(chosen["name"], "MyApp-1.2.3-WINDOWS-X64.ZIP")


class FetchChecksumErrorTests(unittest.TestCase):
    """M6(d): _fetch_checksum used to return None for every failure,
    so a transient network error on the sidecar fetch silently
    downgraded a verified update to an unverified one. Now only 404
    (sidecar not published) and malformed content return None;
    everything else raises."""

    def test_404_returns_none(self):
        import urllib.error
        with patch("utils.build_proxy_opener") as opener_factory:
            opener_factory.return_value.open.side_effect = urllib.error.HTTPError(
                url="https://x.test/", code=404, msg="Not Found",
                hdrs=None, fp=None,
            )
            self.assertIsNone(utils._fetch_checksum("https://x.test/a.sha256", "a.zip"))

    def test_500_raises(self):
        import urllib.error
        with patch("utils.build_proxy_opener") as opener_factory:
            opener_factory.return_value.open.side_effect = urllib.error.HTTPError(
                url="https://x.test/", code=500, msg="Server Error",
                hdrs=None, fp=None,
            )
            with self.assertRaises(urllib.error.HTTPError):
                utils._fetch_checksum("https://x.test/a.sha256", "a.zip")

    def test_network_error_raises(self):
        import urllib.error
        with patch("utils.build_proxy_opener") as opener_factory:
            opener_factory.return_value.open.side_effect = urllib.error.URLError("no net")
            with self.assertRaises(urllib.error.URLError):
                utils._fetch_checksum("https://x.test/a.sha256", "a.zip")

    def test_valid_digest_returned_lowercase(self):
        class FakeResp:
            def read(self, n):
                return b"ABCDEF" + b"0" * 58 + b"  myapp.zip\n"
            def __enter__(self): return self
            def __exit__(self, *a): return False
        with patch("utils.build_proxy_opener") as opener_factory:
            opener_factory.return_value.open.return_value = FakeResp()
            result = utils._fetch_checksum("https://x.test/a.sha256", "a.zip")
        self.assertEqual(result, "abcdef" + "0" * 58)

    def test_malformed_body_returns_none(self):
        class FakeResp:
            def read(self, n):
                return b"not-a-hex-digest\n"
            def __enter__(self): return self
            def __exit__(self, *a): return False
        with patch("utils.build_proxy_opener") as opener_factory:
            opener_factory.return_value.open.return_value = FakeResp()
            self.assertIsNone(utils._fetch_checksum("https://x.test/a.sha256", "a.zip"))

class OpenFileSafetyTests(unittest.TestCase):
    """M15: open_file must refuse to hand a .bat / .exe / .ps1 etc. to
    the OS's default handler. open_folder must not execute files at all."""

    def _touch(self, directory: Path, name: str) -> Path:
        path = directory / name
        path.write_bytes(b"stub")
        return path

    def test_open_file_refuses_dangerous_extensions(self):
        import utils
        with tempfile.TemporaryDirectory() as tmp:
            for name in (".bat", ".cmd", ".exe", ".ps1", ".vbs", ".js",
                         ".jse", ".wsf", ".lnk", ".msi", ".scr", ".hta",
                         ".jar", ".reg", ".com"):
                with self.subTest(ext=name):
                    path = self._touch(Path(tmp), f"danger{name}")
                    # Dangerous extensions must route to reveal_file
                    # (which only opens the containing folder) and
                    # must NOT reach the OS's default handler.
                    with patch("utils._open_with_default_handler") as bad_open, \
                            patch("utils.reveal_file") as reveal:
                        utils.open_file(str(path))
                    bad_open.assert_not_called()
                    reveal.assert_called_once_with(str(path))

    def test_open_file_allows_safe_extensions(self):
        import utils
        with tempfile.TemporaryDirectory() as tmp:
            for name in (".mp4", ".mkv", ".mp3", ".flac", ".jpg",
                         ".png", ".srt", ".pdf", ".txt", ".json"):
                with self.subTest(ext=name):
                    path = self._touch(Path(tmp), f"safe{name}")
                    with patch("utils._open_with_default_handler") as good_open, \
                            patch("utils.reveal_file") as reveal:
                        utils.open_file(str(path))
                    good_open.assert_called_once_with(str(path))
                    reveal.assert_not_called()

    def test_open_folder_never_executes_a_file(self):
        """open_folder on a file path delegates to reveal_file, never
        to the OS's default handler."""
        import utils
        with tempfile.TemporaryDirectory() as tmp:
            path = self._touch(Path(tmp), "danger.bat")
            with patch("utils._open_with_default_handler") as bad_open, \
                    patch("utils.reveal_file") as reveal:
                utils.open_folder(str(path))
            bad_open.assert_not_called()
            reveal.assert_called_once_with(str(path))

    def test_open_folder_on_a_directory_uses_os_handler(self):
        """The directory branch must still open the folder - otherwise
        the fix would break the normal case."""
        import utils
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with patch("utils._open_with_default_handler") as bad_open:
                # On Windows and macOS, open_folder calls subprocess;
                # on Linux xdg-open. All three go through subprocess.run
                # (which the test doesn't patch), so patch subprocess.run
                # to observe the call.
                with patch("utils.subprocess.run") as run, \
                        patch("utils.os.startfile", create=True) as startfile:
                    utils.open_folder(str(folder))
            # Exactly one of the two platform-specific handlers was
            # called; neither is _open_with_default_handler.
            bad_open.assert_not_called()
            self.assertTrue(
                run.called or startfile.called,
                "open_folder on a directory called neither subprocess.run "
                "nor os.startfile",
            )

class OpenFileSafetyTests(unittest.TestCase):
    """M15: open_file must refuse to hand a .bat / .exe / .ps1 etc. to
    the OS's default handler. open_folder must not execute files at all."""

    def _touch(self, directory: Path, name: str) -> Path:
        path = directory / name
        path.write_bytes(b"stub")
        return path

    def test_open_file_refuses_dangerous_extensions(self):
        import utils
        with tempfile.TemporaryDirectory() as tmp:
            for name in (".bat", ".cmd", ".exe", ".ps1", ".vbs", ".js",
                         ".lnk", ".msi", ".scr", ".hta", ".jar", ".reg"):
                with self.subTest(ext=name):
                    path = self._touch(Path(tmp), f"danger{name}")
                    # open_file must route dangerous extensions to
                    # reveal_file (which never executes). Patch
                    # _open_with_default_handler to fail if called; if
                    # the code path bypassed the allow-list, this would
                    # raise and fail the test.
                    with patch("utils._open_with_default_handler") as bad_open, \
                            patch("utils.reveal_file") as reveal:
                        utils.open_file(str(path))
                    bad_open.assert_not_called()
                    reveal.assert_called_once_with(str(path))

    def test_open_file_allows_safe_extensions(self):
        import utils
        with tempfile.TemporaryDirectory() as tmp:
            for name in (".mp4", ".mp3", ".jpg", ".srt", ".pdf", ".txt"):
                with self.subTest(ext=name):
                    path = self._touch(Path(tmp), f"safe{name}")
                    with patch("utils._open_with_default_handler") as good_open, \
                            patch("utils.reveal_file") as reveal:
                        utils.open_file(str(path))
                    good_open.assert_called_once_with(str(path))
                    reveal.assert_not_called()

    def test_open_folder_never_executes_a_file(self):
        """open_folder on a file path delegates to reveal_file, never
        to the OS's default handler."""
        import utils
        with tempfile.TemporaryDirectory() as tmp:
            path = self._touch(Path(tmp), "danger.bat")
            with patch("utils._open_with_default_handler") as bad_open, \
                    patch("utils.reveal_file") as reveal:
                utils.open_folder(str(path))
            bad_open.assert_not_called()
            reveal.assert_called_once_with(str(path))

class SubtitleNoneTests(unittest.TestCase):
    def test_check_link_status_survives_none_subtitles(self):
        import utils
        fake = {
            "_type": "video", "id": "v1", "title": "x",
            "formats": [], "subtitles": None, "automatic_captions": None,
        }
        class FakeYDL:
            def __init__(self, _o): pass
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def extract_info(self, *_a, **_k): return fake
        with patch.object(utils.yt_dlp, "YoutubeDL", FakeYDL):
            result = utils.check_link_status("https://example.test/v")
        self.assertTrue(result["valid"])
        self.assertEqual(result["subtitle_langs"], [])

class BracketedIPv6Tests(unittest.TestCase):
    def test_accepts_bracketed_ipv6(self):
        ok, url = validate_url("http://[::1]/x")
        self.assertTrue(ok, url)

    def test_accepts_bracketed_ipv6_with_port(self):
        ok, url = validate_url("http://[::1]:8080/x")
        self.assertTrue(ok, url)

    def test_accepts_ipv6_with_zone_suffix(self):
        ok, _ = validate_url("http://[fe80::1%eth0]/x")
        self.assertTrue(ok)

    def test_rejects_malformed_ipv6(self):
        for bad in (
            "http://[::::]/x",       # nonsense
            "http://[::1/x",         # missing ]
            "http://[::1]junk/x",    # trailing garbage
            "http://[::1]x:8080/x",  # trailing garbage before port
        ):
            with self.subTest(url=bad):
                self.assertFalse(validate_url(bad)[0], bad)

    def test_ipv4_still_works(self):
        self.assertTrue(validate_url("http://127.0.0.1:8080/x")[0])

class PreviewSSRFGuardTests(unittest.TestCase):
    """L23: user-supplied URLs must not reach private hosts during URL
    preview (this is the only place where user input is fetched)."""

    def _check(self, url):
        from utils import _is_public_http_url
        return _is_public_http_url(url)

    def test_rejects_loopback(self):
        for url in (
            "http://127.0.0.1/x", "http://[::1]/x",
            "http://localhost/x",
        ):
            with self.subTest(url=url):
                safe, _ = self._check(url)
                self.assertFalse(safe, url)

    def test_rejects_private_ranges(self):
        for url in (
            "http://192.168.1.1/x", "http://10.0.0.1/x",
            "http://172.16.0.1/x", "http://169.254.169.254/latest/meta-data/",
        ):
            with self.subTest(url=url):
                self.assertFalse(self._check(url)[0], url)

    def test_allows_public_ip(self):
        # 8.8.8.8 is a public literal IP; no DNS needed to check it.
        self.assertTrue(self._check("http://8.8.8.8/x")[0])

    def test_expand_url_redirect_does_not_fetch_private_host(self):
        import utils
        with patch("utils._build_preview_opener") as build:
            result = utils.expand_url_redirect("http://127.0.0.1/x")
        build.assert_not_called()
        self.assertEqual(result, "http://127.0.0.1/x")

    def test_redirect_to_private_host_is_refused(self):
        """The first hop is public; the redirect target is not. The
        redirect handler must raise before the fetch reaches the
        target."""
        import urllib.error
        import utils
        handler = utils._build_preview_opener().handlers[0]
        handler_cls = type(handler)
        # Drive redirect_request directly — that's where the guard lives.
        req = urllib.request.Request("https://public.test/a")
        with self.assertRaises(urllib.error.HTTPError):
            handler_cls().redirect_request(
                req, None, 302, "Found", {}, "http://169.254.169.254/latest/",
            )

class ExtractionPatternsL27Tests(unittest.TestCase):
    def test_extraction_patterns_no_longer_claim_http_statuses(self):
        import constants
        patterns = constants.ERROR_CATEGORIES["extraction"]["patterns"]
        self.assertNotIn("403", patterns)
        self.assertNotIn("429", patterns)

    def test_403_still_categorizes_as_http(self):
        """The behaviour the removed patterns implied is actually
        provided by the http rule; verify it still holds."""
        self.assertEqual(categorize_error("HTTP Error 403: Forbidden")["category"], "http")

    def test_429_still_categorizes_as_http(self):
        self.assertEqual(categorize_error("HTTP Error 429: Too Many Requests")["category"], "http")

class SupportedSitesTests(unittest.TestCase):
    """Covers the new extractor enumeration used by the
    SupportedSitesDialog and by the site-support hint on the download
    page."""

    def test_list_returns_working_extractors_with_required_fields(self):
        from utils import list_yt_dlp_extractors
        rows = list_yt_dlp_extractors(force_refresh=True)
        self.assertIsInstance(rows, list)
        self.assertGreater(len(rows), 50, "expected hundreds of extractors")
        for row in rows[:20]:
            self.assertIsInstance(row["name"], str)
            self.assertIsInstance(row["url_pattern"], str)
            self.assertIn("hostname", row)

    def test_list_is_sorted_by_name(self):
        from utils import list_yt_dlp_extractors
        rows = list_yt_dlp_extractors(force_refresh=True)
        names = [r["name"].lower() for r in rows]
        self.assertEqual(names, sorted(names))

    def test_extractors_for_known_host(self):
        from utils import list_yt_dlp_extractors, extractors_for_host
        rows = list_yt_dlp_extractors(force_refresh=True)
        matches = extractors_for_host("youtube.com", rows)
        self.assertTrue(
            any("Youtube" in m["name"] or "YouTube" in m["name"]
                for m in matches),
            f"no Youtube extractor matched; got {[m['name'] for m in matches]}",
        )

    def test_extractors_for_unknown_host_returns_empty(self):
        from utils import list_yt_dlp_extractors, extractors_for_host
        rows = list_yt_dlp_extractors(force_refresh=True)
        self.assertEqual(
            extractors_for_host("definitely-not-a-real-site.example", rows),
            [],
        )

    def test_www_prefix_is_stripped(self):
        from utils import list_yt_dlp_extractors, extractors_for_host
        rows = list_yt_dlp_extractors(force_refresh=True)
        bare = extractors_for_host("vimeo.com", rows)
        prefixed = extractors_for_host("www.vimeo.com", rows)
        self.assertEqual({m["name"] for m in bare}, {m["name"] for m in prefixed})

    def test_cache_is_reused(self):
        from utils import list_yt_dlp_extractors
        first = list_yt_dlp_extractors(force_refresh=True)
        second = list_yt_dlp_extractors()
        self.assertIs(first, second)


class SiteSupportHintTests(unittest.TestCase):
    def test_unsupported_hint_mentions_hostname_and_action(self):
        from utils import site_support_hint
        hint = site_support_hint(
            "https://not-a-real-site.example/v/123",
            "ERROR: Unsupported URL: https://not-a-real-site.example/v/123",
        )
        self.assertIn("not-a-real-site.example", hint)
        self.assertIn("Supported Sites", hint)

    def test_login_hint_mentions_cookies(self):
        from utils import site_support_hint
        hint = site_support_hint(
            "https://youtube.com/watch?v=x",
            "ERROR: Sign in to confirm you're not a bot",
        )
        self.assertIn("cookies", hint.lower())

    def test_region_hint_mentions_vpn_or_proxy(self):
        from utils import site_support_hint
        hint = site_support_hint(
            "https://example.test/v",
            "This video is not available in your country",
        )
        self.assertTrue("vpn" in hint.lower() or "proxy" in hint.lower())

    def test_unrelated_error_gets_no_hint(self):
        from utils import site_support_hint
        self.assertEqual(
            site_support_hint("https://x.test/v", "HTTP Error 503"),
            "",
        )

    def test_empty_error_returns_empty(self):
        from utils import site_support_hint
        self.assertEqual(site_support_hint("https://x.test/v", ""), "")

if __name__ == "__main__":
    unittest.main()