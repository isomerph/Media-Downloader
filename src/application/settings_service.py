"""Qt-free access to the saved application settings, for the new interface.

Only a curated set of everyday settings is exposed; every change goes through
``core.persistence.validate_settings`` so invalid values fall back exactly as they do in the classic window.
"""
from typing import Any, Callable, Dict, List, Optional

# Every user-facing scalar setting of the classic Settings page. ``kind`` is one of
# bool | int | float | enum | text | multiline | folder | file | color | multi.
# ``choices`` names a constant in core.constants (or is a literal list); ``show_if`` hides a row until
# another setting has a value. ``advanced`` rows are only listed when the interface level is Advanced.
def _s(key, kind, group, label, hint="", **extra):
    d = {"key": key, "kind": kind, "group": group, "label": label, "hint": hint}
    d.update(extra)
    return d


GROUPS = ["General", "Downloads", "Quality and files", "Reliability", "Network", "Verification",
          "Organisation", "Notifications and automation", "Appearance", "Advanced"]

SPECS: List[Dict[str, Any]] = [
    # ---- General
    _s("ui_level", "enum", "General", "Interface level", "Simple shows resolution and container only", choices=["simple", "advanced"]),
    _s("auto_check_ytdlp_updates", "bool", "General", "Check for yt-dlp updates automatically"),
    _s("auto_check_app_updates", "bool", "General", "Check for app updates automatically"),
    _s("app_update_channel", "enum", "General", "Update channel", choices="APP_UPDATE_CHANNELS", show_if={"key": "auto_check_app_updates"}),
    _s("close_behavior", "enum", "General", "When the window is closed", choices=["tray_always", "tray_if_active", "quit"],
       labels={"tray_always": "Keep running in the tray", "tray_if_active": "Keep running only while downloading", "quit": "Quit"}),
    _s("private_mode", "bool", "General", "Private downloads", "Exclude new downloads from history and statistics"),
    _s("clipboard_monitor", "bool", "General", "Watch clipboard for video links"),
    _s("watch_folder_enabled", "bool", "General", "Watch a folder for link files", ".txt, .url and .list files"),
    _s("watch_folder_path", "folder", "General", "Folder to watch", show_if={"key": "watch_folder_enabled"}),
    _s("pause_on_metered", "bool", "General", "Pause on metered connections"),
    # ---- Downloads
    _s("folder", "folder", "Downloads", "Save folder"),
    _s("max_concurrent_downloads", "int", "Downloads", "Downloads at once", min=1, max=10),
    _s("max_concurrent_per_domain", "int", "Downloads", "Per website at once", "Limit parallel downloads from one site", min=1, max=10),
    _s("speed_limit", "enum", "Downloads", "Speed limit", choices="SPEED_LIMIT_OPTIONS"),
    _s("custom_speed", "text", "Downloads", "Custom speed limit", "For example 750K or 3M", show_if={"key": "speed_limit", "value": "Custom"}),
    _s("scheduled_start", "text", "Downloads", "Start the queue at", "Time of day, HH:MM (blank = now)", advanced=True),
    _s("folder_structure", "enum", "Downloads", "Folder structure", choices="FOLDER_STRUCTURE_OPTIONS"),
    _s("video_folder_name", "text", "Downloads", "Video subfolder name", show_if={"key": "folder_structure", "value": "By type (Videos/Audio)"}),
    _s("audio_folder_name", "text", "Downloads", "Audio subfolder name", show_if={"key": "folder_structure", "value": "By type (Videos/Audio)"}),
    _s("filename_format", "enum", "Downloads", "File name format", choices="FILENAME_FORMAT_OPTIONS"),
    _s("custom_filename_template", "text", "Downloads", "File name template", "yt-dlp template, e.g. %(title)s.%(ext)s", show_if={"key": "filename_format", "value": "Custom"}),
    # ---- Quality and files
    _s("container", "enum", "Quality and files", "Video format", choices="CONTAINER_OPTIONS"),
    _s("preferred_quality", "enum", "Quality and files", "Preferred quality", choices="VIDEO_QUALITY_PRESETS"),
    _s("audio_format", "enum", "Quality and files", "Audio format", choices="AUDIO_FORMAT_OPTIONS"),
    _s("mp3_quality", "enum", "Quality and files", "MP3 quality", choices="MP3_QUALITIES"),
    _s("avoid_overwrite", "bool", "Quality and files", "Never overwrite existing files", "Adds (1), (2)... to repeated names"),
    _s("embed_metadata", "bool", "Quality and files", "Embed title and artist"),
    _s("embed_chapters", "bool", "Quality and files", "Embed chapters"),
    _s("embed_thumb_in_file", "bool", "Quality and files", "Embed thumbnail in the file"),
    _s("download_thumb", "bool", "Quality and files", "Save thumbnail as a file"),
    _s("thumbnail_format", "enum", "Quality and files", "Thumbnail format", choices="THUMBNAIL_FORMAT_OPTIONS", show_if={"key": "download_thumb"}),
    _s("download_subs", "bool", "Quality and files", "Download subtitles"),
    _s("include_auto_captions", "bool", "Quality and files", "Include automatic captions", show_if={"key": "download_subs"}),
    _s("sub_lang", "text", "Quality and files", "Subtitle languages", "Comma separated, e.g. en,es", show_if={"key": "download_subs"}),
    _s("sub_format", "enum", "Quality and files", "Subtitle format", choices="SUBTITLE_FORMAT_OPTIONS", show_if={"key": "download_subs"}),
    _s("subtitle_delivery_mode", "enum", "Quality and files", "Subtitle delivery", choices="SUBTITLE_DELIVERY_MODES", show_if={"key": "download_subs"},
       labels={"sidecar": "Separate file", "embed": "Embedded track", "burn_in": "Burned into the video"}),
    _s("sponsorblock", "bool", "Quality and files", "Remove sponsor segments"),
    _s("sponsorblock_cats", "enum", "Quality and files", "Segments to remove", choices="SPONSORBLOCK_PRESETS", show_if={"key": "sponsorblock"}),
    _s("split_chapters", "bool", "Quality and files", "Split into one file per chapter", advanced=True),
    _s("force_mkv_merge", "bool", "Quality and files", "Always merge into MKV", advanced=True),
    _s("save_comments", "bool", "Quality and files", "Save comments", advanced=True),
    _s("write_infojson", "bool", "Quality and files", "Save info file (.info.json)", advanced=True),
    _s("write_description", "bool", "Quality and files", "Save description file", advanced=True),
    _s("clip_enabled", "bool", "Quality and files", "Download only a clip", "Cut a time range from each video", advanced=True),
    _s("clip_start", "text", "Quality and files", "Clip start", "HH:MM:SS", show_if={"key": "clip_enabled"}, advanced=True),
    _s("clip_end", "text", "Quality and files", "Clip end", "HH:MM:SS (blank = to the end)", show_if={"key": "clip_enabled"}, advanced=True),
    _s("clip_keyframes", "bool", "Quality and files", "Cut at keyframes", "Faster, less precise", show_if={"key": "clip_enabled"}, advanced=True),
    # ---- Reliability
    _s("max_retries", "int", "Reliability", "Retries", min=0, max=10),
    _s("retry_delay_seconds", "int", "Reliability", "Delay between retries (seconds)", min=1, max=3600),
    _s("retry_delay_schedule", "text", "Reliability", "Retry delay schedule", "Seconds, comma separated, e.g. 5,15,60", advanced=True),
    _s("stall_timeout_seconds", "int", "Reliability", "Stall timeout (seconds)", "Restart a download that makes no progress", min=30, max=600),
    _s("resume_partial_downloads", "bool", "Reliability", "Resume partial downloads"),
    _s("retry_network", "bool", "Reliability", "Retry on network errors", advanced=True),
    _s("retry_http", "bool", "Reliability", "Retry on HTTP errors", advanced=True),
    _s("retry_timeout", "bool", "Reliability", "Retry on timeouts", advanced=True),
    _s("retry_extraction", "bool", "Reliability", "Retry on extraction errors", advanced=True),
    _s("retry_fragments", "bool", "Reliability", "Retry failed fragments", advanced=True),
    _s("retry_stalled", "bool", "Reliability", "Retry stalled downloads", advanced=True),
    _s("retry_postprocessing", "bool", "Reliability", "Retry after post-processing errors", advanced=True),
    # ---- Network
    _s("proxy", "text", "Network", "Proxy", "e.g. http://127.0.0.1:8080"),
    _s("user_agent", "text", "Network", "User agent", advanced=True),
    _s("referer", "text", "Network", "Referer", advanced=True),
    _s("custom_headers", "multiline", "Network", "Custom headers", "One Name: value per line", advanced=True),
    _s("force_ip_mode", "enum", "Network", "IP version", choices=["auto", "ipv4", "ipv6"],
       labels={"auto": "Automatic", "ipv4": "IPv4 only", "ipv6": "IPv6 only"}, advanced=True),
    _s("source_address", "text", "Network", "Source address", "Bind to a local IP", advanced=True),
    _s("min_request_interval_ms", "int", "Network", "Minimum delay between requests (ms)", min=0, max=60000, step=100, advanced=True),
    _s("max_request_interval_ms", "int", "Network", "Maximum delay between requests (ms)", min=0, max=60000, step=100, advanced=True),
    _s("concurrent_fragment_downloads", "int", "Network", "Fragments at once", min=1, max=16, advanced=True),
    _s("aria2c_enabled", "bool", "Network", "Use aria2c", "Multi-connection downloader", advanced=True),
    _s("aria2c_connections", "int", "Network", "aria2c connections", min=1, max=16, show_if={"key": "aria2c_enabled"}, advanced=True),
    _s("max_size_mb", "int", "Network", "Skip files larger than (MB)", "0 = no limit", min=0, max=1000000, step=50, advanced=True),
    _s("download_archive_enabled", "bool", "Network", "Skip videos already downloaded", "Keeps an archive file", advanced=True),
    _s("download_archive_path", "file", "Network", "Archive file", show_if={"key": "download_archive_enabled"}, advanced=True),
    _s("cookie_source", "enum", "Network", "Cookies from", choices="COOKIE_SOURCE_OPTIONS", advanced=True),
    _s("cookie_file", "file", "Network", "Cookies file", show_if={"key": "cookie_source", "value": "Cookies file..."}, advanced=True),
    # ---- Verification
    _s("auto_verify_enabled", "bool", "Verification", "Verify finished downloads"),
    _s("auto_verify_scope", "enum", "Verification", "Verify", choices="VERIFY_SCOPE_OPTIONS", show_if={"key": "auto_verify_enabled"}),
    _s("auto_verify_max_size_mb", "int", "Verification", "Skip files larger than (MB)", "0 = verify everything", min=0, max=1000000, step=100, show_if={"key": "auto_verify_enabled"}),
    # ---- Organisation
    _s("categorize_enabled", "bool", "Organisation", "Sort downloads into category folders"),
    _s("category_folder_music", "text", "Organisation", "Music folder", show_if={"key": "categorize_enabled"}),
    _s("category_folder_podcast", "text", "Organisation", "Podcasts folder", show_if={"key": "categorize_enabled"}),
    _s("category_folder_tutorial", "text", "Organisation", "Tutorials folder", show_if={"key": "categorize_enabled"}),
    _s("category_folder_other", "text", "Organisation", "Other folder", show_if={"key": "categorize_enabled"}),
    _s("subdirectory_extractor", "bool", "Organisation", "Folder per website", advanced=True),
    _s("subdirectory_playlist_title", "bool", "Organisation", "Folder per playlist", advanced=True),
    _s("aux_subfolder_subtitle", "bool", "Organisation", "Subtitles in their own folder", advanced=True),
    _s("aux_subfolder_thumbnail", "bool", "Organisation", "Thumbnails in their own folder", advanced=True),
    _s("aux_subfolder_infojson", "bool", "Organisation", "Info files in their own folder", advanced=True),
    _s("aux_subfolder_description", "bool", "Organisation", "Descriptions in their own folder", advanced=True),
    # ---- Notifications and automation
    _s("notify_on_complete", "bool", "Notifications and automation", "Notify when a download finishes"),
    _s("notify_only_when_all_done", "bool", "Notifications and automation", "Only when the whole queue is done", show_if={"key": "notify_on_complete"}),
    _s("completion_action", "enum", "Notifications and automation", "When the queue finishes", choices="COMPLETION_ACTIONS",
       labels={"none": "Do nothing", "sleep": "Sleep the computer", "shutdown": "Shut down the computer"}),
    _s("completion_action_delay_seconds", "int", "Notifications and automation", "Countdown before it happens (seconds)", min=10, max=600, step=10,
       show_if={"key": "completion_action", "not": "none"}),
    _s("webhook_url", "text", "Notifications and automation", "Webhook URL", "Sent as a POST when selected events happen", advanced=True),
    _s("webhook_events", "multi", "Notifications and automation", "Webhook events", choices="WEBHOOK_EVENTS", show_if={"key": "webhook_url"}, advanced=True,
       labels={"per_download": "Each download", "queue_complete": "Queue complete", "queue_failed": "Queue failed"}),
    _s("post_download_command", "text", "Notifications and automation", "Run a command after each download", "Advanced: runs on your computer", advanced=True),
    # ---- Appearance
    _s("theme_mode", "enum", "Appearance", "Theme source", choices=["manual", "system"], labels={"manual": "Chosen below", "system": "Follow system"}),
    _s("dark_mode", "bool", "Appearance", "Dark theme", show_if={"key": "theme_mode", "value": "manual"}),
    _s("accent_source", "enum", "Appearance", "Accent colour source", choices=["default", "color", "system", "wallpaper"],
       labels={"default": "Default", "color": "Pick a colour", "system": "System accent", "wallpaper": "From wallpaper"}),
    _s("accent_color", "color", "Appearance", "Accent colour", show_if={"key": "accent_source", "value": "color"}),
    _s("ui_font_scale", "enum", "Appearance", "Text size", choices=[90, 100, 115, 130], suffix="%"),
    _s("ui_density", "enum", "Appearance", "Density", choices=["comfortable", "compact"]),
    _s("ui_layout_direction", "enum", "Appearance", "Layout direction", choices=["auto", "ltr", "rtl"],
       labels={"auto": "Automatic", "ltr": "Left to right", "rtl": "Right to left"}),
    # ---- Advanced
    _s("advanced_formats", "bool", "Advanced", "Show the advanced format picker", advanced=True),
    _s("raw_ydl_options", "multiline", "Advanced", "Extra yt-dlp options", "Added to every download, e.g. --no-mtime", advanced=True),
]
_BY_KEY = {s["key"]: s for s in SPECS}
# Settings that need a dedicated editor rather than a single control (handled by the list dialogs).
STRUCTURED_KEYS = ["bandwidth_schedules", "per_site_speed_limits", "per_site_request_delay_ms", "post_download_rules",
                   "cookie_profile_id", "download_profile_id"]


