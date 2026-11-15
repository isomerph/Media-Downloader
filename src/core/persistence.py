"""
Load/save for settings, history, stats, and in-flight queue state.
Pure JSON I/O - no UI toolkit dependency.
"""
import re
import json
import logging
import math
import os
import shutil
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Dict, Optional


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

from core.constants import (
    CONFIG_PATH, CONFIG_BACKUP_PATH, HISTORY_PATH, QUEUE_STATE_PATH, STATS_PATH, LOG_PATH,
    SETTINGS_SCHEMA_VERSION, VERIFY_SCOPE_OPTIONS, VIDEO_QUALITY_PRESETS, CONTAINER_OPTIONS, MP3_QUALITIES,
    SUBTITLE_FORMAT_OPTIONS, FOLDER_STRUCTURE_OPTIONS, MIN_CONCURRENT_DOWNLOADS,
    MAX_CONCURRENT_DOWNLOADS_CAP, DEFAULT_MAX_CONCURRENT_DOWNLOADS, FILENAME_FORMAT_OPTIONS,
    SPEED_LIMIT_OPTIONS, SPONSORBLOCK_PRESETS, MIN_ARIA2C_CONNECTIONS,
    MAX_ARIA2C_CONNECTIONS, DEFAULT_ARIA2C_CONNECTIONS, COOKIE_PROFILES_PATH,
    DOWNLOAD_PROFILES_PATH, DOWNLOAD_PROFILES_SCHEMA_VERSION,
    QUEUE_STATE_SCHEMA_VERSION, COOKIE_PROFILES_SCHEMA_VERSION, IGNORED_URLS_PATH,
    URL_RULES_PATH, APP_UPDATE_CHANNELS,
    AUDIO_FORMAT_OPTIONS, COOKIE_SOURCE_OPTIONS, THUMBNAIL_FORMAT_OPTIONS, SUBTITLE_DELIVERY_MODES,
)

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
        from core.constants import APP_DATA_DIR
        APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
        (APP_DATA_DIR / ".ytdlp_gui_session_active").write_text(
            str(time.time()), encoding="utf-8",
        )
    except OSError as e:
        logger.warning(f"Could not write crash-recovery sentinel: {e}")


def mark_session_clean() -> None:
    """Delete the session sentinel on clean exit."""
    try:
        from core.constants import APP_DATA_DIR
        (APP_DATA_DIR / ".ytdlp_gui_session_active").unlink(missing_ok=True)
    except OSError as e:
        logger.warning(f"Could not remove crash-recovery sentinel: {e}")


def session_crashed_last_time() -> Optional[float]:
    """Return the previous session's crash timestamp, or None if the
    previous session ended cleanly (or this is the first run)."""
    try:
        from core.constants import APP_DATA_DIR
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
    out = dict(settings or {})
    for key in _DOWNLOAD_SETTINGS_SECRET_KEYS | _EXPORT_STRIP_EXTRA_KEYS:
        out.pop(key, None)
    panel = out.get("panel")
    if isinstance(panel, dict):
        out["panel"] = {
            k: v for k, v in panel.items()
            if k not in _DOWNLOAD_SETTINGS_SECRET_KEYS
            and k not in _EXPORT_STRIP_EXTRA_KEYS
        }
    return out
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


def _atomic_write_json(path: Path, data: Any, *, indent: int = 2) -> bool:
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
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

