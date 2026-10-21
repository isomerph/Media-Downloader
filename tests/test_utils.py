"""
Unit tests for the Qt-free logic in utils.py - URL validation/normalization,
filename sanitizing, version parsing, quality picking, and size estimation.
Run with: python -m unittest discover -s tests
"""
import tempfile
import time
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
    run_diagnostic_checks, parse_speed,
    # Newer helpers
    parse_clip_time, validate_clip, resolve_entry_url, resolve_outtmpl_for_entry,
    resolve_download_folder, resolve_playlist_folder, cookie_profile_expiry_info,
    format_bitrate, format_upload_date, format_duration, format_speed, format_eta,
    format_count, build_technical_format_rows, available_video_bitrate_values,
    write_netscape_cookiefile,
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
        # expand_url_redirect now routes through _build_preview_opener
        # (the SSRF-guarded variant added in L23), NOT build_proxy_opener.
        # Patching build_proxy_opener no longer has any effect on this
        # path, so the test used to fall through to a real network call,
        # fail DNS for "short.example", and hit the "return normalized"
        # fallback.
        #
        # _is_public_http_url is patched too so the test doesn't depend
        # on whether this machine can resolve short.example - the point
        # of this test is the redirect expansion, not the SSRF guard
        # (which test_redirect_to_private_host_is_refused covers).
        response = MagicMock()
        response.__enter__.return_value.geturl.return_value = "https://media.example/video"
        with patch("utils._build_preview_opener") as opener_factory, \
                patch("utils._is_public_http_url", return_value=(True, "")):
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

    def test_rejects_windows_reserved_device_names(self):
        # M18: CON, PRN, AUX, NUL, COM1..9, LPT1..9
        self.assertEqual(sanitize_filename("CON"), "_CON")
        self.assertEqual(sanitize_filename("con.mp4"), "_con.mp4")
        self.assertEqual(sanitize_filename("NUL.txt"), "_NUL.txt")