def _choices(spec) -> List[Any]:
    ch = spec.get("choices", [])
    if isinstance(ch, str):
        from core import constants
        return list(getattr(constants, ch, []))
    return list(ch)


class SettingsService:
    def __init__(self, load: Callable[[], dict], save: Callable[[dict], bool],
                 on_change: Optional[Callable[[dict], None]] = None):
        self._load, self._save, self._on_change = load, save, on_change
        self.settings: Dict[str, Any] = dict(load() or {})

    # ---- description of every setting, for the page to render
    def groups(self) -> List[str]:
        return list(GROUPS)

    def specs(self) -> List[Dict[str, Any]]:
        out = []
        for s in SPECS:
            item = dict(s)
            if s["kind"] in ("enum", "multi"):
                ch = _choices(s)
                labels = s.get("labels", {})
                suffix = s.get("suffix", "")
                def nice(c):
                    if c in labels:
                        return labels[c]
                    text = str(c)
                    if text.islower():
                        text = text.replace("_", " ").capitalize()
                    return f"{text}{suffix}"
                item["choices"] = [{"value": c, "label": nice(c)} for c in ch]
            out.append(item)
        return out

    # ---- per-download overrides (same settings, applied to one batch without saving them)
    OVERRIDE_GROUPS = ("Quality and files", "Reliability", "Network", "Verification", "Organisation")
    OVERRIDE_EXTRA = ("folder_structure", "filename_format", "custom_filename_template")

    def override_specs(self) -> List[Dict[str, Any]]:
        return [s for s in self.specs() if s["group"] in self.OVERRIDE_GROUPS or s["key"] in self.OVERRIDE_EXTRA]

    def validate_override(self, key: str, value: Any) -> Dict[str, Any]:
        """Check one override like ``set`` does, without saving. Returns {"ok", "value", "error"}."""
        from core.persistence import validate_settings
        spec = _BY_KEY.get(key)
        if spec is None or not (spec["group"] in self.OVERRIDE_GROUPS or key in self.OVERRIDE_EXTRA):
            return {"ok": False, "value": None, "error": "This option can't be changed per download."}
        try:
            value = self._coerce(spec, value)
        except (ValueError, TypeError):
            return {"ok": False, "value": self.values().get(key), "error": "Enter a valid value."}
        candidate = dict(self.settings)
        candidate[key] = value
        return {"ok": True, "value": validate_settings(candidate, base=self.settings).get(key), "error": ""}

    def effective(self, overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Saved values with ``overrides`` laid on top."""
        out = dict(self.values())
        out.update(overrides or {})
        return out

    def values(self) -> Dict[str, Any]:
        from core.persistence import validate_settings
        full = validate_settings(self.settings, base=self.settings)
        return {s["key"]: full.get(s["key"]) for s in SPECS}

    def raw(self, key: str, default: Any = None) -> Any:
        from core.persistence import validate_settings
        return validate_settings(self.settings, base=self.settings).get(key, default)

    def _coerce(self, spec: Dict[str, Any], value: Any) -> Any:
        kind = spec["kind"]
        if kind == "bool":
            return bool(value)
        if kind == "int":
            return int(float(value))
        if kind == "float":
            return float(value)
        if kind == "multi":
            allowed = [str(c) for c in _choices(spec)]
            return [str(v) for v in (value or []) if str(v) in allowed]
        if kind == "enum":
            for c in _choices(spec):
                if str(c) == str(value):
                    return c
            raise ValueError("Not one of the available options.")
        return str(value).strip() if kind != "multiline" else str(value).strip("\n")

    def set(self, key: str, value: Any) -> Dict[str, Any]:
        """Validate, save and apply one setting. Returns {"ok", "value", "error"}."""
        from core.persistence import validate_settings
        spec = _BY_KEY.get(key)
        if spec is None:
            return {"ok": False, "value": None, "error": "Unknown setting."}
        try:
            value = self._coerce(spec, value)
        except ValueError as exc:
            msg = str(exc)
            if msg.startswith("Not one"):
                return {"ok": False, "value": self.values().get(key), "error": msg}
            return {"ok": False, "value": self.values().get(key), "error": "Enter a valid number."}
        except TypeError:
            return {"ok": False, "value": self.values().get(key), "error": "Enter a valid number."}
        candidate = dict(self.settings)
        candidate[key] = value
        validated = validate_settings(candidate, base=self.settings)
        effective = validated.get(key)
        merged = dict(self.settings)
        merged.update(validated)
        if not self._save(merged):
            return {"ok": False, "value": self.values().get(key), "error": "Could not save settings."}
        self.settings = merged
        if self._on_change:
            self._on_change(self.settings)
        return {"ok": True, "value": effective, "error": "" if effective == value else "Adjusted to the nearest allowed value."}

    def set_raw(self, key: str, value: Any) -> bool:
        """Save a structured setting (lists/dicts) after validation; used by the list editors."""
        from core.persistence import validate_settings
        candidate = dict(self.settings)
        candidate[key] = value
        validated = validate_settings(candidate, base=self.settings)
        merged = dict(self.settings)
        merged.update(validated)
        if not self._save(merged):
            return False
        self.settings = merged
        if self._on_change:
            self._on_change(self.settings)
        return True

    def reset_all(self) -> int:
        """Put every setting shown on the Settings page back to its built-in default."""
        from core.persistence import validate_settings
        defaults = validate_settings({}, base={})
        merged = dict(self.settings)
        count = 0
        for spec in SPECS:
            key = spec["key"]
            if key in defaults and merged.get(key) != defaults[key]:
                merged[key] = defaults[key]
                count += 1
        merged = validate_settings(merged, base=self.settings)
        if self._save(merged):
            self.settings = merged
            if self._on_change:
                self._on_change(self.settings)
        return count
