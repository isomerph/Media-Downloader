"""Loading and saving the download-options panel from and to a settings dict (split out of options_panel.py)."""

from core.base import (
    COOKIE_SOURCE_OPTIONS,
    DEFAULT_ARIA2C_CONNECTIONS,
    FOLDER_STRUCTURE_OPTIONS,
    SPONSORBLOCK_PRESETS,
    SUBTITLE_DELIVERY_MODES,
    VERIFY_SCOPE_OPTIONS,
)


class OptionsSettingsIO:
    """Settings <-> controls. Mixed into ``OptionsPanel``."""

    def apply_settings(self, s: dict) -> None:
        """Load a settings dict into the widgets. The retry controls each emit retry_policy_changed;
        that is held back while loading and sent once at the end."""
        self._loading_settings = True
        try:
            self._apply_settings_inner(s)
        finally:
            self._loading_settings = False
        self.retry_policy_changed.emit(self.retry_policy())

    def _apply_settings_inner(self, s: dict) -> None:
        def num(key: str, default: int) -> int:
            """An int from the settings dict; a snapshot read back from disk may hold text or null."""
            try:
                value = s.get(key, default)
                return default if value is None or isinstance(value, bool) else int(value)
            except (TypeError, ValueError, OverflowError):
                return default

        self.video_radio.setChecked(s.get("media_type", "video") == "video")
        self.audio_radio.setChecked(s.get("media_type", "video") == "audio")
        self.preferred_quality_combo.setCurrentText(s.get("preferred_quality", "Best"))
        self.container_combo.setCurrentText(s.get("container", "Auto"))
        self._select_data(self.audio_format_combo, s.get("audio_format", "MP3"))
        self._select_data(self.mp3_quality_combo, s.get("mp3_quality", "192 kbps"))
        self.download_subs_check.setChecked(s.get("download_subs", False))
        self.auto_captions_check.setChecked(s.get("include_auto_captions", True))
        self.download_thumb_check.setChecked(s.get("download_thumb", False))
        self.audio_language_edit.setText(s.get("audio_language", ""))
        self._select_data(self.download_scope_combo, s.get("download_scope", "media"))
        self.sub_lang_edit.setText(s.get("sub_lang", "en"))
        self.sub_format_combo.setCurrentText(s.get("sub_format", "SRT"))
        self.folder_structure_combo.setCurrentText(s.get("folder_structure", FOLDER_STRUCTURE_OPTIONS[0]))
        self.subdirectory_extractor_check.setChecked(s.get("subdirectory_extractor", False))
        self.direct_kind_folders_check.setChecked(bool(s.get("direct_kind_folders", False)))
        self.subdirectory_playlist_title_check.setChecked(s.get("subdirectory_playlist_title", True))
        self.filename_format_combo.setCurrentText(s.get("filename_format", "Title"))
        self.custom_filename_edit.setText(s.get("custom_filename_template", "%(title)s.%(ext)s"))
        self.advanced_formats_check.setChecked(s.get("advanced_formats", False))
        self.avoid_overwrite_check.setChecked(s.get("avoid_overwrite", True))
        self.embed_metadata_check.setChecked(s.get("embed_metadata", False))
        self.embed_chapters_check.setChecked(s.get("embed_chapters", False))
        self.embed_thumb_in_file_check.setChecked(s.get("embed_thumb_in_file", False))
        scan_index = self.virus_scan_combo.findData(s.get("virus_scan", "Risky files"))
        self.virus_scan_combo.setCurrentIndex(scan_index if scan_index >= 0 else 0)
        self.virus_scan_delete_check.setChecked(bool(s.get("virus_scan_delete", False)))
        self.min_free_space_spin.setValue(num("min_free_space_mb", 500))
        dup_index = self.duplicate_action_combo.findData(s.get("duplicate_action", "Ask"))
        self.duplicate_action_combo.setCurrentIndex(dup_index if dup_index >= 0 else 0)
        self.auto_verify_check.setChecked(s.get("auto_verify_enabled", True))
        scope_index = self.auto_verify_scope_combo.findData(s.get("auto_verify_scope", VERIFY_SCOPE_OPTIONS[0]))
        self.auto_verify_scope_combo.setCurrentIndex(scope_index if scope_index >= 0 else 0)
        self.auto_verify_max_size_spin.setValue(num("auto_verify_max_size_mb", 0))
        # Item 20: restore the delivery mode. Falls back to translating
        # the old bool setting so an upgraded settings file loads
        # cleanly (which persistence.validate_settings also handles,
        # but this keeps the widget consistent if someone calls
        # apply_settings directly).
        _mode = s.get("subtitle_delivery_mode")
        if _mode not in SUBTITLE_DELIVERY_MODES:
            _mode = "embed" if s.get("embed_subs", False) else "sidecar"
        _idx = self.subtitle_delivery_combo.findData(_mode)
        self.subtitle_delivery_combo.setCurrentIndex(_idx if _idx >= 0 else 0)
        # Items 19/21/22.
        _fmt = s.get("thumbnail_format", "Original")
        _fmt_idx = self.thumbnail_format_combo.findData(_fmt)
        self.thumbnail_format_combo.setCurrentIndex(_fmt_idx if _fmt_idx >= 0 else 0)
        self.save_infojson_check.setChecked(s.get("write_infojson", False))
        self.save_description_check.setChecked(s.get("write_description", False))
        self.save_comments_check.setChecked(s.get("save_comments", False))
        self.clip_enabled_check.setChecked(s.get("clip_enabled", False))
        self.clip_start_edit.setText(s.get("clip_start", "00:00:00"))
        self.clip_end_edit.setText(s.get("clip_end", ""))
        self.clip_keyframes_check.setChecked(s.get("clip_keyframes", True))
        self.split_chapters_check.setChecked(s.get("split_chapters", False))
        self.force_mkv_merge_check.setChecked(s.get("force_mkv_merge", False))
        self.sponsorblock_check.setChecked(s.get("sponsorblock", False))
        self.sponsorblock_combo.setCurrentText(s.get("sponsorblock_cats", SPONSORBLOCK_PRESETS[0]))
        self.proxy_edit.setText(s.get("proxy", ""))
        self._select_data(self.proxy_policy_combo, s.get("proxy_policy", "auto"))
        self.proxy_rules_edit.setPlainText(s.get("proxy_rules", ""))
        self.user_agent_edit.setText(s.get("user_agent", ""))
        # Item 9: advanced network controls.
        self.referer_edit.setText(s.get("referer", ""))
        self.custom_headers_edit.setPlainText(s.get("custom_headers", ""))
        ip_idx = self.force_ip_combo.findData(s.get("force_ip_mode", "auto"))
        self.force_ip_combo.setCurrentIndex(ip_idx if ip_idx >= 0 else 0)
        self.source_address_edit.setText(s.get("source_address", ""))
        self.max_retries_spin.setValue(num("max_retries", 3))
        self.retry_network_check.setChecked(s.get("retry_network", True))
        self.retry_http_check.setChecked(s.get("retry_http", True))
        self.retry_timeout_check.setChecked(s.get("retry_timeout", True))
        self.retry_extraction_check.setChecked(s.get("retry_extraction", True))
        self.retry_fragments_check.setChecked(s.get("retry_fragments", True))
        self.retry_postprocessing_check.setChecked(s.get("retry_postprocessing", False))
        self.retry_stalled_check.setChecked(s.get("retry_stalled", True))
        self.retry_delay_spin.setValue(num("retry_delay_seconds", 5))
        self.stall_timeout_spin.setValue(num("stall_timeout_seconds", 90) or 90)
        self.min_request_interval_spin.setValue(num("min_request_interval_ms", 0))
        self.max_request_interval_spin.setValue(num("max_request_interval_ms", 0))
        self.retry_schedule_edit.setText(s.get("retry_delay_schedule", ""))
        self.retry_exponential_check.setChecked(bool(s.get("retry_exponential", False)))
        self.resume_partial_check.setChecked(s.get("resume_partial_downloads", True))
        # setChecked no-ops if aria2c isn't available since the checkbox
        # itself is disabled in __init__, so a saved "on" from a machine
        # that had aria2c won't silently misfire here on one that doesn't.
        self.aria2c_enabled_check.setChecked(s.get("aria2c_enabled", False))
        self.aria2c_connections_spin.setValue(num("aria2c_connections", DEFAULT_ARIA2C_CONNECTIONS))
        self.fragment_downloads_spin.setValue(num("concurrent_fragment_downloads", 4) or 4)
        self.max_size_spin.setValue(num("max_size_mb", 0))
        self.download_archive_check.setChecked(s.get("download_archive_enabled", False))
        if s.get("download_archive_path"):
            self.download_archive_edit.setText(s.get("download_archive_path"))
        # _on_archive_toggled is wired via the checkbox's toggled
        # signal, but setChecked may not fire it when the value
        # didn't change - call it explicitly so the enablement is
        # always consistent.
        self._on_archive_toggled(self.download_archive_check.isChecked())

        self._refresh_cookie_profile_combo()
        saved_profile_id = s.get("cookie_profile_id", "")
        idx = self.cookie_profile_combo.findData(saved_profile_id)
        if saved_profile_id and idx == -1:
            # M24.5: the profile was saved earlier but is no longer in
            # the cookie-profile list — most often because the user
            # deleted it from the Cookie Profiles dialog. Silently
            # falling back to "(None)" made downloads appear to
            # authenticate with a profile the user thought was still
            # active; the cookie jar came up empty and the only clue
            # was a login-required error on the next link.
            import logging

            logging.getLogger("MediaDownloader").warning(
                "Saved cookie profile %r is no longer present; falling back to the quick-pick source.",
                saved_profile_id,
            )
            self.cookie_profile_combo.setCurrentIndex(0)
        else:
            self.cookie_profile_combo.setCurrentIndex(idx if idx != -1 else 0)

        # H14: restore the quick-pick source and its companion cookie
        # file. setCurrentText fires _on_cookie_source_changed, which
        # enables/disables the file-edit and browse-button based on the
        # restored source, so the file text below is set afterwards.
        self.cookie_source_combo.setCurrentText(s.get("cookie_source", COOKIE_SOURCE_OPTIONS[0]))
        self.cookie_file_edit.setText(s.get("cookie_file", ""))

    def current_settings_dict(self) -> dict:
        return {
            "media_type": self.media_type(),
            "preferred_quality": self.preferred_quality(),
            "container": self.container(),
            "audio_format": self.audio_format(),
            "mp3_quality": self.mp3_quality(),
            "download_subs": self.download_subs(),
            "include_auto_captions": self.include_auto_captions(),
            "download_thumb": self.download_thumb(),
            "download_scope": self.download_scope(),
            "audio_language": self.audio_language(),
            "sub_lang": self.sub_lang_edit.text(),
            "sub_format": self.sub_format(),
            "folder_structure": self.folder_structure(),
            "subdirectory_extractor": self.subdirectory_extractor(),
            "direct_kind_folders": self.direct_kind_folders(),
            "subdirectory_playlist_title": self.subdirectory_playlist_title(),
            "filename_format": self.filename_format(),
            "custom_filename_template": self.custom_filename_template(),
            "advanced_formats": self.advanced_formats(),
            "avoid_overwrite": self.avoid_overwrite(),
            "virus_scan": self.virus_scan_combo.currentData() or "Risky files",
            "virus_scan_delete": self.virus_scan_delete_check.isChecked(),
            "min_free_space_mb": self.min_free_space_spin.value(),
            "duplicate_action": self.duplicate_action_combo.currentData() or "Ask",
            "auto_verify_enabled": self.auto_verify_check.isChecked(),
            "auto_verify_scope": self.auto_verify_scope_combo.currentData() or VERIFY_SCOPE_OPTIONS[0],
            "auto_verify_max_size_mb": self.auto_verify_max_size_spin.value(),
            "embed_metadata": self.embed_metadata(),
            "embed_chapters": self.embed_chapters(),
            "embed_thumb_in_file": self.embed_thumb_in_file(),
            "subtitle_delivery_mode": self.subtitle_delivery_mode(),
            "thumbnail_format": self.thumbnail_format(),
            "write_infojson": self.save_infojson(),
            "write_description": self.save_description(),
            "save_comments": self.save_comments(),
            "clip_enabled": self.clip_enabled(),
            "clip_start": self.clip_start(),
            "clip_end": self.clip_end(),
            "clip_keyframes": self.clip_keyframes(),
            "split_chapters": self.split_chapters(),
            "force_mkv_merge": self.force_mkv_merge(),
            "sponsorblock": self.sponsorblock_enabled(),
            "sponsorblock_cats": self.sponsorblock_combo.currentText(),
            "proxy": self.proxy(),
            "proxy_policy": self.proxy_policy(),
            "proxy_rules": self.proxy_rules(),
            "user_agent": self.user_agent(),
            "referer": self.referer(),
            "custom_headers": self.custom_headers(),
            "force_ip_mode": self.force_ip_mode(),
            "source_address": self.source_address(),
            "max_retries": self.max_retries(),
            "stall_timeout_seconds": self.stall_timeout_seconds(),
            "min_request_interval_ms": self.min_request_interval_ms(),
            "max_request_interval_ms": self.max_request_interval_ms(),
            **self.retry_policy(),
            "aria2c_enabled": self.aria2c_enabled_check.isChecked(),
            "aria2c_connections": self.aria2c_connections(),
            "concurrent_fragment_downloads": self.concurrent_fragment_downloads(),
            "max_size_mb": self.max_size_mb(),
            "download_archive_enabled": self.download_archive_enabled(),
            "download_archive_path": self.download_archive_path(),
            "cookie_profile_id": self.cookie_profile_id(),
            # H14: the profile-less quick-pick selections need to survive
            # a restart too, not just saved profiles.
            "cookie_source": self.cookie_source(),
            "cookie_file": self.cookie_file(),
        }

    # ------------------------------------------------------------------
    # Media-options builder (ported from _build_media_options)
    # ------------------------------------------------------------------
