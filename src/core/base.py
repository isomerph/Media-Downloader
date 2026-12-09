"""Base: constants, i18n, events, scheduler, timer, design_tokens, pyenv, bandwidth_schedule, dynamic_color, persistence, subscriptions, site_profiles.

Merged from separate modules; each section keeps its original name in the banner."""

from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import sqlite3
import sys
import threading
import time
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

# ============================================================================
# constants - Constants, enums, and static configuration for Media Downloader Ultra.
# ============================================================================

# ---------------------------------------------------------------------------
# Configuration & Constants
# ---------------------------------------------------------------------------






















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


# ============================================================================
# scheduler
# ============================================================================




# ============================================================================
# timer
# ============================================================================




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

# ---------------------------------------------------------------------------
# Seeds from the system
# ---------------------------------------------------------------------------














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


def session_crashed_last_time() -> float | None:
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


def _field_fallback(base: dict | None, key: str, builtin_default: Any) -> Any:
    if base is not None and key in base:
        return base[key]
    return builtin_default


def _raw_or_fallback(raw: dict, base: dict | None, key: str, builtin_default: Any) -> Any:
    if key in raw:
        return raw[key]
    return _field_fallback(base, key, builtin_default)


def _bool_field(raw: dict, base: dict | None, key: str, default: bool) -> bool:
    fallback = _field_fallback(base, key, default)
    return _coerce_bool(_raw_or_fallback(raw, base, key, default), fallback)


def _str_field(raw: dict, base: dict | None, key: str, default: str, *,
               allow_empty: bool = False) -> str:
    fallback = _field_fallback(base, key, default)
    value = _raw_or_fallback(raw, base, key, default)
    if isinstance(value, str) and (allow_empty or value.strip()):
        return value
    return fallback


def _enum_field(raw: dict, base: dict | None, key: str, options, default: str) -> str:
    fallback = _field_fallback(base, key, default)
    value = _raw_or_fallback(raw, base, key, default)
    return value if value in options else fallback

def _clip_time_field(raw: dict, base: dict | None, key: str, default: str) -> str:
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
    """Same rule as ui/system/hotkey.parse_hotkey (kept here because core must not import the UI): one or more of Ctrl,
    Alt, Shift, Win, at least one of Ctrl/Alt/Win, then a letter, digit or F1-F12."""
    parts = [p.strip().lower() for p in text.split("+") if p.strip()]
    if len(parts) < 2 or not (set(parts[:-1]) <= {"ctrl", "control", "alt", "shift", "win"}):
        return False
    if not set(parts[:-1]) & {"ctrl", "control", "alt", "win"}:
        return False
    return bool(re.fullmatch(r"[a-z0-9]|f([1-9]|1[0-2])", parts[-1]))


def _int_field(raw: dict, base: dict | None, key: str, default: int, *,
               min_val: int | None = None, max_val: int | None = None) -> int:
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


def _init_connection(conn: sqlite3.Connection, write: bool, ready: bool = False) -> None:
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


def open_db(write: bool = False) -> sqlite3.Connection:
    """A short-lived connection in autocommit mode: WAL, a busy timeout, the schema ensured.

    ``write=True`` takes the write lock up front (BEGIN IMMEDIATE) so concurrent writers queue behind the busy
    timeout instead of failing halfway through a read-then-write upgrade. Callers use ``db_session``.
    Another thread or process opening the same fresh file at the same moment can make setup report "locked";
    that is retried briefly rather than surfacing as a lost write.
    """
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    last: Exception | None = None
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
    history_rows: list[Any] = []
    kv_rows: list[Any] = []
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


def _import_legacy_json(conn, json_path: Path, key: str, moves: list | None = None) -> Any:
    """First run after the upgrade (inside a write session): read the old JSON file once, keep it as ``.migrated``."""
    if conn.execute("SELECT 1 FROM kv WHERE key=?", (key,)).fetchone():
        return None
    try:
        with open(json_path, encoding="utf-8-sig") as f:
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


def _import_history_legacy(conn, moves: list | None = None) -> None:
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
        with open(IGNORED_URLS_PATH, encoding="utf-8-sig") as f:
            data = json.load(f)
        return [u for u in data if isinstance(u, str)] if isinstance(data, list) else []
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return []


