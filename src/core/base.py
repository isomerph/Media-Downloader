"""Base: constants, i18n, events, scheduler, timer, design_tokens, pyenv, bandwidth_schedule, dynamic_color, persistence, subscriptions, site_profiles.

Merged from separate modules; each section keeps its original name in the banner."""

from __future__ import annotations
import colorsys
import functools
import json
from contextlib import contextmanager
import sqlite3
import logging
import math
import os
import re
import shutil
import sys
import threading
import time
import uuid
from datetime import datetime, time as dtime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urlparse


# ============================================================================
# constants - Constants, enums, and static configuration for Media Downloader Ultra.
# ============================================================================

# ---------------------------------------------------------------------------
# Configuration & Constants
# ---------------------------------------------------------------------------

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
DEFAULT_STALL_TIMEOUT_SECONDS = 90

# Phase 5 items 1-2: bandwidth scheduling defaults. Both are
# empty by default so no behavioural change until the user opts in.
DEFAULT_BANDWIDTH_SCHEDULES: list = []
DEFAULT_PER_SITE_SPEED_LIMITS: dict = {}

# Phase 5 item 8: queue completion action. "none" is the safe
# default so a fresh install never shuts down a machine unasked.
COMPLETION_ACTIONS = ["none", "sleep", "shutdown"]
DEFAULT_COMPLETION_ACTION = "none"
DEFAULT_COMPLETION_ACTION_DELAY_SECONDS = 60

# Phase 7 item 11: remote notification webhook. The user configures a
# URL that receives a small JSON payload on selected events. HTTPS-only
# (enforced in persistence.validate_settings) so a webhook URL can't
# leak titles/URLs in cleartext. The URL itself is treated as a secret -
# Discord/Slack/Teams webhook URLs contain their own auth token, and a
# file that leaks the URL lets anyone post messages as the user.
WEBHOOK_EVENTS = ["per_download", "queue_complete", "queue_failed"]
DEFAULT_WEBHOOK_EVENTS: list = []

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
SAFE_TO_OPEN_EXTENSIONS = frozenset({
    # Video
    ".mp4", ".mkv", ".webm", ".mov", ".avi", ".flv", ".m4v", ".ts",
    ".wmv", ".mpg", ".mpeg", ".3gp", ".ogv",
    # Audio
    ".mp3", ".m4a", ".aac", ".opus", ".ogg", ".oga", ".flac", ".wav",
    ".wma",
    # Images
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tiff",
    # Documents / sidecar files
    ".txt", ".md", ".log", ".json", ".csv", ".srt", ".vtt", ".ass",
    ".sub", ".pdf",
})

# Binaries (ffmpeg, ffprobe, aria2c, deno) are looked up in this order
# at runtime by utils._binary_search_dirs:
#   1. $MD_BIN_DIR (set this to point at a specific folder)
#   2. <project root>/bin and <project root>
#   3. <PyInstaller _MEIPASS>/bin and <exe dir> (frozen builds only)
#   4. ~/Downloads/bin and ~/Downloads
#   5. ~/bin
#   6. /usr/local/bin, /opt/homebrew/bin (POSIX)
#   7. PATH (via shutil.which)
# Setting MD_BIN_DIR is the escape hatch for any location not covered
# above (e.g. a network share).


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
COOKIE_PROFILE_FILE_OPTION = COOKIE_PROFILE_SOURCE_OPTIONS[0]      # the one entry that means "a cookies.txt file"
COOKIE_PROFILE_BROWSER_MAP = {
    "Chrome": "chrome", "Firefox": "firefox", "Edge": "edge", "Brave": "brave", "Safari": "safari",
}

APP_NAME = "Media Downloader Ultra"
__version__ = "0.1.0"
SETTINGS_SCHEMA_VERSION = 1

# ---------------------------------------------------------------------------
# App self-update
#
# Separate from yt-dlp's own auto-update. Points at a GitHub repo
# publishing releases; "Beta" includes prereleases, "Stable" only full
# releases.
#
# RELEASE BLOCKER (H16): APP_UPDATE_REPO below is a *placeholder*.
# Before publishing a release, replace it with the real "owner/repo"
# slug - e.g. "SomeUser/media-downloader-ultra" - and verify a tagged
# release with a .zip asset exists there. Until that's done:
#
#   * app_update_repo_is_placeholder() returns True
#   * utils.app_update_repo_configured() returns False
#   * main.py logs a warning at startup and skips the network check
#
# The previous implementation of the placeholder check lived in
# utils.py as a single exact-string comparison against a private copy
# of this constant. If this constant was ever edited even slightly -
# different username, trailing slash, casing - that check silently
# stopped matching and the app began hitting a nonexistent GitHub repo
# on every startup check, 404ing quietly. Detection is now centralised
# here (see PLACEHOLDER_APP_UPDATE_REPOS + app_update_repo_is_placeholder
# below), matched case-insensitively against a small set of known
# placeholder spellings, so the guard can't be defeated by a trivial
# edit to this line.
# ---------------------------------------------------------------------------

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
PLACEHOLDER_APP_UPDATE_REPOS = frozenset({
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
})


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

VIDEO_QUALITY_PRESETS = ["Best", "2160p", "1440p", "1080p", "720p", "480p", "360p"]

# Audio output formats. The value is what's stored in settings ("audio_format")
# and shown in the combo; AUDIO_FORMAT_CODEC maps it to the
# FFmpegExtractAudio "preferredcodec" yt-dlp expects. "Auto" means keep
# the source audio exactly as downloaded (no conversion, no quality loss).
AUDIO_FORMAT_OPTIONS = ["Auto", "MP3", "M4A", "AAC", "Opus", "Vorbis", "FLAC", "WAV"]
AUDIO_FORMAT_CODEC = {
    "MP3": "mp3", "M4A": "m4a", "AAC": "aac", "Opus": "opus",
    "Vorbis": "vorbis", "FLAC": "flac", "WAV": "wav",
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
    "MP3": "mp3", "M4A": "aac", "AAC": "aac", "Opus": "opus",
    "Vorbis": "vorbis", "FLAC": "flac", "WAV": "wav",
}
# "Auto" = don't force a bitrate (keep the source's own quality).
AUDIO_BITRATES = [
    "Auto", "64 kbps", "96 kbps", "128 kbps", "160 kbps", "192 kbps", "256 kbps", "320 kbps",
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
    "Smallest file": "bestvideo[height<=720]+bestaudio/best[height<=720]",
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
VIRUS_SCAN_OPTIONS = ["Risky files", "All files", "Off"]      # keep in step with core/scanner.py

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
# twice as long as the previous one, capped at the max.
RETRY_BACKOFF_BASE_SECONDS = 2.0
RETRY_BACKOFF_MAX_SECONDS = 60.0
RETRY_CATEGORY_KEYS = {
    "network": "retry_network",
    "proxy": "retry_network",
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
RETRY_POLICY_KEYS = frozenset({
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
    "resume_partial_downloads",
})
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
        "sponsor", "intro", "outro", "selfpromo", "interaction",
        "preview", "music_offtopic", "filler",
    ],
}

COMMON_LANGUAGES = [
    "en", "es", "fr", "de", "it", "pt", "pt-BR", "ru", "ja", "ko", "zh-Hans", "zh-Hant",
    "ar", "hi", "nl", "pl", "tr", "vi", "th", "sv", "da", "fi", "no", "cs", "el",
    "hu", "ro", "sk", "uk", "bg", "hr", "ca", "tl", "ms", "id", "fa", "he", "ta", "te",
    "ur", "bn", "sr", "sl", "lt", "lv", "et",
]

# Display names for the subtitle-language picker (SubtitleLanguagesDialog).
# Every entry in COMMON_LANGUAGES must have one - enforced by a unit test.
LANGUAGE_NAMES = {
    "en": "English", "es": "Spanish", "fr": "French", "de": "German", "it": "Italian",
    "pt": "Portuguese", "pt-BR": "Portuguese (Brazil)", "ru": "Russian", "ja": "Japanese",
    "ko": "Korean", "zh-Hans": "Chinese (Simplified)", "zh-Hant": "Chinese (Traditional)",
    "ar": "Arabic", "hi": "Hindi", "nl": "Dutch", "pl": "Polish", "tr": "Turkish",
    "vi": "Vietnamese", "th": "Thai", "sv": "Swedish", "da": "Danish", "fi": "Finnish",
    "no": "Norwegian", "cs": "Czech", "el": "Greek", "hu": "Hungarian", "ro": "Romanian",
    "sk": "Slovak", "uk": "Ukrainian", "bg": "Bulgarian", "hr": "Croatian", "ca": "Catalan",
    "tl": "Filipino", "ms": "Malay", "id": "Indonesian", "fa": "Persian", "he": "Hebrew",
    "ta": "Tamil", "te": "Telugu", "ur": "Urdu", "bn": "Bengali", "sr": "Serbian",
    "sl": "Slovenian", "lt": "Lithuanian", "lv": "Latvian", "et": "Estonian",
}

ERROR_CATEGORIES = {
    "virus": {
        "patterns": ["virus scan ("],
        "icon": "\U0001f6e1", "title": "Virus Found",
        "suggestion": "The file was flagged by your antivirus. Don't open it. Delete it, or download it from another source.",
        "retryable": False,
    },
    "unsupported": {
        "patterns": ["unsupported url", "unsupported site", "no extractor", "not supported"],
        "icon": "\u274c", "title": "Unsupported URL",
        "suggestion": "This site or URL format is not supported by yt-dlp.",
        "retryable": False,
    },
    "network": {
        "patterns": ["network", "connection", "unreachable", "reset", "refused", "dns", "ssl", "certificate"],
        "icon": "\u26a0", "title": "Network Error",
        "suggestion": "Check your internet connection and try again.",
        "retryable": True,
    },
    "timeout": {
        "patterns": ["timed out", "timeout", "time-out"],
        "icon": "\u23f1", "title": "Timeout",
        "suggestion": "The request timed out; retry after checking the network or proxy.",
        "retryable": True,
    },
    "age_restricted": {
        "patterns": ["age-restricted", "confirm your age"],
        "icon": "\U0001f51e", "title": "Age Restricted",
        "suggestion": (
            "This video requires age verification. Save cookies from a "
            "logged-in session via Tools → Cookie Profiles, then pick "
            "the profile in Advanced options → Authentication."
        ),
        "retryable": False,
    },
    "drm": {
        "patterns": ["protected by drm", "widevine", "playready"],
        "icon": "\U0001f6a7", "title": "DRM Protected",
        "suggestion": (
            "This content is protected by DRM (Widevine/PlayReady). "
            "yt-dlp can't decrypt it - try a different source or a "
            "site that serves the media without DRM."
        ),
        "retryable": False,
    },
    "expired_url": {
        "patterns": ["url has expired", "session has expired"],
        "icon": "\u231b", "title": "URL Expired",
        "suggestion": (
            "The signed URL for this link has expired. Re-check the "
            "link (paste it again or click Retry) to get a fresh one."
        ),
        "retryable": False,
    },
    "rate_limit": {
        "patterns": ["http error 429", "too many requests", "rate limit"],
        "icon": "\u23f3", "title": "Rate Limited",
        "suggestion": (
            "The server is rate-limiting requests. Wait a few minutes "
            "before retrying, or reduce the parallel-downloads setting."
        ),
        "retryable": True,
    },
    "login": {
        "patterns": ["login required", "sign in", "authentication", "private video", "members only"],
        "icon": "\U0001f512", "title": "Login Required",
        "suggestion": "This content requires authentication. Try providing cookies.",
        "retryable": False,
    },
    "unavailable": {
        "patterns": ["video unavailable", "removed", "deleted", "not available", "does not exist", "404"],
        "icon": "\U0001f6ab", "title": "Video Unavailable",
        "suggestion": "This video has been removed or is no longer available.",
        "retryable": False,
    },
    "region": {
        "patterns": ["region", "country", "blocked", "restricted", "not available in your country"],
        "icon": "\U0001f30d", "title": "Region Restricted",
        "suggestion": "This content is not available in your region. A VPN may help.",
        "retryable": False,
    },
    "ffmpeg": {
        "patterns": ["ffmpeg", "ffprobe", "merge", "conversion failed", "remux"],
        "icon": "\U0001f4e6", "title": "FFmpeg Error",
        "suggestion": "FFmpeg is missing or failed. Check the Dependencies dialog.",
        "retryable": False,
    },
    "postprocessing": {
        "patterns": ["postprocessing", "post-processing", "postprocessor", "post-processor"],
        "icon": "\u2699", "title": "Post-processing Error",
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
        "icon": "\u2699", "title": "Fragment Error",
        "suggestion": "A media fragment failed; retrying may recover a transient segment error.",
        "retryable": True,
    },
    "http": {
        "patterns": [
            "http error", "http status", "http 408", "http 403", "http 429",
            "http 500", "http 502", "http 503", "http 504", "status code 429",
            "status code 5", "status code 403",
        ],
        "icon": "\u26a0", "title": "HTTP Error",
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
        "icon": "\u2699", "title": "Extraction Error",
        "suggestion": "Failed to extract video info. The site may have changed.",
        "retryable": True,
    },
    "disk": {
        "patterns": ["disk full", "no space", "permission denied", "read-only"],
        "icon": "\U0001f4be", "title": "Disk Error",
        "suggestion": "Check disk space and permissions for the download folder.",
        "retryable": False,
    },
}

TRANSIENT_ERROR_TYPES = {"network", "http", "timeout", "extraction", "fragment", "postprocessing"}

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
VALID_QUEUE_STATUSES = frozenset({
    "Queued", "Downloading", "Verifying", "Paused",
    "Done", "Failed", "Canceled",
})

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
        bg="#FEF7FF", surface="#F7F2FA", surface_high="#ECE6F0", fg="#1D1B20",
        muted="#49454F", border="#CAC4D0",
        accent="#6750A4", accent_hover="#7965B2", accent_fg="#FFFFFF",
        container="#EADDFF", on_container="#21005D",
        secondary_container="#E8DEF8", on_secondary_container="#1D192B",
        tertiary="#FFD8E4", on_tertiary="#31111D",
        success="#146C2E", danger="#B3261E", danger_hover="#8C1D18",
        warning="#8A5100", select_fg="#FFFFFF",
        # --- Material 3 roles added for the redesign (existing keys unchanged) ---
        surface_container_lowest="#FFFFFF", surface_container_low="#F7F2FA",
        surface_container="#F3EDF7", surface_container_high="#ECE6F0",
        surface_container_highest="#E6E0E9", surface_dim="#DED8E1", surface_bright="#FEF7FF",
        on_surface="#1D1B20", on_surface_variant="#49454F",
        outline="#79747E", outline_variant="#CAC4D0",
        primary="#6750A4", on_primary="#FFFFFF",
        primary_container="#EADDFF", on_primary_container="#21005D",
        error="#B3261E", on_error="#FFFFFF",
        error_container="#F9DEDC", on_error_container="#410E0B",
        inverse_surface="#322F35", inverse_on_surface="#F5EFF7", inverse_primary="#D0BCFF",
        scrim="#000000", shadow="#000000",
    ),
    "dark": dict(
        bg="#141218", surface="#1D1B20", surface_high="#2B2930", fg="#E6E0E9",
        muted="#CAC4D0", border="#49454F",
        accent="#D0BCFF", accent_hover="#B69DF8", accent_fg="#381E72",
        container="#4F378B", on_container="#EADDFF",
        secondary_container="#4A4458", on_secondary_container="#E8DEF8",
        tertiary="#633B48", on_tertiary="#FFD8E4",
        success="#6DD58C", danger="#F2B8B5", danger_hover="#E19C99",
        warning="#F5BD6F", select_fg="#381E72",
        # --- Material 3 roles added for the redesign (existing keys unchanged) ---
        surface_container_lowest="#0F0D13", surface_container_low="#1D1B20",
        surface_container="#211F26", surface_container_high="#2B2930",
        surface_container_highest="#36343B", surface_dim="#141218", surface_bright="#3B383E",
        on_surface="#E6E0E9", on_surface_variant="#CAC4D0",
        outline="#938F99", outline_variant="#49454F",
        primary="#D0BCFF", on_primary="#381E72",
        primary_container="#4F378B", on_primary_container="#EADDFF",
        error="#F2B8B5", on_error="#601410",
        error_container="#8C1D18", on_error_container="#F9DEDC",
        inverse_surface="#E6E0E9", inverse_on_surface="#322F35", inverse_primary="#6750A4",
        scrim="#000000", shadow="#000000",
    ),
}

# ============================================================================
# i18n - Plain translation hook. The UI installs a Qt-backed translator at
# ============================================================================

_Translator = Callable[[str, str], str]
_translator: _Translator = lambda text, context: text


def tr(text: str, context: str = "App") -> str:
    return _translator(text, context)


def set_translator(fn: _Translator) -> None:
    global _translator
    _translator = fn


def reset_translator() -> None:
    global _translator
    _translator = lambda text, context: text

# ============================================================================
# events
# ============================================================================

class Event:
    """Thread-safe multi-listener event. Listeners run on the thread
    that calls emit(). Exceptions from one listener don't stop the
    rest - a broken observer must never take down the download
    pipeline."""

    __slots__ = ("_callbacks", "_lock")

    def __init__(self) -> None:
        self._callbacks: List[Callable[..., Any]] = []
        self._lock = threading.Lock()

    def connect(self, fn: Callable[..., Any]) -> None:
        with self._lock:
            self._callbacks.append(fn)

    def disconnect(self, fn: Callable[..., Any]) -> None:
        with self._lock:
            try:
                self._callbacks.remove(fn)
            except ValueError:
                pass

    def emit(self, *args: Any) -> None:
        with self._lock:
            callbacks = tuple(self._callbacks)
        for fn in callbacks:
            try:
                fn(*args)
            except Exception:  # noqa: BLE001
                # A broken listener must not stop the others, but it
                # shouldn't be invisible either.
                logging.getLogger(__name__).exception("Event listener %r failed", fn)