class ParseVersionTests(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(parse_version("1.2.3")[:3], (1, 2, 3))

    def test_strips_leading_v(self):
        self.assertEqual(parse_version("v2.0.0"), parse_version("2.0.0"))

    def test_prerelease_sorts_below_final(self):
        self.assertLess(parse_version("1.2.3-alpha1"), parse_version("1.2.3-beta1"))
        self.assertLess(parse_version("1.2.3-beta1"), parse_version("1.2.3-beta2"))
        self.assertLess(parse_version("1.2.3-beta1"), parse_version("1.2.3-rc1"))
        self.assertLess(parse_version("1.2.3-rc1"), parse_version("1.2.3"))

    def test_ordering(self):
        self.assertLess(parse_version("1.9.0"), parse_version("1.10.0"))

    def test_empty_string_sorts_below_any_real_version(self):
        self.assertLess(parse_version(""), parse_version("0.0.1"))


class PickQualityForTargetTests(unittest.TestCase):
    def setUp(self):
        self.values = ["Best", "1080p", "720p", "480p", "360p"]

    def test_target_best_returns_best(self):
        self.assertEqual(pick_quality_for_target(self.values, "Best"), "Best")

    def test_exact_match(self):
        self.assertEqual(pick_quality_for_target(self.values, "720p"), "720p")

    def test_falls_back_to_highest_available_at_or_below_target(self):
        self.assertEqual(pick_quality_for_target(self.values, "1440p"), "1080p")

    def test_target_above_all_available_returns_highest_available(self):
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
                self.assertEqual(info["category"], "fragment")
                self.assertTrue(info["retryable"])

    def test_fragment_rule_does_not_swallow_other_categories(self):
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

    def test_permanent_http_errors_are_non_retryable(self):
        for code in ("400", "401", "403", "404", "405", "410", "451"):
            with self.subTest(code=code):
                info = categorize_error(f"HTTP Error {code}: ...")
                self.assertFalse(
                    info["retryable"],
                    f"HTTP {code} should be non-retryable",
                )

    def test_transient_http_errors_are_retryable(self):
        for code in ("408", "429", "500", "502", "503", "504"):
            with self.subTest(code=code):
                info = categorize_error(f"HTTP Error {code}: ...")
                self.assertTrue(info["retryable"], f"HTTP {code} should be retryable")

    def test_dns_failure_is_network_and_retryable(self):
        info = categorize_error("Temporary failure in name resolution")
        self.assertEqual(info["category"], "network")
        self.assertTrue(info["retryable"])

    def test_unmatched_falls_back_to_unknown(self):
        info = categorize_error("some completely novel error text")
        self.assertEqual(info["category"], "unknown")
        self.assertFalse(info["retryable"])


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

    def test_retry_policy_keys_match_retry_policy_dict(self):
        """Every key in RETRY_POLICY_KEYS must appear in the default
        retry_policy dict that OptionsPanel.retry_policy() produces."""
        from queue_manager import QueueManager
        manager = QueueManager()
        self.assertTrue(
            constants.RETRY_POLICY_KEYS <= set(manager.retry_policy),
            "RETRY_POLICY_KEYS references keys not present in the "
            "default retry policy dict",
        )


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
        self.assertNotIn("best[acodec", sel)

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
        self.assertEqual(set(video_rows[:2]), {"299", "248"})
        self.assertEqual(video_rows[2], "137")

    def test_combined_rows_sort_before_video_only_rows(self):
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
    def test_empty_proxy_returns_an_opener(self):
        from utils import build_proxy_opener
        opener = build_proxy_opener("")
        self.assertIsNotNone(opener)

    def test_nonempty_proxy_is_used(self):
        from utils import build_proxy_opener
        with patch("utils.urllib.request.build_opener") as build:
            build.return_value = object()
            build_proxy_opener("http://p.example:8080")
            args, _kwargs = build.call_args
            handler, = args
            self.assertIsInstance(
                handler,
                __import__("urllib.request", fromlist=["ProxyHandler"]).ProxyHandler,
            )

    def test_preview_url_passes_proxy_to_expand_url_redirect(self):
        from utils import preview_url
        with patch("utils.expand_url_redirect", return_value="https://x.test/r") as expand:
            preview_url("https://short.test/a", proxy="http://p.example:8080")
        _, kwargs = expand.call_args
        self.assertEqual(kwargs.get("proxy"), "http://p.example:8080")

    def test_expand_url_redirect_rejects_non_http_scheme(self):
        from utils import expand_url_redirect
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
    def test_bare_number_is_kilobytes_per_second(self):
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
        self.assertIsNone(parse_speed("-5M"))

    def test_non_string_returns_none(self):
        self.assertIsNone(parse_speed(None))
        self.assertIsNone(parse_speed(500))


class AppInstallDirTests(unittest.TestCase):
    def test_frozen_one_file_build_returns_exe_dir(self):
        fake_exe = "/opt/myapp/bin/myapp"
        with patch("sys.frozen", True, create=True), \
             patch("sys._MEIPASS", "/tmp/_MEI12345", create=True), \
             patch("sys.executable", fake_exe):
            expected = os.path.dirname(os.path.abspath(fake_exe))
            self.assertEqual(utils.get_app_install_dir(), expected)

    def test_source_run_returns_project_dir(self):
        with patch("sys.frozen", False, create=True):
            result = utils.get_app_install_dir()
        self.assertEqual(result, str(Path(utils.__file__).resolve().parent))

    def test_get_base_path_still_returns_meipass_when_present(self):
        with patch("sys.frozen", True, create=True), \
             patch("sys._MEIPASS", "/tmp/_MEI45678", create=True), \
             patch("sys.executable", "/opt/myapp/myapp"):
            self.assertEqual(utils.get_base_path(), "/tmp/_MEI45678")
            expected = os.path.dirname(os.path.abspath("/opt/myapp/myapp"))
            self.assertEqual(utils.get_app_install_dir(), expected)


class PickReleaseAssetTests(unittest.TestCase):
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
        assets = [{"name": "myapp-1.2.3.tar.gz", "browser_download_url": "..."}]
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
    def test_404_returns_none(self):
        import urllib.error
        with patch("utils.build_proxy_opener") as opener_factory:
            opener_factory.return_value.open.side_effect = urllib.error.HTTPError(
                url="https://x.test/", code=404, msg="Not Found", hdrs=None, fp=None,
            )
            self.assertIsNone(utils._fetch_checksum("https://x.test/a.sha256", "a.zip"))

    def test_500_raises(self):
        import urllib.error
        with patch("utils.build_proxy_opener") as opener_factory:
            opener_factory.return_value.open.side_effect = urllib.error.HTTPError(
                url="https://x.test/", code=500, msg="Server Error", hdrs=None, fp=None,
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
            def read(self, n): return b"not-a-hex-digest\n"
            def __enter__(self): return self
            def __exit__(self, *a): return False
        with patch("utils.build_proxy_opener") as opener_factory:
            opener_factory.return_value.open.return_value = FakeResp()
            self.assertIsNone(utils._fetch_checksum("https://x.test/a.sha256", "a.zip"))


class OpenFileSafetyTests(unittest.TestCase):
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
            "http://[::::]/x",
            "http://[::1/x",
            "http://[::1]junk/x",
            "http://[::1]x:8080/x",
        ):
            with self.subTest(url=bad):
                self.assertFalse(validate_url(bad)[0], bad)

    def test_ipv4_still_works(self):
        self.assertTrue(validate_url("http://127.0.0.1:8080/x")[0])


class PreviewSSRFGuardTests(unittest.TestCase):
    def _check(self, url):
        from utils import _is_public_http_url
        return _is_public_http_url(url)

    def test_rejects_loopback(self):
        for url in ("http://127.0.0.1/x", "http://[::1]/x", "http://localhost/x"):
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
        self.assertTrue(self._check("http://8.8.8.8/x")[0])

    def test_expand_url_redirect_does_not_fetch_private_host(self):
        import utils
        with patch("utils._build_preview_opener") as build:
            result = utils.expand_url_redirect("http://127.0.0.1/x")
        build.assert_not_called()
        self.assertEqual(result, "http://127.0.0.1/x")

    def test_redirect_to_private_host_is_refused(self):
        # build_opener() returns an OpenerDirector whose .handlers list
        # mixes our _SafeRedirectHandler with a dozen default handlers
        # (UnknownHandler, HTTPHandler, HTTPErrorProcessor, ...) sorted
        # by handler_order. handlers[0] is almost never the redirect
        # handler - on this machine it happened to be UnknownHandler,
        # which has no redirect_request method, hence the AttributeError.
        #
        # Find the redirect handler by type instead.
        import urllib.error
        import urllib.request
        import utils
        opener = utils._build_preview_opener()
        handler = next(
            h for h in opener.handlers
            if isinstance(h, urllib.request.HTTPRedirectHandler)
        )
        req = urllib.request.Request("https://public.test/a")
        with self.assertRaises(urllib.error.HTTPError):
            handler.redirect_request(
                req, None, 302, "Found", {}, "http://169.254.169.254/latest/",
            )


class SupportedSitesTests(unittest.TestCase):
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
            any("Youtube" in m["name"] or "YouTube" in m["name"] for m in matches),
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
        self.assertEqual(site_support_hint("https://x.test/v", "HTTP Error 503"), "")

    def test_empty_error_returns_empty(self):
        from utils import site_support_hint
        self.assertEqual(site_support_hint("https://x.test/v", ""), "")


# ===========================================================================
# New tests for recently-added utility functions
# ===========================================================================

class ParseClipTimeTests(unittest.TestCase):
    """Regression M14: parse_clip_time must reject malformed input that
    the old parser silently coerced into a full-video download."""

    def test_plain_seconds(self):
        self.assertEqual(parse_clip_time("30"), 30.0)

    def test_decimal_seconds(self):
        self.assertEqual(parse_clip_time("30.5"), 30.5)

    def test_mm_ss(self):
        self.assertEqual(parse_clip_time("1:30"), 90.0)

    def test_hh_mm_ss(self):
        self.assertEqual(parse_clip_time("1:30:15"), 5415.0)

    def test_minutes_above_59_allowed_in_mm_ss(self):
        # "90:00" is a valid (if unusual) mm:ss - 90 minutes.
        self.assertEqual(parse_clip_time("90:00"), 90 * 60.0)

    def test_rejects_seconds_at_60_in_mm_ss(self):
        self.assertIsNone(parse_clip_time("1:60"))

    def test_rejects_minutes_at_60_in_hh_mm_ss(self):
        self.assertIsNone(parse_clip_time("1:60:00"))

    def test_rejects_seconds_at_60_in_hh_mm_ss(self):
        self.assertIsNone(parse_clip_time("1:00:60"))

    def test_rejects_scientific_notation(self):
        # The old implementation called float() directly, so "1e3" became
        # 1000.0 seconds. Not a real time format.
        self.assertIsNone(parse_clip_time("1e3"))

    def test_rejects_four_or_more_colon_parts(self):
        self.assertIsNone(parse_clip_time("1:2:3:4"))

    def test_empty_returns_none(self):
        self.assertIsNone(parse_clip_time(""))
        self.assertIsNone(parse_clip_time("   "))
        self.assertIsNone(parse_clip_time(None))

    def test_negative_rejected(self):
        self.assertIsNone(parse_clip_time("-5"))


class ValidateClipTests(unittest.TestCase):
    def test_both_blank_ok(self):
        ok, _ = validate_clip("", "")
        self.assertTrue(ok)

    def test_valid_range(self):
        ok, _ = validate_clip("10", "20")
        self.assertTrue(ok)

    def test_rejects_end_before_start(self):
        ok, err = validate_clip("20", "10")
        self.assertFalse(ok)
        self.assertIn("after", err.lower())

    def test_rejects_invalid_start(self):
        ok, err = validate_clip("bad", "20")
        self.assertFalse(ok)
        self.assertIn("start", err.lower())

    def test_rejects_invalid_end(self):
        ok, err = validate_clip("10", "bad")
        self.assertFalse(ok)
        self.assertIn("end", err.lower())

    def test_blank_start_defaults_to_zero(self):
        ok, _ = validate_clip("", "30")
        self.assertTrue(ok)

    def test_blank_end_means_end_of_video(self):
        ok, _ = validate_clip("30", "")
        self.assertTrue(ok)


class ResolveEntryUrlTests(unittest.TestCase):
    def test_prefers_webpage_url(self):
        self.assertEqual(
            resolve_entry_url({"webpage_url": "https://a.test/v"}),
            "https://a.test/v",
        )

    def test_falls_back_to_url(self):
        self.assertEqual(
            resolve_entry_url({"url": "https://a.test/v"}),
            "https://a.test/v",
        )

    def test_falls_back_to_original_url(self):
        self.assertEqual(
            resolve_entry_url({"original_url": "https://a.test/v"}),
            "https://a.test/v",
        )

    def test_ignores_non_http_urls(self):
        self.assertIsNone(resolve_entry_url({"webpage_url": "notaurl"}))
        self.assertIsNone(resolve_entry_url({"webpage_url": "ftp://a.test/v"}))

    def test_uses_ie_key_template(self):
        self.assertEqual(
            resolve_entry_url({"id": "abc", "ie_key": "Youtube"}),
            "https://www.youtube.com/watch?v=abc",
        )

    def test_vimeo_template(self):
        self.assertEqual(
            resolve_entry_url({"id": "123", "ie_key": "Vimeo"}),
            "https://vimeo.com/123",
        )

    def test_no_url_or_known_ie_key_returns_none(self):
        self.assertIsNone(resolve_entry_url({"id": "abc"}))
        self.assertIsNone(resolve_entry_url({}))
        self.assertIsNone(resolve_entry_url({"ie_key": "Unknown"}))


class ResolveOuttmplForEntryTests(unittest.TestCase):
    def test_substitutes_padded_index(self):
        result = resolve_outtmpl_for_entry(
            "%(playlist_index)03d - %(title)s.%(ext)s", 5,
        )
        self.assertEqual(result, "005 - %(title)s.%(ext)s")

    def test_unpadded_index(self):
        result = resolve_outtmpl_for_entry(
            "%(playlist_index)d - %(title)s.%(ext)s", 42,
        )
        self.assertEqual(result, "42 - %(title)s.%(ext)s")

    def test_two_digit_padding(self):
        result = resolve_outtmpl_for_entry(
            "%(playlist_index)02d - %(title)s.%(ext)s", 7,
        )
        self.assertEqual(result, "07 - %(title)s.%(ext)s")

    def test_no_placeholder_unchanged(self):
        result = resolve_outtmpl_for_entry("%(title)s.%(ext)s", 5)
        self.assertEqual(result, "%(title)s.%(ext)s")


class ResolveFolderTests(unittest.TestCase):
    def test_flat(self):
        result = resolve_download_folder(
            Path("/downloads"), "Flat (all in one folder)", "YouTube", "video",
        )
        self.assertEqual(result, Path("/downloads"))

    def test_by_type_video(self):
        result = resolve_download_folder(
            Path("/downloads"), "By type (Videos/Audio)", "YouTube", "video",
        )
        self.assertEqual(result, Path("/downloads/Videos"))

    def test_by_type_audio(self):
        result = resolve_download_folder(
            Path("/downloads"), "By type (Videos/Audio)", "YouTube", "audio",
        )
        self.assertEqual(result, Path("/downloads/Audio"))

    def test_by_website(self):
        result = resolve_download_folder(
            Path("/downloads"), "By website", "YouTube", "video",
        )
        self.assertEqual(result, Path("/downloads/YouTube"))

    def test_subdirectory_extractor(self):
        result = resolve_download_folder(
            Path("/downloads"), "Flat (all in one folder)", "YouTube", "video",
            subdirectory_extractor=True,
        )
        self.assertEqual(result, Path("/downloads/YouTube"))

    def test_subdirectory_extractor_overrides_by_website(self):
        """By website + subdirectory_extractor should not double-nest the
        website folder. The current implementation nests under the
        extractor and then still appends the type subfolder, not the
        website folder."""
        result = resolve_download_folder(
            Path("/downloads"), "By website", "YouTube", "video",
            subdirectory_extractor=True,
        )
        # Only one "YouTube" - no "/YouTube/YouTube".
        self.assertEqual(str(result).count("YouTube"), 1)

    def test_playlist_default(self):
        result = resolve_playlist_folder(
            Path("/downloads"), "My Playlist", "YouTube",
        )
        self.assertEqual(result, Path("/downloads/My Playlist"))

    def test_playlist_extractor_and_title(self):
        result = resolve_playlist_folder(
            Path("/downloads"), "My Playlist", "YouTube",
            subdirectory_extractor=True, subdirectory_playlist_title=True,
        )
        self.assertEqual(result, Path("/downloads/YouTube/My Playlist"))

    def test_playlist_extractor_only(self):
        result = resolve_playlist_folder(
            Path("/downloads"), "My Playlist", "YouTube",
            subdirectory_extractor=True, subdirectory_playlist_title=False,
        )
        self.assertEqual(result, Path("/downloads/YouTube"))

    def test_playlist_neither(self):
        result = resolve_playlist_folder(
            Path("/downloads"), "My Playlist", "YouTube",
            subdirectory_extractor=False, subdirectory_playlist_title=False,
        )
        self.assertEqual(result, Path("/downloads"))


class FormattingHelperTests(unittest.TestCase):
    def test_format_bitrate_kbps(self):
        self.assertEqual(format_bitrate(500), "500 kbps")

    def test_format_bitrate_mbps(self):
        self.assertEqual(format_bitrate(1500), "1.5 Mbps")

    def test_format_bitrate_none(self):
        self.assertIsNone(format_bitrate(None))
        self.assertIsNone(format_bitrate(0))

    def test_format_upload_date_iso(self):
        self.assertEqual(format_upload_date("20250101"), "2025-01-01")

    def test_format_upload_date_bad(self):
        self.assertEqual(format_upload_date("bad"), "Unknown")
        self.assertEqual(format_upload_date(None), "Unknown")
        self.assertEqual(format_upload_date("202501"), "Unknown")

    def test_format_duration_seconds(self):
        self.assertEqual(format_duration(45), "0:45")

    def test_format_duration_minutes(self):
        self.assertEqual(format_duration(125), "2:05")

    def test_format_duration_hours(self):
        self.assertEqual(format_duration(3661), "1:01:01")

    def test_format_duration_none(self):
        self.assertEqual(format_duration(None), "Unknown")
        self.assertEqual(format_duration(0), "Unknown")

    def test_format_speed_various(self):
        self.assertEqual(format_speed(None), "-")
        self.assertEqual(format_speed(0), "-")
        self.assertIn("KB/s", format_speed(1024))
        self.assertIn("MB/s", format_speed(1024 * 1024))
        self.assertIn("GB/s", format_speed(1024 ** 3))

    def test_format_eta_none(self):
        self.assertEqual(format_eta(None), "-")

    def test_format_eta_minutes(self):
        self.assertEqual(format_eta(125), "2:05")

    def test_format_eta_hours(self):
        self.assertEqual(format_eta(3661), "1:01:01")

    def test_format_count_comma_grouping(self):
        self.assertEqual(format_count(1234), "1,234")
        self.assertEqual(format_count(None), "Unknown")
        self.assertEqual(format_count("garbage"), "garbage")


class BuildTechnicalFormatRowsTests(unittest.TestCase):
    FORMATS = [
        {"format_id": "137", "vcodec": "avc1", "acodec": "none", "height": 1080,
         "fps": 30, "tbr": 4800, "filesize": 1_000_000, "ext": "mp4"},
        {"format_id": "18", "vcodec": "avc1", "acodec": "mp4a", "height": 360,
         "fps": 30, "tbr": 500, "filesize": 50_000_000, "ext": "mp4"},
        {"format_id": "140", "vcodec": "none", "acodec": "mp4a", "abr": 128,
         "filesize": 10_000_000, "ext": "m4a"},
        {"format_id": "sb0", "vcodec": "none", "acodec": "none"},
    ]

    def test_counts_only_real_formats(self):
        rows = build_technical_format_rows(self.FORMATS)
        self.assertEqual(len(rows), 3)  # skips sb0

    def test_video_audio_combined(self):
        rows = build_technical_format_rows(self.FORMATS)
        row = next(r for r in rows if r["format_id"] == "18")
        self.assertEqual(row["type"], "video_audio")
        self.assertEqual(row["vcodec"], "H.264")
        self.assertEqual(row["acodec"], "AAC")

    def test_video_only(self):
        rows = build_technical_format_rows(self.FORMATS)
        row = next(r for r in rows if r["format_id"] == "137")
        self.assertEqual(row["type"], "video")
        self.assertEqual(row["acodec"], "—")

    def test_audio_only(self):
        rows = build_technical_format_rows(self.FORMATS)
        row = next(r for r in rows if r["format_id"] == "140")
        self.assertEqual(row["type"], "audio")
        self.assertEqual(row["vcodec"], "—")

    def test_sorted_video_audio_first(self):
        rows = build_technical_format_rows(self.FORMATS)
        self.assertEqual(rows[0]["type"], "video_audio")

    def test_empty_input(self):
        self.assertEqual(build_technical_format_rows([]), [])


class AvailableVideoBitrateValuesTests(unittest.TestCase):
    def test_sorted_desc(self):
        formats = [
            {"vcodec": "avc1", "vbr": 500},
            {"vcodec": "avc1", "vbr": 1500},
            {"vcodec": "avc1", "vbr": 1000},
        ]
        self.assertEqual(available_video_bitrate_values(formats), [1500, 1000, 500])

    def test_uses_tbr_when_vbr_missing(self):
        formats = [
            {"vcodec": "avc1", "tbr": 800},
            {"vcodec": "avc1", "vbr": 1000},
        ]
        self.assertEqual(available_video_bitrate_values(formats), [1000, 800])

    def test_ignores_audio_only_and_missing(self):
        formats = [
            {"vcodec": "none", "acodec": "opus", "tbr": 128},
            {"vcodec": "avc1"},
        ]
        self.assertEqual(available_video_bitrate_values(formats), [])

    def test_empty(self):
        self.assertEqual(available_video_bitrate_values([]), [])


class CookieProfileExpiryTests(unittest.TestCase):
    def test_browser_sourced_returns_none(self):
        self.assertIsNone(cookie_profile_expiry_info({
            "source": "Chrome", "browser": "chrome",
        }))

    def test_missing_file_returns_none(self):
        self.assertIsNone(cookie_profile_expiry_info({
            "source": "Cookies file...", "file_path": "/does/not/exist",
        }))

    def test_returns_earliest_expiry(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cookies.txt"
            future = int(time.time()) + 86400
            future2 = int(time.time()) + 86400 * 30
            write_netscape_cookiefile([
                {"domain": "a.test", "path": "/", "secure": True,
                 "expiry": future, "name": "a", "value": "x"},
                {"domain": "a.test", "path": "/", "secure": True,
                 "expiry": future2, "name": "b", "value": "y"},
            ], str(path))
            info = cookie_profile_expiry_info({
                "source": "Cookies file...", "file_path": str(path),
            })
        self.assertIsNotNone(info)
        self.assertFalse(info["expired"])
        self.assertEqual(info["earliest_expiry"], future)

    def test_detects_expired(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cookies.txt"
            past = int(time.time()) - 86400
            write_netscape_cookiefile([
                {"domain": "a.test", "path": "/", "secure": True,
                 "expiry": past, "name": "a", "value": "x"},
            ], str(path))
            info = cookie_profile_expiry_info({
                "source": "Cookies file...", "file_path": str(path),
            })
        self.assertIsNotNone(info)
        self.assertTrue(info["expired"])

    def test_session_cookies_ignored(self):
        """A cookie with expiry=0 is a session cookie - not "expired"."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cookies.txt"
            write_netscape_cookiefile([
                {"domain": "a.test", "path": "/", "secure": False,
                 "expiry": 0, "name": "session", "value": "x"},
            ], str(path))
            info = cookie_profile_expiry_info({
                "source": "Cookies file...", "file_path": str(path),
            })
        self.assertIsNone(info)

# ===========================================================================
# T7 gaps: extractor hostname inference and updater rollback
# ===========================================================================

class ExtractorHostnameTests(unittest.TestCase):
    """_extractor_hostname parses a yt-dlp _VALID_URL regex to pull out
    the site's hostname for the site-support hint and the Supported
    Sites filter."""

    def test_extracts_primary_hostname(self):
        from utils import _extractor_hostname
        # yt-dlp patterns embed the hostname as escaped dots; the
        # longest match is the primary domain.
        result = _extractor_hostname(r"https?://(?:www\.)?youtube\.com/watch")
        self.assertIn("youtube.com", result)

    def test_returns_empty_for_non_hostname_pattern(self):
        from utils import _extractor_hostname
        self.assertEqual(_extractor_hostname(""), "")
        self.assertEqual(_extractor_hostname(r"^[0-9]+$"), "")

    def test_unescapes_backslash_dots(self):
        from utils import _extractor_hostname
        result = _extractor_hostname(r"https?://example\.com/x")
        self.assertIn(".", result)
        self.assertNotIn("\\.", result)

    def test_lowercases_result(self):
        from utils import _extractor_hostname
        result = _extractor_hostname(r"https?://YouTube\.Com/x")
        self.assertEqual(result, result.lower())


class UpdateRollbackTests(unittest.TestCase):
    """A failure mid-extraction during an app self-update must roll
    back every file that was already overwritten, so the app is left
    runnable rather than half-updated."""

    def _build_zip(self, path: Path, files: dict) -> bytes:
        import zipfile
        with zipfile.ZipFile(path, "w") as zf:
            for name, content in files.items():
                zf.writestr(name, content)
        return path.read_bytes()

    def test_extraction_failure_restores_overwritten_files(self):
        import utils
        import zipfile

        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp) / "app"
            app_dir.mkdir()
            original_main = app_dir / "main.py"
            original_main.write_text("original content", encoding="utf-8")
            untouched = app_dir / "untouched.py"
            untouched.write_text("untouched content", encoding="utf-8")

            zip_bytes = self._build_zip(Path(tmp) / "u.zip", {
                "main.py": "new content",         # would overwrite
                "broken.py": "new broken content",  # triggers failure
            })

            class FakeResponse:
                def __init__(self, data):
                    self._data = data
                    self._pos = 0
                    self.headers = {"Content-Length": str(len(data))}
                def read(self, n):
                    end = min(self._pos + n, len(self._data))
                    chunk = self._data[self._pos:end]
                    self._pos = end
                    return chunk
                def __enter__(self):
                    return self
                def __exit__(self, *a):
                    return False

            class FakeOpener:
                def open(self, url, timeout=None):
                    return FakeResponse(zip_bytes)

            # Fail extraction on the SECOND file. Using RuntimeError
            # (rather than OSError / PermissionError) bypasses the
            # inner "stage for later" handler and hits the outer
            # except, which is the rollback path.
            original_open = zipfile.ZipFile.open
            calls = [0]
            def failing_open(self, name, mode="r", pwd=None,
                             *, force_zip64=False):
                calls[0] += 1
                if calls[0] == 2:
                    raise RuntimeError("simulated extraction failure")
                return original_open(self, name, mode, pwd,
                                     force_zip64=force_zip64)

            with patch("utils._is_trusted_release_host", return_value=True), \
                 patch("utils.build_proxy_opener", return_value=FakeOpener()), \
                 patch.object(zipfile.ZipFile, "open", failing_open):
                ok, message = utils.download_and_apply_app_update(
                    "https://github.com/x/y/releases/download/v1/update.zip",
                    str(app_dir),
                )

            self.assertFalse(ok)
            self.assertIn("rollback", message.lower())
            # The overwritten file was restored from backup.
            self.assertEqual(original_main.read_text(encoding="utf-8"),
                             "original content")
            # The untouched file is still there.
            self.assertEqual(untouched.read_text(encoding="utf-8"),
                             "untouched content")
            # The half-extracted second file is not present as a
            # truncated stub.
            self.assertFalse((app_dir / "broken.py").exists())

    def test_refuses_untrusted_asset_host(self):
        import utils
        ok, message = utils.download_and_apply_app_update(
            "https://evil.example/update.zip", "/tmp/x",
        )
        self.assertFalse(ok)
        self.assertIn("not a recognized GitHub release host", message)

if __name__ == "__main__":
    unittest.main()