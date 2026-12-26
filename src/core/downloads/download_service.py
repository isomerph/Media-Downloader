"""Download option-building logic extracted from main.py. No Qt (split out of services.py)."""

from pathlib import Path

from core.base import (
    AUX_SUBFOLDERS,
    _scrub_download_settings,
)
from core.utils import (
    build_aria2c_ydl_options,
    detect_content_category,
    parse_custom_headers,
    resolve_download_folder,
    resolve_optional_ydl_extras,
)

# ============================================================================
# download_service - Download option-building logic extracted from main.py. No Qt.
# ============================================================================

# ---------------------------------------------------------------------------
# yt-dlp base options (used by every download and playlist entry)
# ---------------------------------------------------------------------------


def output_template_in(folder: Path, outtmpl: str) -> str:
    """The folder joined to a yt-dlp template. A ``%`` in the folder name is literal text, not a field."""
    return str(folder / outtmpl).replace(str(folder), str(folder).replace("%", "%%"), 1)


def build_base_options(
    options_panel,
    retry_policy: dict,
    folder: Path,
    outtmpl: str,
    *,
    aux_paths: dict | None = None,
) -> tuple:
    """Return (opts_dict, aria2c_warning).

    `opts_dict` is the yt-dlp options every download starts from;
    `aria2c_warning` is "" normally, or the one-line message to log
    when the user has enabled aria2c but no binary is on the system.
    The caller decides whether to actually log it (main.py only logs
    once per session via its own _aria2c_missing_warned flag).

    Side effects deliberately NOT done here:
      * queue_manager.set_retry_policy(retry_policy) — caller's job
      * writing into settings["thumbnail_webm_choice"] — caller's job
    """
    opts = {
        **resolve_optional_ydl_extras(),
        "outtmpl": output_template_in(folder, outtmpl),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "retries": 0,
        "fragment_retries": 0,
        "extractor_retries": 0,
        "socket_timeout": 30,
        "continuedl": retry_policy.get("resume_partial_downloads", True),
        "concurrent_fragment_downloads": options_panel.concurrent_fragment_downloads(),
        "http_chunk_size": 10 * 1024 * 1024,
    }

    min_ms = options_panel.min_request_interval_ms()
    max_ms = options_panel.max_request_interval_ms()
    if min_ms > 0:
        opts["sleep_interval"] = min_ms / 1000.0
        if max_ms >= min_ms:
            opts["max_sleep_interval"] = max_ms / 1000.0

    if aux_paths:
        opts["paths"] = aux_paths

    aria2c_opts = build_aria2c_ydl_options(
        options_panel.aria2c_enabled(),
        options_panel.aria2c_connections(),
    )
    aria2c_warning = ""
    if aria2c_opts:
        opts.update(aria2c_opts)
    elif options_panel.aria2c_requested():
        aria2c_warning = "aria2c is enabled but its binary wasn't found - falling back to the native downloader."

    if options_panel.download_archive_enabled():
        archive_path = options_panel.download_archive_path()
        if archive_path:
            opts["download_archive"] = archive_path

    proxy = options_panel.proxy()
    if proxy:
        opts["proxy"] = proxy

    user_agent = options_panel.user_agent()
    if user_agent:
        opts.setdefault("http_headers", {})["User-Agent"] = user_agent

    referer = options_panel.referer()
    if referer:
        opts.setdefault("http_headers", {})["Referer"] = referer

    custom_headers = parse_custom_headers(options_panel.custom_headers())
    if custom_headers:
        opts.setdefault("http_headers", {}).update(custom_headers)

    force_ip = options_panel.force_ip_mode()
    if force_ip == "ipv4":
        opts["force_ipv4"] = True
    elif force_ip == "ipv6":
        opts["force_ipv6"] = True

    source_address = options_panel.source_address()
    if source_address:
        opts["source_address"] = source_address

    opts.update(options_panel.cookie_ydl_options())
    return opts, aria2c_warning


