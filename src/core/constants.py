"""Constants, enums and static configuration for Media Downloader Ultra (split out of core.base)."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

# ============================================================================
# constants - Constants, enums, and static configuration for Media Downloader Ultra.


COOKIE_SOURCE_OPTIONS = ["None", "Cookies file...", "Chrome", "Firefox", "Edge", "Brave", "Safari"]


MIN_ARIA2C_CONNECTIONS = 1


MAX_ARIA2C_CONNECTIONS = 16


DEFAULT_ARIA2C_CONNECTIONS = 8


DEFAULT_MAX_CONCURRENT_DOWNLOADS = 2


MIN_CONCURRENT_DOWNLOADS = 1


MAX_CONCURRENT_DOWNLOADS_CAP = 5


# App icon, bundled at <project_root>/assets/ICON.ico in a source
# checkout and at <_MEIPASS>/assets/ICON.ico in a PyInstaller build
# (assuming the packager used --add-data "assets:assets"). This
# module lives in src/, so Path(__file__).parent.parent resolves to
# the project root in both cases. Missing icon is not fatal - the
# call sites guard with `.is_file()` and fall back to Qt's default,
# so a run without an icon stays fully functional.
# This file lives in <project_root>/src/core/, so the project root is
# three levels up from the file (core -> src -> root).
_SOURCE_ROOT = Path(__file__).resolve().parents[2]


def _bundle_root() -> Path:
    """Where the bundled ``assets/`` folder lives. In a PyInstaller build that is ``sys._MEIPASS`` (the ``_internal``
    folder of a one-folder build), NOT three levels above this file: there ``__file__`` is ``_internal/core/base.pyc``,
    so the source-tree guess pointed next to the .exe, found no icon or fonts, and the window and taskbar showed
    the default icon."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
    return _SOURCE_ROOT


APP_ICON_PATH = _bundle_root() / "assets" / "ICON.ico"


# ---------------------------------------------------------------------------
# Item 55: portable mode
#
# If a file named `portable.flag` exists beside the executable (frozen
# build) or beside the project root (source run), all app data is
# written to a `data/` subdirectory there instead of the user's home
# directory. This makes the app fully self-contained - no files are
# written outside the portable folder, so it can live on a USB stick
# or network share and be removed cleanly.
#
# Security/privacy notes:
#   * Files that would normally be under ~/.ytdlp_gui_* (settings,
#     history, cookies, logs) go under <portable>/data/ instead. On
#     shared systems this means other users of the same machine can
#     see them - the user opted into that by placing the flag file.
#   * The `data` directory is NOT created automatically at import
#     time (imports shouldn't have side effects); persistence._atomic_write_json
#     creates it on first write.
#   * Cookie files written by the in-app login browser are still
#     chmod-0o600'd on POSIX; the portable folder itself inherits
#     whatever permissions the mount gives it.
def _resolve_app_data_dir() -> Path:
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
    else:
        exe_dir = _SOURCE_ROOT
    flag = exe_dir / "portable.flag"
    try:
        if flag.is_file():
            return exe_dir / "data"
    except OSError:
        pass
    # Linux: honour XDG_CONFIG_HOME (usually ~/.config). Windows and
    # macOS keep the current $HOME-based layout so existing users'
    # files stay where they are.
    if sys.platform.startswith("linux"):
        xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
        base = Path(xdg) if xdg else Path.home() / ".config"
        return base / "mdu"
    return Path.home()


APP_DATA_DIR = _resolve_app_data_dir()


def _is_portable() -> bool:
    """True only when a `portable.flag` file sits next to the executable
    (frozen build) or the project root (source run).

    This is the authoritative test. The previous shortcut
    (`APP_DATA_DIR != Path.home()`) was a proxy for "we didn't take the
    non-portable branch", which was valid only while the non-portable
    branch returned `Path.home()` and nothing else. Adding the XDG path
    for Linux broke that invariant: every Linux user with a non-portable
    install now has `APP_DATA_DIR == ~/.config/mdu`, which is not
    `Path.home()`, so the shortcut reported portable mode as True on
    machines that never had a portable.flag.

    Checking the flag file itself is what the flag means and is immune
    to future changes to where the *non-portable* data directory lives
    (XDG, OS-specific Application Support, etc.)."""
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
    else:
        exe_dir = _SOURCE_ROOT
    try:
        return (exe_dir / "portable.flag").is_file()
    except OSError:
        return False


IS_PORTABLE = _is_portable()


CONFIG_PATH = APP_DATA_DIR / ".ytdlp_gui_settings.json"


API_TOKEN_PATH = APP_DATA_DIR / ".mdu_api_token"


CONFIG_BACKUP_PATH = APP_DATA_DIR / ".ytdlp_gui_settings.backup.json"


HISTORY_PATH = APP_DATA_DIR / ".ytdlp_gui_history.json"


QUEUE_STATE_PATH = APP_DATA_DIR / ".ytdlp_gui_queue_state.json"


STATS_PATH = APP_DATA_DIR / ".ytdlp_gui_stats.json"


LOG_PATH = APP_DATA_DIR / ".ytdlp_gui.log"


COOKIE_PROFILES_PATH = APP_DATA_DIR / ".ytdlp_gui_cookie_profiles.json"


DOWNLOAD_PROFILES_PATH = APP_DATA_DIR / ".ytdlp_gui_download_profiles.json"


# Item 50 (Part B): hostname -> profile-id mapping. Kept in its own
# file so a user who wants per-site defaults can edit it directly
# without touching the main settings JSON.
SITE_PROFILES_PATH = APP_DATA_DIR / ".ytdlp_gui_site_profiles.json"


# Normalized URLs the user has explicitly said not to auto-add again via
# clipboard watching or the watch-folder feature (they can still be
# pasted in manually). See persistence.load_ignored_urls/save_ignored_urls.
IGNORED_URLS_PATH = APP_DATA_DIR / ".ytdlp_gui_ignored_urls.json"


