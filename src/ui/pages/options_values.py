"""Read accessors of the download-options panel (split out of options_panel.py)."""

from core.base import (
    FILENAME_TEMPLATES,
    SPONSORBLOCK_PRESET_MAP,
    load_cookie_profiles,
)
from core.utils import (
    cookie_options_from_profile,
    parse_language_list,
)


class OptionsValues:
    """What the panel's controls currently say, as plain values. Mixed into ``OptionsPanel``."""

    def media_type(self) -> str:
        return "video" if self.video_radio.isChecked() else "audio"

    def advanced_formats(self) -> bool:
        return self.advanced_formats_check.isChecked()

    def preferred_quality(self) -> str:
        return self.preferred_quality_combo.currentText()

    def container(self) -> str:
        return self.container_combo.currentText()

    def audio_format(self) -> str:
        return self.audio_format_combo.currentData() or "MP3"

    def audio_language(self) -> str:
        """F35: "" (the site's default) or language codes such as "en" or "en, de"."""
        return self.audio_language_edit.text().strip()

    def mp3_quality(self) -> str:
        """Audio bitrate label (e.g. "192 kbps") or "Auto"."""
        return self.mp3_quality_combo.currentData() or "Auto"

    def download_subs(self) -> bool:
        return self.download_subs_check.isChecked()

    def sub_langs(self) -> list:
        return parse_language_list(self.sub_lang_edit.text()) or ["en"]

    def include_auto_captions(self) -> bool:
        return self.auto_captions_check.isChecked()

    def sub_format(self) -> str:
        return self.sub_format_combo.currentText()

    def subtitle_delivery_mode(self) -> str:
        """Item 20: "sidecar" | "embed" | "burn_in"."""
        return self.subtitle_delivery_combo.currentData() or "sidecar"

    def embed_subs(self) -> bool:
        """Backwards-compatible shim for code that used the old bool."""
        return self.subtitle_delivery_mode() == "embed"

    def thumbnail_format(self) -> str:
        """Item 19: "Original" | "JPG" | "PNG"."""
        return self.thumbnail_format_combo.currentData() or "Original"

    def save_infojson(self) -> bool:
        """Item 22: save .info.json sidecar."""
        return self.save_infojson_check.isChecked()

    def save_description(self) -> bool:
        """Item 22: save .description sidecar."""
        return self.save_description_check.isChecked()

    def save_comments(self) -> bool:
        """Item 21: extract comments into the info.json sidecar."""
        return self.save_comments_check.isChecked()

    def download_scope(self) -> str:
        """F34: "media" | "subtitles" | "thumbnail"."""
        return self.download_scope_combo.currentData() or "media"

    def download_thumb(self) -> bool:
        return self.download_thumb_check.isChecked()

    def embed_metadata(self) -> bool:
        return self.embed_metadata_check.isChecked()

    def embed_chapters(self) -> bool:
        return self.embed_chapters_check.isChecked()

    def embed_thumb_in_file(self) -> bool:
        return self.embed_thumb_in_file_check.isChecked()

    def avoid_overwrite(self) -> bool:
        return self.avoid_overwrite_check.isChecked()

    def filename_format(self) -> str:
        return self.filename_format_combo.currentText()

    def custom_filename_template(self) -> str:
        stash = getattr(self, "_custom_stash", None)
        if stash is not None and self.filename_format_combo.currentText() != "Custom":
            return stash  # the box shows the preset; the user's own text is kept aside
        return self.custom_filename_edit.text()

    def current_outtmpl(self) -> str:
        choice = self.filename_format()
        if choice == "Custom":
            from core.downloads.template_check import safe_custom_template

            return safe_custom_template(self.custom_filename_template(), FILENAME_TEMPLATES["Title"])
        return FILENAME_TEMPLATES.get(choice, FILENAME_TEMPLATES["Title"])

    def folder_structure(self) -> str:
        return self.folder_structure_combo.currentText()

    def direct_kind_folders(self) -> bool:
        return self.direct_kind_folders_check.isChecked()

    def subdirectory_extractor(self) -> bool:
        return self.subdirectory_extractor_check.isChecked()

    def subdirectory_playlist_title(self) -> bool:
        return self.subdirectory_playlist_title_check.isChecked()

    def cookie_profile_id(self) -> str:
        return self.cookie_profile_combo.currentData() or "" if hasattr(self, "cookie_profile_combo") else ""

    def cookie_source(self) -> str:
        """The quick-pick source currently selected (one of
        COOKIE_SOURCE_OPTIONS). Persisted as "cookie_source" (H14) so a
        Chrome/Firefox choice survives a restart even when no saved
        cookie profile is selected."""
        return self.cookie_source_combo.currentText()

    def cookie_file(self) -> str:
        """The path shown next to the 'Cookies file...' quick pick, if
        the user chose one. Persisted as "cookie_file" (H14) - it used
        to be lost on every restart, which is why 'Login Required'
        errors came back after relaunching with a profile-less file
        selection."""
        return self.cookie_file_edit.text().strip()

    def cookie_ydl_options(self) -> dict:
        profile_id = self.cookie_profile_id()
        if profile_id:
            profile = next((p for p in load_cookie_profiles() if p.get("id") == profile_id), None)
            if profile:
                return cookie_options_from_profile(profile)
            import logging

            logging.getLogger(__name__).warning("The selected cookie profile no longer exists; sending no cookies.")
            return {}
        source = self.cookie_source_combo.currentText()
        if source == "None":
            return {}
        if source == "Cookies file...":
            path = self.cookie_file_edit.text().strip()
            return {"cookiefile": path} if path else {}
        browser_map = {"Chrome": "chrome", "Firefox": "firefox", "Edge": "edge", "Brave": "brave", "Safari": "safari"}
        browser = browser_map.get(source)
        return {"cookiesfrombrowser": (browser,)} if browser else {}

    def proxy(self) -> str:
        """The proxy for code that takes one: the box's text, or the first entry when it holds a list."""
        text = self.proxy_edit.text().strip()
        tokens = text.replace(",", " ").replace(";", " ").split()
        if len(tokens) > 1:
            from core.net.proxy_pool import parse_proxy_list

            good = parse_proxy_list(text)[0]
            return good[0] if good else tokens[0]
        return text

    def proxy_policy(self) -> str:
        """F33: "auto" | "direct" | "required" | "prefer_direct" | "prefer_proxy"."""
        return self.proxy_policy_combo.currentData() or "auto"

    def proxy_rules(self) -> str:
        return self.proxy_rules_edit.toPlainText()

    def proxy_list(self) -> list:
        """Every usable proxy in the box (see core.net.proxy_pool.parse_proxy_list)."""
        from core.net.proxy_pool import parse_proxy_list

        return parse_proxy_list(self.proxy_edit.text())[0]

    def user_agent(self) -> str:
        return self.user_agent_edit.text().strip()

    def referer(self) -> str:
        """Item 9: HTTP Referer header to send with every request."""
        return self.referer_edit.text().strip()

    def custom_headers(self) -> str:
        """Item 9: multi-line "Header: value" text."""
        return self.custom_headers_edit.toPlainText()

    def force_ip_mode(self) -> str:
        """Item 9: "auto" | "ipv4" | "ipv6"."""
        return self.force_ip_combo.currentData() or "auto"

    def source_address(self) -> str:
        """Item 9: local IP or interface name to bind sockets to."""
        return self.source_address_edit.text().strip()

    def stall_timeout_seconds(self) -> int:
        """Item 8: timeout in seconds for stall detection."""
        return self.stall_timeout_spin.value()

    # PART 2: per-site request pacing.
    def min_request_interval_ms(self) -> int:
        return self.min_request_interval_spin.value()

    def max_request_interval_ms(self) -> int:
        return self.max_request_interval_spin.value()

    def concurrent_fragment_downloads(self) -> int:
        """Item 10: parallelism for yt-dlp's native DASH/HLS downloader."""
        return self.fragment_downloads_spin.value()

    def max_retries(self) -> int:
        return self.max_retries_spin.value()

    def retry_policy(self) -> dict:
        return {
            "max_retries": self.max_retries(),
            "retry_network": self.retry_network_check.isChecked(),
            "retry_http": self.retry_http_check.isChecked(),
            "retry_timeout": self.retry_timeout_check.isChecked(),
            "retry_extraction": self.retry_extraction_check.isChecked(),
            "retry_fragments": self.retry_fragments_check.isChecked(),
            "retry_postprocessing": self.retry_postprocessing_check.isChecked(),
            # Item 8: stalled retries.
            "retry_stalled": self.retry_stalled_check.isChecked(),
            "retry_delay_seconds": self.retry_delay_spin.value(),
            "retry_delay_schedule": self.retry_schedule_edit.text().strip(),
            "retry_exponential": self.retry_exponential_check.isChecked(),
            "resume_partial_downloads": self.resume_partial_check.isChecked(),
        }

    def aria2c_enabled(self) -> bool:
        return self._aria2c_available and self.aria2c_enabled_check.isChecked()

    def aria2c_requested(self) -> bool:
        """The box is ticked, whether or not the aria2c binary was found."""
        return self.aria2c_enabled_check.isChecked()

    def max_size_mb(self) -> int:
        """Item 1: user's max download size in MB, or 0 for no cap."""
        return self.max_size_spin.value()

    def max_size_bytes(self) -> int | None:
        """Item 1: user's max download size in bytes, or None for no cap."""
        mb = self.max_size_spin.value()
        return mb * 1024 * 1024 if mb > 0 else None

    def download_archive_enabled(self) -> bool:
        """Item 3: whether the yt-dlp download archive is active."""
        return self.download_archive_check.isChecked()

    def download_archive_path(self) -> str:
        """Item 3: the archive file path, or "" when not configured."""
        return self.download_archive_edit.text().strip()

    def aria2c_connections(self) -> int:
        return self.aria2c_connections_spin.value()

    def clip_enabled(self) -> bool:
        return self.clip_enabled_check.isChecked()

    def clip_start(self) -> str:
        return self.clip_start_edit.text()

    def clip_end(self) -> str:
        return self.clip_end_edit.text()

    def clip_keyframes(self) -> bool:
        return self.clip_keyframes_check.isChecked()

    def split_chapters(self) -> bool:
        return self.split_chapters_check.isChecked()

    def force_mkv_merge(self) -> bool:
        return self.force_mkv_merge_check.isChecked()

    def sponsorblock_enabled(self) -> bool:
        return self.sponsorblock_check.isChecked()

    def sponsorblock_categories(self) -> list:
        return SPONSORBLOCK_PRESET_MAP.get(self.sponsorblock_combo.currentText(), ["sponsor"])

    # ------------------------------------------------------------------
    # Settings <-> panel
    # ------------------------------------------------------------------