# ---------------------------------------------------------------------------
# Per-download options-panel snapshot
# ---------------------------------------------------------------------------


def download_settings_snapshot(
    *,
    panel: dict,
    quick_preset: str,
    folder: Path,
    quality: str,
    selector: str | None,
    vbr: int | None,
    fps: int | None,
    vcodec: str | None,
    acodec: str | None,
) -> dict:
    """Assemble the scrubbed per-download snapshot that gets persisted
    to the queue state and to every history entry.

    Every argument is a value the caller already has; this function
    only combines them and applies the credential scrub. Returns a
    dict with a single "panel" sub-dict whose secret-bearing keys
    are removed."""
    return _scrub_download_settings(
        {
            "panel": panel,
            "folder": str(folder),
            "quick_preset": quick_preset,
            "quality": quality,
            "selector": selector or "",
            "video_bitrate_limit": vbr,
            "fps": fps,
            "vcodec": vcodec,
            "acodec": acodec,
        }
    )


# ---------------------------------------------------------------------------
# Destination folder resolution
# ---------------------------------------------------------------------------


def resolve_standalone_folder(
    base_folder: Path,
    website: str,
    *,
    folder_structure: str,
    media_type: str,
    subdirectory_extractor: bool,
    category_folder: str = "",
    video_folder_name: str = "Videos",
    audio_folder_name: str = "Audio",
) -> Path:
    """Compute and create the destination folder for a single (non-
    playlist) download. Falls back to `base_folder` if the target
    can't be created (permission issue, disk full) so a slightly
    misplaced download is better than a hard failure."""
    folder = resolve_download_folder(
        base_folder,
        folder_structure,
        website,
        media_type,
        subdirectory_extractor=subdirectory_extractor,
        category_folder=category_folder,
        video_folder_name=video_folder_name,
        audio_folder_name=audio_folder_name,
    )
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        return base_folder
    return folder


# ---------------------------------------------------------------------------
# Content categorisation (item 51)
# ---------------------------------------------------------------------------


def category_folder_for(
    info: dict,
    *,
    enabled: bool,
    category_folder_edits: dict,
    settings: dict,
) -> str:
    """Return the category subfolder name for this info dict, or "" if
    auto-categorisation is off.

    `category_folder_edits` is `{category_id: folder_text}`; it may be
    empty (widgets absent), in which case the settings dict's per-
    category override is used, or its default."""
    if not enabled:
        return ""
    category = detect_content_category(info)
    edit_text = category_folder_edits.get(category)
    if edit_text is not None:
        return str(edit_text).strip() or category.capitalize()
    return str(settings.get(f"category_folder_{category}", category.capitalize())).strip() or category.capitalize()


# ---------------------------------------------------------------------------
# Auxiliary-file subfolders (item 52)
# ---------------------------------------------------------------------------


def aux_subfolder_paths(
    folder: Path,
    *,
    enabled_checks: dict,
    settings: dict,
) -> dict:
    """Build the yt-dlp `paths` dict for auxiliary files.

    `enabled_checks` is `{aux_key: bool}` reflecting the current
    widget state; if a key is absent (widgets not yet built), the
    `settings["aux_subfolder_<key>"]` flag is used instead."""
    result: dict = {}
    for aux_key, subdir_name in AUX_SUBFOLDERS.items():
        if aux_key in enabled_checks:
            enabled = bool(enabled_checks[aux_key])
        else:
            enabled = bool(settings.get(f"aux_subfolder_{aux_key}", False))
        if not enabled:
            continue
        sub_path = folder / subdir_name
        try:
            sub_path.mkdir(parents=True, exist_ok=True)
        except OSError:
            continue
        result[aux_key] = str(sub_path)
    return result


# ---------------------------------------------------------------------------
# Thumbnail-embed / WebM container conflict
# ---------------------------------------------------------------------------