# Channels / playlists the app watches for new uploads (core.base).
SUBSCRIPTIONS_PATH = APP_DATA_DIR / ".ytdlp_gui_subscriptions.json"


URL_RULES_PATH = APP_DATA_DIR / ".ytdlp_gui_url_rules.json"


# Phase 5 item 8: queue completion action. "none" is the safe
# default so a fresh install never shuts down a machine unasked.
COMPLETION_ACTIONS = ["none", "sleep", "shutdown"]


DEFAULT_COMPLETION_ACTION = "none"


# Phase 7 item 11: remote notification webhook. The user configures a
# URL that receives a small JSON payload on selected events. HTTPS-only
# (enforced in persistence.validate_settings) so a webhook URL can't
# leak titles/URLs in cleartext. The URL itself is treated as a secret -
# Discord/Slack/Teams webhook URLs contain their own auth token, and a
# file that leaks the URL lets anyone post messages as the user.
WEBHOOK_EVENTS = ["per_download", "queue_complete", "queue_failed"]


# Item 54: minimum dependency versions. Below these, yt-dlp / FFmpeg
# can still run but various features silently break (site extractors
# fail on newer sites, subtitle burn-in needs -filter_complex options
# that older FFmpeg didn't have, etc.). The version check surfaces a
# clear "your X is too old, here's how to upgrade" message instead of
# a cryptic downstream failure.
#
# Values are chosen so current LTS / distro-packaged versions pass.
# YT-DLP is a calendar-versioned package (YYYY.MM.DD); any 2024 or
# later release works with the API this app calls.
MIN_YTDLP_VERSION = "2024.01.01"


# FFmpeg 5.0 (Jan 2022) is the first release that ships all the
# filters this app uses (loudnorm two-pass, zscale-based HDR
# tone-mapping, libplacebo support). 4.x works but with degraded
# results; 5.0+ is the support floor.
MIN_FFMPEG_MAJOR_VERSION = 5


# yt-dlp download archive: a plain-text list of video IDs already
# downloaded. Enabled per-download (or saved in a download profile) so a
# user re-running the same playlist doesn't re-download everything.
# Stored under the app data dir by default, like every other state file
# this app writes.
DEFAULT_DOWNLOAD_ARCHIVE_PATH = APP_DATA_DIR / ".ytdlp_gui_archive.txt"


# Independent schema versions for the other on-disk JSON shapes (queue
# state, cookie profiles). Kept separate from SETTINGS_SCHEMA_VERSION
# since these files change shape on their own schedule, not settings'.
# See persistence.py's migrate_queue_state / normalize_cookie_profile.
QUEUE_STATE_SCHEMA_VERSION = 1


COOKIE_PROFILES_SCHEMA_VERSION = 1


DOWNLOAD_PROFILES_SCHEMA_VERSION = 1


# Private/incognito mode: downloads go under this hidden subfolder of the
# chosen download folder and are not logged to history or stats.
PRIVATE_DOWNLOAD_DIR_NAME = ".private_downloads"


# Where cookies captured via the in-app login browser get written before
# being registered as a cookie profile.
BROWSER_LOGIN_COOKIES_DIR = APP_DATA_DIR / ".ytdlp_gui_login_cookies"


# M15: extensions that are safe to hand to the OS's default handler.
# Anything else is revealed in the file manager rather than executed.
# A downloaded .exe / .bat / .js / .vbs / .lnk / .msi / .ps1 that gets
# "Open File"'d would launch the binary; a media, image, or plain-text
# file that gets "Open File"'d just opens. Only media, image, and
# document extensions here. Add more only when you're certain the
# format can't execute on any supported platform.
SAFE_TO_OPEN_EXTENSIONS = frozenset(
    {
        # Video
        ".mp4",
        ".mkv",
        ".webm",
        ".mov",
        ".avi",
        ".flv",
        ".m4v",
        ".ts",
        ".wmv",
        ".mpg",
        ".mpeg",
        ".3gp",
        ".ogv",
        # Audio
        ".mp3",
        ".m4a",
        ".aac",
        ".opus",
        ".ogg",
        ".oga",
        ".flac",
        ".wav",
        ".wma",
        # Images
        ".jpg",
        ".jpeg",
        ".png",
        ".gif",
        ".webp",
        ".bmp",
        ".tiff",
        # Documents / sidecar files
        ".txt",
        ".md",
        ".log",
        ".json",
        ".csv",
        ".srt",
        ".vtt",
        ".ass",
        ".sub",
        ".pdf",
    }
)


# Shortcuts shown in the in-app login browser's site picker.
BROWSER_LOGIN_QUICK_SITES = {
    "YouTube": "https://accounts.google.com/ServiceLogin?service=youtube",
    "Twitter / X": "https://x.com/login",
    "Instagram": "https://www.instagram.com/accounts/login/",
    "TikTok": "https://www.tiktok.com/login",
    "Reddit": "https://www.reddit.com/login/",
    "Vimeo": "https://vimeo.com/log_in",
}


# Sources a single cookie profile can pull from - same vocabulary as the
# old single-shot COOKIE_SOURCE_OPTIONS, minus "None" (a profile is
# always *something*; "no cookies" is expressed by not picking a profile).
COOKIE_PROFILE_SOURCE_OPTIONS = ["Cookies file...", "Chrome", "Firefox", "Edge", "Brave", "Safari"]


COOKIE_PROFILE_FILE_OPTION = COOKIE_PROFILE_SOURCE_OPTIONS[0]  # the one entry that means "a cookies.txt file"


COOKIE_PROFILE_BROWSER_MAP = {
    "Chrome": "chrome",
    "Firefox": "firefox",
    "Edge": "edge",
    "Brave": "brave",
    "Safari": "safari",
}


APP_NAME = "Media Downloader Ultra"


__version__ = "0.1.6"


SETTINGS_SCHEMA_VERSION = 1


APP_UPDATE_REPO = "isomerph/Media-Downloader"


