"""Download option-building logic extracted from main.py. No Qt.

Every function here takes explicit arguments and returns plain data;
none of them pop dialogs, read widget state, or touch the settings
dict as a side effect. main.DownloaderWindow keeps thin facade methods
with the same names so the rest of that file (and every caller) is
unchanged.
"""

from pathlib import Path
from typing import Optional

from core.constants import AUX_SUBFOLDERS
from core.persistence import _scrub_download_settings
from core.utils import (
    build_aria2c_ydl_options,
    detect_content_category,
    parse_custom_headers,
    resolve_download_folder,
    resolve_optional_ydl_extras,
)


# ---------------------------------------------------------------------------
# yt-dlp base options (used by every download and playlist entry)
# ---------------------------------------------------------------------------

def build_base_options(
    options_panel,
    retry_policy: dict,
    folder: Path,
    outtmpl: str,
    *,
    aux_paths: Optional[dict] = None,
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
        "outtmpl": str(folder / outtmpl),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "retries": 0,
        "fragment_retries": 0,
        "extractor_retries": 0,
        "socket_timeout": 30,
        "continuedl": retry_policy.get("resume_partial_downloads", True),
        "concurrent_fragment_downloads":
            options_panel.concurrent_fragment_downloads(),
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
        options_panel.aria2c_enabled(), options_panel.aria2c_connections(),
    )
    aria2c_warning = ""
    if aria2c_opts:
        opts.update(aria2c_opts)
    elif options_panel.aria2c_enabled_check.isChecked():
        aria2c_warning = (
            "aria2c is enabled but its binary wasn't found - falling "
            "back to the native downloader."
        )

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
    selector: Optional[str],
    vbr: Optional[int],
    fps: Optional[int],
    vcodec: Optional[str],
    acodec: Optional[str],
) -> dict:
    """Assemble the scrubbed per-download snapshot that gets persisted
    to the queue state and to every history entry.

    Every argument is a value the caller already has; this function
    only combines them and applies the credential scrub. Returns a
    dict with a single "panel" sub-dict whose secret-bearing keys
    are removed."""
    return _scrub_download_settings({
        "panel": panel,
        "folder": str(folder),
        "quick_preset": quick_preset,
        "quality": quality,
        "selector": selector or "",
        "video_bitrate_limit": vbr,
        "fps": fps,
        "vcodec": vcodec,
        "acodec": acodec,
    })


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
        base_folder, folder_structure, website, media_type,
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
    return str(
        settings.get(f"category_folder_{category}", category.capitalize())
    ).strip() or category.capitalize()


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
        media_type=media_type, container=container, audio_format=audio_format,
    )
    if not reason:
        return "ok", ""
    if saved_choice == "mkv":
        return "use_mkv", reason
    if saved_choice == "skip":
        return "skip_embed", reason
    return "ask", reason