def detect_thumbnail_incompatibility(
    *,
    media_type: str,
    container: str,
    audio_format: str,
) -> str:
    """Return "" when the current settings produce a container that
    can hold an embedded thumbnail, or a short reason code otherwise.

    Reason codes:
        "video_webm"              explicit WebM video container
        "video_auto_maybe_webm"   "Auto" container - may become WebM
        "audio_wav"               WAV output
        "audio_auto_maybe_webm"   "Auto" audio - Opus-in-WebM is common
    """
    if media_type == "video":
        if container == "WebM":
            return "video_webm"
        if container == "Auto":
            return "video_auto_maybe_webm"
        return ""
    if audio_format == "WAV":
        return "audio_wav"
    if audio_format == "Auto":
        return "audio_auto_maybe_webm"
    return ""


def check_thumbnail_embed_compatibility(
    *,
    embed_thumb: bool,
    media_type: str,
    container: str,
    audio_format: str,
    saved_choice: str,
) -> tuple:
    """Return (action, reason).

    `action` is one of:
        "ok"          no conflict; caller proceeds normally
        "use_mkv"     caller should switch the container and proceed
        "skip_embed"  caller should set _skip_embed_this_batch and proceed
        "ask"         caller should show the choice dialog

    `reason` is the detect_thumbnail_incompatibility() code, or "".

    The caller remains responsible for:
      * showing the dialog when action == "ask"
      * mutating self.settings["thumbnail_webm_choice"] from the result
      * calling _apply_thumbnail_embed_container_choice() on use_mkv
      * setting self._skip_embed_this_batch on skip_embed"""
    if not embed_thumb:
        return "ok", ""
    reason = detect_thumbnail_incompatibility(
        media_type=media_type,
        container=container,
        audio_format=audio_format,
    )
    if not reason:
        return "ok", ""
    if saved_choice == "mkv":
        return "use_mkv", reason
    if saved_choice == "skip":
        return "skip_embed", reason
    return "ask", reason


# ---------------------------------------------------------------------------
# Media options (format, postprocessors, sidecar files)
# ---------------------------------------------------------------------------


# Post-processors that only touch the saved subtitle or picture file; every other step needs the media file.
_SCOPE_KEEP_PP = {"subtitles": {"FFmpegSubtitlesConvertor"}, "thumbnail": {"FFmpegThumbnailsConvertor"}}
_MEDIA_ONLY_KEYS = (
    "format",
    "merge_output_format",
    "audioformat",
    "audioquality",
    "embedsubtitles",
    "embedthumbnail",
    "embedmetadata",
    "embedchapters",
    "sponsorblock_remove",
    "download_ranges",
    "force_keyframes_at_cuts",
    "split_chapters",
    "format_sort",
)


def apply_download_scope(options: dict, panel, scope: str) -> dict:
    """F34: turn media options into "only the subtitles" or "only the thumbnail" options.

    The media file is never fetched (`skip_download`), so every step that needs it (format choice, merge,
    embed, SponsorBlock, clipping) is dropped and only the converter for the wanted file stays. Subtitles
    are saved even when the "Download subtitles" box is off, because asking for them only is the request."""
    out = {key: value for key, value in options.items() if key not in _MEDIA_ONLY_KEYS}
    out["skip_download"] = True
    # A media format may not exist at all (audio-only pages, rate-limited formats); that must not fail a
    # job that never downloads one.
    out["ignore_no_formats_error"] = True
    keep = _SCOPE_KEEP_PP[scope]
    out["postprocessors"] = [pp for pp in out.get("postprocessors", []) if pp.get("key") in keep]
    if not out["postprocessors"]:
        out.pop("postprocessors")
    if scope == "subtitles":
        out.pop("writethumbnail", None)
        out["writesubtitles"] = True
        out["subtitleslangs"] = panel.sub_langs()
        if panel.include_auto_captions():
            out["writeautomaticsub"] = True
        sub_format = panel.sub_format()
        if sub_format:
            out["subtitlesformat"] = sub_format.lower()
        if sub_format and not out.get("postprocessors"):
            out["postprocessors"] = [{"key": "FFmpegSubtitlesConvertor", "format": sub_format.lower()}]
    else:
        for key in ("writesubtitles", "writeautomaticsub", "subtitleslangs", "subtitlesformat"):
            out.pop(key, None)
        out["writethumbnail"] = True
        fmt = panel.thumbnail_format()
        if fmt in ("JPG", "PNG") and not out.get("postprocessors"):
            out["postprocessors"] = [{"key": "FFmpegThumbnailsConvertor", "format": fmt.lower()}]
    return out