# Every spelling of the placeholder repo that should be treated as
# "not configured yet". Matched case-insensitively against the whole
# slug, and (for the *username* half only) against a small set of
# obvious placeholder usernames combined with this app's name - so
# "YourUsername/media-downloader-ultra" and
# "yourusername/Media-Downloader-Ultra" both still register as
# placeholders, but a real repo whose owner happens to contain the
# substring "user" does not.
#
# This set is deliberately small and specific. Anything broader (e.g.
# matching any repo whose name contains "placeholder", or any owner
# containing "your") would risk wrongly classifying a real user's
# legitimate repo as unconfigured, which would silently disable the
# update check for them.
PLACEHOLDER_APP_UPDATE_REPOS = frozenset(
    {
        "yourusername/media-downloader-ultra",
        "your-username/media-downloader-ultra",
        "your_username/media-downloader-ultra",
        "username/media-downloader-ultra",
        "example/media-downloader-ultra",
        "example-user/media-downloader-ultra",
        "owner/media-downloader-ultra",
        "replace-me/media-downloader-ultra",
        "todo/media-downloader-ultra",
        "changeme/media-downloader-ultra",
    }
)


def app_update_repo_is_placeholder(repo: str = "") -> bool:
    """True if `repo` (or APP_UPDATE_REPO when empty) is a placeholder
    that must be replaced before publishing a release.

    Cases treated as "placeholder" (all case-insensitive):
      * the empty string / whitespace-only - i.e. explicitly unset
      * any entry in PLACEHOLDER_APP_UPDATE_REPOS
      * anything of the form "<placeholder-username>/<this-app-name>"
        where <placeholder-username> is one of the tokens above

    Cases deliberately NOT treated as placeholder: a real repo whose
    owner happens to contain the word "user", or whose name happens to
    contain the word "media" - those are not signals, they're just
    common substrings of legitimate repo names, and matching on them
    would silently disable the update check for real users.

    Centralised here so utils.app_update_repo_configured() and any
    future caller (main.py's startup warning, a packaging-time check,
    a CI release script) all agree on what "configured" means. The
    previous check was a bare string compare living in utils.py
    against a *second* copy of the placeholder string, which is how
    the two could drift apart without anyone noticing."""
    candidate = (repo or APP_UPDATE_REPO or "").strip()
    if not candidate:
        return True
    lowered = candidate.lower().rstrip("/")
    if lowered in PLACEHOLDER_APP_UPDATE_REPOS:
        return True
    # "<placeholder-user>/<app-name>" with any of the placeholder owners
    # above but any casing / separator of the app-name half.
    owner, sep, name = lowered.partition("/")
    if sep and owner in {r.partition("/")[0] for r in PLACEHOLDER_APP_UPDATE_REPOS}:
        if name.replace("_", "-") == "media-downloader-ultra":
            return True
    return False


APP_UPDATE_CHANNELS = ["Stable", "Beta"]


APP_UPDATE_CHECK_INTERVAL_SECONDS = 86400


VIDEO_QUALITY_PRESETS = ["Best", "4320p", "2160p", "1440p", "1080p", "720p", "480p", "360p"]


# Audio output formats. The value is what's stored in settings ("audio_format")
# and shown in the combo; AUDIO_FORMAT_CODEC maps it to the
# FFmpegExtractAudio "preferredcodec" yt-dlp expects. "Auto" means keep
# the source audio exactly as downloaded (no conversion, no quality loss).
AUDIO_FORMAT_OPTIONS = ["Auto", "MP3", "M4A", "AAC", "Opus", "Vorbis", "FLAC", "WAV"]


AUDIO_FORMAT_CODEC = {
    "MP3": "mp3",
    "M4A": "m4a",
    "AAC": "aac",
    "Opus": "opus",
    "Vorbis": "vorbis",
    "FLAC": "flac",
    "WAV": "wav",
}


# Friendly video/audio codec labels the Simple-mode filter dropdowns and
# the Format Explorer show, mapped to the yt-dlp format-selector prefix
# used in a [vcodec^=...] / [acodec^=...] clause (utils.video_format_selector).
# "^=" is yt-dlp's "starts with" match, since real codec strings carry a
# profile/level suffix (avc1.640028, mp4a.40.2, etc.) that a plain "="
# would never match.
VCODEC_LABELS = ["H.264", "VP9", "AV1", "HEVC", "VP8"]


VCODEC_SELECTOR_PREFIX = {"H.264": "avc1", "VP9": "vp9", "AV1": "av01", "HEVC": "hev", "VP8": "vp8"}


ACODEC_LABELS = ["AAC", "Opus", "Vorbis", "MP3"]


ACODEC_SELECTOR_PREFIX = {"AAC": "mp4a", "Opus": "opus", "Vorbis": "vorbis", "MP3": "mp3"}


# Lossy formats take a bitrate; FLAC/WAV are lossless and Auto doesn't
# convert at all, so the bitrate picker is hidden for those.
AUDIO_FORMATS_WITH_BITRATE = {"MP3", "M4A", "AAC", "Opus", "Vorbis"}


# Codec "family" each format belongs to, used to decide whether a
# download's source stream can be copied instead of re-encoded (M4A is
# just AAC in an MP4 container, so M4A and AAC are the same family).
AUDIO_FORMAT_FAMILY = {
    "MP3": "mp3",
    "M4A": "aac",
    "AAC": "aac",
    "Opus": "opus",
    "Vorbis": "vorbis",
    "FLAC": "flac",
    "WAV": "wav",
}


# "Auto" = don't force a bitrate (keep the source's own quality).
AUDIO_BITRATES = [
    "Auto",
    "64 kbps",
    "96 kbps",
    "128 kbps",
    "160 kbps",
    "192 kbps",
    "256 kbps",
    "320 kbps",
]


# Kept under its old name: the persisted setting key is still "mp3_quality"
# (renaming it would need a settings migration for no user-visible gain),
# but it now applies to every lossy audio format, not just MP3.
MP3_QUALITIES = AUDIO_BITRATES


CONTAINER_OPTIONS = ["Auto", "MP4", "MKV", "WebM"]