def save_ignored_urls(urls: list) -> bool:
    return _atomic_write_json(IGNORED_URLS_PATH, sorted(set(urls)))


def load_url_rules() -> dict:
    try:
        with open(URL_RULES_PATH, encoding="utf-8-sig") as file:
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
    safe: dict[str, Any] = {}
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
    state: dict[str, Any] = {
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


def load_queue_state() -> dict | None:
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

def normalize_cookie_profile(profile: Any) -> dict | None:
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
        with open(COOKIE_PROFILES_PATH, encoding="utf-8-sig") as f:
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

def normalize_download_profile(profile: Any) -> dict | None:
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
        with open(DOWNLOAD_PROFILES_PATH, encoding="utf-8-sig") as f:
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
        with open(STATS_PATH, encoding="utf-8-sig") as f:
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
        with open(CONFIG_PATH, encoding="utf-8-sig") as f:
            raw = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return validate_settings(migrate_settings(raw))


def validate_settings(raw: dict, base: dict | None = None) -> dict:
    validated: dict[str, Any] = {}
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
    # Part 6: free-text yt-dlp flags added to every download (parsed by core.processing.media).
    from core.shortcuts import clean_overrides
    validated["shortcuts"] = clean_overrides(raw.get("shortcuts"))
    validated["raw_ydl_options"] = _str_field(raw, base, "raw_ydl_options", "", allow_empty=True)
    # Part 8: dynamic colour and window effects (see ui/toolkit/appearance.py).
    validated["accent_source"] = _enum_field(raw, base, "accent_source", ("default", "color", "system", "wallpaper", "preset"), "default")
    from core.theme.presets import DEFAULT_PRESET, preset_ids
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
    from core.processing.media import normalize_rules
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
    # Local REST API / MCP bridge: opt-in, loopback only (see core/system/integration.py).
    validated["api_enabled"] = _bool_field(raw, base, "api_enabled", False)
    validated["start_app_for_browser"] = _bool_field(raw, base, "start_app_for_browser", False)
    hotkey = _str_field(raw, base, "global_hotkey", "", allow_empty=True).strip()
    validated["global_hotkey"] = hotkey if _valid_hotkey(hotkey) else ""      # "" = off; e.g. "Ctrl+Alt+D"
    validated["lan_enabled"] = _bool_field(raw, base, "lan_enabled", False)   # let paired phones reach the app (off)
    validated["lan_https"] = _bool_field(raw, base, "lan_https", False)       # encrypt that access (self-signed certificate)
    validated["api_port"] = _int_field(raw, base, "api_port", 8765, min_val=1024, max_val=65535)
    validated["watch_folder_enabled"] = _bool_field(raw, base, "watch_folder_enabled", False)
    # Item 43: when True, main.py uses QNetworkInformation to hold the
    # queue while the OS reports a metered connection. Default False
    # so existing users see no behaviour change on first launch after
    # upgrading.
    validated["pause_on_metered"] = _bool_field(raw, base, "pause_on_metered", False)
    validated["pause_on_battery"] = _bool_field(raw, base, "pause_on_battery", False)    # hold the queue on battery power
    # Default-download-manager setup (core/system/defaults.py): what the user chose, and when we last reminded them.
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


def normalize_subscription(raw) -> dict | None:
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


def normalize_subscriptions(raw) -> list[dict]:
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


def load_subscriptions() -> list[dict]:
    import json
    try:
        with open(SUBSCRIPTIONS_PATH, encoding="utf-8-sig") as handle:
            return normalize_subscriptions(json.load(handle))
    except (OSError, ValueError):
        return []


def save_subscriptions(subs: list[dict]) -> bool:
    from core.base import _atomic_write_json
    return _atomic_write_json(SUBSCRIPTIONS_PATH, normalize_subscriptions(subs))


def is_due(sub: dict, now: float | None = None) -> bool:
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


def _keywords(text: str) -> list[str]:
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


def apply_check(sub: dict, entries: list[dict], now: float | None = None) -> tuple[dict, list[dict]]:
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


def record_error(sub: dict, message: str, now: float | None = None) -> dict:
    sub = dict(sub)
    sub["last_checked"] = time.time() if now is None else now
    sub["last_error"] = (message or "Check failed")[:300]
    return sub


def _flatten(entries, depth: int = 0) -> list[dict]:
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


def fetch_feed(url: str, cookie_opts: dict | None = None, limit: int = FETCH_LIMIT) -> dict:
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


def check_subscription(sub: dict, cookie_opts: dict | None = None,
                       fetch: Callable | None = None,
                       now: float | None = None) -> tuple[dict, list[dict]]:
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


def merge_user_edits(current: list[dict], edited: list[dict]) -> list[dict]:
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
        with open(SITE_PROFILES_PATH, encoding="utf-8-sig") as f:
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


def _resolve_profile(profile_id: str) -> dict | None:
    """Return the profile dict for a stored id, or None."""
    if not profile_id:
        return None
    if profile_id.startswith("builtin:"):
        return BUILTIN_DOWNLOAD_PROFILES.get(profile_id.split(":", 1)[1])
    return next(
        (p for p in load_download_profiles() if p.get("id") == profile_id),
        None,
    )


def site_profile_for_url(url: str) -> dict | None:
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


def set_site_profile(url_or_host: str, profile_id: str | None) -> bool:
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

from core.constants import (  # noqa: E402,F401 (moved out of this file; still importable from here)
    _SOURCE_ROOT,
    ACODEC_LABELS,
    ACODEC_SELECTOR_PREFIX,
    API_TOKEN_PATH,
    APP_DATA_DIR,
    APP_ICON_PATH,
    APP_NAME,
    APP_UPDATE_CHANNELS,
    APP_UPDATE_CHECK_INTERVAL_SECONDS,
    APP_UPDATE_REPO,
    AUDIO_BITRATES,
    AUDIO_FORMAT_CODEC,
    AUDIO_FORMAT_FAMILY,
    AUDIO_FORMAT_OPTIONS,
    AUDIO_FORMATS_WITH_BITRATE,
    AUX_SUBFOLDERS,
    BROWSER_LOGIN_COOKIES_DIR,
    BROWSER_LOGIN_QUICK_SITES,
    BUILTIN_DOWNLOAD_PROFILES,
    COMMON_LANGUAGES,
    COMPLETION_ACTIONS,
    CONFIG_BACKUP_PATH,
    CONFIG_PATH,
    CONTAINER_OPTIONS,
    CONTENT_CATEGORIES,
    COOKIE_PROFILE_BROWSER_MAP,
    COOKIE_PROFILE_FILE_OPTION,
    COOKIE_PROFILE_SOURCE_OPTIONS,
    COOKIE_PROFILES_PATH,
    COOKIE_PROFILES_SCHEMA_VERSION,
    COOKIE_SOURCE_OPTIONS,
    DEFAULT_ARIA2C_CONNECTIONS,
    DEFAULT_BANDWIDTH_SCHEDULES,
    DEFAULT_CATEGORY_FOLDERS,
    DEFAULT_COMPLETION_ACTION,
    DEFAULT_COMPLETION_ACTION_DELAY_SECONDS,
    DEFAULT_DOWNLOAD_ARCHIVE_PATH,
    DEFAULT_MAX_CONCURRENT_DOWNLOADS,
    DEFAULT_PER_SITE_SPEED_LIMITS,
    DEFAULT_STALL_TIMEOUT_SECONDS,
    DEFAULT_WEBHOOK_EVENTS,
    DOWNLOAD_PROFILES_PATH,
    DOWNLOAD_PROFILES_SCHEMA_VERSION,
    ERROR_CATEGORIES,
    FILENAME_FORMAT_OPTIONS,
    FILENAME_TEMPLATES,
    FOLDER_STRUCTURE_OPTIONS,
    HISTORY_PATH,
    HISTORY_SEARCH_DEBOUNCE_MS,
    IGNORED_URLS_PATH,
    IS_PORTABLE,
    LANGUAGE_NAMES,
    LEGACY_QUALITY_PRESET_ALIASES,
    LOG_PATH,
    MAX_ARIA2C_CONNECTIONS,
    MAX_CONCURRENT_DOWNLOADS_CAP,
    MAX_PLAYLIST_ENTRIES_TO_QUEUE,
    MIN_ARIA2C_CONNECTIONS,
    MIN_CONCURRENT_DOWNLOADS,
    MIN_FFMPEG_MAJOR_VERSION,
    MIN_FREE_DISK_BYTES,
    MIN_YTDLP_VERSION,
    MP3_QUALITIES,
    PLACEHOLDER_APP_UPDATE_REPOS,
    PLAYLIST_DRY_RUN_THRESHOLD,
    PRIORITY_LEVELS,
    PRIORITY_RANK,
    PRIVATE_DOWNLOAD_DIR_NAME,
    QUALITY_PRESET_MAP,
    QUALITY_PRESETS,
    QUEUE_FILTER_DEBOUNCE_MS,
    QUEUE_STATE_PATH,
    QUEUE_STATE_SCHEMA_VERSION,
    RETRY_BACKOFF_BASE_SECONDS,
    RETRY_BACKOFF_MAX_SECONDS,
    RETRY_CATEGORY_KEYS,
    RETRY_POLICY_KEYS,
    SAFE_TO_OPEN_EXTENSIONS,
    SETTINGS_SCHEMA_VERSION,
    SITE_PROFILES_PATH,
    SPEED_LIMIT_MAP,
    SPEED_LIMIT_OPTIONS,
    SPONSORBLOCK_PRESET_MAP,
    SPONSORBLOCK_PRESETS,
    STATS_PATH,
    SUBSCRIPTIONS_PATH,
    SUBTITLE_DELIVERY_MODES,
    SUBTITLE_FORMAT_OPTIONS,
    THEMES,
    THUMBNAIL_FORMAT_OPTIONS,
    TRANSIENT_ERROR_TYPES,
    UNDO_BAR_HIDE_MS,
    URL_CACHE_TTL_SECONDS,
    URL_RULES_PATH,
    URL_SCAN_DEBOUNCE_MS,
    VALID_QUEUE_STATUSES,
    VCODEC_LABELS,
    VCODEC_SELECTOR_PREFIX,
    VERIFY_SCOPE_OPTIONS,
    VIDEO_QUALITY_PRESETS,
    VIRUS_SCAN_OPTIONS,
    WATCH_FOLDER_POLL_MS,
    WATCH_FOLDER_URL_RE,
    WEBHOOK_EVENTS,
    __version__,
    _bundle_root,
    _is_portable,
    _resolve_app_data_dir,
    app_update_repo_is_placeholder,
    normalize_quality_preset,
)
from core.downloads.bandwidth_schedule import (  # noqa: E402,F401 (moved out of this file; still importable from here)
    _DAY_NAMES,
    _HHMM_RE,
    _parse_hhmm,
    _time_in_range,
    current_schedule,
    format_days,
    is_hhmm,
    parse_days,
    per_site_limit,
    per_site_request_delay,
)
from core.events import (  # noqa: E402,F401 (moved out of this file; still importable from here)
    Event,
    OneShotTimer,
    PeriodicTimer,
    Scheduler,
    SynchronousScheduler,
)
from core.theme.design_tokens import (  # noqa: E402,F401 (moved out of this file; still importable from here)
    ELEVATION,
    FONT_PT,
    MOTION_EASING,
    MOTION_MS,
    QSS_PILL,
    RADIUS,
    SPACE,
    STATE_OPACITY,
    TYPE_SCALE,
    elevation,
    motion_ms,
    with_alpha,
)
from core.theme.dynamic_color import (  # noqa: E402,F401 (moved out of this file; still importable from here)
    _HEX,
    _ROLE_MAP,
    CONTRASTS,
    DEFAULT_SEED,
    SEED_PRESETS,
    VARIANTS,
    DynamicColorUnavailable,
    _bucket_saturation,
    _cached,
    _hex,
    _mix,
    _one,
    _read_hkcu_dword,
    _read_hkcu_string,
    _scheme_class,
    available,
    build_palettes,
    contrast_ratio,
    normalize_hex,
    overlay,
    seed_from_pixels,
    wallpaper_path,
    windows_accent,
)