# ============================================================================
# scheduler
# ============================================================================

class Scheduler:
    def post(self, fn: Callable[..., Any], *args: Any) -> None:
        raise NotImplementedError


class SynchronousScheduler(Scheduler):
    """Runs on the caller's thread. Default in core; use it in tests
    and CLI mode."""

    def post(self, fn, *args):
        fn(*args)

# ============================================================================
# timer
# ============================================================================

class PeriodicTimer:
    def __init__(self, interval_seconds: float, fn: Callable[[], None],
                 scheduler: Scheduler) -> None:
        self._interval = interval_seconds
        self._fn = fn
        self._scheduler = scheduler
        self._stop = threading.Event()
        self._thread: "threading.Thread | None" = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive() and not self._stop.is_set():
            return
        # Each run gets its own stop event, so a thread that outlived a stop() (its callback was still
        # running when the join timed out) can never be revived by a later start().
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, args=(self._stop,), daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            # BUG-28: stop() is called from the timer's own callback under the
            # synchronous scheduler; a thread cannot join itself.
            if self._thread is not threading.current_thread():
                self._thread.join(timeout=1.0)
            if not self._thread.is_alive():
                self._thread = None

    def is_active(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._stop.is_set()

    # camelCase alias for callers that follow Qt naming (queue_manager.py
    # uses `isActive()`; the rest of the code uses snake_case). Keeping
    # both names means the caller doesn't have to be touched and there's
    # no ambiguity about which spelling the timer supports.
    isActive = is_active

    # Compatibility with the old QTimer API: queue_manager still calls
    # timer.deleteLater() after stopping or firing a timer. There is no
    # Qt object to delete any more, so this just makes sure it is stopped.
    def deleteLater(self) -> None:  # noqa: N802
        self.stop()

    def _loop(self, stop: threading.Event) -> None:
        while not stop.wait(self._interval):
            try:
                self._scheduler.post(self._fn)
            except Exception:  # noqa: BLE001
                # V6: a failing callback must not stop the timer, but it
                # must not vanish either.
                logging.getLogger(__name__).exception("Periodic timer callback failed")


class OneShotTimer:
    def __init__(self, delay_seconds: float, fn: Callable[[], None],
                 scheduler: Scheduler) -> None:
        self._delay = delay_seconds
        self._fn = fn
        self._scheduler = scheduler
        self._stop = threading.Event()
        self._thread: "threading.Thread | None" = None

    def start(self) -> None:
        # V5: each run gets its own stop event. Re-using one shared event
        # let start(); stop(); start() re-arm a thread that was still
        # waiting, so the callback fired twice. Starting again now cancels
        # any run still pending (QTimer-style restart).
        self._stop.set()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(self._stop,), daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def is_active(self) -> bool:
        """True while the timer thread is still running (i.e. the
        delay hasn't elapsed yet and stop() hasn't been called).

        Note: a single-shot timer that has fired returns False here -
        the thread function returned, so `thread.is_alive()` is False.
        That is the correct contract for callers doing
        "if not timer.isActive(): timer.start()" - the guard means
        "don't start a second timer while one is pending", and a
        fired timer should be restartable."""
        return self._thread is not None and self._thread.is_alive()

    # camelCase alias for queue_manager.py (see PeriodicTimer.isActive).
    isActive = is_active

    # Compatibility with the old QTimer API: queue_manager still calls
    # timer.deleteLater() after stopping or firing a timer. There is no
    # Qt object to delete any more, so this just makes sure it is stopped.
    def deleteLater(self) -> None:  # noqa: N802
        self.stop()

    def _run(self, stop: "threading.Event") -> None:
        if stop.wait(self._delay):
            return
        try:
            self._scheduler.post(self._fn)
        except Exception:  # noqa: BLE001
            logging.getLogger(__name__).exception("One-shot timer callback failed")

# ============================================================================
# design_tokens - Design tokens: the single source of truth for spacing, shape, type, elevation,
# ============================================================================

# --- Spacing: 4-pt grid ------------------------------------------------------
SPACE: Dict[str, int] = {
    "xxs": 2, "xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 24, "xxl": 32, "huge": 48,
}

# --- Shape: corner radii in px -----------------------------------------------
# Expressive uses larger, more varied shapes. "pill" is for buttons, chips,
# search bars and switches. The first four keys keep their old meaning
# (sm / md / lg / pill) so existing code that reads theme.RADIUS still works.
RADIUS: Dict[str, int] = {
    "xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 28, "pill": 999,
}

# Qt stylesheets do NOT clamp a huge radius to "half the height": border-radius
# 999px gives square corners. For QSS, use these per-control pill radii, which are
# slightly under half of each control's normal height (a radius above half the height renders square). (Custom painters can use h / 2.)
QSS_PILL: Dict[str, int] = {
    "button": 16, "icon": 14, "chip": 8, "tab": 14, "nav": 16,
}

# --- Type scale (points) -------------------------------------------------------
# The four legacy keys (caption / body / title / header) are kept because the
# font-size setting scales them and tests read them. "body" stays at 10.5.
FONT_PT: Dict[str, float] = {
    "caption": 9.0,
    "body": 10.5,
    "title": 12.0,
    "header": 22.0,
}

# Full Material 3 style: role -> (size pt, weight). Use for new components.
TYPE_SCALE: Dict[str, Tuple[float, int]] = {
    "display_small": (27.0, 400),
    "headline_medium": (21.0, 600),
    "title_large": (16.5, 600),
    "title_medium": (12.0, 600),
    "body_large": (11.5, 400),
    "body_medium": (10.5, 400),
    "label_large": (10.5, 600),
    "label_medium": (9.0, 600),
}

# --- Elevation ---------------------------------------------------------------
# level -> (blur radius px, y offset px, shadow alpha 0-255).
# Use with QGraphicsDropShadowEffect on containers (cards, dialogs, FAB), not on
# every row of a long list. In dark themes shadows are barely visible, so also
# lift the surface tone (see theme palette keys surface_container_*).
ELEVATION: Dict[int, Tuple[int, int, int]] = {
    0: (0, 0, 0),
    1: (6, 1, 46),
    2: (12, 3, 56),
    3: (24, 8, 66),
}

# --- Motion --------------------------------------------------------------------
# name -> duration in milliseconds. Easing names map to QEasingCurve.Type member
# names so this module stays free of Qt imports.
MOTION_MS: Dict[str, int] = {
    "instant": 0,
    "fast": 100,
    "standard": 200,
    "emphasized": 350,
    "spring": 450,
}
MOTION_EASING: Dict[str, str] = {
    "fast": "OutCubic",
    "standard": "InOutCubic",
    "emphasized": "OutQuint",
    "spring": "OutBack",
}

# --- State layers (Material 3) -------------------------------------------------
# Opacity of the content-colour overlay drawn on top of a surface.
STATE_OPACITY: Dict[str, float] = {
    "hover": 0.08,
    "focus": 0.10,
    "pressed": 0.10,
    "dragged": 0.16,
    "disabled_content": 0.38,
    "disabled_container": 0.12,
}


def motion_ms(name: str, reduced: bool = False) -> int:
    """Duration for a motion token. 0 when the user asked for reduced motion
    (pass accessibility.reduced_motion_enabled())."""
    if reduced:
        return 0
    return MOTION_MS.get(name, MOTION_MS["standard"])


def elevation(level: int) -> Tuple[int, int, int]:
    """(blur, y_offset, alpha) for an elevation level, clamped to 0-3."""
    return ELEVATION[max(0, min(3, int(level)))]


def with_alpha(hex_color: str, opacity: float) -> str:
    """'#RRGGBB' + 0-1 opacity -> 'rgba(r, g, b, a)' for use in a stylesheet."""
    value = hex_color.lstrip("#")
    if len(value) != 6:
        raise ValueError(f"expected #RRGGBB, got {hex_color!r}")
    r, g, b = (int(value[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r}, {g}, {b}, {max(0.0, min(1.0, opacity)):.2f})"

# ============================================================================
# pyenv - Python 3.15 lazy-import repair.
# ============================================================================

_PLACEHOLDER = "lazy_import"


def _is_placeholder(value) -> bool:
    return type(value).__name__ == _PLACEHOLDER


_KNOWN = (
    ("concurrent.futures", "ThreadPoolExecutor", "concurrent.futures.thread"),
    ("concurrent.futures", "ProcessPoolExecutor", "concurrent.futures.process"),
)


def _resolve_known() -> int:
    """Module-level ``__getattr__`` placeholders are not in ``__dict__``; assign the real objects explicitly."""
    import importlib
    fixed = 0
    for mod_name, attr, source in _KNOWN:
        try:
            module = importlib.import_module(mod_name)
            if _is_placeholder(getattr(module, attr, None)):
                setattr(module, attr, getattr(importlib.import_module(source), attr))
                fixed += 1
        except Exception:  # noqa: BLE001
            pass
    return fixed


def repair_lazy_imports() -> int:
    """Replace lazy placeholders in loaded modules with the objects they stand for. Returns how many were fixed."""
    if not hasattr(sys, "get_lazy_imports"):
        return 0
    fixed = _resolve_known()
    for _ in range(3):                      # resolving can import modules that bring their own placeholders
        round_fixed = 0
        for module in list(sys.modules.values()):
            namespace = getattr(module, "__dict__", None)
            if not isinstance(namespace, dict):
                continue
            for name, value in list(namespace.items()):
                if not _is_placeholder(value):
                    continue
                try:
                    real = namespace[name]          # subscripting resolves; attribute access may not
                except Exception:  # noqa: BLE001 - a failing optional import must not break start-up
                    continue
                if not _is_placeholder(real):
                    namespace[name] = real
                    round_fixed += 1
        fixed += round_fixed
        if not round_fixed:
            break
    return fixed

# ============================================================================
# bandwidth_schedule - Time-of-day bandwidth schedules.
# ============================================================================

_HHMM_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


def is_hhmm(text) -> bool:
    """True for a 24-hour ``HH:MM`` time such as ``07:30``."""
    return isinstance(text, str) and bool(_HHMM_RE.match(text.strip()))


def _parse_hhmm(text: str) -> Optional[dtime]:
    if not isinstance(text, str) or not _HHMM_RE.match(text.strip()):
        return None
    parts = text.strip().split(":")
    return dtime(hour=int(parts[0]), minute=int(parts[1]))


_DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def parse_days(value) -> Optional[list]:
    """Weekdays of a schedule rule as sorted numbers 0 (Monday) to 6 (Sunday); [] means every day.

    Accepts a list of numbers or text such as ``"Mon-Fri"``, ``"sat, sun"``, ``"fri-mon"`` (wraps over the weekend),
    ``""`` or ``"every day"``. Returns None when the value is not understood, so the caller can refuse the rule
    instead of silently running it every day."""
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        days = []
        for item in value:
            if isinstance(item, bool) or not isinstance(item, int) or not 0 <= item <= 6:
                return None
            days.append(item)
        return [] if len(set(days)) == 7 else sorted(set(days))
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if text in ("", "daily", "all", "every day", "everyday", "any"):
        return []

    full = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")

    def index(token: str) -> Optional[int]:
        token = token.strip()
        if len(token) < 3 or not token.isascii() or not token.isalpha():
            return None
        for number, name in enumerate(full):
            if name.startswith(token):
                return number
        return None

    found: set = set()
    for part in text.replace(" ", ",").split(","):
        if not part:
            continue
        if "-" in part:
            first, _, last = part.partition("-")
            a, b = index(first), index(last)
            if a is None or b is None:
                return None
            span = range(a, b + 1) if a <= b else list(range(a, 7)) + list(range(0, b + 1))
            found.update(span)
        else:
            number = index(part)
            if number is None:
                return None
            found.add(number)
    return [] if len(found) == 7 else sorted(found)


def format_days(days) -> str:
    """The inverse of parse_days: ``[0, 1, 2, 3, 4]`` -> ``"Mon-Fri"``, ``[]`` -> ``""`` (every day)."""
    parsed = parse_days(days)
    if not parsed:
        return ""
    names = [n.capitalize() for n in _DAY_NAMES]
    parts, i = [], 0
    while i < len(parsed):
        j = i
        while j + 1 < len(parsed) and parsed[j + 1] == parsed[j] + 1:
            j += 1
        parts.append(f"{names[parsed[i]]}-{names[parsed[j]]}" if j - i >= 2 else ", ".join(names[d] for d in parsed[i:j + 1]))
        i = j + 1
    return ", ".join(parts)


def _time_in_range(now: dtime, start: dtime, end: dtime) -> bool:
    """True when `now` is within [start, end), wrapping midnight when
    start > end. Equal start == end is interpreted as "full 24 hours"."""
    if start == end:
        return True
    if start < end:
        return start <= now < end
    # Wraps midnight: e.g. start=22:00, end=06:00.
    return now >= start or now < end


def current_schedule(schedules: list,
                     now: Optional[datetime] = None) -> Tuple[bool, Optional[int]]:
    """Return (matched, limit_bytes) for the current time.

    * (False, None) - no schedule matched; caller falls through to
      the manual limit.
    * (True, None)  - a schedule matched AND specifies "unlimited"
      (limit_kbps == 0); the download should have no rate limit.
    * (True, int)   - a schedule matched with a rate limit; the
      download should use this bytes/sec value.
    """
    if not isinstance(schedules, list) or not schedules:
        return False, None
    current = (now or datetime.now()).time()
    for raw in schedules:
        if not isinstance(raw, dict):
            continue
        start = _parse_hhmm(raw.get("start", ""))
        end = _parse_hhmm(raw.get("end", ""))
        if start is None or end is None:
            continue
        if not _time_in_range(current, start, end):
            continue
        days = parse_days(raw.get("days"))
        if days:
            weekday = (now or datetime.now()).weekday()
            if start > end and current < end:
                weekday = (weekday - 1) % 7      # after midnight this is still the window that began yesterday
            if weekday not in days:
                continue
        try:
            kbps = int(raw.get("limit_kbps", 0))
        except (TypeError, ValueError, OverflowError):
            continue
        if kbps <= 0:
            return True, None
        return True, kbps * 1024
    return False, None

def per_site_request_delay(url: str, per_site_delays: dict) -> Tuple[bool, Optional[int]]:
    """Return (matched, delay_ms) for a URL's host.

    Same three-outcome contract as per_site_limit:
      * (False, None) — no per-site delay; caller uses the global
        min_request_interval_ms / max_request_interval_ms.
      * (True, 0)     — explicit "no delay" for this host (overrides
        the global, like the speed-limit `0 = unlimited` case).
      * (True, N)     — per-site delay; caller should override both
        sleep_interval and max_sleep_interval with N/1000.0.

    Hostname matching is suffix-based, exact entries beat suffixes,
    `www.` is stripped. A None value means "not set" (skip the match
    and keep looking for a less specific rule) — same reasoning as
    per_site_limit's None handling: a None written by an old version
    of the dialog must not be read back as "explicitly zero".
    """
    if not isinstance(per_site_delays, dict) or not per_site_delays:
        return False, None
    from urllib.parse import urlparse
    try:
        host = (urlparse(url).hostname or "").lower().rstrip(".")
    except (ValueError, AttributeError):
        return False, None
    if host.startswith("www."):
        host = host[4:]
    if not host:
        return False, None
    labels = host.split(".")
    for i in range(len(labels)):
        if len(labels) - i < 2:
            break
        candidate = ".".join(labels[i:])
        if candidate not in per_site_delays:
            continue
        value = per_site_delays[candidate]
        if value is None:
            continue
        try:
            delay_ms = int(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if delay_ms <= 0:
            return True, 0
        return True, delay_ms
    return False, None

def per_site_limit(url: str, per_site_limits: dict) -> Tuple[bool, Optional[int]]:
    """Return (matched, limit_bytes) for a URL's host.

    Same three-outcome contract as current_schedule. Hostname matching
    is suffix-based, so "m.youtube.com" matches a "youtube.com" entry.
    Exact entries beat suffix entries (same rule as site_profiles)."""
    if not isinstance(per_site_limits, dict) or not per_site_limits:
        return False, None
    try:
        from urllib.parse import urlparse
        host = (urlparse(url).hostname or "").lower().rstrip(".")
    except (ValueError, AttributeError):
        return False, None
    if host.startswith("www."):
        host = host[4:]
    if not host:
        return False, None
    labels = host.split(".")
    for i in range(len(labels)):
        if len(labels) - i < 2:
            break
        candidate = ".".join(labels[i:])
        if candidate not in per_site_limits:
            continue
        value = per_site_limits[candidate]
        if value is None:
            # None is a legacy artifact: older BandwidthScheduleDialog
            # saves wrote None for a blank Limit field, which the dialog
            # text documents as "inherit the schedule/manual limit".
            # Continue looking for a shorter (less specific) match, so
            # that e.g. {"music.youtube.com": None, "youtube.com": 500}
            # correctly falls through to the 500 KB/s rule instead of
            # silently applying "unlimited" to music.youtube.com.
            continue
        try:
            kbps = int(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if kbps <= 0:
            return True, None
        return True, kbps * 1024
    return False, None

# ============================================================================
# dynamic_color - Dynamic colour (Part 8). Qt-free.
# ============================================================================

DEFAULT_SEED = "#6750A4"

SEED_PRESETS: Tuple[Tuple[str, str], ...] = (
    ("Violet", "#6750A4"), ("Blue", "#1A73E8"), ("Teal", "#00796B"), ("Green", "#2E7D32"),
    ("Lime", "#7C8B00"), ("Amber", "#B26A00"), ("Orange", "#D2531F"), ("Rose", "#C2185B"),
    ("Red", "#C62828"), ("Slate", "#546E7A"),
)

VARIANTS: Tuple[Tuple[str, str], ...] = (
    ("tonal_spot", "Calm"), ("vibrant", "Vibrant"), ("expressive", "Expressive"),
    ("fruit_salad", "Playful"), ("neutral", "Neutral"), ("monochrome", "Mono"),
)
CONTRASTS: Tuple[Tuple[float, str], ...] = ((0.0, "Standard"), (0.5, "Medium"), (1.0, "High"))

_HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")


class DynamicColorUnavailable(RuntimeError):
    pass


def normalize_hex(value, default: Optional[str] = DEFAULT_SEED) -> Optional[str]:
    """'1a73e8' / '#1A73E8' -> '#1A73E8'; anything else -> default."""
    match = _HEX.match(str(value or "").strip())
    return "#" + match.group(1).upper() if match else default


def available() -> bool:
    try:
        import importlib.util
        return importlib.util.find_spec("materialyoucolor") is not None
    except (ImportError, ValueError):
        return False


def _scheme_class(variant: str):
    import importlib
    modules = {
        "tonal_spot": ("scheme_tonal_spot", "SchemeTonalSpot"),
        "vibrant": ("scheme_vibrant", "SchemeVibrant"),
        "expressive": ("scheme_expressive", "SchemeExpressive"),
        "fruit_salad": ("scheme_fruit_salad", "SchemeFruitSalad"),
        "neutral": ("scheme_neutral", "SchemeNeutral"),
        "monochrome": ("scheme_monochrome", "SchemeMonochrome"),
    }
    module, name = modules.get(variant, modules["tonal_spot"])
    return getattr(importlib.import_module(f"materialyoucolor.scheme.{module}"), name)


def _hex(argb: int) -> str:
    return "#{:06X}".format(argb & 0xFFFFFF)


def _mix(a: str, b: str, t: float) -> str:
    ra, ga, ba = (int(a[i:i + 2], 16) for i in (1, 3, 5))
    rb, gb, bb = (int(b[i:i + 2], 16) for i in (1, 3, 5))
    return "#{:02X}{:02X}{:02X}".format(
        round(ra + (rb - ra) * t), round(ga + (gb - ga) * t), round(ba + (bb - ba) * t))


# THEMES key -> materialyoucolor role
_ROLE_MAP = {
    "bg": "surface", "surface": "surfaceContainerLow", "surface_high": "surfaceContainerHigh",
    "fg": "onSurface", "muted": "onSurfaceVariant", "border": "outlineVariant",
    "accent": "primary", "accent_fg": "onPrimary",
    "container": "primaryContainer", "on_container": "onPrimaryContainer",
    "secondary_container": "secondaryContainer", "on_secondary_container": "onSecondaryContainer",
    "tertiary": "tertiaryContainer", "on_tertiary": "onTertiaryContainer",
    "danger": "error", "select_fg": "onPrimary",
    "surface_container_lowest": "surfaceContainerLowest", "surface_container_low": "surfaceContainerLow",
    "surface_container": "surfaceContainer", "surface_container_high": "surfaceContainerHigh",
    "surface_container_highest": "surfaceContainerHighest", "surface_dim": "surfaceDim",
    "surface_bright": "surfaceBright", "on_surface": "onSurface", "on_surface_variant": "onSurfaceVariant",
    "outline": "outline", "outline_variant": "outlineVariant",
    "primary": "primary", "on_primary": "onPrimary",
    "primary_container": "primaryContainer", "on_primary_container": "onPrimaryContainer",
    "error": "error", "on_error": "onError", "error_container": "errorContainer",
    "on_error_container": "onErrorContainer",
    "inverse_surface": "inverseSurface", "inverse_on_surface": "inverseOnSurface",
    "inverse_primary": "inversePrimary", "scrim": "scrim", "shadow": "shadow",
}


def _one(seed: str, dark: bool, variant: str, contrast: float) -> Dict[str, str]:
    from materialyoucolor.dynamiccolor.material_dynamic_colors import MaterialDynamicColors
    from materialyoucolor.hct import Hct
    scheme = _scheme_class(variant)(Hct.from_int(0xFF000000 | int(seed[1:], 16)), dark, float(contrast))
    out = {key: _hex(getattr(MaterialDynamicColors, role).get_argb(scheme))
           for key, role in _ROLE_MAP.items()}
    # Hover shade of the accent: a step toward the text colour.
    out["accent_hover"] = _mix(out["accent"], out["fg"], 0.12)
    out["danger_hover"] = _mix(out["danger"], out["fg"], 0.15)
    return out


def build_palettes(seed: str = DEFAULT_SEED, variant: str = "tonal_spot",
                   contrast: float = 0.0) -> Dict[str, Dict[str, str]]:
    """{'light': {...}, 'dark': {...}} keyed like core.base.THEMES (partial:
    semantic colours such as success / warning are not included)."""
    if not available():
        raise DynamicColorUnavailable("Install the 'materialyoucolor' package to use dynamic colour.")
    seed = normalize_hex(seed) or DEFAULT_SEED
    contrast = max(-1.0, min(1.0, float(contrast)))
    cached = _cached(seed, variant, contrast)
    return {name: dict(palette) for name, palette in cached.items()}


@functools.lru_cache(maxsize=32)
def _cached(seed: str, variant: str, contrast: float) -> Dict[str, Dict[str, str]]:
    """Generating a palette takes ~0.1 s; theme switches and dialog previews repeat the same inputs."""
    return {"light": _one(seed, False, variant, contrast), "dark": _one(seed, True, variant, contrast)}


def overlay(base: Dict[str, Dict[str, str]], seed: str, variant: str = "tonal_spot",
            contrast: float = 0.0) -> Dict[str, Dict[str, str]]:
    """New themes dict: `base` with the generated colours laid over it."""
    generated = build_palettes(seed, variant, contrast)
    return {name: {**palette, **generated.get(name, {})} for name, palette in base.items()}


# ---------------------------------------------------------------------------
# Seeds from the system
# ---------------------------------------------------------------------------

def windows_accent(read: Optional[Callable[[str, str], Optional[int]]] = None) -> Optional[str]:
    """The Windows accent colour as '#RRGGBB', or None (not Windows / unreadable).
    `read(key_path, value_name)` returns the DWORD or None; injected in tests."""
    if read is None:
        if not sys.platform.startswith("win"):
            return None
        read = _read_hkcu_dword
    for path, name in (("Software\\Microsoft\\Windows\\DWM", "AccentColor"),
                       ("Software\\Microsoft\\Windows\\DWM", "ColorizationColor")):
        value = read(path, name)
        if value is None:
            continue
        # AccentColor is ABGR, ColorizationColor is ARGB.
        value = int(value) & 0xFFFFFFFF
        if name == "AccentColor":
            r, g, b = value & 0xFF, (value >> 8) & 0xFF, (value >> 16) & 0xFF
        else:
            r, g, b = (value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF
        return "#{:02X}{:02X}{:02X}".format(r, g, b)
    return None


def _read_hkcu_dword(path: str, name: str) -> Optional[int]:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            value, kind = winreg.QueryValueEx(key, name)
            return int(value) if kind == winreg.REG_DWORD else None
    except Exception:  # noqa: BLE001 - registry missing / blocked
        return None


def wallpaper_path(read_string: Optional[Callable[[str, str], Optional[str]]] = None) -> Optional[str]:
    if read_string is None:
        if not sys.platform.startswith("win"):
            return None
        read_string = _read_hkcu_string
    value = read_string("Control Panel\\Desktop", "WallPaper")
    return value or None


def _read_hkcu_string(path: str, name: str) -> Optional[str]:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            value, _kind = winreg.QueryValueEx(key, name)
            return str(value)
    except Exception:  # noqa: BLE001
        return None


def seed_from_pixels(pixels: Iterable[Sequence[int]]) -> Optional[str]:
    """Pick a pleasant seed from image pixels (r, g, b): colours are bucketed and
    scored by population x saturation, ignoring near-grey, near-black and
    near-white pixels. None when the image has no usable colour."""
    buckets: Dict[Tuple[int, int, int], List[float]] = {}
    for pixel in pixels:
        r, g, b = pixel[0], pixel[1], pixel[2]
        h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
        if s < 0.18 or v < 0.15 or v > 0.97:
            continue
        key = (int(h * 24) % 24, int(s * 4), int(v * 4))
        entry = buckets.setdefault(key, [0.0, 0.0, 0.0, 0.0])
        entry[0] += 1
        entry[1] += r
        entry[2] += g
        entry[3] += b
    if not buckets:
        return None
    best = max(buckets.values(), key=lambda e: e[0] * (0.4 + _bucket_saturation(e)))
    n = best[0]
    return "#{:02X}{:02X}{:02X}".format(round(best[1] / n), round(best[2] / n), round(best[3] / n))


def _bucket_saturation(entry) -> float:
    n = entry[0]
    return colorsys.rgb_to_hsv(entry[1] / n / 255.0, entry[2] / n / 255.0, entry[3] / n / 255.0)[1]


def contrast_ratio(foreground: str, background: str) -> float:
    def lum(hex_value: str) -> float:
        def channel(c):
            c /= 255.0
            return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
        r, g, b = (int(hex_value[i:i + 2], 16) for i in (1, 3, 5))
        return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)
    a, b = lum(foreground), lum(background)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)

# ============================================================================
# persistence - Load/save for settings, history, stats, and in-flight queue state.
# ============================================================================

class _OwnerOnlyRotatingFileHandler(RotatingFileHandler):
    """RotatingFileHandler that creates the log file and every rotated
    backup as owner-only (0o600).

    The default RotatingFileHandler opens its file with the process
    umask (typically 0o644 = world-readable). Log lines contain
    titles, URLs, and full file paths - the same class of data the
    other state files are protected against (see _atomic_write_json's
    chmod comment). On a shared system where $HOME is traversable,
    without this every launch would leave the log readable by other
    users until they happened to be cleaned up.

    `_open` is called on every rotation, so this also tightens each
    new log file as it's created. Files renamed to `.1`, `.2`, etc.
    by doRollover were already 0o600 (from the previous rotation's
    `_open`), so they inherit correctly."""

    def _open(self):
        stream = super()._open()
        try:
            os.chmod(self.baseFilename, 0o600)
        except OSError:
            # Filesystem doesn't support chmod; the file is still
            # written, just with the platform's default permissions.
            pass
        return stream


def configure_logging() -> None:
    """Attach the file + stderr handlers to the "MediaDownloader"
    logger. Idempotent; safe to call more than once.

    Called from main.main() at application startup. NOT called at
    module import: the previous implementation did that, which meant
    importing persistence from a test created ~/.ytdlp_gui.log and
    installed handlers on the *root* logger as a side effect. The
    root-logger part was the worse half - it silently redirected
    every test module's logging to a user-home file. Attaching to
    "MediaDownloader" specifically keeps the effect scoped to this
    application's log records.

    A NullHandler is installed unconditionally at module level (see
    below) so logger.debug/error calls from this module never emit
    Python's "no handlers" fallback warning when the app hasn't
    started yet."""
    app_logger = logging.getLogger("MediaDownloader")
    if any(isinstance(h, RotatingFileHandler) for h in app_logger.handlers):
        return  # already configured
    app_logger.setLevel(logging.INFO)
    try:
        file_handler = _OwnerOnlyRotatingFileHandler(
            LOG_PATH, maxBytes=2_000_000, backupCount=3, encoding="utf-8",
        )
    except OSError:
        # Home dir not writable (a locked-down CI runner, a read-only
        # container). Fall back to stderr-only rather than crashing
        # startup - the app is usable, the log just isn't persisted.
        file_handler = None
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    if file_handler is not None:
        file_handler.setFormatter(formatter)
        app_logger.addHandler(file_handler)
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    app_logger.addHandler(stream_handler)


logger = logging.getLogger("MediaDownloader")
# Silence Python's "no handler" fallback when configure_logging hasn't
# run yet (tests, import-time errors). NullHandler is a no-op.
logger.addHandler(logging.NullHandler())

# ----------------------------------------------------------------------
# PART 2: crash-recovery sentinel.
#
# A marker file is written on every successful GUI startup and deleted
# on every clean exit. If it exists on the *next* startup, the previous
# session ended without running closeEvent — i.e. it crashed or was
# killed. main.py uses this to show a "last session ended unexpectedly"
# dialog with what was restored from the queue state.
# ----------------------------------------------------------------------

def mark_session_active() -> None:
    """Create the session sentinel. Best-effort: a failure to create it
    means the crash-detection dialog simply won't fire next launch,
    which is a degraded feature, not a failure."""
    try:
        from core.base import APP_DATA_DIR
        APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
        (APP_DATA_DIR / ".ytdlp_gui_session_active").write_text(
            str(time.time()), encoding="utf-8",
        )
    except OSError as e:
        logger.warning(f"Could not write crash-recovery sentinel: {e}")


def mark_session_clean() -> None:
    """Delete the session sentinel on clean exit."""
    try:
        from core.base import APP_DATA_DIR
        (APP_DATA_DIR / ".ytdlp_gui_session_active").unlink(missing_ok=True)
    except OSError as e:
        logger.warning(f"Could not remove crash-recovery sentinel: {e}")


def session_crashed_last_time() -> Optional[float]:
    """Return the previous session's crash timestamp, or None if the
    previous session ended cleanly (or this is the first run)."""
    try:
        from core.base import APP_DATA_DIR
        sentinel = APP_DATA_DIR / ".ytdlp_gui_session_active"
        if not sentinel.is_file():
            return None
        try:
            return float(sentinel.read_text(encoding="utf-8").strip())
        except (ValueError, OSError):
            return 0.0  # unparseable — treat as "crashed"
    except OSError:
        return None

_clip_range_warned_item_ids: set = set()


_HISTORY_SAFE_OPTION_KEYS = frozenset({
    "format", "format_sort", "merge_output_format",
    "audioformat", "audioquality",
    "prefer_free_formats", "prefer_ffmpeg",
    "writesubtitles", "writeautomaticsub", "subtitleslangs", "subtitlesformat",
    "writethumbnail", "writeinfojson",
    "embedmetadata", "embedthumbnail", "embedsubtitles", "embedchapters",
    "addmetadata",
    "keepvideo", "keepfragments",
    "nopart", "continuedl", "nooverwrites", "ignoreerrors", "noplaylist",
    "ratelimit", "retries", "fragment_retries",
    "concurrent_fragment_downloads",
    "split_chapters",
    "postprocessors",
    "sponsorblock_mark", "sponsorblock_remove", "sponsorblock_categories",
    "download_ranges", "clip_range",
})

# R2: Options that carry credentials or filesystem-sensitive paths and
# must never be written to the plaintext queue-state file. Filtered in
# save_queue_state and re-injected at restore time by main.py (see
# QueueManager.apply_session_options / main._current_session_options),
# so a restored item still authenticates with the *current* session's
# proxy/cookies rather than stale credentials that were sitting on disk.
_QUEUE_SECRET_OPTION_KEYS = frozenset({
    "proxy", "cookiefile", "cookiesfrombrowser", "username", "password",
    "videopassword", "twofactor", "http_headers",
    # A cookie handed over by the browser extension for one download: kept in memory, never written to disk.
    "direct_cookie_header",
    # Referer and User-Agent from the extension: the page address can carry session ids, so keep it off disk too.
    "direct_headers",
    # V1: options a raw yt-dlp flag can set that also carry credentials.
    "ap_username", "ap_password", "ap_mso",
    "client_certificate", "client_certificate_key", "client_certificate_password",
    "geo_verification_proxy",
})

_SECRET_NAME_RE = re.compile(r"token|secret|password|passwd|key|auth", re.IGNORECASE)


def _scrub_extractor_args(options: dict) -> dict:
    """V1: --extractor-args values such as youtube:po_token=... are
    credentials. Drop inner entries whose name looks secret."""
    args = options.get("extractor_args")
    if not isinstance(args, dict):
        return options
    cleaned = {}
    for extractor, params in args.items():
        if isinstance(params, dict):
            params = {k: v for k, v in params.items() if not _SECRET_NAME_RE.search(str(k))}
            if not params:
                continue
        cleaned[extractor] = params
    out = dict(options)
    if cleaned:
        out["extractor_args"] = cleaned
    else:
        out.pop("extractor_args", None)
    return out

# The same filter, extended for the *panel* dict that lives inside
# download_settings. The panel's keys don't match yt-dlp's option names
# - it uses "cookie_file" (with underscore, a filesystem path to the
# cookie jar) and "user_agent" instead of the "cookiefile" / no-key
# spellings in _QUEUE_SECRET_OPTION_KEYS. So reusing the yt-dlp set on
# the panel dict let both of them through to the queue-state file and
# to every history entry: an absolute path under the user's home
# directory, plus whatever UA string they'd configured (often a
# fingerprintable one they picked to work around a specific site's
# bot detection). Both were already flagged as credentials by the R2
# design; the key-name mismatch was the only reason they weren't being
# filtered. cookie_path and custom_headers are pre-emptive - no current
# writer emits them, but a future options-panel field with those names
# would otherwise slip through the same gap.
_DOWNLOAD_SETTINGS_SECRET_KEYS = _QUEUE_SECRET_OPTION_KEYS | frozenset({
    "cookie_file", "cookie_path", "user_agent", "custom_headers",
    # Item 9: Referer URLs sometimes carry user/session identifiers
    # in the path or query string. Treat as credential-bearing.
    "referer",
    # Phase 7 item 13: webhook URLs frequently embed an auth token in
    # the URL itself (Discord, Slack, Teams all do this). Strip on
    # export for the same reason proxy URLs are stripped.
    "webhook_url",
    # Phase 7 item 13: post_download_command is a shell command the
    # user configured. Exporting it would hand command execution to
    # whoever receives the file; strip and re-confirm on import.
    "post_download_command",
    # BUG-43: free-form yt-dlp flags can carry --username/--password,
    # Authorization headers or a proxy URL with credentials.
    "raw_ydl_options",
})


# X3: fields stripped from the export in addition to the credential
# set. These aren't credentials, but they're local-machine state that
# isn't useful to a recipient and can be sensitive on a shared system:
#   * folder              - an absolute path under the user's home
#   * download_archive_path - ditto
#   * source_address      - the user's local IP / interface name
# The plain "Export Settings" path deliberately keeps these (that
# path is for the user's own machine-to-machine migration). Only the
# comprehensive export - which is advertised as safe to email or
# commit - strips them.
_EXPORT_STRIP_EXTRA_KEYS = frozenset({
    "folder",
    "download_archive_path",
    "source_address",
    # BUG-43: usually C:\\Users\\<name>\\... on Windows.
    "watch_folder_path",
})


def scrub_settings_for_export(settings: dict) -> dict:
    """Phase 7 item 13: return a copy of `settings` safe to export.

    Removes every credential-bearing field (proxy, cookies, UA,
    headers, webhook tokens, post-download command), plus the local-
    only fields listed in _EXPORT_STRIP_EXTRA_KEYS (folder path,
    download-archive path, source address / interface name). Also
    scrubs the nested "panel" dict if one is present.

    Used by comprehensive_export.export_all(); the plain "Export
    Settings" path deliberately does NOT scrub - that path is for the
    user's own machine-to-machine migration, where they want their
    credentials and paths preserved. Comprehensive export is for
    sharing or archiving, so it strips both categories.
    """
    drop = _DOWNLOAD_SETTINGS_SECRET_KEYS | _EXPORT_STRIP_EXTRA_KEYS

    def clean(value):
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items() if k not in drop}
        if isinstance(value, list):
            return [clean(v) for v in value]
        return value

    return clean(dict(settings or {}))


# ======================================================================
# Atomic JSON I/O
# ======================================================================

def _fsync_dir(directory: Path) -> None:
    try:
        fd = os.open(str(directory), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


_WRITE_LOCK = threading.RLock()       # the autosave timer and the UI thread must not share one temp file


def _atomic_write_json(path: Path, data: Any, *, indent: int = 2) -> bool:
    with _WRITE_LOCK:
        return _atomic_write_json_locked(path, data, indent=indent)


def _atomic_write_json_locked(path: Path, data: Any, *, indent: int = 2) -> bool:
    path = Path(path)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    bak = path.with_name(path.name + ".bak")

    # Item 55: portable mode points every state file at
    # <portable>/data/..., which doesn't exist until the first write.
    # Creating it here (rather than at import time) keeps imports
    # side-effect-free while ensuring the atomic write can succeed.
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        logger.error(f"Could not create state directory {path.parent}: {e}")
        return False

    try:
        tmp.unlink()          # a stale temp file from a crash would keep its old (maybe wider) permissions
    except OSError:
        pass
    try:
        # BUG-32: create the temp file owner-only from the start instead of
        # relying on the chmod after the replace.
        with open(tmp, "w", encoding="utf-8",
                  opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
            json.dump(data, f, indent=indent)
            f.flush()
            os.fsync(f.fileno())
    except (OSError, TypeError, ValueError) as e:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        logger.error(f"Failed to write {tmp}: {e}")
        return False

    # The .bak file is the user's rollback point (restore_config_backup
    # reads it). Writing it via shutil.copy2 leaves a torn .bak if the
    # process crashes mid-copy, which the next restore would then blow
    # away a good config with. Do the same tmp -> fsync -> replace dance
    # we use for `path` itself, so a crash mid-backup leaves the old
    # .bak intact rather than a half-written new one.
    if path.exists():
        try:
            tmp_bak = bak.with_name(bak.name + ".tmp")
            shutil.copy2(path, tmp_bak)
            os.replace(tmp_bak, bak)
            _fsync_dir(bak.parent)
        except OSError as e:
            logger.warning(f"Could not back up {path} to {bak}: {e}")
            try:
                tmp_bak.unlink(missing_ok=True)
            except (OSError, UnboundLocalError):
                pass

    try:
        os.replace(tmp, path)
    except OSError as e:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        logger.error(f"Failed to replace {path} with {tmp}: {e}")
        return False

    # Tighten file permissions to owner-only. This module writes
    # every JSON state file the app owns - settings (which holds the
    # proxy URL, routinely "user:pass@host:port"), queue state (URLs,
    # titles, folder paths), history (URLs, titles, file paths),
    # cookie-profile lists (paths to live session cookie files),
    # download-profile lists, URL rules, ignored URLs, and stats.
    # None of that should be readable by other local users, but
    # `open(tmp, "w")` above created `tmp` with the process umask
    # (typically 0644 world-readable), and `os.replace` preserves
    # the file's permissions. This chmod is the actual defense; it
    # also upgrades files left at 0644 by an older build.
    #
    # `shutil.copy2(path, bak)` above inherits `path`'s permissions,
    # so the .bak file is tightened automatically once this runs.
    try:
        os.chmod(path, 0o600)
    except OSError:
        # Filesystem doesn't support chmod (Windows ACLs are the
        # real mechanism there, FAT/exFAT ignore mode entirely).
        # Best-effort: the file is still written correctly, just
        # with the platform's default permissions.
        pass

    _fsync_dir(path.parent)
    return True


# ======================================================================
# Strict settings-field parsers
# ======================================================================

def _coerce_bool(value: Any, fallback: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        if value == 1:
            return True
        if value == 0:
            return False
        return fallback
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("true", "1", "yes", "on"):
            return True
        if text in ("false", "0", "no", "off"):
            return False
    return fallback


def _field_fallback(base: Optional[dict], key: str, builtin_default: Any) -> Any:
    if base is not None and key in base:
        return base[key]
    return builtin_default


def _raw_or_fallback(raw: dict, base: Optional[dict], key: str, builtin_default: Any) -> Any:
    if key in raw:
        return raw[key]
    return _field_fallback(base, key, builtin_default)


def _bool_field(raw: dict, base: Optional[dict], key: str, default: bool) -> bool:
    fallback = _field_fallback(base, key, default)
    return _coerce_bool(_raw_or_fallback(raw, base, key, default), fallback)


def _str_field(raw: dict, base: Optional[dict], key: str, default: str, *,
               allow_empty: bool = False) -> str:
    fallback = _field_fallback(base, key, default)
    value = _raw_or_fallback(raw, base, key, default)
    if isinstance(value, str) and (allow_empty or value.strip()):
        return value
    return fallback


def _enum_field(raw: dict, base: Optional[dict], key: str, options, default: str) -> str:
    fallback = _field_fallback(base, key, default)
    value = _raw_or_fallback(raw, base, key, default)
    return value if value in options else fallback

def _clip_time_field(raw: dict, base: Optional[dict], key: str, default: str) -> str:
    """M14: validate a stored clip-time string. Blank is always valid
    (means "no bound on this side"); anything else must parse via
    core.utils.parse_clip_time. Invalid values fall back to the previous
    value (base) or the built-in default, matching the other
    _*_field parsers' contract."""
    fallback = _field_fallback(base, key, default)
    value = _raw_or_fallback(raw, base, key, default)
    if not isinstance(value, str):
        return fallback
    stripped = value.strip()
    if not stripped:
        return "" if default == "" else fallback
    from core.utils import parse_clip_time
    if parse_clip_time(stripped) is None:
        return fallback
    return value

def _valid_hotkey(text: str) -> bool:
    """Same rule as ui/hotkey.parse_hotkey (kept here because core must not import the UI): one or more of Ctrl,
    Alt, Shift, Win, at least one of Ctrl/Alt/Win, then a letter, digit or F1-F12."""
    parts = [p.strip().lower() for p in text.split("+") if p.strip()]
    if len(parts) < 2 or not (set(parts[:-1]) <= {"ctrl", "control", "alt", "shift", "win"}):
        return False
    if not set(parts[:-1]) & {"ctrl", "control", "alt", "win"}:
        return False
    return bool(re.fullmatch(r"[a-z0-9]|f([1-9]|1[0-2])", parts[-1]))


def _int_field(raw: dict, base: Optional[dict], key: str, default: int, *,
               min_val: Optional[int] = None, max_val: Optional[int] = None) -> int:
    fallback = _field_fallback(base, key, default)
    value = _raw_or_fallback(raw, base, key, default)
    if isinstance(value, int) and not isinstance(value, bool):
        if (min_val is None or value >= min_val) and (max_val is None or value <= max_val):
            return value
    return fallback


def settings_diff(old: dict, new: dict) -> list:
    diff = []
    for key in sorted(set(old) | set(new)):
        old_value = old.get(key)
        new_value = new.get(key)
        if old_value != new_value:
            diff.append((key, old_value, new_value))
    return diff


# ======================================================================
# History / ignored URLs / URL rules
# ======================================================================

HISTORY_LIMIT_ROWS = 20000
LOG = logging.getLogger("MediaDownloader")


def _db_path() -> Path:
    """One SQLite file next to the history file (so a test or portable build that moves HISTORY_PATH moves it too)."""
    return HISTORY_PATH.with_name("mdu.sqlite3")


_SCHEMA_READY: set = set()         # database files whose journal mode and tables were already set up in this process


def _init_connection(conn: "sqlite3.Connection", write: bool, ready: bool = False) -> None:
    if ready:
        conn.execute("PRAGMA synchronous=NORMAL")
        if write:
            conn.execute("BEGIN IMMEDIATE")
        return
    # Switching the journal mode needs an exclusive lock and SQLite does not always wait for it, so only switch when needed.
    if str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() != "wal":
        conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(
        "CREATE TABLE IF NOT EXISTS history ("
        " seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT, date TEXT, status TEXT, url TEXT, title TEXT, data TEXT NOT NULL);"
        "CREATE INDEX IF NOT EXISTS history_url ON history(url);"
        "CREATE INDEX IF NOT EXISTS history_status ON history(status);"
        "CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
    )
    if write:
        conn.execute("BEGIN IMMEDIATE")


def _restrict_db_files(path: Path) -> None:
    """Best effort: the database holds URLs, titles and file paths, so keep it (and its WAL files) owner-only."""
    for suffix in ("", "-wal", "-shm"):
        try:
            os.chmod(str(path) + suffix, 0o600)
        except OSError:
            pass


def open_db(write: bool = False) -> "sqlite3.Connection":
    """A short-lived connection in autocommit mode: WAL, a busy timeout, the schema ensured.

    ``write=True`` takes the write lock up front (BEGIN IMMEDIATE) so concurrent writers queue behind the busy
    timeout instead of failing halfway through a read-then-write upgrade. Callers use ``db_session``.
    Another thread or process opening the same fresh file at the same moment can make setup report "locked";
    that is retried briefly rather than surfacing as a lost write.
    """
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    last: Optional[Exception] = None
    for attempt in range(60):
        conn = sqlite3.connect(str(path), timeout=30.0, isolation_level=None)
        try:
            try:
                stat = path.stat()
                key = f"{path}|{stat.st_dev}|{stat.st_ino}"       # a replaced or rebuilt file is a new file
            except OSError:
                key = ""
            ready = bool(key) and key in _SCHEMA_READY
            if ready:
                _init_connection(conn, write, True)
            else:
                _init_connection(conn, write)
                try:
                    stat = path.stat()
                    key = f"{path}|{stat.st_dev}|{stat.st_ino}"
                except OSError:
                    key = ""
            if not ready:
                _restrict_db_files(path)
                if key:
                    _SCHEMA_READY.add(key)
            return conn
        except sqlite3.OperationalError as exc:
            conn.close()
            if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                raise
            last = exc
            time.sleep(0.02 + 0.01 * attempt)
        except BaseException:
            conn.close()                      # an unreadable file must not leak the handle
            raise
    raise last if last else sqlite3.OperationalError("could not open the database")


@contextmanager
def db_session(write: bool = False):
    """``with db_session(True) as conn``: commit on success, roll back on error, always close."""
    conn = open_db(write)
    try:
        yield conn
        if write:
            conn.execute("COMMIT")
    except BaseException:
        if write and conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def check_database() -> dict:
    """Integrity check of the history/queue database: ``{"ok", "detail", "exists", "history_rows"}``.

    Read-only; a missing file is fine (it is created on first use).
    """
    path = _db_path()
    if not path.exists():
        return {"ok": True, "detail": "No database yet (created on first use)", "exists": False, "history_rows": 0}
    try:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=10.0, isolation_level=None)
        try:
            problems = [row[0] for row in conn.execute("PRAGMA integrity_check")]
            rows = conn.execute("SELECT COUNT(*) FROM history").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return {"ok": False, "detail": f"Cannot read the database: {exc}", "exists": True, "history_rows": 0}
    if problems == ["ok"]:
        return {"ok": True, "detail": f"Database is healthy ({rows} history row(s))", "exists": True, "history_rows": rows}
    return {"ok": False, "detail": "; ".join(problems[:3]), "exists": True, "history_rows": rows}


def rebuild_database() -> dict:
    """Move a damaged database aside and build a new one from every row that can still be read.

    The old file is kept as ``mdu.sqlite3.corrupt-<time>`` (with its -wal/-shm files). Returns
    ``{"ok", "kept_history", "kept_settings", "backup", "detail"}``.
    """
    path = _db_path()
    if not path.exists():
        return {"ok": True, "kept_history": 0, "kept_settings": 0, "backup": "", "detail": "Nothing to rebuild"}
    history_rows: List[Any] = []
    kv_rows: List[Any] = []
    try:
        old = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=10.0, isolation_level=None)
        try:
            for table, bucket, query in (("history", history_rows, "SELECT id, date, status, url, title, data FROM history ORDER BY seq"),
                                         ("kv", kv_rows, "SELECT key, value FROM kv")):
                try:
                    cursor = old.execute(query)
                    while True:
                        try:
                            row = cursor.fetchone()
                        except sqlite3.DatabaseError:
                            break                    # the rest of this table is unreadable; keep what we have
                        if row is None:
                            break
                        bucket.append(row)
                except sqlite3.DatabaseError:
                    continue
        finally:
            old.close()
    except sqlite3.Error:
        pass                                          # unreadable from the first byte: start fresh
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.corrupt-{stamp}")
    path.replace(backup)
    for suffix in ("-wal", "-shm"):
        side = path.with_name(path.name + suffix)
        if side.exists():
            side.replace(backup.with_name(backup.name + suffix))
    with db_session(True) as conn:
        conn.executemany("INSERT INTO history(id, date, status, url, title, data) VALUES (?, ?, ?, ?, ?, ?)", history_rows)
        conn.executemany("INSERT OR REPLACE INTO kv(key, value) VALUES (?, ?)", kv_rows)
    return {"ok": True, "kept_history": len(history_rows), "kept_settings": len(kv_rows), "backup": str(backup),
            "detail": f"Rebuilt: kept {len(history_rows)} history row(s); damaged file saved as {backup.name}"}


def _finish_legacy_moves(moves: list) -> None:
    """Keep the imported JSON files as ``.migrated`` - only after the import has been committed."""
    for src in moves:
        try:
            os.replace(src, str(src) + ".migrated")
        except OSError:
            pass


def _import_legacy_json(conn, json_path: Path, key: str, moves: Optional[list] = None) -> Any:
    """First run after the upgrade (inside a write session): read the old JSON file once, keep it as ``.migrated``."""
    if conn.execute("SELECT 1 FROM kv WHERE key=?", (key,)).fetchone():
        return None
    try:
        with open(json_path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        data = None
    conn.execute("INSERT OR REPLACE INTO kv(key, value) VALUES (?, ?)", (key, "1"))
    if data is not None and moves is not None:
        moves.append(json_path)           # renamed by the caller once the transaction has committed
    return data


def _flag_set(key: str) -> bool:
    with db_session() as conn:
        return conn.execute("SELECT 1 FROM kv WHERE key=?", (key,)).fetchone() is not None


DEFAULT_QUEUE = "Default"
MAX_QUEUES = 12


def normalize_queue_name(name) -> str:
    """A queue name as stored: trimmed, at most 40 characters, "Default" when empty."""
    text = " ".join(str(name or "").split())[:40]
    return text or DEFAULT_QUEUE


def normalize_queue_settings(raw) -> dict:
    """``{name: {"max_concurrent", "paused", "days", "start", "end"}}`` with every field valid.

    ``max_concurrent`` 0 means no limit beyond the global one; ``days`` is the same syntax as the scheduled
    start ("daily", "weekdays", "weekend", "mon,wed"); ``start`` and ``end`` are "HH:MM" (both empty: always open).
    """
    clean: dict = {}
    if not isinstance(raw, dict):
        return clean
    for name, spec in raw.items():
        if len(clean) >= MAX_QUEUES or not isinstance(spec, dict):
            continue
        key = normalize_queue_name(name)
        entry = {"max_concurrent": 0, "paused": bool(spec.get("paused", False)), "days": "daily", "start": "", "end": ""}
        try:
            entry["max_concurrent"] = max(0, min(int(spec.get("max_concurrent", 0) or 0), MAX_CONCURRENT_DOWNLOADS_CAP))
        except (TypeError, ValueError):
            pass
        for field_name in ("start", "end"):
            value = str(spec.get(field_name) or "").strip()
            if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value):
                entry[field_name] = value
        days = str(spec.get("days") or "daily").strip().lower().replace(" ", "")
        names = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}
        if days in ("daily", "all", "weekdays", "weekend") or (days and set(days.split(",")) <= names):
            entry["days"] = days
        clean[key] = entry
    return clean


def load_queue_settings() -> dict:
    try:
        with db_session() as conn:
            row = conn.execute("SELECT value FROM kv WHERE key='queue_settings'").fetchone()
        return normalize_queue_settings(json.loads(row[0])) if row else {}
    except (sqlite3.Error, ValueError):
        return {}


def save_queue_settings(settings: dict) -> bool:
    try:
        with db_session(True) as conn:
            conn.execute("INSERT OR REPLACE INTO kv(key, value) VALUES ('queue_settings', ?)",
                         (json.dumps(normalize_queue_settings(settings)),))
        return True
    except sqlite3.Error:
        return False


def _history_row(entry: dict) -> tuple:
    return (str(entry.get("id") or ""), str(entry.get("date") or ""), str(entry.get("status") or ""),
            str(entry.get("url") or ""), str(entry.get("title") or ""), json.dumps(entry, ensure_ascii=False, default=str))


def _import_history_legacy(conn, moves: Optional[list] = None) -> None:
    legacy = _import_legacy_json(conn, HISTORY_PATH, "history_imported", moves)
    if isinstance(legacy, list):
        conn.executemany("INSERT INTO history(id, date, status, url, title, data) VALUES (?,?,?,?,?,?)",
                         [_history_row(e) for e in legacy[-HISTORY_LIMIT_ROWS:] if isinstance(e, dict)])


def load_history() -> list:
    try:
        if not _flag_set("history_imported"):
            moves: list = []
            with db_session(True) as conn:
                _import_history_legacy(conn, moves)
            _finish_legacy_moves(moves)
        with db_session() as conn:
            rows = conn.execute("SELECT data FROM history ORDER BY seq").fetchall()
    except sqlite3.Error:
        LOG.exception("history database unreadable")
        return []
    out = []
    for (blob,) in rows:
        try:
            entry = json.loads(blob)
        except ValueError:
            continue
        if isinstance(entry, dict):
            out.append(entry)
    return out


def save_history(history: list) -> bool:
    """Replace the stored history with ``history`` (newest ``HISTORY_LIMIT_ROWS`` kept) in one transaction."""
    rows = [_history_row(e) for e in history[-HISTORY_LIMIT_ROWS:] if isinstance(e, dict)]
    try:
        with db_session(True) as conn:
            conn.execute("DELETE FROM history")
            conn.executemany("INSERT INTO history(id, date, status, url, title, data) VALUES (?,?,?,?,?,?)", rows)
            conn.execute("INSERT OR REPLACE INTO kv(key, value) VALUES ('history_imported', '1')")
        return True
    except sqlite3.Error:
        LOG.exception("could not save history")
        return False


def append_history(entry: dict) -> bool:
    """Add one finished download without rewriting the rest (used by the headless server)."""
    try:
        moves: list = []
        with db_session(True) as conn:
            _import_history_legacy(conn, moves)
            conn.execute("INSERT INTO history(id, date, status, url, title, data) VALUES (?,?,?,?,?,?)", _history_row(entry))
            conn.execute("DELETE FROM history WHERE seq <= (SELECT MAX(seq) FROM history) - ?", (HISTORY_LIMIT_ROWS,))
        _finish_legacy_moves(moves)
        return True
    except sqlite3.Error:
        LOG.exception("could not append history")
        return False


def load_ignored_urls() -> list:
    try:
        with open(IGNORED_URLS_PATH, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        return [u for u in data if isinstance(u, str)] if isinstance(data, list) else []
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return []


def save_ignored_urls(urls: list) -> bool:
    return _atomic_write_json(IGNORED_URLS_PATH, sorted(set(urls)))


def load_url_rules() -> dict:
    try:
        with open(URL_RULES_PATH, "r", encoding="utf-8-sig") as file:
            data = json.load(file)
        if not isinstance(data, dict):
            return {"allowlist": [], "blocklist": []}
        return {
            name: sorted({value.strip().lower() for value in (data.get(name) or [] if isinstance(data.get(name), list) else [])
                    if isinstance(value, str) and value.strip()})
            for name in ("allowlist", "blocklist")
        }
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {"allowlist": [], "blocklist": []}


def save_url_rules(rules: dict) -> bool:
    clean = {
        name: sorted({value.strip().lower() for value in (rules.get(name) or [] if isinstance(rules.get(name), (list, set, tuple)) else [])
                if isinstance(value, str) and value.strip()})
        for name in ("allowlist", "blocklist")
    }
    return _atomic_write_json(URL_RULES_PATH, clean)


# ======================================================================
# JSON-safe options for queue state (full) and history (whitelisted)
# ======================================================================

_unsafe_option_warned: set = set()


def _json_safe_options(options: dict, item_title: str = "", item_id: str = "") -> dict:
    safe: Dict[str, Any] = {}
    for key, value in options.items():
        if key == "download_ranges":
            try:
                spans = value(None, None)
                span = spans[0] if spans else None
            except Exception as e:  # noqa: BLE001
                span = None
                if item_id not in _clip_range_warned_item_ids:
                    _clip_range_warned_item_ids.add(item_id)
                    logger.warning(
                        f"Couldn't read clip range for '{item_title or 'item'}' while saving "
                        f"queue state ({e}); it will download the FULL video if resumed. "
                        "(This is logged once per item, not on every autosave.)"
                    )
            if span:
                end_time = span.get("end_time")
                safe["clip_range"] = {
                    "start_time": span.get("start_time", 0.0),
                    "end_time": end_time if end_time not in (None, float("inf")) else None,
                }
            continue
        if isinstance(value, set):
            safe[key] = sorted(value)
        elif key == "postprocessors" and isinstance(value, list):
            safe_pps = []
            for pp in value:
                pp = dict(pp)
                for pp_key, pp_val in pp.items():
                    if isinstance(pp_val, set):
                        pp[pp_key] = sorted(pp_val)
                safe_pps.append(pp)
            safe[key] = safe_pps
        else:
            # BUG-42: callables/objects (from --match-filters, --retry-sleep,
            # --dateafter ...) are not JSON. Drop just that key instead of
            # letting json.dump fail for the whole queue file.
            try:
                json.dumps(value)
            except (TypeError, ValueError, OverflowError):
                if (item_id, key) not in _unsafe_option_warned:
                    _unsafe_option_warned.add((item_id, key))
                    logger.warning(
                        f"Option '{key}' for '{item_title or 'item'}' can't be saved "
                        "to the queue file and will be missing if the item is resumed."
                    )
                continue
            safe[key] = value
    return safe


def _history_safe_options(options: dict, item_title: str = "", item_id: str = "") -> dict:
    filtered = {k: v for k, v in options.items() if k in _HISTORY_SAFE_OPTION_KEYS}
    return _json_safe_options(filtered, item_title, item_id)


# ======================================================================
# Queue state
# ======================================================================
# NOTE (R7): persistence no longer has a "_redacted_private_entry"
# helper. The previous approach was to write a redacted placeholder for
# private items and rely on restore_state recognising and dropping it.
# That round-tripped back to an empty-URL download on the next launch:
# the placeholder was in the state file, restore_state passed it
# through unchanged, and the queue ended up starting a download with no
# URL that failed immediately, wrote a *public* "Failed" row into
# history, and incremented the failure counter. Private items are now
# skipped entirely at write time (see save_queue_state) and any
# left-over private entries in older state files are dropped at load
# time (see migrate_queue_state). Both paths count what they skip into
# state["skipped_private"] so the caller can report it.

def _scrub_download_settings(settings: Any) -> dict:
    """Return a copy of a download_settings dict with credential-bearing
    fields stripped.

    download_settings is a snapshot of the options panel taken at
    enqueue time (see main._download_settings_snapshot). It travels to
    disk in two places - the queue-state file and every history entry -
    so the same fields R2 filters out of item["options"] must be
    filtered here too.

    The panel dict (options_panel.current_settings_dict) is where the
    leak lived: it holds proxy (whose URL often carries user:pass),
    user_agent (a fingerprintable string, and one the user may have set
    site-specifically), cookie_file (an absolute path under their home
    directory), cookie_profile_id, and cookie_source. The panel's key
    names don't match the yt-dlp option names that _QUEUE_SECRET_OPTION_KEYS
    filters - cookie_file vs cookiefile; user_agent has no equivalent
    at all - which is why _DOWNLOAD_SETTINGS_SECRET_KEYS exists as a
    separate superset.

    The scrub is a no-op when download_settings has no "panel" key, so
    a hand-built state dict (tests, older formats) still passes
    through unchanged."""
    if not isinstance(settings, dict):
        return {}
    out = dict(settings)
    # A flat dict (no "panel" key) from another caller is scrubbed too.
    for key in _DOWNLOAD_SETTINGS_SECRET_KEYS:
        out.pop(key, None)
    panel = out.get("panel")
    if isinstance(panel, dict):
        scrubbed = {
            key: value for key, value in panel.items()
            if key not in _DOWNLOAD_SETTINGS_SECRET_KEYS
        }
        # cookie_profile_id and cookie_source aren't credentials per se,
        # but restoring them would silently re-apply whatever cookies
        # the referenced profile holds today - not the ones the download
        # actually used. That's a data-consistency problem as much as a
        # privacy one, so they're dropped alongside the secrets.
        scrubbed.pop("cookie_profile_id", None)
        scrubbed.pop("cookie_source", None)
        out["panel"] = scrubbed
    return out

def save_queue_state(queue_items: dict, pending_ids: list) -> bool:
    skipped_private = 0
    state: Dict[str, Any] = {
        "schema_version": QUEUE_STATE_SCHEMA_VERSION,
        "timestamp": time.time(),
        "items": {},
        "pending_ids": list(pending_ids),
        # Overwritten below with the real count; initialised here so the
        # key is present even when there's nothing to write.
        "skipped_private": 0,
    }
    for item_id, item in queue_items.items():
        # M12: also persist Verifying. A download that finished its
        # bytes but was interrupted mid-verification is a resumable
        # state - the file is on disk, only the decode pass is
        # missing - but the previous filter dropped it, so the item
        # vanished on restart and the file was orphaned.
        if item["status"] in ("Queued", "Downloading", "Paused", "Verifying"):
            # R7: private items are not written to disk at all. ...
            if item.get("private"):
                skipped_private += 1
                continue
            # R2: never persist credential-bearing options to the plaintext
            # state file - see _QUEUE_SECRET_OPTION_KEYS above. The values
            # are re-applied to the restored item from the *current*
            # session's options panel (see main._current_session_options),
            # so a restored download still authenticates.
            safe_options = _scrub_extractor_args({
                key: value for key, value in item["options"].items()
                if key not in _QUEUE_SECRET_OPTION_KEYS
            })
            state["items"][item_id] = {
                "url": item["url"],
                "options": _json_safe_options(safe_options, item.get("title", ""), item_id),
                "title": item["title"],
                "status": item["status"],
                "folder": item.get("folder"),
                "group_id": item.get("group_id"),
                "group_title": item.get("group_title") or "",
                "priority": item.get("priority", "Normal"),
                "queue": item.get("queue", DEFAULT_QUEUE),
                "video_id": item.get("video_id"),
                # R2: scrub credentials from the nested panel dict too.
                # See _scrub_download_settings' docstring for why the
                # filter can't live on item["options"] alone.
                "download_settings": _scrub_download_settings(
                    item.get("download_settings")
                ),
                "retry_policy": item.get("retry_policy", {}),
                "private": False,
                # Reservation triple: needed so a restored item re-claims
                # its title on the in-memory reservation set. Without it,
                # a same-title enqueue during the restored item's first
                # run could pick the same path (see _duplicate_action /
                # title_is_reserved in main.py and queue_manager.py).
                "reserved_folder": item.get("reserved_folder"),
                "reserved_title": item.get("reserved_title"),
            }
    state["skipped_private"] = skipped_private
    return _store_queue_state(state)

def migrate_queue_state(state: dict) -> dict:
    version = state.get("schema_version", 0)
    if not isinstance(version, int) or version < 0:
        version = 0

    # R7: carry forward the count from save_queue_state (which tells the
    # restore prompt how many private items were dropped at save time),
    # and add to it any private entries we drop here while cleaning up
    # an older state file. Either source means "N private items that
    # couldn't be restored" from the user's point of view, so summing is
    # what they want to see.
    raw_skipped = state.get("skipped_private", 0)
    skipped_private = raw_skipped if isinstance(raw_skipped, int) and raw_skipped >= 0 else 0

    raw_items = state.get("items", {})
    if not isinstance(raw_items, dict):
        raw_items = {}

    clean_items = {}
    for item_id, item in raw_items.items():
        if not isinstance(item, dict):
            logger.warning(f"Dropping unrestorable queue-state entry '{item_id}' (not a dict).")
            continue

        # R7: private entries from older state files - H7-era redacted
        # placeholders (empty url/title) or pre-H7 entries that carried
        # a "private": True flag but weren't yet being filtered on save -
        # are dropped here rather than restored. A redacted placeholder
        # has nothing to restore, and a non-redacted private entry would
        # be restored as a *public* download and defeat private mode.
        # Both count into skipped_private so main can report them.
        if item.get("private"):
            skipped_private += 1
            continue

        if not item.get("url") or "options" not in item:
            logger.warning(f"Dropping unrestorable queue-state entry '{item_id}' (missing required fields).")
            continue
        clean_items[item_id] = {
            "url": item["url"],
            "options": item.get("options") if isinstance(item.get("options"), dict) else {},
            "title": item.get("title") or item["url"],
            "status": item.get("status") if item.get("status") in
            ("Queued", "Downloading", "Paused", "Verifying") else "Queued",
            "folder": item.get("folder"),
            "group_id": item.get("group_id"),
            "group_title": item.get("group_title") if isinstance(item.get("group_title"), str) else "",
            "priority": item.get("priority") if item.get("priority") in PRIORITY_LEVELS else "Normal",
            "queue": normalize_queue_name(item.get("queue")),
            "video_id": item.get("video_id") if isinstance(item.get("video_id"), str) else None,
            "download_settings": _scrub_download_settings(item.get("download_settings")),
            "retry_policy": item.get("retry_policy") if isinstance(item.get("retry_policy"), dict) else {},
            "private": False,
            "reserved_folder": item.get("reserved_folder") if isinstance(item.get("reserved_folder"), str) else None,
            "reserved_title": item.get("reserved_title") if isinstance(item.get("reserved_title"), str) else None,
        }

    pending_ids = state.get("pending_ids", [])
    if not isinstance(pending_ids, list):
        pending_ids = []

    return {
        "schema_version": QUEUE_STATE_SCHEMA_VERSION,
        "timestamp": state.get("timestamp", time.time()),
        "items": clean_items,
        "pending_ids": [i for i in pending_ids if isinstance(i, str)],
        "skipped_private": skipped_private,
    }


def _store_queue_state(state: dict) -> bool:
    try:
        with db_session(True) as conn:
            conn.execute("INSERT OR REPLACE INTO kv(key, value) VALUES ('queue_state', ?)", (json.dumps(state, ensure_ascii=False, default=str),))
            conn.execute("INSERT OR REPLACE INTO kv(key, value) VALUES ('queue_state_imported', '1')")
        return True
    except sqlite3.Error:
        LOG.exception("could not save queue state")
        return False


def load_queue_state() -> Optional[dict]:
    try:
        if not _flag_set("queue_state_imported"):
            moves: list = []
            with db_session(True) as conn:
                legacy = _import_legacy_json(conn, QUEUE_STATE_PATH, "queue_state_imported", moves)
                if isinstance(legacy, dict):
                    conn.execute("INSERT OR REPLACE INTO kv(key, value) VALUES ('queue_state', ?)", (json.dumps(legacy),))
            _finish_legacy_moves(moves)
        with db_session() as conn:
            row = conn.execute("SELECT value FROM kv WHERE key='queue_state'").fetchone()
        state = json.loads(row[0]) if row else None
        if not isinstance(state, dict) or "items" not in state:
            return None
        return migrate_queue_state(state)
    except (sqlite3.Error, ValueError):
        return None


def clear_queue_state() -> None:
    try:
        with db_session(True) as conn:
            conn.execute("DELETE FROM kv WHERE key='queue_state'")
    except sqlite3.Error:
        pass


# ======================================================================
# Cookie profiles
# ======================================================================

def normalize_cookie_profile(profile: Any) -> Optional[dict]:
    if not isinstance(profile, dict):
        return None
    profile_id = profile.get("id")
    name = profile.get("name")
    source = profile.get("source")
    if not isinstance(profile_id, str) or not isinstance(name, str) or not isinstance(source, str):
        return None
    normalized = {
        "schema_version": COOKIE_PROFILES_SCHEMA_VERSION,
        "id": profile_id,
        "name": name,
        "source": source,
        "file_path": profile.get("file_path") if isinstance(profile.get("file_path"), str) else "",
        "browser": profile.get("browser") if isinstance(profile.get("browser"), str) else "",
        "browser_profile": profile.get("browser_profile") if isinstance(profile.get("browser_profile"), str) else "",
    }
    return normalized


def load_cookie_profiles() -> list:
    try:
        with open(COOKIE_PROFILES_PATH, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return []
    if not isinstance(data, list):
        return []

    profiles = []
    for raw in data:
        normalized = normalize_cookie_profile(raw)
        if normalized is None:
            logger.warning(f"Dropping unreadable cookie profile entry: {raw!r}")
            continue
        profiles.append(normalized)
    return profiles


def save_cookie_profiles(profiles: list) -> bool:
    return _atomic_write_json(COOKIE_PROFILES_PATH, profiles)


# ======================================================================
# Download profiles
# ======================================================================

def normalize_download_profile(profile: Any) -> Optional[dict]:
    if not isinstance(profile, dict):
        return None
    profile_id = profile.get("id")
    name = profile.get("name")
    settings = profile.get("settings")
    if not isinstance(profile_id, str) or not isinstance(name, str) or not isinstance(settings, dict):
        return None

    raw_format = profile.get("format")
    raw_format = raw_format if isinstance(raw_format, dict) else {}
    return {
        "schema_version": DOWNLOAD_PROFILES_SCHEMA_VERSION,
        "id": profile_id,
        "name": name,
        "settings": validate_settings(settings),
        "destination": profile.get("destination") if isinstance(profile.get("destination"), str) else "",
        "quick_preset": profile.get("quick_preset") if isinstance(profile.get("quick_preset"), str) else "",
        "format": {
            key: raw_format.get(key) if isinstance(raw_format.get(key), str) else ""
            for key in ("quality", "height", "bitrate", "vbr", "selector", "fps", "vcodec", "acodec", "format_id")
        },
    }


def load_download_profiles() -> list:
    try:
        with open(DOWNLOAD_PROFILES_PATH, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return []
    if not isinstance(data, list):
        return []

    profiles = []
    for raw in data:
        normalized = normalize_download_profile(raw)
        if normalized is None:
            logger.warning(f"Dropping unreadable download profile entry: {raw!r}")
            continue
        profiles.append(normalized)
    return profiles


def save_download_profiles(profiles: list) -> bool:
    return _atomic_write_json(DOWNLOAD_PROFILES_PATH, profiles)


# ======================================================================
# Stats
# ======================================================================

def get_default_stats() -> dict:
    return {
        "total_downloads": 0,
        "successful": 0,
        "failed": 0,
        "total_bytes": 0,
        "total_time": 0,
        "by_website": {},
        "by_format": {},
        "history": [],
    }


def load_stats() -> dict:
    try:
        with open(STATS_PATH, "r", encoding="utf-8-sig") as f:
            raw = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return get_default_stats()
    return _normalize_stats(raw)


def _clean_stats_entry(entry: dict) -> dict:
    """Make size/duration finite non-negative numbers so the dashboard's
    sums can't raise on a null or text value in a hand-edited file."""
    cleaned = dict(entry)
    for key in ("size", "duration"):
        value = cleaned.get(key, 0)
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value < 0):
            value = 0
        cleaned[key] = value
    return cleaned


def _normalize_stats(raw: Any) -> dict:
    """Return a stats dict with every expected key present and each
    value the right type, layering whatever the on-disk file has over
    get_default_stats().

    Without this, a stats file that's empty ({}), missing keys, or has
    a "history" that isn't a list makes load_stats() return a malformed
    dict, and update_stats() then raises on its first
    `stats["total_downloads"] += 1` (KeyError) or
    `stats["history"].append(...)` (AttributeError). Before this guard
    existed, that exception propagated up through
    QueueManager._complete_download on the GUI thread and skipped
    summary_changed and _try_start_next - so a single hand-edited or
    truncated stats file could leave the queue permanently stalled
    after the next download finished.

    Unknown extra keys are dropped (there shouldn't be any); a
    "history" list keeps only the dict entries so a stray string or
    null in the middle of the list doesn't break per-entry reads in
    stats_analytics."""
    if not isinstance(raw, dict):
        return get_default_stats()
    result = dict(get_default_stats())
    for key in ("total_downloads", "successful", "failed",
                "total_bytes", "total_time"):
        value = raw.get(key)
        if isinstance(value, bool):
            continue
        if key == "total_time":
            # update_stats adds float durations, so a float is valid here.
            if isinstance(value, (int, float)) and math.isfinite(value) and value >= 0:
                result[key] = value
        elif isinstance(value, int):
            result[key] = value
    for key in ("by_website", "by_format"):
        value = raw.get(key)
        if isinstance(value, dict):
            result[key] = {
                str(k): int(v) for k, v in value.items()
                if isinstance(v, (int, float)) and not isinstance(v, bool)
                and (isinstance(v, int) or math.isfinite(v))
            }
    history = raw.get("history")
    if isinstance(history, list):
        result["history"] = [_clean_stats_entry(h) for h in history if isinstance(h, dict)]
    return result


def save_stats(stats: dict) -> bool:
    return _atomic_write_json(STATS_PATH, stats)


def update_stats(success: bool, file_size: int = 0, duration: float = 0,
                  website: str = "", fmt: str = "") -> None:
    """Append one download event to the persistent stats log.

    Phase 6 (statistics dashboard): each history row now also carries
    "duration" and "format" so the dashboard can compute average speed
    per website and breakdowns by format without a separate store.
    Older rows lacking those fields are handled by stats_analytics'
    defensive reads, so no migration is needed.

    The history cap is 5000 (up from 100). Each entry is ~120 bytes, so
    the file stays under 1 MB even at the cap - small enough to load
    synchronously on every stats read, large enough to give the "All
    time" range meaningful data.

    The whole body is wrapped in try/except because this runs on the
    GUI thread from QueueManager._complete_download, and a raised
    exception here would skip summary_changed and _try_start_next and
    leave the queue stalled after the current download finishes.
    load_stats() is now defensive so a malformed file doesn't raise,
    but the belt-and-braces guard means a future change to this
    function (or an unexpected input) still can't stall the pipeline.
    Failures are logged and swallowed."""
    try:
        stats = load_stats()
        stats["total_downloads"] += 1
        if success:
            stats["successful"] += 1
            stats["total_bytes"] += file_size
            stats["total_time"] += duration
        else:
            stats["failed"] += 1
        if website:
            stats["by_website"][website] = stats["by_website"].get(website, 0) + 1
        if fmt:
            stats["by_format"][fmt] = stats["by_format"].get(fmt, 0) + 1
        stats["history"].append({
            "time": datetime.now().isoformat(),
            "success": success,
            "size": file_size,
            "website": website,
            "duration": float(duration) if duration else 0.0,
            "format": fmt or "",
        })
        stats["history"] = stats["history"][-5000:]
        save_stats(stats)
    except Exception as e:  # noqa: BLE001
        logger.error(f"Could not update stats: {e}")


# ======================================================================
# Settings
# ======================================================================

def backup_config() -> bool:
    """Copy the current settings file to CONFIG_BACKUP_PATH, atomically.

    Before this, the copy was a bare shutil.copy2 — a crash mid-copy
    left a torn CONFIG_BACKUP_PATH, and the next
    restore_config_backup() would overwrite a good CONFIG_PATH with
    that torn backup. Same failure shape as _atomic_write_json's own
    .bak handling (fixed in the same batch): the .bak file is the
    user's rollback point, so it must be written as atomically as the
    file it backs up."""
    try:
        if not CONFIG_PATH.exists():
            return False
        tmp = CONFIG_BACKUP_PATH.with_name(f"{CONFIG_BACKUP_PATH.name}.{os.getpid()}.tmp")
        with _WRITE_LOCK:
            shutil.copy2(CONFIG_PATH, tmp)
            os.replace(tmp, CONFIG_BACKUP_PATH)
        _fsync_dir(CONFIG_BACKUP_PATH.parent)
        return True
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except (OSError, UnboundLocalError):
            pass
        return False


def restore_config_backup() -> bool:
    """Replace CONFIG_PATH with CONFIG_BACKUP_PATH, atomically.

    Same reasoning as backup_config — a crash mid-copy here would
    leave CONFIG_PATH torn, destroying the user's current settings
    even though the backup file itself is intact. Writing to a tmp
    then os.replace-ing means the pre-restore CONFIG_PATH survives a
    crash and can be recovered from its own .bak."""
    try:
        if not CONFIG_BACKUP_PATH.exists():
            return False
        tmp = CONFIG_PATH.with_name(f"{CONFIG_PATH.name}.{os.getpid()}.tmp")
        with _WRITE_LOCK:
            shutil.copy2(CONFIG_BACKUP_PATH, tmp)
            os.replace(tmp, CONFIG_PATH)
        _fsync_dir(CONFIG_PATH.parent)
        return True
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except (OSError, UnboundLocalError):
            pass
        return False

def migrate_settings(raw: dict) -> dict:
    if not isinstance(raw, dict):
        return {}
    version = raw.get("schema_version", 0)
    if not isinstance(version, int) or version < 0:
        version = 0
    if version < SETTINGS_SCHEMA_VERSION:
        raw["schema_version"] = SETTINGS_SCHEMA_VERSION
    return raw


def load_settings() -> dict:
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8-sig") as f:
            raw = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return validate_settings(migrate_settings(raw))


def validate_settings(raw: dict, base: Optional[dict] = None) -> dict:
    validated: Dict[str, Any] = {}
    validated["schema_version"] = SETTINGS_SCHEMA_VERSION

    validated["folder"] = _str_field(
        raw, base, "folder", str(Path.home() / "Downloads"), allow_empty=True,
    )
    validated["media_type"] = _enum_field(raw, base, "media_type", ("video", "audio"), "video")
    validated["preferred_quality"] = _enum_field(
        raw, base, "preferred_quality", VIDEO_QUALITY_PRESETS, "Best",
    )
    validated["container"] = _enum_field(raw, base, "container", CONTAINER_OPTIONS, "Auto")

    audio_default = _field_fallback(base, "audio_format", "MP3")
    audio_value = _raw_or_fallback(raw, base, "audio_format", "MP3")
    if audio_value == "WebM":
        audio_value = "Opus"
    validated["audio_format"] = audio_value if audio_value in AUDIO_FORMAT_OPTIONS else audio_default

    validated["mp3_quality"] = _enum_field(raw, base, "mp3_quality", MP3_QUALITIES, "192 kbps")

    validated["download_subs"] = _bool_field(raw, base, "download_subs", False)
    validated["include_auto_captions"] = _bool_field(raw, base, "include_auto_captions", True)
    validated["download_thumb"] = _bool_field(raw, base, "download_thumb", False)
    validated["dark_mode"] = _bool_field(raw, base, "dark_mode", False)
    validated["auto_check_ytdlp_updates"] = _bool_field(raw, base, "auto_check_ytdlp_updates", True)
    validated["auto_check_app_updates"] = _bool_field(raw, base, "auto_check_app_updates", True)
    validated["app_update_channel"] = _enum_field(
        raw, base, "app_update_channel", APP_UPDATE_CHANNELS, "Stable",
    )
    validated["last_app_update_check"] = _str_field(
        raw, base, "last_app_update_check", "", allow_empty=True,
    )
    # Item 5: last version whose What's New dialog was acknowledged.
    # Blank on a fresh install (no dialog) or after a first-run wizard
    # (also no dialog - the wizard is the intro). Set on every
    # subsequent version bump whose version has release notes.
    validated["last_seen_version"] = _str_field(
        raw, base, "last_seen_version", "", allow_empty=True,
    )
    validated["last_ytdlp_update_check"] = _str_field(
        raw, base, "last_ytdlp_update_check", "", allow_empty=True,
    )
    validated["theme_mode"] = _enum_field(raw, base, "theme_mode", ("manual", "system"), "manual")
        # Part 5: Simple shows resolution + container only; Advanced shows everything.
    validated["ui_level"] = _enum_field(raw, base, "ui_level", ("simple", "advanced"), "simple")
    # Part 6: free-text yt-dlp flags added to every download (parsed by core.media).
    validated["raw_ydl_options"] = _str_field(raw, base, "raw_ydl_options", "", allow_empty=True)
    # Part 8: dynamic colour and window effects (see ui/appearance.py).
    validated["accent_source"] = _enum_field(raw, base, "accent_source", ("default", "color", "system", "wallpaper", "preset"), "default")
    from core.presets import DEFAULT_PRESET, preset_ids
    validated["theme_preset"] = _enum_field(raw, base, "theme_preset", tuple(preset_ids()), DEFAULT_PRESET)
    validated["glass_strength"] = _enum_field(raw, base, "glass_strength", ("subtle", "balanced", "bold"), "bold")
    validated["reduce_transparency"] = _bool_field(raw, base, "reduce_transparency", False)
    _accent = _str_field(raw, base, "accent_color", "#6750A4")
    validated["accent_color"] = _accent if re.fullmatch(r"#[0-9A-Fa-f]{6}", _accent or "") else "#6750A4"
    validated["accent_variant"] = _enum_field(
        raw, base, "accent_variant",
        ("tonal_spot", "vibrant", "expressive", "fruit_salad", "neutral", "monochrome"), "tonal_spot")
    _contrast = raw.get("accent_contrast", (base or {}).get("accent_contrast", 0.0))
    try:
        validated["accent_contrast"] = max(0.0, min(1.0, float(_contrast)))
    except (TypeError, ValueError, OverflowError):
        try:
            validated["accent_contrast"] = max(0.0, min(1.0, float((base or {}).get("accent_contrast", 0.0))))
        except (TypeError, ValueError, OverflowError):
            validated["accent_contrast"] = 0.0
    validated["window_material"] = _enum_field(raw, base, "window_material", ("none", "mica", "mica_alt", "acrylic"), "none")
    validated["fx_titlebar"] = _bool_field(raw, base, "fx_titlebar", True)
    validated["fx_theme_fade"] = _bool_field(raw, base, "fx_theme_fade", True)
    validated["fx_window_fade"] = _bool_field(raw, base, "fx_window_fade", True)
    # PART 2: layout direction. "auto" defers to Qt (which reads the
    # system locale), "ltr" / "rtl" force it. Used by main._apply_theme.
    validated["ui_layout_direction"] = _enum_field(
        raw, base, "ui_layout_direction",
        ("auto", "ltr", "rtl"), "auto",
    )
    # Window memory: saveGeometry() bytes as base64 text, and the page
    # that was open. Anything malformed falls back to "no saved state"
    # so a hand-edited file can never stop the window from opening.
    _geo = raw.get("window_geometry", (base or {}).get("window_geometry", ""))
    validated["window_geometry"] = (
        _geo if isinstance(_geo, str) and 0 < len(_geo) <= 4096
        and re.fullmatch(r"[A-Za-z0-9+/=]+", _geo) else ""
    )
    validated["ui_density"] = _enum_field(
        raw, base, "ui_density", ("comfortable", "compact"), "comfortable",
    )
    validated["last_page"] = _enum_field(
        raw, base, "last_page",
        ("download", "queue", "torrents", "history", "tools", "settings"), "download",
    )
    # Item 13: font-size scale (percentage). The four values the
    # Appearance tab offers are the only valid ones; anything else
    # (a hand-edited file, a value from a future version we don't know
    # about) falls back to 100 so the stylesheet can't be produced
    # with an absurd font size.
    _scale = _int_field(raw, base, "ui_font_scale", 100, min_val=90, max_val=130)
    validated["ui_font_scale"] = _scale if _scale in (90, 100, 115, 130) else 100
    validated["minimize_to_tray"] = _bool_field(raw, base, "minimize_to_tray", True)
    # Close-button behavior. Three-way enum replacing the old boolean,
    # which was a source of confusion: users expected the X button to
    # quit unless a download was running, and the old boolean only
    # offered "always hide" or "always quit". "tray_if_active" is the
    # middle ground most people want.
    #
    # Migration: an old settings file that only has "minimize_to_tray"
    # maps to "tray_always" (True) or "quit" (False) so existing users
    # see no behavioral change until they pick a new mode.
    _close_choices = ("tray_always", "tray_if_active", "quit")
    _raw_close = raw.get("close_behavior")
    if _raw_close in _close_choices:
        validated["close_behavior"] = _raw_close
    elif "minimize_to_tray" not in raw and (base or {}).get("close_behavior") in _close_choices:
        # Partial update that mentions neither key: keep the base value
        # instead of collapsing tray_if_active into tray_always.
        validated["close_behavior"] = (base or {})["close_behavior"]
    else:
        # No close_behavior field in the file (or an invalid value) -
        # derive from the legacy boolean so the migration is lossless.
        validated["close_behavior"] = (
            "tray_always" if validated["minimize_to_tray"] else "quit"
        )
    # Keep minimize_to_tray in sync with close_behavior. Any code
    # (including any external script or an older version of this app)
    # that still reads the legacy key sees the right "close to tray at
    # all" answer without needing to know about the new enum.
    validated["minimize_to_tray"] = validated["close_behavior"] != "quit"
    # "" = ask each time; "mkv" = auto-switch container when a WebM
    # output would break thumbnail embedding; "skip" = never switch,
    # just skip the embed for that download. Empty string keeps the
    # original ask-every-time behaviour for existing users.
    validated["thumbnail_webm_choice"] = _str_field(
        raw, base, "thumbnail_webm_choice", "", allow_empty=True,
    )
    validated["advanced_formats"] = _bool_field(raw, base, "advanced_formats", False)

    validated["sub_lang"] = _str_field(raw, base, "sub_lang", "en", allow_empty=False)
    validated["sub_format"] = _enum_field(raw, base, "sub_format", SUBTITLE_FORMAT_OPTIONS, "SRT")
    validated["folder_structure"] = _enum_field(
        raw, base, "folder_structure", FOLDER_STRUCTURE_OPTIONS, FOLDER_STRUCTURE_OPTIONS[0],
    )
    # Phase 5 item 7: custom folder names for "By type (Videos/Audio)".
    # sanitize_filename runs at use time (in resolve_download_folder),
    # so a bad value here can't escape into the filesystem.
    validated["video_folder_name"] = _str_field(
        raw, base, "video_folder_name", "Videos", allow_empty=False,
    )
    validated["audio_folder_name"] = _str_field(
        raw, base, "audio_folder_name", "Audio", allow_empty=False,
    )
    validated["max_concurrent_downloads"] = _int_field(
        raw, base, "max_concurrent_downloads", DEFAULT_MAX_CONCURRENT_DOWNLOADS,
        min_val=MIN_CONCURRENT_DOWNLOADS, max_val=MAX_CONCURRENT_DOWNLOADS_CAP,
    )
    validated["max_concurrent_per_domain"] = _int_field(
        raw, base, "max_concurrent_per_domain", 2,
        min_val=1, max_val=MAX_CONCURRENT_DOWNLOADS_CAP,
    )

    # Phase 5 item 1: bandwidth schedules. Each entry must be a dict
    # with valid HH:MM start/end and a non-negative int limit_kbps.
    # Invalid entries are dropped (not raised) so a hand-edited
    # settings file can't crash startup.
    raw_schedules = _raw_or_fallback(
        raw, base, "bandwidth_schedules", [],
    )
    clean_schedules: list = []
    if isinstance(raw_schedules, list):
        for entry in raw_schedules:
            if not isinstance(entry, dict):
                continue
            try:
                start = str(entry.get("start", "")).strip()
                end = str(entry.get("end", "")).strip()
                limit = int(entry.get("limit_kbps", 0))
            except (TypeError, ValueError, OverflowError):
                continue
            from core.base import _HHMM_RE as _SCHED_RE
            if not _SCHED_RE.match(start) or not _SCHED_RE.match(end):
                continue
            if limit < 0:
                continue
            days = parse_days(entry.get("days"))
            if days is None:
                continue
            clean_schedules.append({
                "start": start, "end": end, "limit_kbps": limit, "days": days,
            })
    validated["bandwidth_schedules"] = clean_schedules

    # Phase 5 item 2: per-site speed overrides. Dict of {host: kbps|None}.
    # None (like a missing host) means "inherit"; use 0 for unlimited. Host strings are
    # lowercased; invalid values are dropped.
    raw_site_limits = _raw_or_fallback(
        raw, base, "per_site_speed_limits", {},
    )
    clean_site_limits: dict = {}
    if isinstance(raw_site_limits, dict):
        for host, value in raw_site_limits.items():
            if not isinstance(host, str) or not host.strip():
                continue
            host = host.strip().lower().removeprefix("www.").rstrip(".")
            if not host:
                continue
            if value is None:
                clean_site_limits[host] = None
                continue
            try:
                kbps = int(value)
            except (TypeError, ValueError, OverflowError):
                continue
            if kbps >= 0:
                clean_site_limits[host] = kbps
    validated["per_site_speed_limits"] = clean_site_limits

    # #17: per-site request delay. Same shape as per-site speed
    # limits but stores milliseconds-to-sleep-between-requests. A
    # value of 0 means "no delay for this host" (overriding the
    # global min/max request interval). None / missing means
    # "inherit" and is dropped from the dict on save.
    raw_site_delays = _raw_or_fallback(
        raw, base, "per_site_request_delay_ms", {},
    )
    clean_site_delays: dict = {}
    if isinstance(raw_site_delays, dict):
        for host, value in raw_site_delays.items():
            if not isinstance(host, str) or not host.strip():
                continue
            host = host.strip().lower().removeprefix("www.").rstrip(".")
            if not host:
                continue
            if value is None:
                continue
            try:
                delay_ms = int(value)
            except (TypeError, ValueError, OverflowError):
                continue
            if delay_ms >= 0:
                clean_site_delays[host] = delay_ms
    validated["per_site_request_delay_ms"] = clean_site_delays    

    # Phase 5 item 8: queue completion action + delay.
    from core.base import COMPLETION_ACTIONS, DEFAULT_COMPLETION_ACTION
    validated["completion_action"] = _enum_field(
        raw, base, "completion_action",
        COMPLETION_ACTIONS, DEFAULT_COMPLETION_ACTION,
    )
    # Phase 7 item 11: webhook URL + subscribed events.
    # URL must be empty or start with "https://"; anything else is
    # dropped, because a plain-http webhook leaks everything it
    # reports to anyone on the network path. If the user needs to
    # point at an internal HTTP service, they can set up a local
    # HTTPS reverse proxy - that's an explicit choice, not a default.
    _webhook_raw = _str_field(raw, base, "webhook_url", "", allow_empty=True)
    if _webhook_raw and not _webhook_raw.startswith("https://"):
        _webhook_raw = ""
    validated["webhook_url"] = _webhook_raw
    from core.base import WEBHOOK_EVENTS as _WEBHOOK_EVENTS
    _events_raw = _raw_or_fallback(raw, base, "webhook_events", [])
    if not isinstance(_events_raw, list):
        _events_raw = []
    validated["webhook_events"] = [
        e for e in _events_raw if isinstance(e, str) and e in _WEBHOOK_EVENTS
    ]
    validated["completion_action_delay_seconds"] = _int_field(
        raw, base, "completion_action_delay_seconds", 60,
        min_val=10, max_val=600,
    )
    validated["filename_format"] = _enum_field(
        raw, base, "filename_format", FILENAME_FORMAT_OPTIONS, "Title",
    )
    validated["custom_filename_template"] = _str_field(
        raw, base, "custom_filename_template", "%(title)s.%(ext)s", allow_empty=True,
    )
    validated["speed_limit"] = _enum_field(
        raw, base, "speed_limit", SPEED_LIMIT_OPTIONS, "Unlimited",
    )
    validated["custom_speed"] = _str_field(raw, base, "custom_speed", "", allow_empty=True)

    validated["notify_on_complete"] = _bool_field(raw, base, "notify_on_complete", True)
    validated["notify_only_when_all_done"] = _bool_field(raw, base, "notify_only_when_all_done", False)
    validated["scheduled_start"] = _str_field(raw, base, "scheduled_start", "", allow_empty=True)
    # R1: the absolute datetime at which the schedule fires, stored as
    # an ISO-8601 string. Restored by main.py via
    # queue_manager.restore_schedule_target so a restart honors the
    # original armed time rather than recomputing one from "now" - see
    # the docstring on that method for the overnight case this makes
    # work. Absent from older settings files, where it defaults to ""
    # and the pin is recomputed from "now" as if the value had just
    # been typed.
    validated["scheduled_start_at"] = _str_field(
        raw, base, "scheduled_start_at", "", allow_empty=True,
    )
    validated["post_download_command"] = _str_field(
        raw, base, "post_download_command", "", allow_empty=True,
    )
    from core.media import normalize_rules
    validated["post_download_rules"] = normalize_rules(
        raw["post_download_rules"] if "post_download_rules" in raw
        else (base or {}).get("post_download_rules", [])
    )
    validated["avoid_overwrite"] = _bool_field(raw, base, "avoid_overwrite", True)
    validated["embed_metadata"] = _bool_field(raw, base, "embed_metadata", False)
    validated["embed_chapters"] = _bool_field(raw, base, "embed_chapters", False)
    validated["embed_thumb_in_file"] = _bool_field(raw, base, "embed_thumb_in_file", False)
    validated["embed_subs"] = _bool_field(raw, base, "embed_subs", False)
    validated["clip_enabled"] = _bool_field(raw, base, "clip_enabled", False)
    validated["clip_start"] = _clip_time_field(raw, base, "clip_start", "00:00:00")
    validated["clip_end"] = _clip_time_field(raw, base, "clip_end", "")
    validated["clip_keyframes"] = _bool_field(raw, base, "clip_keyframes", True)
    validated["sponsorblock"] = _bool_field(raw, base, "sponsorblock", False)
    validated["sponsorblock_cats"] = _enum_field(
        raw, base, "sponsorblock_cats", SPONSORBLOCK_PRESETS, SPONSORBLOCK_PRESETS[0],
    )
    validated["clipboard_monitor"] = _bool_field(raw, base, "clipboard_monitor", False)
    validated["drop_zone_visible"] = _bool_field(raw, base, "drop_zone_visible", False)
    _zone_pos = raw.get("drop_zone_pos", (base or {}).get("drop_zone_pos"))
    validated["drop_zone_pos"] = (
        [int(_zone_pos[0]), int(_zone_pos[1])]
        if isinstance(_zone_pos, (list, tuple)) and len(_zone_pos) == 2
        and all(isinstance(v, int) and not isinstance(v, bool) and -100_000 <= v <= 100_000 for v in _zone_pos)
        else None
    )
    # Local REST API / MCP bridge: opt-in, loopback only (see core/integration.py).
    validated["api_enabled"] = _bool_field(raw, base, "api_enabled", False)
    validated["start_app_for_browser"] = _bool_field(raw, base, "start_app_for_browser", False)
    hotkey = _str_field(raw, base, "global_hotkey", "", allow_empty=True).strip()
    validated["global_hotkey"] = hotkey if _valid_hotkey(hotkey) else ""      # "" = off; e.g. "Ctrl+Alt+D"
    validated["lan_enabled"] = _bool_field(raw, base, "lan_enabled", False)   # let paired phones reach the app (off)
    validated["api_port"] = _int_field(raw, base, "api_port", 8765, min_val=1024, max_val=65535)
    validated["watch_folder_enabled"] = _bool_field(raw, base, "watch_folder_enabled", False)
    # Item 43: when True, main.py uses QNetworkInformation to hold the
    # queue while the OS reports a metered connection. Default False
    # so existing users see no behaviour change on first launch after
    # upgrading.
    validated["pause_on_metered"] = _bool_field(raw, base, "pause_on_metered", False)
    validated["pause_on_battery"] = _bool_field(raw, base, "pause_on_battery", False)    # hold the queue on battery power
    # Default-download-manager setup (core/defaults.py): what the user chose, and when we last reminded them.
    validated["start_with_windows"] = _bool_field(raw, base, "start_with_windows", False)
    validated["default_setup_done"] = _bool_field(raw, base, "default_setup_done", False)
    validated["defaults_last_nag"] = _int_field(raw, base, "defaults_last_nag", 0, min_val=0)
    validated["watch_folder_path"] = _str_field(
        raw, base, "watch_folder_path", "", allow_empty=True,
    )
    validated["proxy"] = _str_field(raw, base, "proxy", "", allow_empty=True)
    validated["user_agent"] = _str_field(raw, base, "user_agent", "", allow_empty=True)
    validated["max_retries"] = _int_field(raw, base, "max_retries", 3, min_val=0, max_val=10)
    for setting, default in (
        ("retry_network", True), ("retry_http", True), ("retry_timeout", True),
        ("retry_extraction", True), ("retry_fragments", True),
        ("retry_postprocessing", False), ("resume_partial_downloads", True),
        ("retry_stalled", True),
    ):
        validated[setting] = _bool_field(raw, base, setting, default)
    validated["retry_delay_seconds"] = _int_field(
        raw, base, "retry_delay_seconds", 5, min_val=1, max_val=3600,
    )
    # PART 2: per-site request pacing. Passed straight to yt-dlp's
    # sleep_interval / max_sleep_interval. Zero means "no artificial
    # delay" (current behaviour).
    validated["min_request_interval_ms"] = _int_field(
        raw, base, "min_request_interval_ms", 0, min_val=0, max_val=60000,
    )
    validated["max_request_interval_ms"] = _int_field(
        raw, base, "max_request_interval_ms", 0, min_val=0, max_val=60000,
    )
    # Item 8: stall detection. Bounded 30..600 s: below 30 s a slow
    # but healthy download would be killed spuriously; above 600 s
    # a genuinely dead connection wastes ten minutes before retry.
    validated["stall_timeout_seconds"] = _int_field(
        raw, base, "stall_timeout_seconds", 90, min_val=30, max_val=600,
    )
    validated["virus_scan"] = _enum_field(raw, base, "virus_scan", VIRUS_SCAN_OPTIONS, VIRUS_SCAN_OPTIONS[0])
    validated["virus_scan_delete"] = _bool_field(raw, base, "virus_scan_delete", False)
    validated["min_free_space_mb"] = _int_field(raw, base, "min_free_space_mb", 500, min_val=0, max_val=10_000_000)
    validated["duplicate_action"] = _enum_field(raw, base, "duplicate_action", ("Ask", "Skip", "Allow"), "Ask")
    validated["auto_verify_enabled"] = _bool_field(raw, base, "auto_verify_enabled", True)
    validated["auto_verify_max_size_mb"] = _int_field(
        raw, base, "auto_verify_max_size_mb", 0, min_val=0, max_val=1_000_000,
    )
    validated["auto_verify_scope"] = _enum_field(
        raw, base, "auto_verify_scope", VERIFY_SCOPE_OPTIONS, VERIFY_SCOPE_OPTIONS[0],
    )
    validated["retry_delay_schedule"] = _str_field(
        raw, base, "retry_delay_schedule", "", allow_empty=True,
    )

    validated["aria2c_enabled"] = _bool_field(raw, base, "aria2c_enabled", False)
    validated["aria2c_connections"] = _int_field(
        raw, base, "aria2c_connections", DEFAULT_ARIA2C_CONNECTIONS,
        min_val=MIN_ARIA2C_CONNECTIONS, max_val=MAX_ARIA2C_CONNECTIONS,
    )
    # Item 1: max download size. 0 = disabled.
    validated["max_size_mb"] = _int_field(
        raw, base, "max_size_mb", 0, min_val=0, max_val=1_000_000,
    )
    # Item 3: download archive. The path is validated lazily (yt-dlp
    # handles a missing file by creating it), so any string is fine.
    validated["download_archive_enabled"] = _bool_field(
        raw, base, "download_archive_enabled", False,
    )
    validated["download_archive_path"] = _str_field(
        raw, base, "download_archive_path", "", allow_empty=True,
    )

    validated["subdirectory_extractor"] = _bool_field(raw, base, "subdirectory_extractor", False)
    validated["subdirectory_playlist_title"] = _bool_field(raw, base, "subdirectory_playlist_title", True)
    validated["private_mode"] = _bool_field(raw, base, "private_mode", False)

    validated["cookie_profile_id"] = _str_field(
        raw, base, "cookie_profile_id", "", allow_empty=True,
    )
    validated["download_profile_id"] = _str_field(
        raw, base, "download_profile_id", "", allow_empty=True,
    )
    validated["cookie_source"] = _enum_field(
        raw, base, "cookie_source", COOKIE_SOURCE_OPTIONS, COOKIE_SOURCE_OPTIONS[0],
    )
    validated["cookie_file"] = _str_field(
        raw, base, "cookie_file", "", allow_empty=True,
    )

    validated["split_chapters"] = _bool_field(raw, base, "split_chapters", False)
    validated["force_mkv_merge"] = _bool_field(raw, base, "force_mkv_merge", False)

    # Item 19: thumbnail output format.
    validated["thumbnail_format"] = _enum_field(
        raw, base, "thumbnail_format", THUMBNAIL_FORMAT_OPTIONS, "Original",
    )
    # Item 20: subtitle delivery mode. Backwards compatible with the
    # old bool "embed_subs" - if that was True but no new mode is
    # stored, treat it as "embed". If False, "sidecar". The old bool
    # is not read anywhere else, so no writer needs to keep it.
    validated["subtitle_delivery_mode"] = _enum_field(
        raw, base, "subtitle_delivery_mode", SUBTITLE_DELIVERY_MODES,
        "embed" if _bool_field(raw, base, "embed_subs", False) else "sidecar",
    )
    # Item 21: comments (extracted into the .info.json sidecar).
    validated["save_comments"] = _bool_field(raw, base, "save_comments", False)
    # Item 22: sidecar files.
    validated["write_infojson"] = _bool_field(raw, base, "write_infojson", False)
    validated["write_description"] = _bool_field(raw, base, "write_description", False)

    # Item 9: advanced network controls. Referer and custom_headers
    # both go into yt-dlp's http_headers option; keeping them separate
    # in settings lets the UI present them distinctly (Referer is
    # commonly used alone; custom headers is a power feature).
    validated["referer"] = _str_field(raw, base, "referer", "", allow_empty=True)
    validated["custom_headers"] = _str_field(
        raw, base, "custom_headers", "", allow_empty=True,
    )
    validated["force_ip_mode"] = _enum_field(
        raw, base, "force_ip_mode", ("auto", "ipv4", "ipv6"), "auto",
    )
    validated["source_address"] = _str_field(
        raw, base, "source_address", "", allow_empty=True,
    )

    # Item 10: fragments per download. Parallel to the aria2c
    # connections setting but applies to yt-dlp's native DASH/HLS
    # downloader, not aria2c.
    validated["concurrent_fragment_downloads"] = _int_field(
        raw, base, "concurrent_fragment_downloads", 4, min_val=1, max_val=16,
    )

    # Item 51: auto-categorisation. When enabled, downloads land in a
    # per-category subfolder (Music/Podcasts/Tutorials/Other). The
    # category folder names are user-configurable via the settings UI,
    # but validation only ensures they're non-empty strings - a name
    # that breaks the sanitizer is that function's problem, not ours.
    validated["categorize_enabled"] = _bool_field(
        raw, base, "categorize_enabled", False,
    )
    for _cat_key in ("music", "podcast", "tutorial", "other"):
        validated[f"category_folder_{_cat_key}"] = _str_field(
            raw, base, f"category_folder_{_cat_key}",
            _default_category_folder(_cat_key),
            allow_empty=False,
        )

    # Item 52: auxiliary-file subfolder toggles. Each maps a
    # yt-dlp `paths` entry (subtitle / thumbnail / infojson /
    # description) to "put in its own folder".
    for _aux_key in ("subtitle", "thumbnail", "infojson", "description"):
        validated[f"aux_subfolder_{_aux_key}"] = _bool_field(
            raw, base, f"aux_subfolder_{_aux_key}", False,
        )

    return validated


def _default_category_folder(category: str) -> str:
    """Map a CONTENT_CATEGORIES id to its default subfolder name.

    Kept local rather than importing DEFAULT_CATEGORY_FOLDERS from
    core.base, so this module doesn't grow a runtime dependency on
    core.base that's only used for a default. If the two ever diverge
    that's a bug in one of them; validation's fallback here is the
    correct place to catch it.
    """
    return {
        "music": "Music", "podcast": "Podcasts",
        "tutorial": "Tutorials", "other": "Other",
    }.get(category, "Other")


def save_settings(data: dict) -> bool:
    return _atomic_write_json(CONFIG_PATH, data)

def migrate_linux_legacy_data() -> list:
    """C4: one-shot migration of Linux data files from ~ to ~/.config/mdu.

    Before this function existed, the app wrote state directly in the
    user's home folder (~). When the Linux layout moved to
    ~/.config/mdu (or $XDG_CONFIG_HOME/mdu), nothing copied the old
    files, so an existing user saw an empty app on first launch after
    the update.

    Copies every legacy state file/dir into the new location, but only
    if that file doesn't already exist there. Running twice is safe.
    Old files are left in place (a future "reset to defaults" could
    use them; deleting them would destroy a user's only copy).

    Returns a list of migrated names for logging / user notification.
    Empty list = nothing to do (not Linux, portable mode, or the new
    location already has a settings file).
    """
    import sys
    if not sys.platform.startswith("linux"):
        return []
    from core.base import APP_DATA_DIR, IS_PORTABLE
    if IS_PORTABLE:
        return []
    old_dir = Path.home()
    new_dir = APP_DATA_DIR
    try:
        if old_dir.resolve() == new_dir.resolve():
            return []
    except OSError:
        return []
    if (new_dir / ".ytdlp_gui_settings.json").exists():
        return []  # new location already in use — don't touch anything

    state_files = [
        ".ytdlp_gui_settings.json",
        ".ytdlp_gui_settings.backup.json",
        ".ytdlp_gui_history.json",
        "mdu.sqlite3",
        ".ytdlp_gui_queue_state.json",
        ".ytdlp_gui_stats.json",
        ".ytdlp_gui_cookie_profiles.json",
        ".ytdlp_gui_download_profiles.json",
        ".ytdlp_gui_site_profiles.json",
        ".ytdlp_gui_ignored_urls.json",
        ".ytdlp_gui_url_rules.json",
        ".ytdlp_gui_archive.txt",
        ".ytdlp_gui.log",
    ]
    state_dirs = [".ytdlp_gui_login_cookies"]

    migrated: list = []
    try:
        new_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return []

    for name in state_files:
        src, dst = old_dir / name, new_dir / name
        if not src.is_file() or dst.exists():
            continue
        try:
            shutil.copy2(src, dst)
            migrated.append(name)
        except OSError as e:
            logger.warning(f"C4 migration: could not copy {src} -> {dst}: {e}")

    for name in state_dirs:
        src, dst = old_dir / name, new_dir / name
        if not src.is_dir() or dst.exists():
            continue
        try:
            shutil.copytree(src, dst)
            migrated.append(name + "/")
        except OSError as e:
            logger.warning(f"C4 migration: could not copy {src} -> {dst}: {e}")

    if migrated:
        logger.info(
            f"C4 migration: copied {len(migrated)} legacy data item(s) "
            f"from {old_dir} to {new_dir}: {', '.join(migrated)}"
        )
        # Best-effort owner-only permissions, matching _atomic_write_json.
        try:
            for name in migrated:
                if not name.endswith("/"):
                    os.chmod(new_dir / name, 0o600)
        except OSError:
            pass
    return migrated

# ============================================================================
# subscriptions - Subscriptions: watch a channel or playlist and surface new uploads.
# ============================================================================

MODES = ("notify", "queue")
MAX_SUBSCRIPTIONS = 50
MAX_SEEN = 3000
MAX_PENDING = 200
FETCH_LIMIT = 50                 # newest entries looked at per check
ERROR_RETRY_SECONDS = 3600       # retry a failed check sooner than the full interval


def new_subscription(url: str, name: str = "") -> dict:
    return {
        "id": uuid.uuid4().hex[:12], "name": name or url, "url": url.strip(),
        "enabled": True, "interval_hours": 6, "mode": "notify",
        "include": "", "exclude": "", "min_minutes": 0, "max_minutes": 0,
        "backfill": 0, "initialized": False, "seen": [], "pending": [],
        "last_checked": 0.0, "last_error": "", "found_total": 0,
    }


def _text(value, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _int(value, low: int, high: int, default: int) -> int:
    try:
        return max(low, min(int(value), high))
    except (TypeError, ValueError, OverflowError):     # OverflowError: a hand-edited "Infinity"
        return default


def normalize_subscription(raw) -> Optional[dict]:
    """A clean copy of ``raw`` or None if it isn't a usable subscription
    (needs an http(s) URL). Bad field values fall back to defaults."""
    if not isinstance(raw, dict):
        return None
    url = _text(raw.get("url"), 1000)
    if not url.lower().startswith(("http://", "https://")):
        return None
    base = new_subscription(url)
    sub = dict(base)
    sub["id"] = _text(raw.get("id"), 32) or base["id"]
    sub["name"] = _text(raw.get("name"), 100) or url
    sub["enabled"] = bool(raw.get("enabled", True))
    sub["interval_hours"] = _int(raw.get("interval_hours"), 1, 168, 6)
    mode = raw.get("mode")
    sub["mode"] = mode if mode in MODES else "notify"
    sub["include"] = _text(raw.get("include"), 200)
    sub["exclude"] = _text(raw.get("exclude"), 200)
    sub["min_minutes"] = _int(raw.get("min_minutes"), 0, 100_000, 0)
    sub["max_minutes"] = _int(raw.get("max_minutes"), 0, 100_000, 0)
    sub["backfill"] = _int(raw.get("backfill"), 0, 50, 0)
    sub["initialized"] = bool(raw.get("initialized", False))
    seen = raw.get("seen")
    sub["seen"] = [str(i) for i in seen if i][-MAX_SEEN:] if isinstance(seen, list) else []
    pending = []
    for entry in (raw.get("pending") or [] if isinstance(raw.get("pending"), list) else []):
        if isinstance(entry, dict) and entry.get("id") and entry.get("url"):
            pending.append({"id": str(entry["id"]), "url": _text(entry["url"], 1000),
                            "title": _text(entry.get("title"), 200)})
    sub["pending"] = pending[:MAX_PENDING]
    try:
        checked = float(raw.get("last_checked", 0) or 0)
        sub["last_checked"] = max(0.0, checked) if math.isfinite(checked) else 0.0
    except (TypeError, ValueError, OverflowError):
        sub["last_checked"] = 0.0
    sub["last_error"] = _text(raw.get("last_error"), 300)
    sub["found_total"] = _int(raw.get("found_total"), 0, 10 ** 9, 0)
    return sub


def normalize_subscriptions(raw) -> List[dict]:
    if not isinstance(raw, list):
        return []
    out, ids = [], set()
    for item in raw:
        sub = normalize_subscription(item)
        if sub is None or sub["id"] in ids:
            continue
        ids.add(sub["id"])
        out.append(sub)
        if len(out) >= MAX_SUBSCRIPTIONS:
            break
    return out


def load_subscriptions() -> List[dict]:
    import json
    try:
        with open(SUBSCRIPTIONS_PATH, "r", encoding="utf-8-sig") as handle:
            return normalize_subscriptions(json.load(handle))
    except (OSError, ValueError):
        return []


def save_subscriptions(subs: List[dict]) -> bool:
    from core.base import _atomic_write_json
    return _atomic_write_json(SUBSCRIPTIONS_PATH, normalize_subscriptions(subs))


def is_due(sub: dict, now: Optional[float] = None) -> bool:
    if not sub.get("enabled", True):
        return False
    now = time.time() if now is None else now
    last = float(sub.get("last_checked") or 0)
    if last <= 0:
        return True
    wait = int(sub.get("interval_hours", 6)) * 3600
    if sub.get("last_error"):
        wait = min(wait, ERROR_RETRY_SECONDS)
    return now - last >= wait


def _keywords(text: str) -> List[str]:
    return [p.strip().lower() for p in (text or "").replace(";", ",").split(",") if p.strip()]


def passes_filters(sub: dict, entry: dict) -> bool:
    title = str(entry.get("title") or "").lower()
    include = _keywords(sub.get("include", ""))
    if include and not any(word in title for word in include):
        return False
    if any(word in title for word in _keywords(sub.get("exclude", ""))):
        return False
    duration = entry.get("duration")
    if isinstance(duration, (int, float)) and duration > 0:
        minutes = duration / 60.0
        if sub.get("min_minutes") and minutes < sub["min_minutes"]:
            return False
        if sub.get("max_minutes") and minutes > sub["max_minutes"]:
            return False
    return True


def apply_check(sub: dict, entries: List[dict], now: Optional[float] = None) -> Tuple[dict, List[dict]]:
    """Fold one feed fetch into ``sub``. ``entries`` are newest-first dicts
    with ``id``, ``url`` and optionally ``title`` / ``duration``. Returns
    ``(updated copy, newly pending entries)``; the input is not modified."""
    now = time.time() if now is None else now
    sub = dict(sub)
    seen = list(sub.get("seen") or [])
    seen_set = set(seen)
    fresh = [e for e in entries if e.get("id") and str(e["id"]) not in seen_set]
    if not sub.get("initialized"):
        candidates = fresh[: int(sub.get("backfill") or 0)]
        sub["initialized"] = True
    else:
        candidates = fresh
    announced = [e for e in candidates if passes_filters(sub, e) and e.get("url")]
    for entry in fresh:                       # filtered-out ones must not come back next time
        seen.append(str(entry["id"]))
    sub["seen"] = seen[-MAX_SEEN:]
    pending = list(sub.get("pending") or [])
    pending_ids = {p["id"] for p in pending}
    added = []
    for entry in announced:
        pid = str(entry["id"])
        if pid in pending_ids:
            continue
        item = {"id": pid, "url": entry["url"], "title": str(entry.get("title") or "")[:200]}
        pending.append(item)
        pending_ids.add(pid)
        added.append(item)
    sub["pending"] = pending[-MAX_PENDING:]
    sub["last_checked"] = now
    sub["last_error"] = ""
    sub["found_total"] = int(sub.get("found_total") or 0) + len(added)
    return sub, added


def record_error(sub: dict, message: str, now: Optional[float] = None) -> dict:
    sub = dict(sub)
    sub["last_checked"] = time.time() if now is None else now
    sub["last_error"] = (message or "Check failed")[:300]
    return sub


def _flatten(entries, depth: int = 0) -> List[dict]:
    out = []
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        nested = entry.get("entries")
        if nested is not None and depth < 2:
            out.extend(_flatten(nested, depth + 1))
            continue
        if str(entry.get("ie_key") or "").lower().endswith("tab"):
            continue                          # a channel tab (Videos / Shorts), not a video
        out.append(entry)
    return out


def fetch_feed(url: str, cookie_opts: Optional[dict] = None, limit: int = FETCH_LIMIT) -> dict:
    """Fetch the newest entries of a channel / playlist (network).
    Returns ``{"title": str, "entries": [...]}`` or raises on failure."""
    import yt_dlp
    from core.utils import QuietLogger, resolve_entry_url, resolve_optional_ydl_extras
    opts = {
        "quiet": True, "no_warnings": True, "logger": QuietLogger(),
        "extract_flat": True, "playlistend": limit, "skip_download": True,
        **resolve_optional_ydl_extras(), **(cookie_opts or {}),
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False) or {}
    entries = []
    for entry in _flatten(info.get("entries") if "entries" in info else [info])[:limit]:
        video_url = resolve_entry_url(entry)
        if entry.get("id") and video_url:
            entries.append({
                "id": str(entry["id"]), "url": video_url,
                "title": entry.get("title") or "", "duration": entry.get("duration"),
            })
    return {"title": info.get("title") or "", "entries": entries}


def check_subscription(sub: dict, cookie_opts: Optional[dict] = None,
                       fetch: Optional[Callable] = None,
                       now: Optional[float] = None) -> Tuple[dict, List[dict]]:
    """Fetch and fold in one subscription. Never raises: a failed fetch
    comes back as the subscription with ``last_error`` set and no new items.
    ``fetch`` is injectable for tests."""
    fetch = fetch or fetch_feed
    try:
        feed = fetch(sub["url"], cookie_opts)
    except Exception as error:  # noqa: BLE001
        text = str(error).replace("ERROR: ", "").strip().splitlines()[0] if str(error).strip() else ""
        return record_error(sub, text or type(error).__name__, now), []
    updated, added = apply_check(sub, feed.get("entries") or [], now)
    if feed.get("title") and sub.get("name") == sub.get("url"):
        updated["name"] = str(feed["title"])[:100]       # first successful check names it
    return updated, added


_USER_KEYS = ("name", "url", "enabled", "interval_hours", "mode", "include", "exclude",
              "min_minutes", "max_minutes", "backfill")


def merge_user_edits(current: List[dict], edited: List[dict]) -> List[dict]:
    """Combine the list the user edited in the dialog with the live list.

    Checks run in the background while the dialog is open, so the live list
    owns the runtime state (seen ids, pending, last check); the dialog owns
    the user-editable fields and which subscriptions exist. Changing a URL
    starts that subscription afresh."""
    live = {s["id"]: s for s in normalize_subscriptions(current)}
    merged = []
    for item in normalize_subscriptions(edited):
        old = live.get(item["id"])
        if old is None:
            merged.append(item)
            continue
        result = dict(old)
        for key in _USER_KEYS:
            result[key] = item[key]
        if item["url"] != old["url"]:
            result.update({"initialized": False, "seen": [], "pending": [],
                           "last_checked": 0.0, "last_error": "", "found_total": 0})
        merged.append(result)
    return merged

# ============================================================================
# site_profiles - Item 50: per-site default download profiles.
# ============================================================================

logger = logging.getLogger("MediaDownloader")


def _normalize_host(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "").lower().rstrip(".")
    except (ValueError, AttributeError):
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


def load_site_profiles() -> dict:
    """Load the hostname -> profile-id map. Missing/malformed file
    yields {} rather than raising, so a hand-edited or truncated file
    can't prevent the app from starting."""
    try:
        with open(SITE_PROFILES_PATH, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
    if not isinstance(data, dict):
        return {}
    clean: dict = {}
    for key, value in data.items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        key = key.strip().lower().removeprefix("www.").rstrip(".")
        if key and value.strip():
            clean[key] = value.strip()
    return clean


def save_site_profiles(profiles: dict) -> bool:
    """Persist the map. Sanitizes entries the same way load_site_profiles
    does, so a bad entry saved by mistake can't later crash the loader."""
    clean: dict = {}
    for key, value in (profiles or {}).items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        key = key.strip().lower().removeprefix("www.").rstrip(".")
        if key and value.strip():
            clean[key] = value.strip()
    return _atomic_write_json(SITE_PROFILES_PATH, clean)


def _resolve_profile(profile_id: str) -> Optional[dict]:
    """Return the profile dict for a stored id, or None."""
    if not profile_id:
        return None
    if profile_id.startswith("builtin:"):
        return BUILTIN_DOWNLOAD_PROFILES.get(profile_id.split(":", 1)[1])
    return next(
        (p for p in load_download_profiles() if p.get("id") == profile_id),
        None,
    )


def site_profile_for_url(url: str) -> Optional[dict]:
    """Return the site profile that applies to `url`, or None.

    Match order:
      1. Exact hostname (e.g. "music.youtube.com" for
         "https://music.youtube.com/watch?v=...")
      2. Progressively shorter suffixes, ending at the last two labels
         ("youtube.com" for "m.youtube.com")
    """
    host = _normalize_host(url)
    if not host:
        return None
    profiles = load_site_profiles()
    if not profiles:
        return None
    labels = host.split(".")
    # Try the full host first, then drop leading labels one at a time
    # (never below two - "youtube" alone is not a valid site match).
    for i in range(len(labels)):
        if len(labels) - i < 2:
            break
        candidate = ".".join(labels[i:])
        profile_id = profiles.get(candidate)
        if profile_id:
            profile = _resolve_profile(profile_id)
            if profile is not None:
                return profile
    return None


def set_site_profile(url_or_host: str, profile_id: Optional[str]) -> bool:
    """Set (or clear, when profile_id is falsy) the default profile for
    the host of `url_or_host`."""
    host = _normalize_host(url_or_host) or (url_or_host or "").strip().lower()
    if not host:
        return False
    profiles = load_site_profiles()
    if profile_id:
        profiles[host] = profile_id
    else:
        profiles.pop(host, None)
    return save_site_profiles(profiles)