URL_SCAN_DEBOUNCE_MS = 900


MAX_PLAYLIST_ENTRIES_TO_QUEUE = 300


URL_CACHE_TTL_SECONDS = 600  # re-check a link if it's been longer than this


# Above this many total playlist items in one "Add All to Queue" click,
# show a confirmation with an estimated total size / item count first,
# so a 300-video playlist doesn't silently start filling the disk.
PLAYLIST_DRY_RUN_THRESHOLD = 10


FILENAME_TEMPLATES = {
    "Title": "%(title)s.%(ext)s",
    "Title + ID": "%(title)s [%(id)s].%(ext)s",
    "Playlist Index + Title": "%(playlist_index)03d - %(title)s.%(ext)s",
}


# Item 52: auxiliary-file subfolders. When a checkbox in
# Settings → Downloads is on, the corresponding yt-dlp `paths` entry
# puts that artifact type in its own subfolder of the download folder.
# Keys match yt-dlp's `paths` option names exactly (see
# https://github.com/yt-dlp/yt-dlp#output-template).
AUX_SUBFOLDERS = {
    "subtitle": "Subs",
    "thumbnail": "Thumbnails",
    "infojson": "Metadata",
    "description": "Metadata",
}


FILENAME_FORMAT_OPTIONS = list(FILENAME_TEMPLATES.keys()) + ["Custom"]


SPEED_LIMIT_OPTIONS = ["Unlimited", "500 KB/s", "1 MB/s", "2 MB/s", "5 MB/s", "10 MB/s", "Custom"]


SPEED_LIMIT_MAP = {
    "Unlimited": None,
    "500 KB/s": 500 * 1024,
    "1 MB/s": 1024 * 1024,
    "2 MB/s": 2 * 1024 * 1024,
    "5 MB/s": 5 * 1024 * 1024,
    "10 MB/s": 10 * 1024 * 1024,
}


QUALITY_PRESETS = ["Best quality", "Best compatibility", "Smallest file", "1080p H.264", "4K", "Audio only"]


# Item 49: built-in "archive" profile. A "download preset bundle" in
# every sense the review asked for - it carries a full snapshot of the
# options-panel fields that make an archival download archive-worthy:
# best quality, subtitles, chapters, embedded metadata + thumbnail,
# info.json sidecar. Presented in the download-profile combo alongside
# user-saved profiles, distinguished by the "builtin:" id prefix so
# _apply_download_profile knows to load from this dict instead of the
# on-disk profile file.
BUILTIN_DOWNLOAD_PROFILES = {
    # Item 4: Podcast MP3 — small audio file, embedded metadata and
    # cover art, no sidecars. Matches the shape people actually want
    # for podcast episodes on a phone.
    "podcast_mp3": {
        "name": "Podcast MP3",
        "settings": {
            "media_type": "audio",
            "preferred_quality": "Best",
            "container": "Auto",
            "audio_format": "MP3",
            "mp3_quality": "128 kbps",
            "download_subs": False,
            "include_auto_captions": False,
            "download_thumb": True,
            "embed_metadata": True,
            "embed_chapters": False,
            "embed_thumb_in_file": True,
            "subtitle_delivery_mode": "sidecar",
            "thumbnail_format": "JPG",
            "write_infojson": False,
            "write_description": False,
            "save_comments": False,
            "avoid_overwrite": True,
            "advanced_formats": False,
        },
        "destination": "",
        "quick_preset": "Audio only",
        "format": {},
    },
    # Item 4: Phone-friendly MP4 — 720p H.264 + AAC in MP4. Plays on
    # every Android and iOS device without transcoding. Caps resolution
    # so file size stays reasonable on mobile data.
    "phone_mp4": {
        "name": "Phone-friendly MP4 (720p H.264)",
        "settings": {
            "media_type": "video",
            "preferred_quality": "720p",
            "container": "MP4",
            "download_subs": False,
            "include_auto_captions": False,
            "download_thumb": False,
            "embed_metadata": True,
            "embed_chapters": False,
            "embed_thumb_in_file": False,
            "subtitle_delivery_mode": "sidecar",
            "thumbnail_format": "Original",
            "write_infojson": False,
            "write_description": False,
            "save_comments": False,
            "avoid_overwrite": True,
            "advanced_formats": False,
        },
        "destination": "",
        "quick_preset": "Best compatibility",
        "format": {
            "vcodec": "H.264",
            "acodec": "AAC",
            "height": "720",
            "quality": "720p",
            "selector": "",
            "bitrate": "",
            "vbr": "",
            "fps": "",
            "format_id": "",
        },
    },
    "archive": {
        "name": "Archive (best + subs + chapters + info)",
        "settings": {
            "media_type": "video",
            "preferred_quality": "Best",
            "container": "MKV",
            "download_subs": True,
            "include_auto_captions": True,
            "sub_lang": "en,en-US,en-GB",
            "sub_format": "SRT",
            "download_thumb": True,
            "embed_metadata": True,
            "embed_chapters": True,
            "embed_thumb_in_file": False,
            "embed_subs": False,
            "subtitle_delivery_mode": "sidecar",
            "thumbnail_format": "Original",
            "write_infojson": True,
            "write_description": False,
            "avoid_overwrite": True,
        },
        "destination": "",
        "quick_preset": "Best quality",
        "format": {},
    },
    # PART 2: additional one-click presets. Each targets a distinct
    # real-world workflow that the existing three leave unserved.
    "music_mp3_320": {
        "name": "Music MP3 (320 kbps + cover)",
        "settings": {
            "media_type": "audio",
            "audio_format": "MP3",
            "mp3_quality": "320 kbps",
            "embed_metadata": True,
            "embed_thumb_in_file": True,
            "thumbnail_format": "JPG",
            "download_thumb": True,
            "avoid_overwrite": True,
        },
        "destination": "",
        "quick_preset": "Audio only",
        "format": {},
    },
    "podcast_mono": {
        "name": "Podcast (MP3 128 kbps)",
        "settings": {
            "media_type": "audio",
            "audio_format": "MP3",
            "mp3_quality": "128 kbps",
            "embed_metadata": True,
            "embed_thumb_in_file": True,
            "thumbnail_format": "JPG",
            "download_thumb": True,
            "avoid_overwrite": True,
        },
        "destination": "",
        "quick_preset": "Audio only",
        "format": {},
    },
    "archive_mp4": {
        "name": "Archive MP4 (best + subs + chapters + info)",
        "settings": {
            "media_type": "video",
            "preferred_quality": "Best",
            "container": "MP4",
            "download_subs": True,
            "include_auto_captions": True,
            "sub_lang": "en,en-US,en-GB",
            "sub_format": "SRT",
            "download_thumb": True,
            "embed_metadata": True,
            "embed_chapters": True,
            "embed_thumb_in_file": False,
            "subtitle_delivery_mode": "sidecar",
            "thumbnail_format": "Original",
            "write_infojson": True,
            "avoid_overwrite": True,
        },
        "destination": "",
        "quick_preset": "Best compatibility",
        "format": {},
    },
    "phone_mp4_small": {
        "name": "Phone-friendly MP4 (480p, smallest)",
        "settings": {
            "media_type": "video",
            "preferred_quality": "480p",
            "container": "MP4",
            "avoid_overwrite": True,
            "embed_metadata": True,
        },
        "destination": "",
        "quick_preset": "Smallest file",
        "format": {
            "quality": "480p",
            "height": "480",
            "vcodec": "H.264",
            "acodec": "AAC",
            "selector": "",
            "bitrate": "",
            "vbr": "",
            "fps": "",
            "format_id": "",
        },
    },
}