def load_history() -> list:
    try:
        with open(HISTORY_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        # Keep only dict entries so one stray string/null doesn't break readers.
        return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return []


def save_history(history: list) -> bool:
    return _atomic_write_json(HISTORY_PATH, history[-1000:])


def load_ignored_urls() -> list:
    try:
        with open(IGNORED_URLS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return [u for u in data if isinstance(u, str)] if isinstance(data, list) else []
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return []


def save_ignored_urls(urls: list) -> bool:
    return _atomic_write_json(IGNORED_URLS_PATH, sorted(set(urls)))


def load_url_rules() -> dict:
    try:
        with open(URL_RULES_PATH, "r", encoding="utf-8") as file:
            data = json.load(file)
        if not isinstance(data, dict):
            return {"allowlist": [], "blocklist": []}
        return {
            name: sorted({value.strip().lower() for value in data.get(name, []) if isinstance(value, str) and value.strip()})
            for name in ("allowlist", "blocklist")
        }
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {"allowlist": [], "blocklist": []}


def save_url_rules(rules: dict) -> bool:
    clean = {
        name: sorted({value.strip().lower() for value in rules.get(name, []) if isinstance(value, str) and value.strip()})
        for name in ("allowlist", "blocklist")
    }
    return _atomic_write_json(URL_RULES_PATH, clean)


# ======================================================================
# JSON-safe options for queue state (full) and history (whitelisted)
# ======================================================================

_unsafe_option_warned: set = set()


def _json_safe_options(options: dict, item_title: str = "", item_id: str = "") -> dict:
    safe = {}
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
    state = {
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
    return _atomic_write_json(QUEUE_STATE_PATH, state)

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
            "priority": item.get("priority", "Normal"),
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


def load_queue_state() -> Optional[dict]:
    try:
        with open(QUEUE_STATE_PATH, "r", encoding="utf-8") as f:
            state = json.load(f)
        if not isinstance(state, dict) or "items" not in state:
            return None
        return migrate_queue_state(state)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None


def clear_queue_state() -> None:
    try:
        QUEUE_STATE_PATH.unlink(missing_ok=True)
    except OSError:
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
        with open(COOKIE_PROFILES_PATH, "r", encoding="utf-8") as f:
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
        with open(DOWNLOAD_PROFILES_PATH, "r", encoding="utf-8") as f:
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
        with open(STATS_PATH, "r", encoding="utf-8") as f:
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
        tmp = CONFIG_BACKUP_PATH.with_name(CONFIG_BACKUP_PATH.name + ".tmp")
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
        tmp = CONFIG_PATH.with_name(CONFIG_PATH.name + ".tmp")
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
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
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
    # Part 6: free-text yt-dlp flags added to every download (parsed by core.raw_options).
    validated["raw_ydl_options"] = _str_field(raw, base, "raw_ydl_options", "", allow_empty=True)
    # Part 8: dynamic colour and window effects (see ui/appearance.py).
    validated["accent_source"] = _enum_field(raw, base, "accent_source", ("default", "color", "system", "wallpaper"), "default")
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
        ("download", "queue", "history", "tools", "settings"), "download",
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
        validated["close_behavior"] = base["close_behavior"]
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
            from core.bandwidth_schedule import _HHMM_RE as _SCHED_RE
            if not _SCHED_RE.match(start) or not _SCHED_RE.match(end):
                continue
            if limit < 0:
                continue
            clean_schedules.append({
                "start": start, "end": end, "limit_kbps": limit,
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
    from core.constants import COMPLETION_ACTIONS, DEFAULT_COMPLETION_ACTION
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
    from core.constants import WEBHOOK_EVENTS as _WEBHOOK_EVENTS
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
    from core.post_rules import normalize_rules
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
    # Local REST API / MCP bridge: opt-in, loopback only (see core/api_server.py).
    validated["api_enabled"] = _bool_field(raw, base, "api_enabled", False)
    validated["api_port"] = _int_field(raw, base, "api_port", 8765, min_val=1024, max_val=65535)
    validated["watch_folder_enabled"] = _bool_field(raw, base, "watch_folder_enabled", False)
    # Item 43: when True, main.py uses QNetworkInformation to hold the
    # queue while the OS reports a metered connection. Default False
    # so existing users see no behaviour change on first launch after
    # upgrading.
    validated["pause_on_metered"] = _bool_field(raw, base, "pause_on_metered", False)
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
    core.constants, so this module doesn't grow a runtime dependency on
    core.constants that's only used for a default. If the two ever diverge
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
    from core.constants import APP_DATA_DIR, IS_PORTABLE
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