def _with_audio_language(selector: str, fmt_id: str, languages: list[str]) -> str:
    """F35: a chosen video stream plus the wanted audio language(s), falling back to the plain best audio."""
    if not languages:
        return selector
    wanted = "+".join(f"bestaudio[language^={lang}]" for lang in languages)
    return f"{fmt_id}+{wanted}/{selector}"


def build_media_options(
    panel,
    quality_value: str,
    audio_formats=None,
    audio_format_id=None,
    video_format_info=None,
    format_selector_override=None,
    fps=None,
    vcodec=None,
    acodec=None,
    max_vbr=None,
) -> dict:
    """yt-dlp options for the chosen media type: format selector, convert/embed
    postprocessors, subtitles, thumbnails, SponsorBlock, clip, sidecar files.

    `panel` is anything exposing the option accessors (the widget OptionsPanel, or
    application.download_options.PanelOptions). Moved verbatim from OptionsPanel."""
    from core.downloads.format_selection import clean_audio_languages
    from core.processing import media as raw_options
    from core.utils import build_audio_postprocessor, video_format_selector

    options: dict = {}
    audio_languages = clean_audio_languages(getattr(panel, "audio_language", lambda: "")())
    if panel.media_type() == "video":
        if format_selector_override:
            options["format"] = format_selector_override
        elif video_format_info:
            fmt_id = video_format_info["format_id"]
            if video_format_info["needs_audio"]:
                options["format"] = _with_audio_language(f"{fmt_id}+bestaudio/best", fmt_id, audio_languages)
            else:
                options["format"] = fmt_id
        else:
            # fps/vcodec/acodec are the friendly Simple-mode filter
            # dropdowns (video_tab.py) - "Any" unless the person
            # narrowed things down, in which case they just add
            # another yt-dlp format-selector clause (see
            # utils.video_format_selector's docstring for why this
            # is filter clauses rather than an enumerated format_id).
            options["format"] = video_format_selector(
                quality_value,
                fps=fps,
                vcodec_label=vcodec,
                acodec_label=acodec,
                max_vbr=max_vbr,
                max_size_bytes=panel.max_size_bytes(),
                audio_languages=audio_languages,
            )
        if len(audio_languages) > 1:
            options["allow_multiple_audio_streams"] = True  # F35: keep one track per wanted language
        container = panel.container()
        if container != "Auto":
            ext = container.lower()
            options["merge_output_format"] = ext
            options.setdefault("postprocessors", []).append({"key": "FFmpegVideoRemuxer", "preferedformat": ext})
        elif panel.force_mkv_merge():
            # Only sets the merge container for multi-stream downloads;
            # doesn't add a remux postprocessor, so single-stream files
            # are left in their original container untouched.
            options["merge_output_format"] = "mkv"
    else:
        chosen_fmt = None
        if audio_formats:
            chosen_fmt = (
                next((f for f in audio_formats if f.get("format_id") == audio_format_id), None) or audio_formats[0]
            )
        options["format"] = chosen_fmt["format_id"] if chosen_fmt else "bestaudio/best"
        if not chosen_fmt and audio_languages:
            options["format"] = f"bestaudio[language^={audio_languages[0]}]/bestaudio/best"  # F35

        # None for "Auto" (keep the source audio untouched); otherwise
        # the FFmpegExtractAudio step, with a bitrate only when it makes
        # sense (see utils.build_audio_postprocessor).
        audio_pp = build_audio_postprocessor(panel.audio_format(), panel.mp3_quality(), chosen_fmt)
        if audio_pp:
            options["postprocessors"] = [audio_pp]

    # Cutting comes before every embed step (yt-dlp runs it in this order too); cutting afterwards
    # re-writes the file and can lose the cover image, subtitles and chapters.
    if panel.sponsorblock_enabled():
        categories = panel.sponsorblock_categories()
        options["sponsorblock_remove"] = set(categories)
        options.setdefault("postprocessors", []).extend(
            [
                {"key": "SponsorBlock", "categories": set(categories), "when": "after_filter"},
                {"key": "ModifyChapters", "remove_sponsor_segments": set(categories)},
            ]
        )

    if panel.download_subs() and panel.sub_langs_entered():
        langs = panel.sub_langs()
        options["writesubtitles"] = True
        options["subtitleslangs"] = langs
        if panel.include_auto_captions():
            options["writeautomaticsub"] = True
        sub_format = panel.sub_format()
        if sub_format:
            options["subtitlesformat"] = sub_format.lower()
            options.setdefault("postprocessors", []).append(
                {"key": "FFmpegSubtitlesConvertor", "format": sub_format.lower()}
            )
        # Item 20: three delivery modes.
        #
        #   sidecar  - .srt/.vtt lands next to the media file, no
        #              embed step, no burn-in. What "Download
        #              subtitles" alone used to do.
        #
        #   embed    - soft track inside the video container. Only
        #              works for video (audio containers don't have
        #              a subtitle track). "already_have_subtitle"
        #              keeps the sidecar file (M13 fix, preserved).
        #
        #   burn_in  - permanently visible, re-encoded. Falls back
        #              to embed for audio (subs can't be burned
        #              into an audio-only file) and for multi-language
        #              selections (each language would otherwise need
        #              its own output file). The log message is added
        #              at enqueue time (see main._add_all_to_queue).
        mode = panel.subtitle_delivery_mode()
        if mode in ("embed", "burn_in") and panel.media_type() == "video":
            if mode == "embed" or len(langs) != 1:
                options["embedsubtitles"] = True
                options.setdefault("postprocessors", []).append(
                    {"key": "FFmpegEmbedSubtitle", "already_have_subtitle": True}
                )
            else:
                # Single-language burn-in. Requires the
                # BurnSubtitles PP to have been registered (the
                # worker does this at run() time; see workers.py).
                options.setdefault("postprocessors", []).append(
                    {
                        "key": "BurnSubtitles",
                        "lang": langs[0],
                        "sub_format": sub_format.lower() if sub_format else "srt",
                    }
                )

    if panel.download_thumb():
        options["writethumbnail"] = True
        # Item 19: convert to the chosen format if not "Original".
        # For audio embeds, yt-dlp's EmbedThumbnail PP will still
        # convert to JPG for MP3/M4A internally regardless of this
        # setting - this only affects the sidecar image file.
        fmt = panel.thumbnail_format()
        if fmt in ("JPG", "PNG"):
            options.setdefault("postprocessors", []).append(
                {
                    "key": "FFmpegThumbnailsConvertor",
                    "format": fmt.lower(),
                }
            )

    # F35: yt-dlp writes each audio track's language tag only through the metadata step, so a file that keeps
    # several tracks needs it even when "Embed metadata" is off (the tags are how a player lists the tracks).
    keeps_tracks = panel.media_type() == "video" and len(audio_languages) > 1
    if panel.embed_metadata() or panel.embed_chapters() or keeps_tracks:
        # FFmpegMetadata is the *one* postprocessor that both
        # --add-metadata and --embed-chapters resolve to in the
        # yt-dlp CLI; there is no "chapters" PP and no "metadata"
        # PP. So the two checkboxes have to share a single entry
        # in the postprocessors list, with each sub-flag set to
        # match its own checkbox.
        #
        # The old code hard-coded add_chapters=True on the
        # metadata-only path (so "Embed metadata" always pulled
        # chapters in too), then wrote two keys - options[
        # "addmetadata"] and options["addchapters"] - that are
        # only CLI flag names, not Python-API option keys. They
        # were silently ignored, which is why "Embed chapters"
        # alone did nothing. Both top-level writes are gone.
        #
        # Pass add_metadata=False explicitly when the metadata
        # checkbox is off: the PP's own default for add_metadata
        # is True, so omitting the key would re-introduce the
        # "chapters-only drags metadata along" bug.
        options.setdefault("postprocessors", []).append(
            {
                "key": "FFmpegMetadata",
                "add_metadata": panel.embed_metadata() or keeps_tracks,
                "add_chapters": panel.embed_chapters(),
            }
        )
    if panel.embed_thumb_in_file():
        # Let EmbedThumbnail run its own pipeline end-to-end:
        # fetch the thumbnail, convert webp → jpg (or png for mkv)
        # as required by the output container, then attach it as
        # the cover image.
        #
        # Do NOT add FFmpegThumbnailsConvertor manually, and do NOT
        # set already_have_thumbnail=True. Both of those tell
        # EmbedThumbnail to skip its internal conversion, and
        # because YouTube serves .webp files that mp4/mkv can't
        # accept as an attached picture, the embed silently no-ops:
        # the side file gets written, the cover is not. Letting the
        # PP do its own thing is what makes --write-thumbnail
        # --embed-thumbnail work from the CLI.
        options["writethumbnail"] = True
        # Keep the standalone picture when the user also asked for it (yt-dlp deletes it after embedding otherwise).
        options.setdefault("postprocessors", []).append(
            {"key": "EmbedThumbnail", "already_have_thumbnail": bool(panel.download_thumb())}
        )

    if panel.clip_enabled():
        from core.utils import parse_clip_time

        # M14: parse_clip_time is now strict - "1e3" and "1:60:00"
        # both return None. If the *start* is non-blank but invalid
        # we don't silently coerce to 0 (the old `or 0.0`), which
        # used to turn a typo into a "download the whole video"
        # fallback. The user-facing error is raised before enqueue
        # by main._add_all_to_queue via utils.validate_clip; this
        # branch's job is only to not half-apply a broken range.
        start_text = panel.clip_start().strip()
        end_text = panel.clip_end().strip()
        start = parse_clip_time(start_text) if start_text else 0.0
        end = parse_clip_time(end_text) if end_text else None
        if start is not None and (end is None or end > start):
            span = {"start_time": start, "end_time": end if end is not None else float("inf")}
            options["download_ranges"] = lambda info, ydl, _s=span: [dict(_s)]
            options["force_keyframes_at_cuts"] = panel.clip_keyframes()

    if panel.split_chapters():
        options["split_chapters"] = True
        options.setdefault("postprocessors", []).append(
            {"key": "FFmpegSplitChapters", "force_keyframes": panel.clip_keyframes()}
        )

    # Items 21 + 22: sidecar files. getcomments (item 21) needs
    # writeinfojson to be useful, so enabling comments auto-enables
    # the info.json sidecar - the tooltip says so.
    if panel.save_infojson() or panel.save_comments():
        options["writeinfojson"] = True
        if panel.save_comments():
            options["getcomments"] = True
    if panel.save_description():
        options["writedescription"] = True

    scope = getattr(panel, "download_scope", lambda: "media")()
    if scope in ("subtitles", "thumbnail"):
        options = apply_download_scope(options, panel, scope)
    return raw_options.apply(options)