QUALITY_PRESET_MAP = {
    "Best quality": "bestvideo+bestaudio/best",
    "Best compatibility": "bestvideo[ext=mp4][vcodec^=avc1]+bestaudio[ext=m4a]/best[ext=mp4]",
    # Small on purpose: at most 480p video with low-bitrate audio; falls back to the smallest stream if nothing fits.
    "Smallest file": "bestvideo[height<=480]+bestaudio[abr<=?96]/best[height<=480]/worst",
    "1080p H.264": "bestvideo[height<=1080][vcodec^=avc1]+bestaudio/best[height<=1080]",
    # Renamed from "4K HDR" - the selector below only caps *height* at
    # 2160, it doesn't require an HDR dynamic range. The preset did
    # pick the best 4K stream when the source had one, but a
    # non-HDR 4K source was equally eligible, so the label was
    # misleading on any site that publishes both.
    "4K": "bestvideo[height<=2160]+bestaudio/best[height<=2160]",
}


# Preset names that were renamed and are still persisted in saved
# download profiles from earlier versions. normalize_quality_preset
# maps them forward so a profile saved under "4K HDR" continues to
# resolve to the same selector instead of silently falling back to
# "Recommended" the next time it's applied.
LEGACY_QUALITY_PRESET_ALIASES = {
    "4K HDR": "4K",
}


def normalize_quality_preset(name: str) -> str:
    """Map an old preset name to its current form. Unknown names pass
    through unchanged, so this is safe to call unconditionally on
    values read out of saved profiles or settings files."""
    return LEGACY_QUALITY_PRESET_ALIASES.get(name, name)


FOLDER_STRUCTURE_OPTIONS = ["Flat (all in one folder)", "By type (Videos/Audio)", "By website"]


# Which finished downloads automatic verification applies to.
VERIFY_SCOPE_OPTIONS = ["All media", "Video only", "Audio only"]


VIRUS_SCAN_OPTIONS = ["Risky files", "All files", "Off"]  # keep in step with core/processing/scanner.py


# Item 51: auto-categorisation. The category names are also the
# subfolder names when `categorize_enabled` is on. "other" is the
# catch-all bucket; it still gets a subfolder when the feature is
# enabled (users can rename it to e.g. "Misc" in settings).
CONTENT_CATEGORIES = ["music", "podcast", "tutorial", "other"]


DEFAULT_CATEGORY_FOLDERS = {
    "music": "Music",
    "podcast": "Podcasts",
    "tutorial": "Tutorials",
    "other": "Other",
}


SUBTITLE_FORMAT_OPTIONS = ["SRT", "VTT", "ASS"]


# Download priorities: higher-priority queued items are started before
# lower-priority ones; ties keep the original queue (FIFO) order.
PRIORITY_LEVELS = ["High", "Normal", "Low"]


PRIORITY_RANK = {"High": 0, "Normal": 1, "Low": 2}


# Auto-retry backoff for transient failures: each successive retry waits
# twice as long as the previous one.
RETRY_BACKOFF_BASE_SECONDS = 2.0


RETRY_CATEGORY_KEYS = {
    "network": "retry_network",
    "proxy": "retry_network",
    # A name that does not resolve is retried like any network fault: with no connection at all the same message appears.
    "host_not_found": "retry_network",
    "http": "retry_http",
    # rate_limit: HTTP 429 and its textual variants were given their
    # own category (see utils._CATEGORY_RULES) so the error banner can
    # give the user a distinct "wait a few minutes" suggestion. Before
    # that split, 429 fell under "http" and retried under the
    # "Retry HTTP" toggle; keep that association here so the retry
    # scheduler still honours the same user setting. Without this
    # entry, _complete_download sees retry_key=None and refuses to
    # schedule a retry, and _auto_retry_item re-derives the same
    # dead-end - a 429 became permanently non-retryable despite the
    # category declaring retryable=True.
    "rate_limit": "retry_http",
    "timeout": "retry_timeout",
    "extraction": "retry_extraction",
    "fragment": "retry_fragments",
    "postprocessing": "retry_postprocessing",
    # Item 8: a stalled download (no byte progress for the timeout
    # window) is a distinct failure category so users can retry it
    # independently of network/timeout retries.
    "stalled": "retry_stalled",
}


# M24.1: keys that make up a retry policy. Used by main.py when a
# historical download-settings snapshot seeds a clone / redownload: the
# snapshot's "panel" dict contains the retry fields (because
# OptionsPanel.current_settings_dict() flattens retry_policy() into it)
# but also media_type, container, preferred_quality, aria2c_connections,
# and so on. Passing the whole panel as retry_policy produced a
# semantically-polluted item["retry_policy"] that then round-tripped
# through the plaintext queue-state file unfiltered (retry_policy is not
# covered by persistence._scrub_download_settings). Filtering to this
# set keeps only the fields the retry scheduler and _retry_delay read.
RETRY_POLICY_KEYS = frozenset(
    {
        "max_retries",
        "retry_network",
        "retry_http",
        "retry_timeout",
        "retry_extraction",
        "retry_fragments",
        "retry_postprocessing",
        # Item 8: stalled-download retries. Kept out of the "network"
        # bucket because a stall can happen on a perfectly healthy
        # connection (a broken CDN edge, a hung segment server) and a
        # user may want stalled retries without network retries.
        "retry_stalled",
        "retry_delay_seconds",
        "retry_delay_schedule",
        "retry_exponential",
        "resume_partial_downloads",
    }
)


QUEUE_FILTER_DEBOUNCE_MS = 250


# The History page's search box. Same reasoning as QUEUE_FILTER_DEBOUNCE_MS:
# the filter is per-keystroke, and rebuilding every card widget on every
# keypress gets visibly laggy on a history with a few hundred entries.
HISTORY_SEARCH_DEBOUNCE_MS = 250


# Stop starting new downloads when the destination drive has less free
# space than this; already-running downloads are not touched.
MIN_FREE_DISK_BYTES = 500 * 1024 * 1024


WATCH_FOLDER_POLL_MS = 3000


WATCH_FOLDER_URL_RE = re.compile(r"https?://[^\s<>\"']+")


UNDO_BAR_HIDE_MS = 10000


# Item 19: thumbnail output format.
THUMBNAIL_FORMAT_OPTIONS = ["Original", "JPG", "PNG"]


# Item 20: subtitle delivery modes.
#   "sidecar"  - save as separate .srt/.vtt next to the media file
#   "embed"    - attach as a soft track (MKV/MP4 only; ignored for audio)
#   "burn_in"  - re-encode the video with subtitles permanently visible
SUBTITLE_DELIVERY_MODES = ["sidecar", "embed", "burn_in"]

# F34: what a job fetches. "media" is the normal download; "subtitles" and "thumbnail" save only that
# file next to where the media would have gone (yt-dlp `skip_download`), with no media file at all.
DOWNLOAD_SCOPES = ["media", "subtitles", "thumbnail"]

# F33: the proxy policy choices ("auto" = a configured proxy is required, none means direct).
PROXY_POLICIES = ["auto", "direct", "required", "prefer_direct", "prefer_proxy"]


# SponsorBlock category presets -> yt-dlp sponsorblock_remove values.
SPONSORBLOCK_PRESETS = [
    "Sponsors only",
    "Sponsors + intros/outros",
    "Sponsors + self-promo + interaction",
    "Everything skippable",
]


SPONSORBLOCK_PRESET_MAP = {
    "Sponsors only": ["sponsor"],
    "Sponsors + intros/outros": ["sponsor", "intro", "outro"],
    "Sponsors + self-promo + interaction": ["sponsor", "selfpromo", "interaction"],
    "Everything skippable": [
        "sponsor",
        "intro",
        "outro",
        "selfpromo",
        "interaction",
        "preview",
        "music_offtopic",
        "filler",
    ],
}


COMMON_LANGUAGES = [
    "en",
    "es",
    "fr",
    "de",
    "it",
    "pt",
    "pt-BR",
    "ru",
    "ja",
    "ko",
    "zh-Hans",
    "zh-Hant",
    "ar",
    "hi",
    "nl",
    "pl",
    "tr",
    "vi",
    "th",
    "sv",
    "da",
    "fi",
    "no",
    "cs",
    "el",
    "hu",
    "ro",
    "sk",
    "uk",
    "bg",
    "hr",
    "ca",
    "tl",
    "ms",
    "id",
    "fa",
    "he",
    "ta",
    "te",
    "ur",
    "bn",
    "sr",
    "sl",
    "lt",
    "lv",
    "et",
]


# Display names for the subtitle-language picker (SubtitleLanguagesDialog).
# Every entry in COMMON_LANGUAGES must have one - enforced by a unit test.
LANGUAGE_NAMES = {
    "en": "English",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "it": "Italian",
    "pt": "Portuguese",
    "pt-BR": "Portuguese (Brazil)",
    "ru": "Russian",
    "ja": "Japanese",
    "ko": "Korean",
    "zh-Hans": "Chinese (Simplified)",
    "zh-Hant": "Chinese (Traditional)",
    "ar": "Arabic",
    "hi": "Hindi",
    "nl": "Dutch",
    "pl": "Polish",
    "tr": "Turkish",
    "vi": "Vietnamese",
    "th": "Thai",
    "sv": "Swedish",
    "da": "Danish",
    "fi": "Finnish",
    "no": "Norwegian",
    "cs": "Czech",
    "el": "Greek",
    "hu": "Hungarian",
    "ro": "Romanian",
    "sk": "Slovak",
    "uk": "Ukrainian",
    "bg": "Bulgarian",
    "hr": "Croatian",
    "ca": "Catalan",
    "tl": "Filipino",
    "ms": "Malay",
    "id": "Indonesian",
    "fa": "Persian",
    "he": "Hebrew",
    "ta": "Tamil",
    "te": "Telugu",
    "ur": "Urdu",
    "bn": "Bengali",
    "sr": "Serbian",
    "sl": "Slovenian",
    "lt": "Lithuanian",
    "lv": "Latvian",
    "et": "Estonian",
}


ERROR_CATEGORIES = {
    "virus": {
        "patterns": ["virus scan ("],
        "icon": "\U0001f6e1",
        "title": "Virus Found",
        "suggestion": "The file was flagged by your antivirus. Don't open it. Delete it, or download it from another source.",
        "retryable": False,
    },
    "unsupported": {
        "patterns": ["unsupported url", "unsupported site", "no extractor", "not supported"],
        "icon": "\u274c",
        "title": "Unsupported URL",
        "suggestion": "This site or URL format is not supported by yt-dlp.",
        "retryable": False,
    },
    "host_not_found": {
        "patterns": ["failed to resolve", "name or service not known", "getaddrinfo failed"],
        "icon": "\U0001f50d",
        "title": "Site Not Found",
        "suggestion": (
            "No site was found at this address. Check the link for a typing mistake. "
            "If other sites do not open either, check your internet connection."
        ),
        "retryable": True,
    },
    "network": {
        "patterns": ["network", "connection", "unreachable", "reset", "refused", "dns", "ssl", "certificate"],
        "icon": "\u26a0",
        "title": "Network Error",
        "suggestion": "Check your internet connection and try again.",
        "retryable": True,
    },
    "timeout": {
        "patterns": ["timed out", "timeout", "time-out"],
        "icon": "\u23f1",
        "title": "Timeout",
        "suggestion": "The request timed out; retry after checking the network or proxy.",
        "retryable": True,
    },
    "age_restricted": {
        "patterns": ["age-restricted", "confirm your age"],
        "icon": "\U0001f51e",
        "title": "Age Restricted",
        "suggestion": (
            "This video requires age verification. Save cookies from a "
            "logged-in session via Tools → Cookie Profiles, then pick "
            "the profile in Advanced options → Authentication."
        ),
        "retryable": False,
    },
    "drm": {
        "patterns": ["protected by drm", "widevine", "playready"],
        "icon": "\U0001f6a7",
        "title": "DRM Protected",
        "suggestion": (
            "This content is protected by DRM (Widevine/PlayReady). "
            "yt-dlp can't decrypt it - try a different source or a "
            "site that serves the media without DRM."
        ),
        "retryable": False,
    },
    "expired_url": {
        "patterns": ["url has expired", "session has expired"],
        "icon": "\u231b",
        "title": "URL Expired",
        "suggestion": (
            "The signed URL for this link has expired. Re-check the "
            "link (paste it again or click Retry) to get a fresh one."
        ),
        "retryable": False,
    },
    "rate_limit": {
        "patterns": ["http error 429", "too many requests", "rate limit"],
        "icon": "\u23f3",
        "title": "Rate Limited",
        "suggestion": (
            "The server is rate-limiting requests. Wait a few minutes "
            "before retrying, or reduce the parallel-downloads setting."
        ),
        "retryable": True,
    },
    "login": {
        "patterns": ["login required", "sign in", "authentication", "private video", "members only"],
        "icon": "\U0001f512",
        "title": "Login Required",
        "suggestion": "This content requires authentication. Try providing cookies.",
        "retryable": False,
    },
    "unavailable": {
        "patterns": ["video unavailable", "removed", "deleted", "not available", "does not exist", "404"],
        "icon": "\U0001f6ab",
        "title": "Video Unavailable",
        "suggestion": "This video has been removed or is no longer available.",
        "retryable": False,
    },
    "region": {
        "patterns": ["region", "country", "blocked", "restricted", "not available in your country"],
        "icon": "\U0001f30d",
        "title": "Region Restricted",
        "suggestion": "This content is not available in your region. A VPN may help.",
        "retryable": False,
    },
    "ffmpeg": {
        "patterns": ["ffmpeg", "ffprobe", "merge", "conversion failed", "remux"],
        "icon": "\U0001f4e6",
        "title": "FFmpeg Error",
        "suggestion": "FFmpeg is missing or failed. Check the Dependencies dialog.",
        "retryable": False,
    },
    "postprocessing": {
        "patterns": ["postprocessing", "post-processing", "postprocessor", "post-processor"],
        "icon": "\u2699",
        "title": "Post-processing Error",
        "suggestion": "A post-processing step failed; check FFmpeg and output permissions.",
        "retryable": True,
    },
    # Reachable only via an explicit category_override passed to
    # categorize_error (see QueueManager._complete_download). No entry
    # in utils._CATEGORY_RULES because a verification failure doesn't
    # have a distinguishing substring - the ffmpeg decode error
    # underneath can look like any of the other categories, and a
    # "timeout" or "connection reset" in that error used to make the
    # failure look retryable. The override exists to say "no, this is
    # a verification failure, do not auto-retry."
    "verification": {
        "patterns": [],
        "icon": "\U0001f50d",
        "title": "Verification Failed",
        "suggestion": (
            "The downloaded file failed the post-download decode check. "
            "The source may be corrupt or the download may be truncated. "
            "Try downloading again from the source, or pick a different "
            "format. Automatic retries are disabled for this category "
            "because re-downloading the same source usually produces the "
            "same result."
        ),
        "retryable": False,
    },
    # Item 8: our own synthetic error, emitted by
    # queue_manager._check_for_stalls when a download hasn't moved
    # bytes for longer than the stall timeout. Distinguishing it from
    # "timeout" matters because:
    #   * the *cause* differs (a stalled TCP read reports a timeout;
    #     a stalled stream just stops reporting bytes with no error),
    #   * a stall is safer to auto-retry than a timeout: retrying a
    #     stalled download resumes the same .part file with `continuedl`
    #     rather than re-opening the TCP socket from scratch.
    "stalled": {
        "patterns": [],
        "icon": "\u23f8",
        "title": "Download Stalled",
        "suggestion": (
            "The download stopped making progress for too long. "
            "Retrying usually resolves a stalled connection - partial "
            "data is kept so the retry resumes where it left off."
        ),
        "retryable": True,
    },
    "fragment": {
        "patterns": ["fragment", "segment", "dash fragment", "hls fragment"],
        "icon": "\u2699",
        "title": "Fragment Error",
        "suggestion": "A media fragment failed; retrying may recover a transient segment error.",
        "retryable": True,
    },
    "http": {
        "patterns": [
            "http error",
            "http status",
            "http 408",
            "http 403",
            "http 429",
            "http 500",
            "http 502",
            "http 503",
            "http 504",
            "status code 429",
            "status code 5",
            "status code 403",
        ],
        "icon": "\u26a0",
        "title": "HTTP Error",
        "suggestion": "The server returned an HTTP error; retrying may succeed if it is temporary.",
        "retryable": True,
    },
    "extraction": {
        # L27: "403" and "429" used to be listed here. They have no
        # effect — utils.categorize_error does the actual matching via
        # its own ordered _CATEGORY_RULES table, where the "http"
        # category (checked earlier) owns 403/429. The patterns here
        # are documentation-only; keeping them accurate avoids
        # misleading a future contributor into thinking extraction
        # handles client errors or rate limits.
        "patterns": ["extract", "parse", "decode", "format", "manifest"],
        "icon": "\u2699",
        "title": "Extraction Error",
        "suggestion": "Failed to extract video info. The site may have changed.",
        "retryable": True,
    },
    "disk": {
        "patterns": ["disk full", "no space", "permission denied", "read-only"],
        "icon": "\U0001f4be",
        "title": "Disk Error",
        "suggestion": "Check disk space and permissions for the download folder.",
        "retryable": False,
    },
}


# L25: DownloadStatus (a str-based Enum) used to live here but was
# never referenced outside this module. Every status comparison across
# queue_manager, queue_widget, history_widget, group_tracker,
# persistence, and main uses plain strings directly. The enum was also
# incomplete — it lacked a Verifying member, which is a first-class
# status in the queue. Half-migrated enums are worse than no enum:
# they invite a future contributor to "just start using it" and
# silently reintroduce the missing-member bug. VALID_QUEUE_STATUSES
# below is the useful replacement — a single canonical frozenset any
# future code can reference when it currently hand-rolls the same
# literal list.
VALID_QUEUE_STATUSES = frozenset(
    {
        "Queued",
        "Downloading",
        "Verifying",
        "Paused",
        "Done",
        "Failed",
        "Canceled",
    }
)


# ---------------------------------------------------------------------------
# Material 3 Expressive tonal palettes
#
# Keys map onto M3 roles:
#   bg               -> surface
#   surface          -> surface-container-low  (cards / fields)
#   surface_high     -> surface-container-high (raised rows, tabs)
#   fg / muted       -> on-surface / on-surface-variant
#   border           -> outline-variant
#   accent           -> primary,   accent_fg  -> on-primary
#   container        -> primary-container, on_container -> on-primary-container
#   tertiary         -> tertiary-container accents for chips/badges
# ---------------------------------------------------------------------------
THEMES = {
    "light": dict(
        bg="#FEF7FF",
        surface="#F7F2FA",
        surface_high="#ECE6F0",
        fg="#1D1B20",
        muted="#49454F",
        border="#CAC4D0",
        accent="#6750A4",
        accent_hover="#7965B2",
        accent_fg="#FFFFFF",
        container="#EADDFF",
        on_container="#21005D",
        secondary_container="#E8DEF8",
        on_secondary_container="#1D192B",
        tertiary="#FFD8E4",
        on_tertiary="#31111D",
        success="#146C2E",
        danger="#B3261E",
        danger_hover="#8C1D18",
        warning="#8A5100",
        select_fg="#FFFFFF",
        # --- Material 3 roles added for the redesign (existing keys unchanged) ---
        surface_container_lowest="#FFFFFF",
        surface_container_low="#F7F2FA",
        surface_container="#F3EDF7",
        surface_container_high="#ECE6F0",
        surface_container_highest="#E6E0E9",
        surface_dim="#DED8E1",
        surface_bright="#FEF7FF",
        on_surface="#1D1B20",
        on_surface_variant="#49454F",
        outline="#79747E",
        outline_variant="#CAC4D0",
        primary="#6750A4",
        on_primary="#FFFFFF",
        primary_container="#EADDFF",
        on_primary_container="#21005D",
        error="#B3261E",
        on_error="#FFFFFF",
        error_container="#F9DEDC",
        on_error_container="#410E0B",
        inverse_surface="#322F35",
        inverse_on_surface="#F5EFF7",
        inverse_primary="#D0BCFF",
        scrim="#000000",
        shadow="#000000",
    ),
    "dark": dict(
        bg="#141218",
        surface="#1D1B20",
        surface_high="#2B2930",
        fg="#E6E0E9",
        muted="#CAC4D0",
        border="#49454F",
        accent="#D0BCFF",
        accent_hover="#B69DF8",
        accent_fg="#381E72",
        container="#4F378B",
        on_container="#EADDFF",
        secondary_container="#4A4458",
        on_secondary_container="#E8DEF8",
        tertiary="#633B48",
        on_tertiary="#FFD8E4",
        success="#6DD58C",
        danger="#F2B8B5",
        danger_hover="#E19C99",
        warning="#F5BD6F",
        select_fg="#381E72",
        # --- Material 3 roles added for the redesign (existing keys unchanged) ---
        surface_container_lowest="#0F0D13",
        surface_container_low="#1D1B20",
        surface_container="#211F26",
        surface_container_high="#2B2930",
        surface_container_highest="#36343B",
        surface_dim="#141218",
        surface_bright="#3B383E",
        on_surface="#E6E0E9",
        on_surface_variant="#CAC4D0",
        outline="#938F99",
        outline_variant="#49454F",
        primary="#D0BCFF",
        on_primary="#381E72",
        primary_container="#4F378B",
        on_primary_container="#EADDFF",
        error="#F2B8B5",
        on_error="#601410",
        error_container="#8C1D18",
        on_error_container="#F9DEDC",
        inverse_surface="#E6E0E9",
        inverse_on_surface="#322F35",
        inverse_primary="#6750A4",
        scrim="#000000",
        shadow="#000000",
    ),
}
