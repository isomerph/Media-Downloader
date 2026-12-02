"""Utils: utils, url_ops, filename_preview, error_display, error_actions, command_search, link_router.

Merged from separate modules; each section keeps its original name in the banner."""

import ipaddress
import locale
import math
from core.safe import non_negative_int
import logging
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import yt_dlp
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import parse_qs, parse_qsl, unquote, urlencode, urlparse
from core.base import (
    ACODEC_SELECTOR_PREFIX,
    APP_UPDATE_REPO,
    app_update_repo_is_placeholder,
    AUDIO_FORMAT_CODEC,
    AUDIO_FORMAT_FAMILY,
    AUDIO_FORMATS_WITH_BITRATE,
    ERROR_CATEGORIES,
    PRIVATE_DOWNLOAD_DIR_NAME,
    tr,
    VCODEC_SELECTOR_PREFIX,
    VIDEO_QUALITY_PRESETS,
)


# ============================================================================
# utils - Pure utility functions - formatting, validation, yt-dlp helpers.
# ============================================================================

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_URL_IN_TEXT_RE = re.compile(r"(?:https?://|ftps?://|www\.)[^\s<>\"{}]+", re.IGNORECASE)


# Matched against the whole error message before categorization, so a
# user's own filename or a URL embedded in the error can't supply the
# trigger word that decides the category. Before M1, "Error opening
# input file /home/user/My Network Video.mp4" was classified as a
# network error because of the word "Network" in the filename, and
# "blocked.example.com/some/url" would have matched region's bare
# "blocked" pattern. Runs on the un-lowercased text so path letters
# still match; the caller lowercases afterwards.
_CLASSIFY_STRIP_RE = re.compile(
    r"[a-zA-Z][a-zA-Z0-9+.\-]*://[^\s\"']+"        # any URL scheme
    r"|[A-Za-z]:[\\/][^\s\"']*"                    # Windows drive path
    r"|\\\\[^\s\"']+"                              # UNC \\server\share\...
    r"|/(?:[^\s/\"':]+/)+[^\s/\"':]*"             # POSIX multi-segment path
)


def _sanitize_for_classification(text: str) -> str:
    return _CLASSIFY_STRIP_RE.sub(" <path> ", text or "")


# Ordered classification rules for categorize_error(): (category_key,
# retryable, patterns).
#
# Kept here rather than in constants.ERROR_CATEGORIES because getting
# the *matching* wrong is a behavioural bug - wrong advice shown to the
# user, wrong auto-retry decisions for the queue - not a translation or
# presentation concern. constants still supplies the user-facing title/
# icon/suggestion text for each category, so strings stay in one place;
# see the fallback lookup at the top of categorize_error for how the
# two are combined.
#
# Order matters (first match wins), and every pattern below is anchored
# to at least one diagnostic word - a bare "network", "removed" or
# "blocked" would swallow half the other categories, which is exactly
# what M1 was. The tests in test_utils.py (test_categorize_error_*) are
# table-driven against this table's expectations and exist to keep that
# from regressing.
_CATEGORY_RULES: Tuple[Tuple[str, bool, Tuple[str, ...]], ...] = (
    # -- Disk: fail-fast, non-retryable. Only match write-side failures;
    # "permission denied" alone is too broad (it's also how some network
    # fetches fail, and it appears in file paths the sanitizer misses).
    ("disk", False, (
        "no space left on device", "disk full", "not enough space",
        "read-only file system",
    )),

    # -- Age-restricted: content that exists but is gated behind an
    # age-check. Must come BEFORE "login" because YouTube's message
    # ("Sign in to confirm your age") contains "sign in to confirm",
    # which the login rule would otherwise swallow and misclassify.
    ("age_restricted", False, (
        "age-restricted", "age restricted", "age-gated", "age gated",
        "inappropriate for some users", "confirm your age",
        "you must be 18", "18 or older",
    )),

    # -- DRM: the file exists but the site won't let yt-dlp download
    # it without a decryption path it doesn't have. Non-retryable -
    # retrying won't produce a licence. Distinct from "login" because
    # the fix is different (find a non-DRM source), not "provide
    # cookies".
    ("drm", False, (
        "protected by drm", "drm-protected", "drm protected",
        "widevine", "playready",
        "encrypted media", "digital rights management",
    )),

    # -- Expired URL: signed URLs whose token has timed out. Non-
    # retryable with the same URL; the user must re-check the link to
    # get a fresh token. Patterns are specific enough not to catch
    # "certificate has expired" (network) or "subscription has
    # expired" (login).
    ("expired_url", False, (
        "url has expired", "link has expired", "video has expired",
        "session has expired", "token has expired",
        "signature has expired",
    )),

    # -- Login: 401-style content-auth failures. Distinct from region -
    # "sign in to confirm you're not a bot" and "this video is private"
    # both mean "authenticate", not "you're in the wrong country".
    ("login", False, (
        "login required", "sign in to confirm", "sign in to view",
        "authentication required", "private video", "members-only",
        "members only", "this video is private", "you need to log in",
        "cookies are required",
    )),

    # -- Region: geo-restrictions. Placed before "unavailable" because
    # the messages almost always contain "not available in your country",
    # which unavailable's older bare "not available" pattern used to
    # swallow.
    ("region", False, (
        "not available in your country", "not available in your region",
        "not available in your location", "blocked in your country",
        "blocked in your region", "geo-restricted", "geo restricted",
        "geoblocked", "geo-blocked",
    )),

    # -- Unavailable: content gone, copyright, or 404-as-content. Every
    # pattern requires more than a bare word, so a filename like
    # "removed-video.mp4" no longer matches and a copyright block is no
    # longer misclassified as region.
    ("unavailable", False, (
        "video unavailable", "has been removed", "video was removed",
        "video is no longer available", "this video is not available",
        "this video has been deleted", "video does not exist",
        "no longer available", "blocked on copyright grounds",
        "copyright grounds", "removed for violating",
        "removed by the uploader",
        "account associated with this video has been terminated",
    )),

    # -- Unsupported: shapes yt-dlp has no extractor for at all. NOT the
    # same as "user picked an unavailable format" - that's the "format"
    # rule below, which is user-actionable by picking a different
    # resolution.
    ("unsupported", False, (
        "unsupported url", "unsupported site", "no suitable extractor",
        "is not a valid url", "not supported",
    )),

    # -- Format: the chosen format/quality isn't offered by the source.
    # Its own category because the fix is "pick a different format",
    # and retrying with an identical selector will fail identically.
    # Non-retryable for that reason. Uses _EXTRA_CATEGORY_META below,
    # not constants.ERROR_CATEGORIES.
    ("format", False, (
        "requested format is not available", "requested format not available",
        "no video formats found matching", "no formats found matching",
        "format not available",
    )),

    # -- Postprocessing pipeline: before ffmpeg so its own messages
    # aren't swallowed by the more generic ffmpeg patterns. Transient
    # (a retry re-runs the postprocessor from the downloaded file).
    ("postprocessing", True, (
        "postprocessing:", "postprocessing failed",
        "post-processor", "postprocessor",
    )),

    # -- FFmpeg / postprocessor binary failures. The "error opening
    # input file" family are ffmpeg's own strings when its arg parser
    # rejects the downloaded file - non-retryable, because the same
    # input will fail the same way. This rule must come before the
    # network rule so "/home/user/My Network Video.mp4" (whose filename
    # contains "network") is classified by the error string, not by the
    # file's name.
    ("ffmpeg", False, (
        "ffmpeg not found", "ffprobe not found",
        "error opening input file", "error opening input files",
        "invalid data found when processing input",
        "moov atom not found", "could not find codec parameters",
        "conversion failed", "remux failed", "merge failed",
    )),

    # -- Fragment / DASH / HLS chunk failures: transient by nature.
    #
    # These are regexes (see the docstring on the matcher loop inside
    # categorize_error). Real yt-dlp messages embed the fragment index:
    #
    #   "fragment 12 not found, unable to continue"      (dash.py)
    #   "Unable to download fragment 5: HTTP Error 503"  (fragment.py)
    #   "Fragment 12 failed to download"
    #
    # so the previous literal patterns ("fragment not found",
    # "fragment download failed") only ever matched a message that
    # yt-dlp doesn't actually produce. Every real fragment failure
    # fell through to "unknown" (retryable=False), which is why the
    # queue never auto-retried them despite the rule being flagged
    # retryable=True right here.
    #
    # The two regexes below cover the variants with and without an
    # embedded number; the middle two stay as literal fallbacks for
    # messages that happen to use those exact word orders.
    ("fragment", True, (
        r"fragment(?:\s+\d+)?\s+(?:not found|failed)",
        r"(?:unable|failed) to download fragment",
        "fragment download failed",
        "dash fragment", "hls fragment",
        "segment not found",
    )),

    # -- Stalled: our own synthetic error text from
    # queue_manager._check_for_stalls. Matched only against the exact
    # phrasing we emit, so a yt-dlp error that happens to contain the
    # word "stall" doesn't get misclassified. Placed BEFORE the
    # generic "timeout" and "network" rules because a stall is a
    # distinct retry decision from either of those.
    ("stalled", True, (
        "download stalled for more than",
    )),

    # -- Timeout: transient.
    ("timeout", True, (
        "timed out", "timeout", "time-out",
    )),

    # -- Rate limit: 429 is technically an HTTP error but deserves its
    # own category so the suggestion ("wait before retrying") differs
    # from the generic "retrying may succeed". Placed before the "http"
    # rules so it wins.
    ("rate_limit", True, (
        "http error 429", "http status 429",
        "too many requests",
        "rate limit", "rate-limit", "rate limited", "rate-limited",
    )),

    # -- HTTP, split by status class. 4xx client errors (except 408 and
    # 429) are permanent: retrying an identical request with an
    # identical session will produce the same 401/403/404, so the queue
    # no longer burns retry attempts (and network bandwidth) on them.
    # The old single http rule flagged every one as retryable and, for
    # 403 in particular, was silently duplicating an entry that also
    # lived in extraction's pattern list.
    ("http", False, (
        "http error 400", "http error 401", "http error 403",
        "http error 404", "http error 405", "http error 410",
        "http error 451",
        "http status 400", "http status 401", "http status 403",
        "http status 404", "http status 410",
    )),
    ("http", True, (
        "http error 408", "http error 429",
        "http error 500", "http error 502", "http error 503",
        "http error 504", "http error 521", "http error 522",
        "http error 523", "http error 524",
        "http status 408", "http status 429", "http status 500",
        "http status 502", "http status 503", "http status 504",
        "too many requests",
    )),

    # -- Network: transport-level failures. Every pattern requires a
    # diagnostic word next to "network"/"connection" so a filename like
    # "My Network Video.mp4" or a URL like "/region/..." can't land
    # here by accident (the sanitizer also removes those, but being
    # conservative here is cheap). This is where DNS failures now live:
    # "Temporary failure in name resolution" used to fall all the way
    # through to Unknown because the old patterns only knew the literal
    # word "dns", and Unknown is non-retryable.
    ("network", True, (
        "network is unreachable", "network error", "network failure",
        "network connection",
        "connection reset", "connection refused", "connection aborted",
        "connection error", "broken pipe",
        "name or service not known", "temporary failure in name resolution",
        "nodename nor servname provided", "getaddrinfo",
        "name resolution",
        "ssl certificate", "certificate verify failed",
        "sslerror", "tlsv1 alert", "certificate has expired",
    )),

    # -- Extraction: generic yt-dlp extractor fallbacks. Retryable
    # because most extraction failures here really are transient (page
    # changed, signature rotated, ad-hoc API hiccup). The old version
    # mixed "format", "403" and "429" into this list, which is how a
    # failed format selection and a 403 got here instead of the more
    # specific rules above.
    ("extraction", True, (
        "unable to extract", "failed to extract", "unable to parse",
        "failed to parse", "unable to download webpage",
        "unable to download video data", "manifest",
        "could not find player config",
    )),
)


# Metadata for categories that exist only in this file (not in
# constants.ERROR_CATEGORIES). Kept minimal and specific to the one
# extra category the M1 fix introduces.
_EXTRA_CATEGORY_META = {
    "format": {
        "icon": "\U0001f6a7",
        "title": "Format Not Available",
        "suggestion": (
            "The chosen format or resolution isn't offered by this source. "
            "Try a different resolution or format in the tab's dropdown, or "
            "switch on Advanced formats to see what's actually available."
        ),
    },
}

_UNKNOWN_ERROR_META = {
    "icon": "\u2753",
    "title": "Unknown Error",
    "suggestion": "An unexpected error occurred. Check the log for details.",
}


def _find_source_root(start: Path) -> Path:
    """Walk up from `start` looking for the project root of a source
    checkout. Needed because the app's Python files can live in a
    `src/` subfolder while the bundled binaries (bin/ffmpeg,
    bin/aria2c, deno) live at the project root.

    Search order, first hit wins:

      1. The nearest ancestor containing a project marker -
         `pyproject.toml`, `setup.py`, `setup.cfg`, or `.git`. These
         are decisive: a real Python project almost always has one.

      2. The nearest ancestor with a `bin/` subdirectory (but not the
         filesystem root - `/bin` exists on every POSIX system, but
         `/` is not a project).

      3. If `start` is itself named `src`, its parent - covers a
         plain `src/` layout with no project marker at all.

    Returns `start` unchanged when nothing matches, so a script run
    outside any project context still gets a sensible default."""
    chain = [start, *start.parents]
    for candidate in chain:
        if any((candidate / marker).exists()
               for marker in ("pyproject.toml", "setup.py", "setup.cfg", ".git")):
            return candidate
    for candidate in chain:
        if candidate.parent == candidate:
            # Filesystem root - skip; a bin/ there is the system's,
            # not a project's.
            continue
        if (candidate / "bin").is_dir():
            return candidate
    for candidate in chain:
        if candidate.name == "src":
            return candidate.parent
    return start

def get_base_path() -> str:
    """Directory where the app's *bundled resources* live.

    In a frozen build this is sys._MEIPASS - the directory
    PyInstaller extracted the bundle into. That's the correct
    answer for locating bin/ffmpeg, bin/aria2c, and any other data
    files that ship with the app: PyInstaller puts them there, and
    nothing else reads them.

    Running from source, this is the project root - not the directory
    this file happens to live in. Under a `src/` layout (`src/utils.py`,
    `bin/ffmpeg`), returning `src/` would make every bundled-binary
    lookup miss. See _find_source_root for the walk-up logic.

    Do NOT use this to decide where to write persistent files - see
    get_app_install_dir() below for why."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return meipass
        return os.path.dirname(sys.executable)
    return str(_find_source_root(Path(__file__).resolve().parent))


def get_app_install_dir() -> str:
    """Directory the app's own files live in, i.e. where an in-place
    update must be applied.

    Distinct from get_base_path() in a frozen build:

      * get_base_path() returns sys._MEIPASS, which for a one-file
        PyInstaller build is a temp directory that PyInstaller wipes
        on exit. It's the right answer for *reading* bundled
        binaries because that's where PyInstaller extracted them.

      * get_app_install_dir() returns the directory containing the
        executable itself - the user's actual install location.
        That's where an update has to write, because it's the only
        path that survives the app exiting and relaunching.

    Before this distinction existed, download_and_apply_app_update
    wrote updates into _MEIPASS on one-file builds. The files landed
    in the temp directory, appeared to be there when the process
    exited, and vanished with the extraction directory before the
    user reopened the app - the update silently did nothing.

    Running from source, both functions return the project directory."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return get_base_path()


# L8: subprocess.run/Popen kwarg that suppresses the console window
# Windows otherwise creates for every child console process (ffmpeg,
# ffprobe, pip, yt-dlp, aria2c). In a GUI build (pythonw or a
# PyInstaller bundle with console=False), each such call flashes a
# black window for the duration of the call. CREATE_NO_WINDOW is a
# Windows-only constant; on every other platform this returns {} so
# call sites can spread it unconditionally.
def _subprocess_creation_flags() -> dict:
    if platform.system() == "Windows":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


# Backward-compatible module constants - still defined so any external
# caller that reads them keeps working, but the *lookup* below searches
# a much wider set of directories, and no runtime code should rely on
# these pointing at the actual location a binary was found in.
base_path = get_base_path()

ffmpeg_path = os.path.join(base_path, "bin")
deno_exe = "deno.exe" if platform.system() == "Windows" else "deno"
deno_path = os.path.join(base_path, deno_exe)
aria2c_exe = "aria2c.exe" if platform.system() == "Windows" else "aria2c"
aria2c_bundled_path = os.path.join(base_path, "bin", aria2c_exe)


def _binary_search_dirs() -> list:
    """Directories to check for bundled/app-supplied binaries, in
    priority order. Recomputed on every lookup so an MD_BIN_DIR change
    between test setup and lookup takes effect immediately.

    Search order:

      1. MD_BIN_DIR environment variable (explicit override - highest
         priority so a user who's moved the binaries somewhere unusual
         can point at them without touching code).
      2. The project's bin/ then the project root (bundled layout).
      3. Frozen-build directory and its bin/ (only when frozen).
      4. ~/Downloads/bin, then ~/Downloads. Kept in the default list
         because that's where people commonly dump portable binaries
         they've just downloaded - and if there's a system ffmpeg too,
         the earlier entries win.
      5. ~/bin (POSIX convention for user-local binaries).
      6. /usr/local/bin, /opt/homebrew/bin on POSIX (PATH usually
         covers these, but a fresh test process might not inherit a
         full PATH).

    The final fallback is `shutil.which`, handled by _find_binary."""
    dirs: list = []
    seen: set = set()

    def add(path) -> None:
        p = Path(path)
        try:
            key = str(p.resolve())
        except OSError:
            key = str(p)
        if key not in seen and p.is_dir():
            seen.add(key)
            dirs.append(p)

    override = os.environ.get("MD_BIN_DIR", "").strip()
    if override:
        add(override)

    base = Path(get_base_path())
    add(base / "bin")
    add(base)

    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        add(exe_dir / "bin")
        add(exe_dir)

    # ~/Downloads is deliberately not searched: the app's own downloads land
    # there under names a link chooses, so a file called ffmpeg.exe could get
    # run. Point MD_BIN_DIR at a folder to use binaries kept elsewhere.
    home = Path.home()
    add(home / "bin")

    if platform.system() != "Windows":
        add("/usr/local/bin")
        add("/opt/homebrew/bin")

    return dirs


def _find_binary(name: str) -> Optional[str]:
    """Find an executable called `name` in the search list or on PATH.
    Tries both `name` and `name.exe` on Windows; returns the full path
    of the first hit, or None."""
    candidates = [name]
    if platform.system() == "Windows" and not name.lower().endswith(".exe"):
        candidates.insert(0, f"{name}.exe")

    for directory in _binary_search_dirs():
        for candidate in candidates:
            path = directory / candidate
            try:
                if path.is_file():
                    return str(path)
            except OSError:
                continue

    return shutil.which(name)

def _bundled_binary(name: str) -> Optional[str]:
    """Path to a bundled or user-supplied executable, or None.

    Delegates to _find_binary, which searches the project's bin/, the
    project root, ~/Downloads, ~/bin, the standard POSIX bin dirs, and
    PATH (in that order), plus an MD_BIN_DIR override. This is what
    lets the user drop ffmpeg.exe into ~/Downloads and have it work
    without configuring PATH or symlinking it into the project."""
    return _find_binary(name)


def find_bundled_ffmpeg() -> Optional[str]:
    return _bundled_binary("ffmpeg")


def find_bundled_ffprobe() -> Optional[str]:
    return _bundled_binary("ffprobe")

def find_ffmpeg() -> Optional[str]:
    """Locate an ffmpeg binary - bundled copy first, then PATH.

    Same precedence as find_aria2c(): a bundled/portable binary beats
    whatever the system PATH happens to resolve to. Used by the audio
    and video processing pipelines, which should not have to import a
    UI-adjacent module (media_tools) just to locate a binary.

    media_tools.find_ffmpeg has its own copy of this exact logic and
    predates this helper. Both are correct and both work; the
    duplication is left in place because consolidating them would be
    an unrelated change with its own risk surface.
    """
    bundled = find_bundled_ffmpeg()
    if bundled:
        return bundled
    return shutil.which("ffmpeg")

def find_bundled_deno() -> Optional[str]:
    """Path to a Deno executable (bundled or on PATH), or None."""
    return _bundled_binary("deno")


def update_ytdlp_with_rollback(python: str, previous: str, run=None, timeout: int = 120) -> Tuple[bool, str]:
    """``pip install -U yt-dlp``, then check the new copy still starts; if it does not, put ``previous`` back.

    Returns (ok, text): on success the text is pip's error tail (empty); on failure it explains what happened,
    including whether the old version was restored. ``run`` is injectable for tests."""
    import subprocess
    run = run or subprocess.run
    flags = _subprocess_creation_flags()

    def pip(*args):
        return run([python, "-m", "pip", "install", "--disable-pip-version-check", *args],
                   capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, **flags)

    result = pip("-U", "yt-dlp")
    tail = (result.stderr or "").strip()[-600:]
    if result.returncode != 0:
        return False, tail
    try:
        check = run([python, "-c", "import yt_dlp.version as v; print(v.__version__)"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, **flags)
        started = check.returncode == 0 and bool((check.stdout or "").strip())
        detail = (check.stderr or "").strip()[-300:]
    except (OSError, subprocess.SubprocessError) as exc:
        started, detail = False, str(exc)
    if started:
        return True, ""
    if not previous or previous == "unknown":
        return False, "The new yt-dlp did not start and the old version is not known, so it could not be put back. " + detail
    back = pip(f"yt-dlp=={previous}")
    if back.returncode == 0:
        return False, f"The new yt-dlp did not start, so version {previous} was put back. {detail}".strip()
    return False, (f"The new yt-dlp did not start and version {previous} could not be put back "
                   f"({(back.stderr or '').strip()[-200:]}). {detail}").strip()


def find_bundled_ytdlp() -> Optional[str]:
    """Path to a bundled yt-dlp executable in bin/, or None if bin/
    doesn't exist or the executable isn't in it.

    Only the frozen-build self-update path uses this: running from
    source, the app imports yt-dlp as a Python module and updates it
    via `python -m pip install -U yt-dlp`, not by exec'ing a bundled
    binary. A packager who wants in-place yt-dlp updates in a frozen
    build must drop the standalone `yt-dlp[.exe]` binary into the
    bundle's bin/ directory alongside ffmpeg and aria2c — matching the
    existing bundling convention. If it isn't there, the app treats
    yt-dlp as non-updatable in that build and points the user at the
    app's release page instead."""
    return _bundled_binary("yt-dlp")

def resolve_optional_ydl_extras() -> dict:
    extras: Dict[str, Any] = {}
    # Hand yt-dlp the directory containing the ffmpeg we actually found
    # - which may be ~/Downloads/bin/, or the project's bin/, or a
    # system path, depending on which search entry matched. Passing
    # the *directory* (not the file path) lets yt-dlp locate ffprobe
    # next to it if it's there too; otherwise yt-dlp still falls back
    # to PATH for ffprobe.
    ffmpeg_found = find_bundled_ffmpeg()
    if ffmpeg_found:
        extras["ffmpeg_location"] = os.path.dirname(ffmpeg_found)
    deno_found = find_bundled_deno()
    if deno_found:
        extras["js_runtimes"] = {"deno": {"path": deno_found}}
    return extras


def find_bundled_aria2c() -> Optional[str]:
    """Path to an aria2c executable, or None.

    Delegates to _bundled_binary, which searches the project's bin/,
    the project root, ~/Downloads/bin, ~/Downloads, ~/bin, the
    standard POSIX bin dirs, PATH, and an MD_BIN_DIR override. This
    is the same search the ffmpeg / ffprobe / deno finders use -
    the previous implementation hard-coded <base_path>/bin/aria2c.exe
    and only fell back to PATH via find_aria2c, so an aria2c.exe
    dropped into ~/Downloads was never found."""
    return _bundled_binary("aria2c")

def find_aria2c() -> Optional[str]:
    """Bundled copy takes priority over whatever's on PATH, matching
    find_bundled_ffmpeg()'s precedence."""
    bundled = find_bundled_aria2c()
    if bundled:
        return bundled
    return shutil.which("aria2c")


try:
    CancelledError = yt_dlp.utils.DownloadCancelled
except AttributeError:
    class CancelledError(Exception):
        pass


class PauseException(Exception):
    pass


class QuietLogger:
    def debug(self, msg):
        pass

    def warning(self, msg):
        pass

    def error(self, msg):
        pass


def clean_error_text(text: str) -> str:
    return _ANSI_RE.sub("", text).strip()


def reveal_file(path: str) -> None:
    """Show a file in the OS's file manager, without executing it.

    Opens the containing folder and, where the platform supports it,
    selects the file inside it. This is the safe primitive for any
    code path that has a file path from a download - see open_file for
    how the app decides whether opening is safe.

    On Windows: `explorer /select,<path>` opens the containing folder
    with the file highlighted. Opening a *file* directly on Windows is
    what started this whole class of bug (os.startfile runs .exe /
    .bat / .ps1 etc.), so we deliberately never do that here.
    On macOS: `open -R <path>` reveals in Finder.
    On Linux: `xdg-open <containing folder>` (no standard "select"
    verb across file managers)."""
    path = (path or "").strip()
    if not path:
        return
    target = os.path.abspath(path)
    if os.path.isfile(target):
        folder = os.path.dirname(target)
    elif os.path.isdir(target):
        folder = target
    else:
        parent = os.path.dirname(target)
        if not os.path.isdir(parent):
            return
        folder = parent

    system = platform.system()
    try:
        if system == "Windows":
            if os.path.isfile(target):
                subprocess.run(
                    ["explorer", "/select,", target], check=False, timeout=15,
                )
            else:
                os.startfile(folder)  # noqa: S606 - folder, not a file
        elif system == "Darwin":
            if os.path.isfile(target):
                subprocess.run(["open", "-R", target], check=False, timeout=15)
            else:
                subprocess.run(["open", folder], check=False, timeout=15)
        else:
            subprocess.run(["xdg-open", folder], check=False, timeout=15)
    except Exception:  # noqa: BLE001
        pass


def _open_with_default_handler(path: str) -> None:
    """Internal. Only called by open_file after the extension
    allow-list has passed. Never called with a folder."""
    system = platform.system()
    try:
        if system == "Windows":
            os.startfile(path)  # noqa: S606 - allow-listed above
        elif system == "Darwin":
            subprocess.run(["open", path], check=False, timeout=15)
        else:
            subprocess.run(["xdg-open", path], check=False, timeout=15)
    except Exception:  # noqa: BLE001
        pass


def open_file(path: str) -> None:
    """Open a file with the OS's default handler, refusing extensions
    that could execute code.

    M15: on Windows, os.startfile() runs the file with whatever
    application is registered for its extension - and for .exe, .bat,
    .cmd, .ps1, .lnk, .reg, .vbs, .js etc. that means executing it.
    Downloads land in the user's chosen folder with a name derived from
    a video title, so a malicious title like "video.mp4.exe" (yt-dlp's
    sanitizer keeps .exe) becomes a double-click-to-run.

    Only extensions on SAFE_TO_OPEN_EXTENSIONS are opened with their
    default handler; everything else falls back to reveal_file, which
    only ever opens the containing folder."""
    from core.base import SAFE_TO_OPEN_EXTENSIONS

    path = (path or "").strip()
    if not path or not os.path.isfile(path):
        return
    extension = os.path.splitext(path)[1].lower()
    if extension not in SAFE_TO_OPEN_EXTENSIONS:
        reveal_file(path)
        return
    _open_with_default_handler(path)


def open_folder(path: str) -> None:
    """Open a folder, or the containing folder of a file, in the OS's
    file manager. Never executes the file.

    M15: the previous implementation called os.startfile(path) for any
    path, which on Windows means *execute* when the path happens to be
    a file. This now delegates to reveal_file for file paths, and only
    opens the path directly when it's a folder."""
    path = (path or "").strip()
    if not path:
        return
    if os.path.isfile(path):
        reveal_file(path)
        return
    system = platform.system()
    try:
        if system == "Windows":
            os.startfile(path)  # noqa: S606 - validated not-a-file above
        elif system == "Darwin":
            subprocess.run(["open", path], check=False, timeout=15)
        else:
            subprocess.run(["xdg-open", path], check=False, timeout=15)
    except Exception:  # noqa: BLE001
        pass

def run_post_download_command(command: str, file_path: str, timeout: float = 60.0) -> Tuple[bool, str]:
    """Safe primitive for the (currently unused - see settings key
    "post_download_command") idea of running a user-supplied command
    after a download finishes.

    NOTE: nothing in this app currently calls this function - there is
    no UI to set a post-download command and no queue/worker code path
    invokes one. It's provided so that if this feature ever does get
    wired up, there is exactly one, already-safe way to do it, rather
    than someone reaching for the easy but dangerous
    `subprocess.run(command, shell=True)` / os.system() later:

      - the command string is split with shlex (POSIX-style quoting)
        into an argument list and run with shell=False, so shell
        metacharacters in either the stored command or the substituted
        file path (`;`, `&&`, `$(...)`, backticks, etc.) are inert -
        they're passed through as literal argv bytes, never
        interpreted.
      - the literal token "{file}" in the command is substituted with
        the completed download's path *as a single argv element*
        (again, no shell involved), so a filename an attacker fully
        controls (e.g. a malicious video title) can't break out of its
        argument no matter what characters it contains.
      - a timeout prevents a hung command from blocking the queue
        indefinitely.

    Returns (ok, message). Never raises.
    """
    import shlex

    try:
        if os.name == "nt":
            # POSIX splitting would eat the backslashes of C:\\paths; keep them and drop only the quotes.
            args = [a[1:-1] if len(a) >= 2 and a[0] == a[-1] == '"' else a for a in shlex.split(command, posix=False)]
        else:
            args = shlex.split(command)
    except ValueError as e:
        return False, f"Couldn't parse command: {e}"
    if not args:
        return False, "Empty command."

    args = [file_path if a == "{file}" else a for a in args]

    try:
        result = subprocess.run(
            args, shell=False, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
            **_subprocess_creation_flags(),
        )
    except FileNotFoundError:
        return False, f"Command not found: {args[0]}"
    except subprocess.TimeoutExpired:
        return False, f"Command timed out after {timeout:.0f}s"
    except OSError as e:
        return False, f"Failed to run command: {e}"

    if result.returncode != 0:
        return False, (result.stderr or result.stdout or f"Exited with code {result.returncode}").strip()[:500]
    return True, ""


def categorize_error(error_message: str) -> dict:
    """Map a yt-dlp/FFmpeg error message to a user-facing category.

    Classification is driven by _CATEGORY_RULES (ordered, first match
    wins) rather than constants.ERROR_CATEGORIES' pattern list: getting
    the matching wrong is a behavioural bug - wrong advice shown to the
    user, wrong auto-retry decision for the queue - not a presentation
    concern, so the patterns belong next to the matcher. The category's
    title/icon/suggestion text still comes from the constants table so
    user-facing strings live in one place.

    The message is URL- and path-stripped before matching (see
    _sanitize_for_classification) because a user's own filename or a
    URL embedded in the error can otherwise supply the trigger word
    that decides the category - "My Network Video.mp4" was the original
    report's example, and any domain containing "blocked" or "region"
    was a latent version of the same bug."""
    text = _sanitize_for_classification(error_message or "").lower()

    for category, retryable, patterns in _CATEGORY_RULES:
        for pattern in patterns:
            # Patterns are regular expressions, not literal substrings.
            # The fragment rule below is the reason: real yt-dlp
            # messages embed the fragment index ("fragment 12 not
            # found, unable to continue", "unable to download fragment
            # 5", "Fragment 12 failed to download"), so a literal
            # "fragment not found" pattern never matched the common
            # case and those errors fell through to "unknown", which is
            # non-retryable - the queue silently stopped auto-retrying
            # the one class of transient failure it exists to retry.
            #
            # Every other pattern in the table is unaffected: none of
            # them contain regex metacharacters, so re.search(pattern,
            # text) behaves identically to pattern in text for them.
            # If a future rule needs a literal "." or "(" it must
            # re.escape() it - the tests in test_utils.py's
            # CategorizeErrorTests are what catch that class of typo.
            if re.search(pattern, text):
                # A rule whose category has no metadata is a bug in this
                # table, but categorize_error runs while handling an
                # already-failed download - degrade to the unknown-error
                # display rather than raising a second failure on the
                # failure path.
                meta = (
                    ERROR_CATEGORIES.get(category)
                    or _EXTRA_CATEGORY_META.get(category)
                    or _UNKNOWN_ERROR_META
                )
                return {
                    "icon": meta["icon"],
                    "title": meta["title"],
                    "suggestion": meta["suggestion"],
                    "category": category,
                    "retryable": retryable,
                }
    return {**_UNKNOWN_ERROR_META, "category": "unknown", "retryable": False}


_IPV4_RE = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")
_IPV6_BRACKETED_INNER_RE = re.compile(r"^[0-9a-fA-F:]+$")
_HOST_LABEL_RE = re.compile(r"^[a-z0-9\-_\u00a1-\uffff]+$")


def validate_url(url: str) -> Tuple[bool, str]:
    """Stricter than the original app's version, which accepted almost
    any non-empty string by unconditionally prepending https:// and
    only checking that urlparse() produced a non-empty netloc - that
    let plain copied text (e.g. "not a url, just some text") through as
    a "valid URL", which became a real annoyance once clipboard-watch
    started feeding this function automatically.

    M19 changes over the previous implementation:

      * Trailing sentence punctuation (,.;) is stripped before
        anything else, so a URL pasted from prose
        ("see https://example.com/a,") doesn't keep the comma.
      * The scheme check is case-insensitive, so "HTTP://example.com/a"
        is accepted (the previous startswith check was case-sensitive
        and produced "https://HTTP://example.com/a").
      * Bracketed IPv6 hosts ("[::1]:8080") are accepted. The previous
        strip("[]") stripped *all* leading/trailing brackets, so
        "[::1]:8080" produced "::1" and then failed the "no dot" check.
      * Host validation no longer just requires a dot; each dot-
        separated label must look like a hostname. This rejects
        "Done." (from prose like "All Done.") which used to be
        accepted as "https://Done.".
    """
    url = url.strip()
    if not url:
        return False, "Empty URL"

    # Trailing sentence punctuation. Only strips the characters that
    # show up when a URL is pasted from prose; a legitimate path can
    # end in a slash or a filename extension, both of which are kept.
    while url and url[-1] in ".,;":
        url = url[:-1]
    if not url:
        return False, "Empty URL"

    # M19(c): strip a trailing ")" only when it is unmatched. A URL
    # pasted from prose often ends in ")" that belongs to the
    # surrounding sentence, but a path that legitimately contains
    # balanced parens (".../File_(song).mp4") must be preserved. The
    # subsequent punctuation strip runs again because a "url)." pattern
    # leaves a "." exposed after the ")" comes off.
    while url.endswith(")") and url.count(")") > url.count("("):
        url = url[:-1]
    while url and url[-1] in ".,;":
        url = url[:-1]
    if not url:
        return False, "Empty URL"

    # Phase 5 item 11: yt-dlp search expressions, e.g. "ytsearch10:cats"
    # or "ytsearch5:cats and dogs". These are pseudo-URLs yt-dlp expands
    # into a playlist of search results. They may contain spaces (which
    # normal URLs cannot) and have no hostname - so they bypass the
    # rest of the validation, having already been matched against the
    # strict ytsearch prefix.
    import re as _re
    if _re.match(r"^ytsearch\d*:\S", url):
        return True, url
    if any(c.isspace() for c in url):
        return False, "URL contains spaces"

    # Case-insensitive scheme check. urlparse already lowercases the
    # scheme internally, so we only need to decide whether to prepend
    # one or not.
    lowered = url.lower()
    if not lowered.startswith(("http://", "https://", "ftp://")):
        url = "https://" + url

    try:
        result = urlparse(url)
        netloc = result.netloc
        if not netloc:
            return False, "Invalid URL format"

        # M19: extract the bracketed IPv6 host BEFORE splitting on ':',
        # because the bracket form contains colons inside the brackets
        # (which would be the first split point). The old code did
        # `.split(":", 1)[0]` first, so for "[::1]:8080" the host came
        # back as "[" — the bracket branch below never fired, and every
        # valid bracketed-IPv6 URL was rejected as "Invalid URL format".
        netloc_host = netloc.rsplit("@", 1)[-1].strip()

        if netloc_host.startswith("["):
            close = netloc_host.find("]")
            if close == -1:
                return False, "Invalid URL format"
            host = netloc_host[:close + 1]
            # Everything after the closing bracket must be optional
            # ":port" (or empty) — anything else is malformed.
            remainder = netloc_host[close + 1:]
            if remainder and not remainder.startswith(":"):
                return False, "Invalid URL format"
        else:
            host = netloc_host.split(":", 1)[0]
        host = host.strip()

        # Bracketed IPv6 form. Handle it explicitly rather than
        # strip("[]"), which would strip all leading/trailing brackets
        # and produce a bare "::1" that then fails the dot check.
        if host.startswith("[") and host.endswith("]"):
            inner = host[1:-1]
            # M19(a): use ipaddress.IPv6Address for validation rather
            # than the character-class regex. The regex accepted
            # nonsense like "::::" (four colons and nothing else) while
            # in principle rejecting legitimate link-local addresses
            # with a zone suffix ("fe80::1%eth0"). ipaddress does both
            # correctly.
            try:
                import ipaddress
                ipaddress.IPv6Address(inner)
            except ValueError:
                return False, "Invalid URL format"
            return True, url

        if not host:
            return False, "Invalid URL format"

        if host.lower() == "localhost" or _IPV4_RE.match(host):
            return True, url

        # Hostname form. Must have at least two labels, each non-empty
        # and drawn from the hostname-safe charset. This is what
        # rejects "Done." - it has a dot but the single label "Done"
        # after the dot is empty, and even if it weren't, "Done" is a
        # real-looking label while the trailing dot is not.
        if "." not in host:
            return False, "Invalid URL format"
        labels = host.split(".")
        if len(labels) < 2:
            return False, "Invalid URL format"
        if any(not label for label in labels):
            return False, "Invalid URL format"
        for label in labels:
            if not _HOST_LABEL_RE.match(label.lower()):
                return False, "Invalid URL format"

        return True, url
    except Exception:
        return False, "Invalid URL format"


# M19(b): only tracking keys are dropped. Blank-valued parameters are
# preserved (they can be meaningful: "?q=&page=2" is not the same query
# as "?page=2" on several filter APIs), and bare "ref" is preserved
# because it isn't always tracking (some sites use it as a real
# identifier, e.g. a git commit ref). "ref_src" is kept in the drop
# list - it's the Twitter/X "referring source" tag and never carries
# meaning for the destination. "mc_eid" is Mailchimp's click id and is
# added here so the drop list matches the audit's intent.
_TRACKING_QUERY_KEYS = frozenset({
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "fbclid", "gclid", "mc_eid", "ref_src",
})


def normalize_url(url: str) -> str:
    """Strip tracking parameters from a URL's query string.

    Parameter order and blank values are preserved. Only keys in
    _TRACKING_QUERY_KEYS are removed."""
    try:
        parsed = urlparse(url)
        # parse_qsl preserves order and blank values, unlike parse_qs
        # which builds a dict (losing order) and by default drops
        # blanks. Both properties matter here.
        pairs = parse_qsl(parsed.query, keep_blank_values=True)
        filtered = [
            (key, value) for key, value in pairs
            if key.lower() not in _TRACKING_QUERY_KEYS
        ]
        new_query = urlencode(filtered)
        return parsed._replace(query=new_query).geturl()
    except Exception:
        return url


# Numbered batches: http://h/img[001-100].jpg, [a-e], [1-99:2] (step), [jpg,png] (a list).
PATTERN_LIMIT = 2000
_PATTERN_RE = re.compile(r"\[([^\[\]\s]+)\]")
_RANGE_RE = re.compile(r"^(\d+)-(\d+)(?::(\d+))?$")
_LETTER_RE = re.compile(r"^([A-Za-z])-([A-Za-z])(?::(\d+))?$")


def _pattern_values(body: str) -> Optional[list]:
    """The values one ``[...]`` group stands for, or None when it is not a pattern (an IPv6 host, say)."""
    match = _RANGE_RE.match(body)
    if match:
        first, last = match.group(1), match.group(2)
        try:
            step = max(1, int(match.group(3) or 1))
            low, high = int(first), int(last)
        except ValueError:  # absurdly long digit strings
            return None
        width = len(first) if first.startswith("0") and len(first) > 1 else 0
        # Count arithmetically: len(range) raises OverflowError past sys.maxsize.
        if (abs(high - low) // step) + 1 > PATTERN_LIMIT:
            return None
        numbers = range(low, high + 1, step) if low <= high else range(low, high - 1, -step)
        return [str(n).zfill(width) for n in numbers]
    match = _LETTER_RE.match(body)
    if match:
        low, high = ord(match.group(1)), ord(match.group(2))
        step = max(1, int(match.group(3) or 1))
        letters = range(low, high + 1, step) if low <= high else range(low, high - 1, -step)
        return [chr(c) for c in letters]
    if "," in body and not any(ch in body for ch in ":/@"):
        parts = [part for part in body.split(",") if part]
        return parts or None
    return None


def has_url_pattern(text: str) -> bool:
    return any(_pattern_values(m.group(1)) is not None for m in _PATTERN_RE.finditer(text or ""))


def expand_url_pattern(url: str, limit: int = PATTERN_LIMIT) -> list:
    """``http://h/p[01-03].jpg`` -> the three links. A link with no pattern comes back as it is.

    Several groups multiply (``[1-2]/[a-b]`` gives four). The result is cut at ``limit`` so one typo cannot add a million links.
    """
    results = [""]
    position = 0
    found = False
    for match in _PATTERN_RE.finditer(url):
        values = _pattern_values(match.group(1))
        if values is None:
            continue
        found = True
        head = url[position:match.start()]
        results = [r + head + v for r in results for v in values][:limit]
        position = match.end()
    if not found:
        return [url]
    tail = url[position:]
    return [r + tail for r in results][:limit]


def extract_urls_from_text(text: str) -> list:
    urls = []
    seen = set()
    for match in _URL_IN_TEXT_RE.findall(text or ""):
        base = match.rstrip(".,;:!?")
        for closing, opening in ((")", "("), ("]", "["), ("}", "{")):
            while base.endswith(closing) and base.count(closing) > base.count(opening):
                base = base[:-1]
        for candidate in expand_url_pattern(base):
            if len(urls) >= PATTERN_LIMIT * 5:
                return urls
            if candidate.lower().startswith("www."):
                candidate = "https://" + candidate
            key = normalize_url(candidate)
            if key and key not in seen:
                seen.add(key)
                urls.append(candidate)
    return urls


_SHA256_IN_LINE_RE = re.compile(r"(?<![0-9A-Fa-f])([0-9A-Fa-f]{64})(?![0-9A-Fa-f])")


def checksums_from_text(text: str) -> dict:
    """``{link: sha256}`` for lines that hold one link and a 64-digit SHA-256 (``URL sha256:HASH``, ``URL HASH``).

    Lines with several links or several hashes are ignored, so a hash can never be attached to the wrong file.
    """
    found = {}
    for line in (text or "").splitlines():
        links = extract_urls_from_text(line)
        hashes = _SHA256_IN_LINE_RE.findall(line)
        if len(links) == 1 and len(hashes) == 1:
            found[links[0]] = hashes[0].lower()
    return found


def normalize_host_rule(value: str) -> Optional[str]:
    raw = (value or "").strip().lower()
    if not raw:
        return None
    if "://" in raw:
        raw = urlparse(raw).hostname or ""
    raw = raw.removeprefix("*.").strip("./ ")
    if raw.startswith("www."):
        raw = raw[4:]
    if not raw or any(char.isspace() for char in raw) or "/" in raw or ":" in raw:
        return None
    return raw


def url_matches_host_rules(url: str, allowlist: list, blocklist: list) -> bool:
    host = (urlparse(url).hostname or "").lower().removeprefix("www.").rstrip(".")
    if not host:
        return False

    def matches(rules: list) -> bool:
        for raw_rule in rules:
            rule = normalize_host_rule(raw_rule)
            if rule and (host == rule or host.endswith("." + rule)):
                return True
        return False

    if matches(blocklist):
        return False
    return not allowlist or matches(allowlist)


def detect_url_type(url: str, info: Optional[dict] = None) -> str:
    info = info or {}
    live_status = str(info.get("live_status") or "").lower()
    if info.get("is_live") or live_status == "is_live":
        return "livestream"

    parsed = urlparse(url)
    path = parsed.path.lower().rstrip("/")
    query = parse_qs(parsed.query)
    host = (parsed.hostname or "").lower()
    if path.startswith("/live/") or path.endswith("/live"):
        return "livestream"
    if path.startswith(("/@", "/channel/", "/user/", "/c/")):
        return "channel"
    if path == "/playlist" or (query.get("list") and not query.get("v")):
        return "playlist"
    if info.get("_type") in ("playlist", "multi_video") or info.get("entries") is not None:
        if "channel" in str(info.get("_type") or "").lower():
            return "channel"
        return "playlist"
    if path.startswith(("/videos/", "/watch/", "/shorts/")) or query.get("v"):
        return "video"
    if host.endswith("twitch.tv") and path.count("/") <= 1:
        return "channel"
    return "video"

def build_channel_tab_url(url: str, tab: str) -> str:
    """Build a URL for a specific channel tab.

    tab is one of: "videos" (default), "shorts", "streams" (live).

    Works for /@handle, /channel/UCxxx, /c/Name, /user/name - all the
    URL shapes yt-dlp accepts as channel roots. Strips any existing
    tab suffix first so switching back and forth doesn't accumulate
    path segments, then appends the requested one.
    """
    parsed = urlparse(url)
    path = parsed.path.rstrip("/")
    for suffix in ("/videos", "/shorts", "/streams", "/live", "/featured"):
        if path.endswith(suffix):
            path = path[:-len(suffix)]
            break
    if tab and tab not in ("videos", ""):
        path = f"{path}/{tab}"
    else:
        path = f"{path}/videos"
    return parsed._replace(path=path).geturl()

def _is_http_url(url: str) -> bool:
    """True when `url` is a well-formed http:// or https:// URL.

    Used to gate every user-controlled fetch (thumbnails, redirect
    expansion). Extractor metadata can hand us any scheme the source
    site chose to put in a "thumbnail" field, and passing file:// or
    ftp:// to urlopen would let a malicious playlist read local files
    (or hit a protocol we never intended to support) through the app.
    The check is on the raw URL, not on validate_url's output - that
    function prepends https:// to anything without a scheme, so it
    can't be used as a scheme guard."""
    if not isinstance(url, str) or not url:
        return False
    try:
        parsed = urlparse(url)
    except (ValueError, AttributeError):
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)

def _is_unsafe_ip(addr) -> bool:
    """L23: True for IPs that a user-supplied URL must never reach —
    private networks, loopback, link-local, multicast, reserved and
    unspecified addresses. Errs on the side of blocking: on a corporate
    network, blocking a private mirror of an *external* host is fine
    because the preview is only for the user's own link expansion, not
    for the app's own update/version checks (those still go through the
    unguarded build_proxy_opener)."""
    mapped = getattr(addr, "ipv4_mapped", None)
    if mapped is not None:
        addr = mapped
    return (
        addr.is_private or addr.is_loopback or addr.is_link_local
        or addr.is_multicast or addr.is_reserved or addr.is_unspecified
    )


def _is_public_http_url(url: str) -> tuple:
    """L23: (is_safe, reason) for a user-supplied URL. Rejects non-http(s)
    schemes, empty hostnames, literal IPs in unsafe ranges, and hostnames
    that resolve to such IPs (best-effort DNS check — unresolvable hosts
    pass through and let the fetch fail naturally).

    Both literal-IP and DNS-resolved checks are necessary: a literal
    `http://192.168.1.1/` is caught by the first branch; a domain with
    an A record pointing at 127.0.0.1 is caught by the second. The
    redirect handler below re-checks each hop because a public hostname
    can redirect to a private IP, and only checking the initial URL
    would leave that open."""
    if not _is_http_url(url):
        return False, "not an http(s) URL"
    try:
        host = urlparse(url).hostname or ""
    except (ValueError, AttributeError):
        return False, "invalid URL"
    if not host:
        return False, "empty hostname"
    # Literal IP: check directly, no DNS.
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        addr = None
    if addr is not None:
        if _is_unsafe_ip(addr):
            return False, f"unsafe IP {addr}"
        return True, ""
    # Hostname: resolve and inspect every A/AAAA record.
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, OSError):
        # Can't resolve: not a security issue in itself — the actual
        # fetch will fail with the same error. Let it through so the
        # preview dialog shows the natural "couldn't reach" state
        # instead of a spurious "blocked".
        return True, ""
    for info in infos:
        try:
            resolved = ipaddress.ip_address(info[4][0])
        except (ValueError, TypeError):
            continue
        if _is_unsafe_ip(resolved):
            return False, f"{host} resolves to unsafe IP {resolved}"
    return True, ""


def _build_preview_opener(proxy: str = ""):
    """L23: preview-only opener with SSRF guards. Every redirect hop is
    checked; the total chain is capped at 5 (urllib's default is 10).
    Uses the same proxy plumbing as build_proxy_opener so a corporate
    user's preview still goes through the configured proxy."""
    class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
        max_redirections = 5

        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if not _is_http_url(newurl):
                logging.getLogger("MediaDownloader").warning(
                    f"Refusing non-http redirect {req.get_full_url()!r} -> {newurl!r}"
                )
                raise urllib.error.HTTPError(
                    req.get_full_url(), code,
                    "refused non-http redirect", headers, fp,
                )
            safe, reason = _is_public_http_url(newurl)
            if not safe:
                logging.getLogger("MediaDownloader").warning(
                    f"Refusing redirect {req.get_full_url()!r} -> {newurl!r}: {reason}"
                )
                raise urllib.error.HTTPError(
                    req.get_full_url(), code,
                    f"refused unsafe redirect: {reason}", headers, fp,
                )
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    handlers = [_SafeRedirectHandler()]
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    return urllib.request.build_opener(*handlers)

def build_proxy_opener(proxy: str = ""):
    """Build a urllib opener that honours the user's configured proxy.

    When `proxy` is a non-empty URL (http://host:port, socks5://..., or
    the same shape yt-dlp accepts), all http/https requests made
    through the returned opener go via that proxy. When it's blank,
    this falls back to a plain build_opener(), which still respects the
    HTTP_PROXY / HTTPS_PROXY environment variables - matching what
    urlopen() did before, so an un-configured user sees no change.

    Used by every network fetch the app makes on the user's behalf
    *outside* of yt-dlp itself: thumbnail images, URL-preview redirect
    expansion, the diagnostics "Internet"/"Website" checks, the yt-dlp
    PyPI version check, and the GitHub app-update check. The panel
    proxy is passed to yt-dlp via _build_base_options, so before this
    helper existed the download went through the proxy but everything
    around it - previews, thumbnails, update checks - connected
    directly and leaked the user's real IP to whatever CDN/host it
    talked to.

    Not a good place to install a custom SSL context: an https proxy
    will terminate TLS at the proxy, and any verification we do here
    is against the proxy's certificate, not the origin's. The user
    who configured a proxy is the one who decided to trust it."""
    if not proxy:
        return urllib.request.build_opener()
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy, "https": proxy}),
    )

def expand_url_redirect(url: str, timeout: float = 6.0, proxy: str = "") -> str:
    """Follows HTTP redirects for URL preview.

    `proxy` (optional) routes the request through the user's configured
    proxy. The caller - dialogs.URLPreviewDialog via main._preview_urls -
    passes the current panel proxy, so previewing a short URL doesn't
    expose the user's real IP to the shortener and every host it
    redirects through.

    Also refuses anything that isn't http/https. validate_url would
    already reject "file://..." (it prepends https://, urlparse then
    produces a hostname with no dot, and the validator returns False),
    but doing the check explicitly here documents the intent and means
    a future change to validate_url can't silently re-open the hole."""
    ok, normalized = validate_url(url)
    if not ok:
        return url
    if not _is_http_url(normalized):
        return normalized
    # L23: refuse previews of private/loopback/reserved hosts.
    # App-controlled fetches (GitHub updates, thumbnails) keep
    # build_proxy_opener — a corporate DNS may legitimately point them
    # at internal mirrors.
    safe, reason = _is_public_http_url(normalized)
    if not safe:
        logging.getLogger("MediaDownloader").warning(
            f"Refusing URL preview for {normalized!r}: {reason}"
        )
        return normalized
    opener = _build_preview_opener(proxy)
    for method in ("HEAD", "GET"):
        request = urllib.request.Request(
            normalized, method=method,
            headers={"User-Agent": "Mozilla/5.0", "Range": "bytes=0-0"},
        )
        try:
            with opener.open(request, timeout=timeout) as response:
                return response.geturl()
        except urllib.error.HTTPError as error:
            error.close()
            if error.code in (405, 501) and method == "HEAD":
                continue
            return error.geturl()
        except (urllib.error.URLError, TimeoutError, ValueError):
            return normalized
    return normalized


def preview_url(url: str, proxy: str = "") -> dict:
    ok, normalized_input = validate_url(url)
    if not ok:
        return {
            "original": url, "normalized": url, "redirected": url,
            "url_type": "invalid", "error": normalized_input,
        }
    normalized = normalize_url(normalized_input)
    redirected = expand_url_redirect(normalized, proxy=proxy)
    return {
        "original": url, "normalized": normalized,
        "redirected": normalize_url(redirected),
        "url_type": detect_url_type(redirected), "error": "",
    }

# M18: Windows reserved device names. Any of these as a *stem* is
# reserved regardless of extension, so "CON", "CON.txt", "con.mp4"
# all refer to the console device (or fail to create) on Windows.
_WINDOWS_RESERVED_NAMES = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})

def sanitize_filename(name: str) -> str:
    """Make a string safe to use as a filename on Windows, macOS, and
    Linux.

    Replaces characters invalid on Windows ('<>:"/\\|?*'), strips
    leading/trailing whitespace and dots, truncates to 200 characters,
    and rejects the empty result in favour of "untitled".

    M18: also handles three cases the previous version let through:

      * **Control characters.** "a\\x00b" was returned with the NUL
        intact, which truncates the string at the OS boundary (open()
        sees "a") - surprising and, on some filesystems, exploitable.
        Strips every character in ord(range(0, 32)) and DEL (0x7F).
      * **Tabs.** "a\\tb" was returned as-is. Legal on Linux but shows
        as whitespace everywhere and confuses shell tools. Replaced
        with a space.
      * **Windows reserved device names.** "CON.mp4" (or "con",
        "NUL.txt", "LPT1.wav") can't be created on Windows - the OS
        treats the stem as a device reference. The previous version
        returned these unchanged, so a video titled "CON" silently
        failed to download. Prefixed with an underscore instead.
    """
    # Replace characters invalid on Windows.
    for char in '<>:"/\\|?*':
        name = name.replace(char, "_")

    # Strip control characters and DEL. Tab becomes a space.
    name = name.replace("\t", " ")
    name = "".join(c for c in name if ord(c) >= 32 and ord(c) != 127)

    # Strip leading/trailing whitespace and dots. Trailing dots are
    # invalid on Windows; leading dots are technically fine but the
    # old code stripped them so preserve that.
    name = name.strip(". ")

    # Windows reserved device names. Applied to the stem only so a
    # file named "CON.txt" is caught (the reserved name is "CON" with
    # any extension).
    stem = name.split(".", 1)[0].rstrip()
    if stem.upper() in _WINDOWS_RESERVED_NAMES:
        name = "_" + name

    if len(name) > 200:
        name = name[:200].rstrip(". ")
    return name or "untitled"


# Prerelease rank per PEP 440-ish ordering, extended to cover the tags
# release managers actually use: alpha < beta < rc < final. A final
# release sorts strictly above every prerelease of the same core, which
# is what lets "1.2.3-beta2" -> "1.2.3" register as an upgrade.
_PRERELEASE_RANK = {
    "alpha": 1, "a": 1,
    "beta": 2, "b": 2,
    "rc": 3, "pre": 3, "preview": 3,
}
_FINAL_RANK = 4


def parse_version(v: str) -> tuple:
    """Version tuple suitable for numeric comparison.

    Core dotted-integer parts (leading "v" stripped, leading zeros
    dropped, non-numeric chunks int()-ed to 0) are followed by a
    two-element prerelease marker: ``(rank, ordinal)``. Rank is 4 for
    a final release, 1/2/3 for alpha/beta/rc, so:

        1.2.3-alpha1 < 1.2.3-beta1 < 1.2.3-beta2 < 1.2.3-rc1 < 1.2.3

    The previous version dropped the "-beta1" suffix entirely, so all
    four of those tuples collapsed to (1,2,3) and the update check
    couldn't see a beta-to-final upgrade. Leading zeros are still
    normalised, so "2026.08.19" and "2026.8.19" compare equal - which
    is what makes calendar-style tags work.

    An unrecognized prerelease tag falls into rank 1 (alpha tier),
    which is the safe direction: a version we can't reason about
    ranks below a final release of the same core, so the update is
    offered rather than suppressed."""
    v = (v or "").lstrip("vV")
    if not v:
        # Empty / scheme-stripped-to-nothing: sort below every real
        # version. Without this early return, core.split(".") on ""
        # produces [""], the loop appends a single 0, and the function
        # falls into the "final release" branch and returns (0, 4, 0)
        # - which actually sorts *above* any real multi-component
        # version like (0, 0, 1, 4, 0). The old `if not parts: return
        # (0,)` guard was dead code because parts was never empty.
        return (0,)
    core, _sep, pre = v.partition("-")
    parts = []
    for chunk in core.split("."):
        m = re.match(r"\d+", chunk)
        parts.append(int(m.group()) if m else 0)
    if not parts:
        return (0,)
    if not pre:
        return tuple(parts) + (_FINAL_RANK, 0)
    if pre[0].isascii() and pre[0].isdigit():                 # "1.2.3-1": a packaging revision, not a prerelease
        m = re.match(r"\d+", pre)
        return tuple(parts) + (_FINAL_RANK, int(m.group()))
    pre = pre.lower()
    m = re.match(r"([a-z]+)\.?(\d*)", pre)
    kind = m.group(1) if m else ""
    num_text = m.group(2) if m else ""
    rank = _PRERELEASE_RANK.get(kind, 1)
    try:
        ordinal = int(num_text) if num_text else 0
    except ValueError:
        ordinal = 0
    return tuple(parts) + (rank, ordinal)


def app_update_repo_configured() -> bool:
    """False while APP_UPDATE_REPO is still a placeholder - lets callers
    (update_checker's startup check, in-app update menu) skip hitting
    GitHub's API against a repo that doesn't exist instead of silently
    404ing.

    Delegates to constants.app_update_repo_is_placeholder() so the
    definition of "placeholder" lives next to the constant itself (H16).

    The previous version kept a second, hard-coded copy of the
    placeholder string here (``_PLACEHOLDER_APP_UPDATE_REPO =
    "yourusername/media-downloader-ultra"``) and did a bare ``!=``
    against it. Any trivial edit to constants.APP_UPDATE_REPO -
    different username, casing change, trailing slash - would silently
    stop matching, and the app would begin hitting a nonexistent repo
    on every check with no visible error. That's now impossible: the
    two files can't disagree because there's only one definition."""
    return not app_update_repo_is_placeholder()


def check_app_update(current_version: str, channel: str, repo: Optional[str] = None,
                      proxy: str = "") -> dict:
    """Check APP_UPDATE_REPO's GitHub releases for a newer version.

    Returns a *typed* result so the three distinct outcomes can't be
    collapsed into one, which is what the previous version did by
    returning None for both "nothing newer" and every failure:

        {"status": "update_available", "release": {...}}
            release is the same dict this function used to return:
            {version, tag, notes, html_url, asset_url, expected_sha256,
             prerelease}

        {"status": "up_to_date"}
            The API was reachable and no release is newer than
            current_version on the chosen channel.

        {"status": "error", "error": "<human-readable message>"}
            The check couldn't be completed - network, HTTP, or a
            malformed API response. Callers should surface this rather
            than pretending the version is current (M4).

    Version comparison is numeric (parse_version, dots to int tuples),
    not string equality, so a channel whose latest tag is "2026.8.19"
    is not considered newer than a locally installed "2026.08.19", and
    a release tagged "2026.09.0" is not offered as a downgrade from
    "2026.10.1".

    Meant to run on a background thread (it blocks on network I/O) -
    see update_checker.UpdateCheckMixin._check_app_update, which wraps
    this in run_in_background(). Callers should gate this on
    app_update_repo_configured() - a placeholder repo will 404 and
    come back as {"status": "error"}."""
    import json

    url = f"https://api.github.com/repos/{repo or APP_UPDATE_REPO}/releases"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            # GitHub's API 403s requests with no User-Agent at all.
            "User-Agent": "media-downloader-ultra-update-check",
        },
    )
    try:
        opener = build_proxy_opener(proxy)
        with opener.open(req, timeout=10) as resp:
            releases = json.load(resp)
    except urllib.error.HTTPError as e:
        # HTTPError is a subclass of URLError, so it must be caught
        # first to preserve the status code in the message.
        reason = getattr(e, "reason", None) or "no reason given"
        e.close()
        return {"status": "error", "error": f"GitHub API returned HTTP {e.code}: {reason}"}
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return {"status": "error", "error": clean_error_text(str(e))}
    except ValueError as e:
        return {"status": "error", "error": f"Couldn't parse GitHub API response: {e}"}
    except Exception as e:  # noqa: BLE001
        # Catch-all so a bug in a future proxy handler (or a
        # monkeypatched opener in tests) can't escape. The caller is a
        # background thread; anything raised here would vanish
        # silently and leave the UI showing a stale "checking…".
        return {
            "status": "error",
            "error": f"Unexpected error during update check: {clean_error_text(str(e))}",
        }

    if not isinstance(releases, list):
        return {"status": "error", "error": "Unexpected response shape from GitHub API."}

    include_prerelease = channel == "Beta"
    current = parse_version(current_version)

    # Collect every candidate first, then pick the highest. The GitHub
    # API returns releases sorted by publish date, not by tag version,
    # so "first one newer than current" could pick an older release if
    # two were published out of tag order - e.g. a hotfix for an old
    # line published after a new major. The comparison uses the same
    # parse_version tuple as the per-release gate, so prereleases are
    # ranked correctly against finals and each other.
    candidates = []
    for rel in releases:
        if not isinstance(rel, dict) or rel.get("draft"):
            continue
        if rel.get("prerelease") and not include_prerelease:
            continue
        tag = rel.get("tag_name", "")
        version = parse_version(tag)
        if version <= current:
            continue
        candidates.append((version, tag, rel))

    if not candidates:
        return {"status": "up_to_date"}

    candidates.sort(key=lambda item: item[0], reverse=True)

    # Iterate highest-version first. A release whose asset list has
    # nothing for this platform is skipped, so a higher-version
    # release published for a different OS doesn't hide a usable
    # update on an earlier release.
    for _version, tag, rel in candidates:
        assets = rel.get("assets", []) or []
        # Platform-aware pick, not "first .zip" — see
        # _pick_release_asset's docstring.
        chosen_asset = _pick_release_asset(assets)
        if chosen_asset is None:
            # This release doesn't publish a bundle for our platform.
            continue

        asset_url = chosen_asset.get("browser_download_url")
        asset_name = str(chosen_asset.get("name", ""))

        expected_sha256 = None
        if asset_url and _is_trusted_release_host(asset_url):
            checksum_name = f"{asset_name}.sha256"
            checksum_url = next(
                (a.get("browser_download_url") for a in assets
                 if isinstance(a, dict) and a.get("name") == checksum_name),
                None,
            )
            if checksum_url and _is_trusted_release_host(checksum_url):
                try:
                    expected_sha256 = _fetch_checksum(
                        checksum_url, asset_name, proxy=proxy,
                    )
                except Exception as error:  # noqa: BLE001
                    return {
                        "status": "error",
                        "error": (
                            "Couldn't fetch the release's checksum sidecar: "
                            f"{clean_error_text(str(error))}"
                        ),
                    }

        if channel == "Stable" and asset_url and expected_sha256 is None:
            return {
                "status": "error",
                "error": (
                    "The latest Stable release doesn't publish a "
                    "checksum sidecar (<asset>.sha256), so the download "
                    "cannot be verified. Switch to the Beta channel to "
                    "install unverified, or wait for a release with a "
                    "sidecar."
                ),
            }

        return {
            "status": "update_available",
            "release": {
                "version": tag.lstrip("vV") or tag,
                "tag": tag,
                "notes": rel.get("body", "") or "",
                "html_url": rel.get("html_url", ""),
                "asset_url": asset_url,
                "expected_sha256": expected_sha256,
                "prerelease": bool(rel.get("prerelease")),
            },
        }

    # No candidate had a usable asset for this platform.
    return {"status": "up_to_date"}

# Filename fragments that identify a release asset as targeting a
# specific platform. Matched case-insensitively against the asset
# name. Kept short on purpose: this is a best-effort heuristic over
# packagers' naming, not a parser, and a packager who uses none of
# these still gets a hit via the "no known platform tag = generic"
# fallback in _pick_release_asset.
_PLATFORM_ASSET_TAGS = {
    "windows": ("windows", "win64", "win32", "win-", "-win."),
    "darwin": ("macos", "osx", "darwin", "-mac", "apple"),
    "linux": ("linux", "-lin"),
}


def platform_asset_tag() -> str:
    """Key of _PLATFORM_ASSET_TAGS that applies to the current
    platform, or "" for a system we don't have tags for."""
    system = platform.system()
    if system == "Windows":
        return "windows"
    if system == "Darwin":
        return "darwin"
    if system == "Linux":
        return "linux"
    return ""


def _pick_release_asset(assets: list, tag: Optional[str] = None) -> Optional[dict]:
    """Choose the platform-appropriate .zip from a release's asset list.

    Preference order:
      1. A .zip whose name contains the current platform's tag
         (e.g. "windows" on Windows).
      2. A .zip that contains no known platform tag at all - a
         generic name like "myapp-1.2.3.zip" that's presumably the
         right binary for whatever platform the user is on.
      3. None.

    Assets naming a *different* platform are skipped outright. The
    old code picked the first `.zip` in API order, which meant a
    repo publishing several per-platform bundles could hand a Mac
    user the Windows installer if GitHub happened to list it
    first; installing it would replace their app with a binary
    that won't run. Worse, it did so silently - the update looked
    successful.

    `tag` overrides the auto-detected platform (used by tests)."""
    if tag is None:
        tag = platform_asset_tag()
    own_fragments = _PLATFORM_ASSET_TAGS.get(tag, ())
    other_fragments = tuple(
        fragment
        for other_tag, fragments in _PLATFORM_ASSET_TAGS.items()
        if other_tag != tag
        for fragment in fragments
    )

    zips = [
        asset for asset in assets
        if isinstance(asset, dict)
        and str(asset.get("name", "")).lower().endswith(".zip")
    ]
    
    def name_of(asset: dict) -> str:
        return str(asset.get("name", "")).lower()

    # Pass 1: platform-specific match.
    for asset in zips:
        if any(fragment in name_of(asset) for fragment in own_fragments):
            return asset

    # Pass 2: generic - nothing tells us it's for another platform.
    for asset in zips:
        if not any(fragment in name_of(asset) for fragment in other_fragments):
            return asset

    return None

# Self-update downloads are only ever trusted from GitHub's own release
# hosts - never from an arbitrary URL, even one that superficially looks
# like a GitHub link (e.g. "github.com.evil.example"). Matched by exact
# host or as a subdomain of one of these, never by substring.
_TRUSTED_UPDATE_HOSTS = ("github.com", "githubusercontent.com")


def _is_trusted_release_host(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in _TRUSTED_UPDATE_HOSTS)


def _fetch_checksum(checksum_url: str, asset_name: str, proxy: str = "") -> Optional[str]:
    """Downloads a small "<asset>.sha256" sidecar file and extracts the
    hex digest from it. Tolerates both a bare hex digest and the
    "<hash>  <filename>" form sha256sum(1) produces.

    Returns the lowercase hex digest on success.

    Returns None only for the *expected* absence of a sidecar:
      * HTTP 404 - the release didn't publish one.
      * A body that doesn't contain a valid 64-character hex digest -
        the file exists but is empty or malformed.

    Raises for a real failure to fetch (network error, HTTP 5xx,
    proxy failure). The previous "return None on every error" was
    the bug this fix exists to close: a transient network blip on
    the checksum fetch silently downgraded a verified update to an
    unverified one, and callers had no way to tell "no sidecar
    published" apart from "couldn't reach GitHub to check."

    `proxy` routes the fetch through the user's configured proxy, so a
    corporate-network user whose only route to GitHub is the proxy
    doesn't see the checksum silently go missing and thereby disable
    the integrity check without realising it."""

    req = urllib.request.Request(
        checksum_url, headers={"User-Agent": "media-downloader-ultra-update-check"},
    )
    opener = build_proxy_opener(proxy)
    try:
        with opener.open(req, timeout=10) as resp:
            raw = resp.read(4096)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            error.close()
            return None  # sidecar not published - expected absence
        # Any other HTTP status is a real failure to check; bubble it
        # up so the caller can decide (Stable will refuse to install,
        # Beta will warn and proceed).
        raise
    except (urllib.error.URLError, TimeoutError, OSError):
        # Network failure while fetching a checksum that the API says
        # exists. Do not silently return None.
        raise

    try:
        text = raw.decode("utf-8", errors="replace")
    except UnicodeDecodeError:
        return None  # unreadable body; treat as malformed

    first_token = text.strip().split()[0] if text.strip() else ""
    if re.fullmatch(r"[0-9a-fA-F]{64}", first_token):
        return first_token.lower()
    return None


def download_and_apply_app_update(asset_url: str, app_dir: str,
                                    expected_sha256: Optional[str] = None,
                                    proxy: str = "") -> Tuple[bool, str]:
    """Downloads a release .zip and extracts it over app_dir, after
    backing up every file it's about to overwrite into a timestamped
    backups/ folder (so a bad update can be manually rolled back).
    Meant to run on a background thread. Returns (ok, message).

    This only overwrites files present in the zip; it never deletes
    files that aren't in the update, and it refuses to extract anything
    that would land outside app_dir (zip-slip guard).

    SECURITY: this function overwrites the app's own files based on a
    URL fetched from a network response - treat it as a supply-chain
    edge, not a routine download:
      - asset_url is only ever followed if it resolves to a GitHub
        release host (see _is_trusted_release_host); anything else is
        refused before a single byte is requested, so a compromised or
        malformed API response can't redirect this into fetching (and
        then running) an arbitrary payload from an arbitrary host.
      - when the release published a "<asset>.sha256" sidecar
        (expected_sha256, from check_app_update), the downloaded bytes
        are hashed and compared before anything is extracted - a
        mismatch aborts with no files touched. If the release didn't
        publish one, the update still proceeds (there's no signature
        scheme to fall back on here), but callers should make sure the
        person sees that integrity couldn't be verified before they
        confirm the install (update_checker._offer_app_update does this).
            `proxy` routes the download and any integrity check through the
        user's configured proxy. Note that both the zip and its sidecar
        checksum travel through the same connection, so a malicious proxy
        could in principle serve matching substitutes for both - the
        checksum catches a compromised GitHub/asset, not a compromised
        proxy. The user who configured the proxy is the one who decided
        to trust it; refusing to use it here would break every corporate
        network where it's the only route to GitHub.
    """
    import hashlib
    import tempfile
    import time
    import zipfile

    if not _is_trusted_release_host(asset_url):
        return False, "Refused to download update: asset URL is not a recognized GitHub release host."

    # Stream to a temp file, hashing as bytes arrive, rather than
    # resp.read() into memory and hashing afterwards. Three reasons:
    #
    #   * Memory: a 200 MB asset used to be held in full twice (the
    #     raw bytes plus the BytesIO copy), on top of whatever the
    #     extraction step was allocating. Streaming keeps the peak
    #     footprint flat regardless of asset size.
    #   * Size cap: the Content-Length header lets us refuse a
    #     too-large download before reading a single body byte, and
    #     the running total catches a server that lied about (or
    #     omitted) the header.
    #   * Integrity: hashing the stream as it lands means the
    #     checksum mismatch is detected after one pass, not two.
    tmp_path: Optional[Path] = None
    try:
        opener = build_proxy_opener(proxy)
        with opener.open(asset_url, timeout=30) as resp:
            declared_size = resp.headers.get("Content-Length")
            if declared_size is not None:
                try:
                    declared_size = int(declared_size)
                except (TypeError, ValueError):
                    declared_size = None
            if declared_size is not None and declared_size > _MAX_UPDATE_BYTES:
                return False, (
                    f"Update asset is {declared_size} bytes, above the "
                    f"{_MAX_UPDATE_BYTES} byte cap. Refusing to download."
                )

            fd, tmp_name = tempfile.mkstemp(prefix="app_update_", suffix=".zip")
            tmp_path = Path(tmp_name)
            hasher = hashlib.sha256()
            total = 0
            with os.fdopen(fd, "wb") as out:
                while True:
                    chunk = resp.read(64 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > _MAX_UPDATE_BYTES:
                        out.close()
                        tmp_path.unlink(missing_ok=True)
                        return False, (
                            f"Update asset exceeded the {_MAX_UPDATE_BYTES} "
                            "byte cap while downloading. Refusing to continue."
                        )
                    hasher.update(chunk)
                    out.write(chunk)
    except Exception as e:  # noqa: BLE001
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        return False, f"Download failed: {e}"

    if expected_sha256:
        actual = hasher.hexdigest()
        if actual.lower() != expected_sha256.lower():
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            return False, (
                "Update aborted: downloaded file's checksum doesn't match the "
                "release's published checksum. No files were changed."
            )

    app_dir_path = Path(app_dir).resolve()
    backup_dir = app_dir_path / "backups" / time.strftime("%Y%m%d_%H%M%S")
    # (dest, staged) pairs for files that couldn't be overwritten in
    # place because they were locked (e.g. the running executable or
    # entry script on Windows) - finished off by apply_pending_app_update()
    # on the next launch instead of failing the whole update.
    pending_renames: list = []

    try:
        with zipfile.ZipFile(tmp_path) as zf:
            names = zf.namelist()
            # Only consider well-formed entries when detecting the
            # release zip's top-level wrapper folder (if any) - an
            # escaping entry (../evil.py) has no common prefix with the
            # legitimate files, which would otherwise poison the prefix
            # detection for everything else and leave real files
            # un-stripped. The zip-slip guard below still independently
            # blocks any escaping entry regardless of this detection.
            safe_names = [n for n in names if not n.startswith("/") and ".." not in Path(n).parts]
            common_prefix = os.path.commonpath(safe_names) if len(safe_names) > 1 else ""
            if common_prefix and all(
                n.startswith(common_prefix + "/") or n == common_prefix for n in safe_names
            ):
                strip_len = len(common_prefix) + 1
            else:
                strip_len = 0

            for name in names:
                if name.endswith("/"):
                    continue
                rel_name = name[strip_len:]
                if not rel_name:
                    continue
                dest = (app_dir_path / rel_name).resolve()
                if app_dir_path not in dest.parents and dest != app_dir_path:
                    continue  # zip-slip guard: skip anything escaping app_dir

                if dest.exists():
                    backup_target = backup_dir / rel_name
                    backup_target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(dest, backup_target)

                dest.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with zf.open(name) as src, open(dest, "wb") as out:
                        shutil.copyfileobj(src, out)
                    # Linux: preserve the executable bit from the zip
                    # entry's Unix mode. Without this, a frozen build's
                    # own ELF/binary loses +x and won't relaunch after
                    # the update. On Windows this is a no-op.
                    if platform.system() != "Windows":
                        _mode = zf.getinfo(name).external_attr >> 16
                        if _mode & 0o111:
                            try:
                                os.chmod(dest, _mode & 0o777)
                            except OSError:
                                pass
                except (PermissionError, OSError):
                    # File is locked (typically the running app's own
                    # executable/script). Stage the new content next to
                    # it and defer the actual replace to next startup
                    # rather than aborting the whole update here.
                    staged = dest.with_name(dest.name + ".update_staged")
                    with zf.open(name) as src, open(staged, "wb") as out:
                        shutil.copyfileobj(src, out)
                    # R-Update: owner-only. Staged files are replacement
                    # binaries; they shouldn't be readable by other
                    # local users on a shared system, and if they're
                    # writeable by another user that user could replace
                    # the staged content before apply_pending_app_update
                    # runs at next startup - which would then install
                    # whatever they wrote over the app's own binary.
                    try:
                        os.chmod(staged, 0o600)
                    except OSError:
                        pass
                    pending_renames.append((str(dest), str(staged)))
    except Exception as e:  # noqa: BLE001
        # R-Update rollback: the exception fired mid-extraction, so the
        # app is now a mix of old and new files. Every file that was
        # already overwritten has a backup under backup_dir (created
        # before each overwrite above); copy each one back over its
        # target in app_dir_path, so the on-disk state matches the
        # state before this call started. Files that weren't
        # overwritten yet have no backup and are untouched.
        #
        # Rollback happens here, before the `finally` block deletes the
        # downloaded zip, because the copies come from backup_dir (not
        # from the zip). It runs synchronously on the caller's worker
        # thread.
        rollback_errors = []
        try:
            if backup_dir.exists():
                for backup_file in backup_dir.rglob("*"):
                    if not backup_file.is_file():
                        continue
                    try:
                        rel = backup_file.relative_to(backup_dir)
                        target = app_dir_path / rel
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(backup_file, target)
                    except OSError as rb_err:
                        rollback_errors.append(f"{backup_file}: {rb_err}")
        except OSError as rb_err:
            rollback_errors.append(f"backup walk: {rb_err}")

        note = ""
        if rollback_errors:
            note = (
                f" Rollback also failed for {len(rollback_errors)} file(s) "
                f"(first error: {rollback_errors[0]}). The app may be in a "
                f"partially-updated state - reinstall from the release page "
                f"if it won't run."
            )
        elif backup_dir.exists():
            note = " Attempted rollback from the backups folder."
        return False, (
            f"Update failed while applying files: {e}.{note}"
        )
    finally:
        # The zip has been fully read into ZipFile's own structures
        # by the time the `with` exits; the temp file is now dead
        # weight. Remove it here so both the success and failure
        # paths clean up.
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    if pending_renames:
        try:
            _save_pending_update(app_dir_path, pending_renames)
        except OSError as e:
            return False, (
                f"Updated most files (backed up to {backup_dir}), but couldn't record "
                f"{len(pending_renames)} locked file(s) to finish replacing on restart: {e}"
            )
        names = ", ".join(Path(dest).name for dest, _ in pending_renames)
        return True, (
            f"Updated. Previous files backed up to {backup_dir}. "
            f"{len(pending_renames)} file(s) currently in use ({names}) will finish "
            "updating automatically the next time you start the app."
        )

    return True, f"Updated. Previous files backed up to {backup_dir}."


_PENDING_UPDATE_FILENAME = "_pending_update.json"
# Hard ceiling on a release asset, checked against both the
# server-declared Content-Length (before any bytes are read) and the
# running total while streaming. 500 MB is generous for a
# PyInstaller-bundled app; anything larger is either a mistake or a
# hostile response, and either way the right move is to refuse
# rather than let the download fill the disk.
_MAX_UPDATE_BYTES = 500 * 1024 * 1024


def _save_pending_update(app_dir_path: Path, pending_renames: list) -> None:
    """pending_renames: list of (dest_path_str, staged_path_str) pairs
    still waiting to be swapped in - see apply_pending_app_update()."""
    import json
    path = app_dir_path / _PENDING_UPDATE_FILENAME
    path.write_text(json.dumps(pending_renames), encoding="utf-8")
    # R-Update: owner-only. The file lists full paths under the
    # install directory; not credentials, but on a shared system
    # another user shouldn't be able to read the update history,
    # and more importantly shouldn't be able to *write* it - a
    # tampered marker file could point apply_pending_app_update at
    # an attacker-controlled staged path on next startup.
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def apply_pending_app_update(app_dir: str) -> None:
    """Finishes an app self-update that couldn't overwrite some files
    last run because they were locked (typically the running .exe or
    the main script itself, on Windows, where an open file can't be
    replaced in place). Call this once at startup, before anything else
    has a chance to open those same files.

    Safe to call even when there's nothing pending: it's a no-op if the
    marker file from download_and_apply_app_update() isn't present.
    """
    import json
    app_dir_path = Path(app_dir).resolve()
    marker = app_dir_path / _PENDING_UPDATE_FILENAME
    if not marker.exists():
        return

    try:
        pending = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        marker.unlink(missing_ok=True)
        return

    if not isinstance(pending, list):
        marker.unlink(missing_ok=True)
        return
    still_pending = []
    for pair in pending:
        if not (isinstance(pair, (list, tuple)) and len(pair) == 2):
            continue
        dest_str, staged_str = pair
        try:
            dest, staged = Path(dest_str), Path(staged_str)
            inside = (app_dir_path in dest.resolve().parents
                      and app_dir_path in staged.resolve().parents)
        except (TypeError, ValueError, OSError):
            continue
        if not inside:
            continue  # a tampered marker must not move files outside the app folder
        if not staged.exists():
            continue  # nothing left to apply for this one
        try:
            os.replace(staged, dest)
        except OSError:
            # Still locked (e.g. still running under this same file
            # name) - leave it queued for the next startup instead of
            # losing track of it.
            still_pending.append((dest_str, staged_str))

    if still_pending:
        marker.write_text(json.dumps(still_pending), encoding="utf-8")
    else:
        marker.unlink(missing_ok=True)


_BACKUP_NAME_RE = re.compile(r"\d{8}_\d{6}")


def list_app_backups(app_dir: str) -> List[dict]:
    """The copies kept by earlier updates (and earlier rollbacks), newest first.

    Each is ``{"name", "when", "files"}``; ``name`` is the folder under ``<app>/backups``."""
    root = Path(app_dir) / "backups"
    out: List[dict] = []
    try:
        entries = list(root.iterdir())
    except OSError:
        return out
    for entry in entries:
        if not (entry.is_dir() and _BACKUP_NAME_RE.fullmatch(entry.name)):
            continue
        count = sum(1 for f in entry.rglob("*") if f.is_file())
        if count:
            when = f"{entry.name[:4]}-{entry.name[4:6]}-{entry.name[6:8]} {entry.name[9:11]}:{entry.name[11:13]}"
            out.append({"name": entry.name, "when": when, "files": count})
    return sorted(out, key=lambda b: b["name"], reverse=True)


def restore_app_backup(app_dir: str, name: str) -> Tuple[bool, str]:
    """Put the files of one backup back, so the app returns to the version it had before that update.

    The current copies are saved first as a new backup, so a rollback can itself be undone. A file that is in use
    (the running program on Windows) is staged and swapped in at the next start, exactly like an update."""
    import json
    if not _BACKUP_NAME_RE.fullmatch(name or ""):
        return False, "That is not a backup name."
    app_dir_path = Path(app_dir).resolve()
    source = app_dir_path / "backups" / name
    if not source.is_dir():
        return False, "That backup no longer exists."
    files = [f for f in source.rglob("*") if f.is_file()]
    if not files:
        return False, "That backup is empty."
    offset = 0
    safety = app_dir_path / "backups" / time.strftime("%Y%m%d_%H%M%S")
    while safety.exists():                      # two restores in the same second must not share a folder
        offset += 1
        safety = app_dir_path / "backups" / time.strftime("%Y%m%d_%H%M%S", time.localtime(time.time() + offset))
    pending: list = []
    restored = 0
    try:
        for backup_file in files:
            rel = backup_file.relative_to(source)
            dest = (app_dir_path / rel).resolve()
            if app_dir_path not in dest.parents:
                continue                                    # never write outside the app folder
            if dest.exists():
                kept = safety / rel
                kept.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, kept)
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(backup_file, dest)
            except OSError:
                staged = dest.with_name(dest.name + ".update_staged")
                shutil.copy2(backup_file, staged)
                try:
                    os.chmod(staged, 0o600)
                except OSError:
                    pass
                pending.append((str(dest), str(staged)))
            restored += 1
    except OSError as exc:
        return False, f"Restoring stopped: {exc}. The copy of your current files is in backups/{safety.name}."
    if pending:
        marker = app_dir_path / _PENDING_UPDATE_FILENAME
        try:
            existing = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            existing = []
        _save_pending_update(app_dir_path, list(existing) + pending)
    note = " Restart the app to finish." if pending else " Restart the app to use it."
    return True, f"Restored {restored} file(s) from {name}.{note}"


def resolve_private_folder(base_folder: Path) -> Path:
    """Private/incognito downloads go in a dedicated hidden subfolder of
    the normal download folder rather than mixing into it, so a quick
    glance at the regular folder doesn't reveal anything. On Unix a
    leading dot already hides it from default file-manager/`ls` views;
    on Windows the dot alone does nothing, so the folder's Windows
    "hidden" attribute is also set (best-effort - failure to set the
    attribute doesn't block the download, it just leaves the folder
    visible like a normal one)."""
    folder = base_folder / PRIVATE_DOWNLOAD_DIR_NAME
    folder.mkdir(parents=True, exist_ok=True)
    if platform.system() == "Windows":
        _set_windows_hidden_attribute(folder)
    return folder


def _set_windows_hidden_attribute(path: Path) -> None:
    try:
        import ctypes
        FILE_ATTRIBUTE_HIDDEN = 0x02
        ctypes.windll.kernel32.SetFileAttributesW(str(path), FILE_ATTRIBUTE_HIDDEN)
    except Exception:  # noqa: BLE001 - best-effort only, never blocks a download
        pass


def write_netscape_cookiefile(cookies: list, path: str) -> None:
    """Writes cookies in the Netscape cookies.txt format yt-dlp's
    --cookies / cookiefile option expects. Each cookie is a plain dict
    (not a Qt type) so this is independently testable and reusable from
    anywhere - browser_login.py converts QNetworkCookie objects to this
    shape before calling in.

    Expected keys per cookie: domain, path, secure (bool), expiry (unix
    timestamp int, 0/None for a session cookie), name, value.

    SECURITY: this file contains live session credentials for whatever
    site the cookies belong to - anyone who can read it can act as the
    logged-in user. It's written with the process' default file
    permissions (typically world/group-readable on POSIX), so we lock
    it down to the owner only right after writing, best-effort: a
    permissions failure here shouldn't block the save, since the file
    still works for its intended purpose without it, just less safely.
    """
    lines = ["# Netscape HTTP Cookie File", ""]
    skipped = 0
    for c in cookies:
        domain = c.get("domain", "")
        http_only = bool(c.get("http_only"))
        path_ = c.get("path") or "/"
        secure = "TRUE" if c.get("secure") else "FALSE"
        try:
            expiry = int(c.get("expiry") or 0)
        except (TypeError, ValueError, OverflowError):  # inf/nan/junk -> session cookie
            expiry = 0
        name = c.get("name", "")
        value = c.get("value", "")

        # M17: reject any field containing a tab, newline, or carriage
        # return. The Netscape format is tab-separated with newline-
        # separated rows, so a tab or newline inside a cookie value
        # would corrupt the file for every cookie after it (and, in
        # the value case, could inject a fake cookie row). Real
        # cookies can't contain these characters per RFC 6265; anything
        # that does is malformed input, and skipping it is strictly
        # better than writing a corrupt file.
        if any("\t" in f or "\n" in f or "\r" in f
               for f in (domain, path_, name, value)):
            skipped += 1
            continue

        # M17: emit the "#HttpOnly_" prefix that yt-dlp and browsers
        # use for HttpOnly cookies, so a cookie read back from a file
        # we wrote round-trips through read_netscape_cookiefile below.
        domain_line = f"#HttpOnly_{domain}" if http_only else domain

        include_subdomains = "TRUE" if domain.startswith(".") else "FALSE"
        lines.append("\t".join([
            domain_line, include_subdomains, path_, secure,
            str(expiry), name, value,
        ]))

    if skipped:
        logging.getLogger("MediaDownloader").warning(
            f"Skipped {skipped} malformed cookie(s) while writing {path}"
        )
    # Create the file with mode 0o600 atomically, rather than opening
    # it with the process umask (typically 0o644 → world-readable) and
    # chmod-ing afterwards. The file already contains live cookie
    # data by the time the first byte is written, so any window where
    # it exists with the default permissions is a window where another
    # user on the same machine could read the session.
    #
    # os.open(O_CREAT, 0o600) is also subject to the umask on POSIX,
    # but umask can only *narrow* the mode, never widen it - so the
    # result is 0o600 or stricter, never 0o644. The chmod below stays
    # as a belt-and-braces no-op for the POSIX case and the only
    # mechanism available on Windows (where the mode argument is
    # largely ignored and ACLs are the real story).
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    except Exception:
        # If os.fdopen itself raised (rare), it never took ownership
        # of the fd; close it here so we don't leak it. If the write
        # inside the with-block raised, fdopen has already closed the
        # fd and this becomes a harmless double-close that we swallow.
        try:
            os.close(fd)
        except OSError:
            pass
        raise
    _restrict_to_owner(path)


def _restrict_to_owner(path: str) -> None:
    """Best-effort lock-down of a sensitive file (cookies, saved
    credentials) to owner-read/write only. No-op on failure - Windows'
    permission model doesn't map onto POSIX chmod bits the same way,
    and NTFS ACL surgery isn't worth the complexity for this; POSIX
    (Linux/macOS, the common case for this app) gets real protection."""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def read_netscape_cookiefile(path: str) -> list:
    """Inverse of write_netscape_cookiefile(). Originally test/tooling-only
    (yt-dlp reads the file directly, not this app), but cookie_profile_expiry_info()
    now also uses it to read back a saved profile's cookies for the
    "this profile's cookies expired on X" check in CookieProfilesDialog -
    so unlike a pure test helper, a malformed line here can no longer be
    allowed to blow up with an uncaught exception; it's just skipped
    (and logged) like any other unreadable row, the same as a truncated
    or hand-edited cookies.txt someone might have pointed a profile at."""
    cookies = []
    with open(path, "r", encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            line = line.rstrip("\n").rstrip("\r")
            if not line:
                continue

            # M17: handle the "#HttpOnly_" prefix yt-dlp and browsers
            # write for HttpOnly cookies. Treating these as comments
            # (the previous behaviour) dropped every HttpOnly cookie
            # from the parsed set - including the session cookies the
            # profile most likely exists to preserve.
            http_only = False
            if line.startswith("#HttpOnly_"):
                http_only = True
                line = line[len("#HttpOnly_"):]
            elif line.startswith("#"):
                continue

            parts = line.split("\t")
            if len(parts) != 7:
                continue
            domain, include_subdomains, path_, secure, expiry, name, value = parts
            try:
                expiry_int = int(expiry)
            except ValueError:
                logging.getLogger("MediaDownloader").warning(
                    f"Skipping malformed cookie line {line_no} in {path}: bad expiry {expiry!r}"
                )
                continue
            cookies.append({
                "domain": domain, "path": path_, "secure": secure == "TRUE",
                "expiry": expiry_int, "name": name, "value": value,
                "http_only": http_only,
            })
    return cookies


def cookie_profile_expiry_info(profile: dict) -> Optional[dict]:
    """Best-effort expiry summary for a saved cookie profile, used by
    CookieProfilesDialog to warn "this profile's cookies expired on X"
    instead of the user only finding out when downloads mysteriously
    start failing with a login-required error.

    Only "Cookies file..." profiles carry an inspectable expiry - a
    cookiesfrombrowser profile reads live from the browser's own cookie
    store at download time, so there's nothing fixed to report here.

    Returns None when there's nothing to say (browser-sourced profile,
    unreadable/missing file, or a file with no persistent cookies -
    session-only cookies are expiry=0 and are excluded, since a 0 isn't
    "expired", it's "not time-limited"). Otherwise returns:
        {"expired": bool, "earliest_expiry": int (unix ts)}
    where earliest_expiry is the soonest expiration among any of the
    profile's persistent cookies (the whole session typically breaks
    once its *first* required cookie expires, not its last).
    """
    if not profile or profile.get("source") != "Cookies file...":
        return None
    path = profile.get("file_path")
    if not path or not os.path.isfile(path):
        return None
    try:
        cookies = read_netscape_cookiefile(path)
    except (OSError, UnicodeDecodeError):
        return None

    expiries = [c["expiry"] for c in cookies if c.get("expiry")]
    if not expiries:
        return None

    import time as _time
    earliest = min(expiries)
    return {"expired": earliest <= _time.time(), "earliest_expiry": earliest}


def check_yt_dlp() -> tuple:
    """Item 54: verify yt-dlp is importable AND recent enough.

    A yt-dlp older than MIN_YTDLP_VERSION has stale extractors and
    will silently fail on newer site layouts. Catching that here
    gives the user an actionable error ("update yt-dlp") instead of
    a Failed row on every download until they figure it out."""
    from core.base import MIN_YTDLP_VERSION
    try:
        version_str = getattr(yt_dlp.version, "__version__", None) or ""
        if not version_str:
            return True, "Version unknown (older than the app expects)"
        parsed = parse_version(version_str)
        minimum = parse_version(MIN_YTDLP_VERSION)
        if parsed < minimum:
            return (
                False,
                f"Version {version_str} is older than the minimum "
                f"supported ({MIN_YTDLP_VERSION}). Run Help → "
                f"Check for yt-dlp Update, or `pip install -U yt-dlp`.",
            )
        # curl-cffi is yt-dlp's optional impersonation dependency.
        # A missing or wrong version makes yt-dlp silently fall back
        # to a non-impersonating HTTP client, which some site WAFs
        # reject with 410/403 while the CLI (which has curl-cffi at
        # the expected version) succeeds on the same URL. Surfacing
        # the version here makes that difference visible in the
        # Diagnostics bundle rather than leaving the user with a
        # mystery 410.
        cffi_version = "not installed"
        try:
            import curl_cffi  # type: ignore[import-untyped]
            cffi_version = getattr(curl_cffi, "__version__", "unknown")
        except ImportError:
            pass
        return True, f"Version {version_str} (curl-cffi: {cffi_version})"
    except Exception as e:
        return False, f"Imported, but version check failed: {clean_error_text(str(e))}"


def check_ffmpeg() -> tuple:
    """Item 54: verify FFmpeg is present AND meets the minimum major
    version. Older FFmpeg (< 5.0) is missing filters the app depends
    on for HDR tone-mapping and two-pass loudnorm."""
    from core.base import MIN_FFMPEG_MAJOR_VERSION
    bundled = find_bundled_ffmpeg()
    path = bundled or shutil.which("ffmpeg")
    if not path:
        return False, "Not found - merging video+audio, remuxing, and MP3/M4A conversion won't work"
    try:
        result = subprocess.run(
            [path, "-version"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=5,
            **_subprocess_creation_flags(),
        )
        first_line = (result.stdout or "").splitlines()[0] if result.stdout else ""
        # Typical: "ffmpeg version 6.1.1 Copyright (c) 2000-2023 ..."
        import re as _re
        match = _re.search(r"ffmpeg version (\d+)\.", first_line)
        location = "Bundled" if bundled else "System install"
        if match:
            major = int(match.group(1))
            if major < MIN_FFMPEG_MAJOR_VERSION:
                return (
                    False,
                    f"{location} FFmpeg version {major} is older than the "
                    f"minimum supported ({MIN_FFMPEG_MAJOR_VERSION}). "
                    f"Some post-processing features (HDR tone-mapping, "
                    f"two-pass loudness) may fail - upgrade FFmpeg.",
                )
        return True, f"{location} ({path})"
    except (OSError, subprocess.TimeoutExpired):
        # Version check failed but the binary runs - don't fail the
        # check on that, since FFmpeg with no -version output is still
        # FFmpeg (very unusual, but the check is best-effort).
        return True, f"{'Bundled' if bundled else 'System install'} ({path})"


def check_deno() -> tuple:
    found = find_bundled_deno()
    if found:
        return True, f"Found ({found})"
    return False, "Not installed - only affects sites that need JS execution to resolve a link"


def check_aria2c() -> tuple:
    bundled = find_bundled_aria2c()
    if bundled:
        return True, f"Bundled ({bundled})"
    system_path = shutil.which("aria2c")
    if system_path:
        return True, f"System install ({system_path})"
    return False, "Not installed - only affects the 'Use aria2c' speed option; native downloads still work"


def check_folder_writable(folder_path: str) -> tuple:
    try:
        folder = Path(folder_path)
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / f".ytdlp_gui_write_test_{os.getpid()}.tmp"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True, f"Writable ({folder})"
    except Exception as e:
        return False, f"Can't write to {folder_path}: {clean_error_text(str(e))}"


def run_dependency_checks(folder_path: str) -> list:
    yt_dlp_ok, yt_dlp_detail = check_yt_dlp()
    ffmpeg_ok, ffmpeg_detail = check_ffmpeg()
    deno_ok, deno_detail = check_deno()
    aria2c_ok, aria2c_detail = check_aria2c()
    folder_ok, folder_detail = check_folder_writable(folder_path)
    return [
        {"name": "yt-dlp", "ok": yt_dlp_ok, "detail": yt_dlp_detail, "required": True},
        {"name": "ffmpeg", "ok": ffmpeg_ok, "detail": ffmpeg_detail, "required": True},
        {"name": "Deno", "ok": deno_ok, "detail": deno_detail, "required": False},
        {"name": "aria2c", "ok": aria2c_ok, "detail": aria2c_detail, "required": False},
        {"name": "Download folder", "ok": folder_ok, "detail": folder_detail, "required": True},
    ]


def _diagnostic_result(name: str, check, required: bool = True) -> dict:
    try:
        ok, detail = check()
        return {"name": name, "ok": bool(ok), "detail": str(detail), "required": required}
    except Exception as error:
        return {"name": name, "ok": False, "detail": clean_error_text(str(error)), "required": required}


def _probe_url(url: str, opener=None, timeout: float = 6.0) -> Tuple[bool, str]:
    request = urllib.request.Request(
        url, method="GET", headers={"User-Agent": "MediaDownloader-Diagnostics/1.0", "Range": "bytes=0-0"},
    )
    try:
        # The `or urllib.request` fallback was wrong: urllib.request the
        # *module* has urlopen() but not open(); an OpenerDirector (what
        # build_proxy_opener() returns, and what urllib.request.build_opener()
        # returns) has open() but not urlopen(). The old code called
        # .urlopen() on an OpenerDirector and raised AttributeError,
        # which is what produced the "'OpenerDirector' object has no
        # attribute 'urlopen'" failure in the Diagnostics report for
        # both the Internet and Website reachability checks. Branch on
        # what the caller actually passed in, and use the correct
        # method for each.
        if opener is not None:
            response = opener.open(request, timeout=timeout)
        else:
            response = urllib.request.urlopen(request, timeout=timeout)
        with response:
            status = getattr(response, "status", 200)
            return status < 500, f"HTTP {status}; connected to {response.geturl()}"
    except urllib.error.HTTPError as error:
        error.close()
        return error.code < 500, f"HTTP {error.code}; server responded at {error.geturl()}"
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        return False, clean_error_text(str(error))

def _check_binary_version(binary: Optional[str], args: list, label: str) -> Tuple[bool, str]:
    if not binary:
        return False, f"{label} executable not found"
    try:
        result = subprocess.run(
            [binary, *args], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=8, check=False,
            **_subprocess_creation_flags(),
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, clean_error_text(str(error))
    output = (result.stdout or result.stderr).strip().splitlines()
    detail = output[0] if output else f"Exited with code {result.returncode}"
    return result.returncode == 0, detail[:300]


def run_diagnostic_checks(folder_path: str, proxy: str = "", cookie_opts: Optional[dict] = None,
                          website_url: str = "https://www.youtube.com/",
                          selected_tests: Optional[list] = None) -> list:
    cookie_opts = cookie_opts or {}
    selected = set(selected_tests) if selected_tests is not None else None
    results = []

    def add(name: str, check, required: bool = True) -> None:
        if selected is not None and name not in selected:
            results.append({"name": name, "ok": None, "detail": "Not run", "required": required, "skipped": True})
        else:
            results.append(_diagnostic_result(name, check, required))

    # Route the two HTTP-based connectivity checks through the same
    # opener the app actually uses for downloads, so a user whose only
    # route to the internet is a configured proxy doesn't see
    # "Internet: FAIL" in diagnostics while downloads work fine.
    #
    # Previously these went direct regardless of the proxy setting -
    # the "Proxy test" that follows was the *only* check that used the
    # proxy, which meant the diagnostic was really testing the direct
    # path and reporting failure for a working proxy-only setup.
    proxy_opener = build_proxy_opener(proxy)

    add("Internet test", lambda: _probe_url(
        "https://connectivitycheck.gstatic.com/generate_204",
        opener=proxy_opener,
    ))

    def dns_check():
        # DNS resolution is deliberately still done on the system
        # resolver, not through the proxy: HTTP proxies get a hostname
        # and resolve it themselves, so if this fails but the checks
        # below succeed, the fix is on the resolver side (VPN, hosts
        # file, corporate DNS), not the proxy.
        addresses = sorted({record[4][0] for record in socket.getaddrinfo("www.youtube.com", 443, type=socket.SOCK_STREAM)})
        return bool(addresses), ", ".join(addresses[:4]) or "No addresses returned"

    add("DNS test", dns_check)
    add("Website reachability test", lambda: _probe_url(website_url, opener=proxy_opener))

    if proxy:
        def proxy_check():
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
            return _probe_url("https://www.youtube.com/", opener=opener)
        add("Proxy test", proxy_check, required=False)
    else:
        add("Proxy test", lambda: (True, "Skipped: no proxy is configured"), required=False)
        results[-1]["skipped"] = True

    if cookie_opts:
        def cookie_check():
            from yt_dlp.cookies import load_cookies
            with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True}) as ydl:
                jar = load_cookies(cookie_opts.get("cookiefile"), cookie_opts.get("cookiesfrombrowser"), ydl)
                return True, f"Loaded {len(jar)} cookie(s) without making a site request"
        add("Cookie test", cookie_check, required=False)
    else:
        add("Cookie test", lambda: (True, "Skipped: no cookie source is configured"), required=False)
        results[-1]["skipped"] = True

    add("yt-dlp test", check_yt_dlp)
    add("FFmpeg test", lambda: _check_binary_version(
        find_bundled_ffmpeg() or shutil.which("ffmpeg"), ["-version"], "FFmpeg",
    ))
    # FFprobe lives in the same bundle as ffmpeg but is resolved
    # independently (it can be present without ffmpeg, or vice versa) -
    # see find_bundled_ffprobe()'s note.
    ffprobe = find_bundled_ffprobe() or shutil.which("ffprobe")
    add("FFprobe test", lambda: _check_binary_version(ffprobe, ["-version"], "FFprobe"))
    add("aria2c test", lambda: _check_binary_version(find_aria2c(), ["--version"], "aria2c"), required=False)
    deno_binary = find_bundled_deno()
    add("Deno test", lambda: _check_binary_version(deno_binary, ["--version"], "Deno"), required=False)
    add("Download folder", lambda: check_folder_writable(folder_path))

    def database_check():
        from core.base import check_database
        report = check_database()
        return report["ok"], report["detail"] + ("" if report["ok"] else " - run `python main.py --db-rebuild` to repair")
    add("Database integrity", database_check)
    return results


def build_aria2c_ydl_options(enabled: bool, connections: int) -> dict:
    """Returns the yt-dlp options dict that routes downloads through
    aria2c, or {} if the feature is off or no aria2c binary can be found
    (bundled or on PATH) - callers should treat an empty dict as "fell
    back to the native downloader" rather than an error.

    Only http/https protocols are routed to aria2c. DASH/HLS fragments
    are deliberately left on yt-dlp's native downloader: aria2c doesn't
    handle fragmented/segmented streams well, and those already get
    parallelized via concurrent_fragment_downloads. aria2c's value-add
    is specifically splitting a single progressive file into multiple
    ranged connections, which the native downloader (aside from
    http_chunk_size's sequential chunking) doesn't do.
    """
    if not enabled:
        return {}
    exe = find_aria2c()
    if not exe:
        return {}

    try:
        connections = max(1, min(int(connections), 16))
    except (ValueError, TypeError, OverflowError):
        connections = 16

    return {
        "external_downloader": {"http": exe, "https": exe},
        "external_downloader_args": {
            "aria2c": [
                f"--max-connection-per-server={connections}",
                f"--split={connections}",
                "--min-split-size=1M",
                "--max-tries=5",
                "--retry-wait=2",
                # With stdout captured for queue progress, aria2c no longer
                # redraws its TTY status line; periodic summaries keep its
                # byte/speed/ETA information available to the adapter.
                "--summary-interval=1",
                "--console-log-level=warn",
            ]
        },
    }


_ENTRY_URL_TEMPLATES = {
    "youtube": "https://www.youtube.com/watch?v={id}",
    "vimeo": "https://vimeo.com/{id}",
    "soundcloud": "https://soundcloud.com/{id}",
    "dailymotion": "https://www.dailymotion.com/video/{id}",
    "twitch": "https://www.twitch.tv/videos/{id}",
}


def resolve_entry_url(entry: dict) -> Optional[str]:
    for key in ("webpage_url", "url", "original_url"):
        val = entry.get(key)
        if val and str(val).startswith(("http://", "https://")):
            return val

    vid = entry.get("id")
    if not vid:
        return None

    extractor = (entry.get("ie_key") or entry.get("extractor") or "").lower()
    for name, template in _ENTRY_URL_TEMPLATES.items():
        if name in extractor:
            return template.format(id=vid)

    return None


def resolve_outtmpl_for_entry(template: str, index: int) -> str:
    def _sub(match):
        width = match.group(1)
        width = min(int(width), 30) if width else 1
        return f"{index:0{width}d}"
    return re.sub(r"%\(playlist_index\)0?(\d*)d", _sub, template)


def format_upload_date(raw) -> str:
    if not raw or len(str(raw)) != 8:
        return "Unknown"
    raw = str(raw)
    return f"{raw[0:4]}-{raw[4:6]}-{raw[6:8]}"


def format_duration(seconds) -> str:
    if not seconds:
        return "Unknown"
    try:
        seconds = int(seconds)
    except (ValueError, TypeError, OverflowError):  # nan / inf / junk
        return "Unknown"
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def format_count(n) -> str:
    if n is None:
        return "Unknown"
    try:
        return f"{int(n):,}"
    except (ValueError, TypeError, OverflowError):
        return str(n)


_locale_lock = threading.Lock()
_locale_ready = False


def _ensure_user_locale() -> None:
    """Bind the C runtime's locale to the user's environment once.
    Caller must hold _locale_lock."""
    global _locale_ready
    if _locale_ready:
        return
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass
    _locale_ready = True


def _locale_number(value: int) -> str:
    with _locale_lock:
        _ensure_user_locale()
        try:
            return locale.format_string("%d", value, grouping=True)
        except (TypeError, ValueError, locale.Error):
            return f"{value:,}"


def _locale_short_date(dt) -> str:
    with _locale_lock:
        _ensure_user_locale()
        try:
            fmt = locale.nl_langinfo(locale.D_L_FMT)
            return dt.strftime(fmt)
        except (AttributeError, ValueError, locale.Error):
            return dt.strftime("%Y-%m-%d")

def format_count_localized(n) -> str:
    """Locale-aware integer formatting.

    "1,234" in en_US, "1.234" in de_DE, "١٬٢٣٤" in ar_SA. Falls back
    to format_count's English output when QLocale is unavailable, so
    call sites that need locale-awareness can use this unconditionally
    without an is-Qt-present branch."""
    if n is None:
        return "Unknown"
    try:
        value = int(n)
    except (ValueError, TypeError, OverflowError):
        return str(n)
    return _locale_number(value)

def format_date_localized(raw) -> str:
    """Locale-aware display of a stored date string.

    Accepts the formats the app itself writes:
        "%Y-%m-%d %H:%M"   (history entry "date")
        "%Y-%m-%d %H:%M:%S"
        "%Y-%m-%d"
    Anything else (empty, unrecognised) returns the input unchanged
    so a hand-edited file doesn't crash the display layer."""
    if not raw:
        return "Unknown"
    text = str(raw).strip()
    if not text:
        return "Unknown"
    from datetime import datetime
    dt = None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(text, fmt)
            break
        except ValueError:
            continue
    if dt is None:
        return text
    return _locale_short_date(dt)

def format_speed(bytes_per_sec) -> str:
    if not bytes_per_sec:
        return "-"
    val = float(bytes_per_sec)
    for unit in ("B/s", "KB/s", "MB/s", "GB/s"):
        if val < 1024:
            return f"{val:.1f} {unit}"
        val /= 1024
    return f"{val:.1f} TB/s"


# Multiplier per suffix for parse_speed. Binary units (1024-based) to
# match format_speed above and SPEED_LIMIT_MAP in constants - using
# decimal units here would make a "1M" custom limit 976 KB/s instead
# of 1 MB/s and disagree with every other size in the app.
_SPEED_UNIT_MULTIPLIERS = {
    "": 1024,          # bare number = KB/s (matches the old field's behaviour)
    "B": 1,
    "K": 1024, "KB": 1024, "KIB": 1024,
    "M": 1024 ** 2, "MB": 1024 ** 2, "MIB": 1024 ** 2,
    "G": 1024 ** 3, "GB": 1024 ** 3, "GIB": 1024 ** 3,
    "T": 1024 ** 4, "TB": 1024 ** 4, "TIB": 1024 ** 4,
}
# Number, optional unit letters, optional "/s" or "/sec". The slash
# suffix is accepted so a user who pastes "1.5 M/s" (with a space, or
# copying from a speedtest result) isn't silently rejected.
_SPEED_RE = re.compile(
    r"^\s*(\d+(?:[.,]\d+)?)\s*([a-zA-Z]*)\s*(?:/\s*s(?:ec)?)?\s*$"
)


def parse_speed(text: str) -> Optional[int]:
    """Parse a user-entered speed-limit string into bytes/sec.

    Accepts:
      "500"      -> 512000    (bare number = KB/s, matching the field's
                               documented default unit)
      "500K"     -> 512000
      "500KB"    -> 512000
      "1.5M"     -> 1572864   (the reported bug: this used to be
                               rejected as unparseable)
      "1,5M"     -> 1572864   (comma as decimal separator)
      "2G"       -> 2147483648
      "512B"     -> 512       (explicit bytes, for very small caps)
      "1.5 M/s"  -> 1572864   (whitespace and trailing "/s" tolerated)
      ""         -> None      (empty = no custom value)
      "banana"   -> None

    Returns None for empty input, unparseable text, zero, or a negative
    value. Callers uniformly treat None as "no rate limit", which means
    an invalid custom value degrades to unlimited rather than crashing
    the download - the widget shows a red border to make the problem
    visible (queue_widget._on_custom_speed_changed).

    Binary (1024-based) multipliers, not decimal: a "1M" limit must
    mean the same thing here as it does in format_speed and in
    SPEED_LIMIT_MAP's "1 MB/s" entry, or a user comparing the two
    would see numbers that don't quite line up."""
    if not isinstance(text, str):
        return None
    match = _SPEED_RE.match(text)
    if match is None:
        return None
    number_text = match.group(1).replace(",", ".")
    try:
        number = float(number_text)
    except ValueError:
        return None
    if number <= 0 or not math.isfinite(number):
        return None
    unit = match.group(2).upper()
    # Bare number has no unit; "" is in the map as the KB/s default.
    multiplier = _SPEED_UNIT_MULTIPLIERS.get(unit)
    if multiplier is None:
        return None
    return int(number * multiplier)


def format_eta(seconds) -> str:
    if seconds is None:
        return "-"
    try:
        seconds = max(0, int(seconds))
    except (ValueError, TypeError, OverflowError):
        return "-"
    m, s = divmod(seconds, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def format_size(size) -> str:
    if not size:
        return "Unknown"
    try:
        size = float(size)
    except (TypeError, ValueError, OverflowError):
        return "Unknown"
    if not math.isfinite(size) or size < 0:
        return "Unknown"
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def format_bytes_progress(downloaded, total) -> str:
    """'384.0 MB / 465.0 MB' for an in-flight download; just the
    downloaded amount when the total isn't known (live/unsized streams);
    empty string before any bytes have arrived."""
    if not downloaded:
        return ""
    if total:
        return f"{format_size(downloaded)} / {format_size(total)}"
    return format_size(downloaded)


def parse_language_list(text: str) -> list:
    """'en, es;fr' -> ['en', 'es', 'fr']. Splits on commas, semicolons
    and whitespace, drops blanks and repeats (keeping first-seen order).
    yt-dlp's own patterns ('en.*', '-live_chat') pass through untouched
    since they contain none of those separators."""
    seen = []
    for part in re.split(r"[,;\s]+", text or ""):
        if part and part not in seen:
            seen.append(part)
    return seen


def format_language_list(codes) -> str:
    return ",".join(codes)

def parse_custom_headers(text: str) -> dict:
    """Parse a user-entered "Header: value" list into a dict.

    One header per line; blank lines and lines without a colon are
    silently ignored (this is a settings field, not a config file -
    making a user dismiss a modal dialog for a typo'd header line
    would be hostile). Duplicate header names: last one wins, which
    matches how HTTP request builders typically merge.

    Example:

        User-Agent: MyCustomUA
        Accept-Language: en-US,en;q=0.9
        Referer: https://example.test/

    Returns {} for empty input. Never raises.
    """
    headers: dict = {}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        name, _, value = line.partition(":")
        name = name.strip()
        value = value.strip()
        if name and value:
            headers[name] = value
    return headers

def source_audio_family(fmt: Optional[dict]) -> Optional[str]:
    """Codec family ('aac', 'opus', 'vorbis', 'flac', 'mp3', 'wav') of a
    yt-dlp audio format dict, or None if it can't be told. Prefers the
    reported acodec; falls back to the container extension, except for
    .webm, which could hold Opus or Vorbis and so stays unknown."""
    if not fmt:
        return None
    acodec = (fmt.get("acodec") or "").lower()
    ext = (fmt.get("ext") or "").lower()
    if acodec.startswith("mp4a") or acodec == "aac":
        return "aac"
    if acodec.startswith("opus"):
        return "opus"
    if acodec.startswith("vorbis"):
        return "vorbis"
    if acodec == "flac":
        return "flac"
    if acodec.startswith("mp3"):
        return "mp3"
    if acodec.startswith("pcm") or ext == "wav":
        return "wav"
    return {
        "m4a": "aac", "aac": "aac", "opus": "opus", "ogg": "vorbis",
        "flac": "flac", "mp3": "mp3", "wav": "wav",
    }.get(ext)


def build_audio_postprocessor(output_format: str, bitrate_label: str,
                               source_fmt: Optional[dict] = None) -> Optional[dict]:
    """The FFmpegExtractAudio postprocessor for an audio-only download,
    or None when nothing should be converted ("Auto" keeps the source
    audio exactly as downloaded).

    A bitrate is only passed for lossy targets, only when one was
    actually chosen (not "Auto"), and only when the source is a
    *different* codec family - if the source is already in the target
    family (say Opus source -> Opus target) yt-dlp can copy the stream,
    and forcing a bitrate would just re-encode lossy audio for a worse
    result at no benefit."""
    codec = AUDIO_FORMAT_CODEC.get(output_format)
    if codec is None:
        return None
    pp = {"key": "FFmpegExtractAudio", "preferredcodec": codec}
    if output_format in AUDIO_FORMATS_WITH_BITRATE:
        digits = re.match(r"\s*(\d+)", bitrate_label or "")
        same_family = source_audio_family(source_fmt) == AUDIO_FORMAT_FAMILY[output_format]
        if digits and not same_family:
            pp["preferredquality"] = digits.group(1)
    return pp


_CLIP_PLAIN_NUMBER_RE = re.compile(r"^\d+(?:\.\d+)?$")


def parse_clip_time(text: str) -> Optional[float]:
    """Parse 'hh:mm:ss', 'mm:ss', or plain seconds into seconds.

    Returns None for empty or invalid input.

    M14: the previous implementation accepted several malformed inputs
    it should have rejected:
      * "1e3" was accepted as 1000.0 - Python's float() reads
        scientific notation, which is not a time format.
      * "1:60:00" was accepted as 7200.0 - the minute field was only
        checked for non-negativity, not for the 0-59 range.
      * Any number of colon-separated parts was accepted, so
        "1:2:3:4:5" produced a nonsense result.

    The parser is now strict:
      * no colon: non-negative plain seconds
      * one colon: mm:ss (seconds < 60)
      * two colons: hh:mm:ss (minutes < 60, seconds < 60)
      * anything else: None
    """
    text = (text or "").strip()
    if not text:
        return None

    if ":" not in text:
        if not _CLIP_PLAIN_NUMBER_RE.match(text):
            return None
        try:
            value = float(text)
        except ValueError:
            return None
        return value if 0 <= value < float("inf") else None

    parts = text.split(":")
    if len(parts) not in (2, 3):
        return None

    stripped_parts = [p.strip() for p in parts]
    if any(not _CLIP_PLAIN_NUMBER_RE.match(p) for p in stripped_parts):
        return None
    try:
        numbers = [float(p) for p in stripped_parts]
    except ValueError:
        return None

    if not all(math.isfinite(n) for n in numbers):
        return None
    if len(parts) == 3:
        hours, minutes, seconds = numbers
        if minutes >= 60 or seconds >= 60:
            return None
        return hours * 3600 + minutes * 60 + seconds

    # mm:ss - allow minutes > 59 as a practical convenience, but
    # seconds must be < 60.
    minutes, seconds = numbers
    if seconds >= 60:
        return None
    return minutes * 60 + seconds


def validate_clip(start_text: str, end_text: str) -> Tuple[bool, str]:
    """Validate a clip range entered in the options panel.

    Returns (ok, error_message). Checks:
      * each non-blank side parses cleanly via parse_clip_time
      * the resulting range is non-empty (end > start)
      * the start side, if blank, defaults to 0.0 (start of video)
      * the end side, if blank, means "to end of video"

    Used by main.py before enqueue (to refuse the batch with a clear
    dialog instead of silently downloading the whole video) and by
    persistence.validate_settings (to fall back to defaults rather
    than store a value the parser will reject on next load)."""
    start_text = (start_text or "").strip()
    end_text = (end_text or "").strip()

    start = 0.0
    if start_text:
        start = parse_clip_time(start_text)
        if start is None:
            return False, f"Invalid start time: {start_text!r}"

    if end_text:
        end = parse_clip_time(end_text)
        if end is None:
            return False, f"Invalid end time: {end_text!r}"
        if end <= start:
            return False, f"End time ({end}s) must be after start time ({start}s)"

    return True, ""


def check_link_status(url, cookie_opts=None):
    try:
        selected_video_ids = parse_qs(urlparse(url).query).get("v", [])
        selected_video_id = selected_video_ids[0] if selected_video_ids else None
        base_opts = {
            "quiet": True, "no_warnings": True, "logger": QuietLogger(),
            **resolve_optional_ydl_extras(),
            **(cookie_opts or {}),
        }
        with yt_dlp.YoutubeDL({**base_opts, "extract_flat": True}) as ydl:
            flat_info = ydl.extract_info(url, download=False)
            if (
                flat_info.get("_type") == "url"
                and flat_info.get("url")
                and flat_info["url"] != url
            ):
                flat_info = ydl.extract_info(flat_info["url"], download=False) or flat_info

        if not isinstance(flat_info, dict):
            return {"valid": False, "error": "No information could be extracted for this link."}
        is_playlist = flat_info.get("_type") == "playlist" or "entries" in flat_info
        selected_video_entry = None

        if is_playlist:
            flat_entries = list(flat_info.get("entries") or [])
            if selected_video_id:
                selected_video_entry = next(
                    (entry for entry in flat_entries if str(entry.get("id")) == selected_video_id),
                    None,
                )
            playlist_count = len(flat_entries)
            playlist_id = flat_info.get("id")
            durations = [
                e.get("duration") for e in flat_entries
                if isinstance(e.get("duration"), (int, float)) and not isinstance(e.get("duration"), bool)
                and math.isfinite(e.get("duration")) and e.get("duration") > 0
            ]
            total_duration = (
                sum(durations) if durations and len(durations) == len(flat_entries) else None
            )
            first_titles = [e.get("title") or "Untitled" for e in flat_entries[:5]]

            sample = {}
            sample_entry = selected_video_entry or (flat_entries[0] if flat_entries else None)
            if sample_entry:
                first_url = resolve_entry_url(sample_entry)
                if first_url:
                    try:
                        with yt_dlp.YoutubeDL(base_opts) as ydl2:
                            sample = ydl2.extract_info(first_url, download=False) or {}
                    except Exception:
                        sample = {}
            display_info = flat_info
            formats = sample.get("formats", [])
            entries = flat_entries
        else:
            playlist_count = None
            playlist_id = None
            total_duration = None
            first_titles = []
            sample = flat_info
            display_info = flat_info
            formats = flat_info.get("formats", [])
            entries = None

        website = display_info.get("extractor_key") or display_info.get("extractor")
        if not website:
            website = urlparse(url).netloc or "Unknown"

        resolutions = set()
        audio_formats = []
        for fmt in formats:
            height = fmt.get("height")
            if height is not None and fmt.get("vcodec") != "none":
                resolutions.add(height)
            if fmt.get("vcodec") == "none" and fmt.get("acodec") != "none":
                audio_formats.append(fmt)
        audio_formats = dedupe_audio_formats(audio_formats)

        # .get(key, {}) only supplies {} when the key is *missing*; several
        # extractors explicitly set the key to None (e.g. yt-dlp's generic
        # extractor, and some site-specific ones when a video has neither
        # manual nor auto captions). `None.keys()` raised AttributeError and
        # the whole link was reported invalid — exactly the M21 symptom.
        # `(x or {})` collapses both "missing" and "explicitly None" to an
        # empty dict.
        manual_subs = set((sample.get("subtitles") or {}).keys())
        auto_subs = set((sample.get("automatic_captions") or {}).keys())
        subtitle_langs = sorted(manual_subs | auto_subs)

        return {
            "valid": True,
            "is_playlist": is_playlist,
            "url_type": detect_url_type(url, sample or flat_info),
            "playlist_count": playlist_count,
            "playlist_id": playlist_id,
            "selected_video_id": selected_video_id,
            "selected_video_entry": selected_video_entry,
            "total_duration": total_duration,
            "first_titles": first_titles,
            "entries": entries,
            "website": website,
            "video_id": sample.get("id"),
            "like_count": sample.get("like_count"),
            "upload_date": sample.get("upload_date"),
            "resolutions": sorted(resolutions, reverse=True),
            "formats": formats,
            "audio_formats": audio_formats,
            "subtitle_langs": subtitle_langs,
            "info": display_info,
        }

    except yt_dlp.utils.DownloadError as e:
        return {"valid": False, "error": clean_error_text(str(e))}
    except Exception as e:
        return {"valid": False, "error": f"Unexpected error: {clean_error_text(str(e))}"}


def audio_label(fmt: dict) -> str:
    bitrate = fmt.get("abr")
    bitrate_text = f"{bitrate:.0f} kbps" if bitrate else "Unknown bitrate"
    return f"{bitrate_text} ({fmt.get('ext', 'unknown')})"


_VCODEC_LABELS = (
    (("avc1", "h264"), "H.264"),
    (("vp9", "vp09"), "VP9"),
    (("vp8", "vp08"), "VP8"),
    (("av01", "av1"), "AV1"),
    (("hev1", "hvc1", "h265", "hevc"), "HEVC"),
)


def simplify_vcodec(vcodec: str) -> Optional[str]:
    if not vcodec or vcodec == "none":
        return None
    v = vcodec.lower()
    for prefixes, label in _VCODEC_LABELS:
        if v.startswith(prefixes):
            return label
    return vcodec.split(".")[0].upper()


def format_bitrate(kbps) -> Optional[str]:
    if not kbps:
        return None
    kbps = float(kbps)
    if kbps >= 1000:
        return f"{kbps / 1000:.1f} Mbps"
    return f"{kbps:.0f} kbps"


def is_hdr_format(fmt: dict) -> bool:
    dynamic_range = (fmt.get("dynamic_range") or "").upper()
    if dynamic_range and dynamic_range != "SDR":
        return True
    return "HDR" in (fmt.get("format_note") or "").upper()


def build_video_format_label(fmt: dict) -> str:
    parts = []
    height = fmt.get("height")
    parts.append(f"{height}p" if height else (fmt.get("format_note") or "Unknown"))

    fps = fmt.get("fps")
    if fps:
        parts.append(f"{int(fps)} FPS")

    codec = simplify_vcodec(fmt.get("vcodec"))
    if codec:
        parts.append(f"{codec} HDR" if is_hdr_format(fmt) else codec)

    bitrate = format_bitrate(fmt.get("tbr") or fmt.get("vbr"))
    if bitrate:
        parts.append(bitrate)

    return " \u2022 ".join(parts)


def build_video_format_map(formats: list) -> "OrderedDict":
    video_formats = [
        f for f in formats
        if f.get("vcodec") and f.get("vcodec") != "none" and f.get("height")
    ]
    video_formats.sort(
        key=lambda f: (f.get("height") or 0, f.get("tbr") or f.get("vbr") or 0, f.get("fps") or 0),
        reverse=True,
    )

    base_labels = [build_video_format_label(f) for f in video_formats]
    counts = {}
    for label in base_labels:
        counts[label] = counts.get(label, 0) + 1

    mapping = OrderedDict()
    for fmt, label in zip(video_formats, base_labels):
        fmt_id = fmt.get("format_id", "")
        display = f"{label} [{fmt_id}]" if counts[label] > 1 else label
        mapping[display] = {
            "format_id": fmt_id,
            "needs_audio": fmt.get("acodec") in (None, "none"),
            "filesize": fmt.get("filesize") or fmt.get("filesize_approx"),
            "height": fmt.get("height"),
        }
    return mapping


def build_audio_format_map(audio_formats: list) -> "OrderedDict":
    base_labels = [audio_label(fmt) for fmt in audio_formats]
    counts = {}
    for label in base_labels:
        counts[label] = counts.get(label, 0) + 1

    mapping = OrderedDict()
    for fmt, label in zip(audio_formats, base_labels):
        fmt_id = fmt.get("format_id", "")
        display = f"{label} [{fmt_id}]" if counts[label] > 1 else label
        mapping[display] = fmt_id
    return mapping


def dedupe_audio_formats(audio_formats: list) -> list:
    """YouTube (and some other sites) list the same audio track multiple
    times across HLS/DASH/progressive manifests, often with abr missing
    on the HLS copies. Keep one representative format per (ext, rounded
    bitrate) group - preferring the copy that actually has a known
    bitrate and/or filesize - so the quality dropdown and info panel
    don't show 20+ near-identical "Unknown bitrate" entries."""
    best_by_key: "OrderedDict[tuple, dict]" = OrderedDict()
    for fmt in audio_formats:
        abr = fmt.get("abr")
        ext = fmt.get("ext", "unknown")
        key = (ext, round(abr / 5) * 5 if abr else None)
        existing = best_by_key.get(key)
        if existing is None:
            best_by_key[key] = fmt
            continue
        existing_score = (existing.get("abr") is not None, bool(existing.get("filesize") or existing.get("filesize_approx")))
        candidate_score = (fmt.get("abr") is not None, bool(fmt.get("filesize") or fmt.get("filesize_approx")))
        if candidate_score > existing_score:
            best_by_key[key] = fmt

    deduped = list(best_by_key.values())
    known_exts = {f.get("ext") for f in deduped if f.get("abr") is not None}
    deduped = [
        f for f in deduped
        if f.get("abr") is not None or f.get("ext") not in known_exts
    ]
    deduped.sort(key=lambda f: f.get("abr") or 0, reverse=True)
    return deduped


def video_format_selector(quality_value: str, fps: Optional[int] = None,
                           vcodec_label: Optional[str] = None,
                           acodec_label: Optional[str] = None,
                           max_vbr: Optional[int] = None,
                           max_size_bytes: Optional[int] = None) -> str:
    """Builds a yt-dlp format-selector string for Simple-mode video
    downloads. fps/vcodec_label/acodec_label are the friendly filter
    dropdowns next to the Resolution combo (video_tab.py) - each is
    "Any"/None unless the person actually narrowed it down, and each
    just appends one more yt-dlp filter clause rather than requiring an
    exact enumerated format_id the way Advanced mode or the Format
    Explorer do. That makes this robust across sites/formats it's never
    seen (unlike picking a specific format_id, a filter clause that
    matches nothing just falls through to yt-dlp's own "best" fallback),
    at the cost of not guaranteeing an exact match exists.

    Note the "<=?" (rather than "<=") on the fps and vbr clauses.
    yt-dlp treats a bare comparison against a field the format doesn't
    report as a *failure* of that filter, so on sites whose video
    streams don't publish fps and/or vbr, filtering on either silently
    excluded every matching format and ended in "Requested format is
    not available" - despite there being perfectly good streams below
    the cap. The trailing "?" flips that so a missing field passes the
    filter: it means "≤ N, or unknown", which is what a user typing a
    cap actually intends (they want to avoid *known*-too-fast/too-big
    formats, not to require the metadata to exist).

    The height clause is deliberately left as a bare "<=" because real
    video formats always report a height, and both sides of the "/"
    already scope it to a stream type (video / combined) where that
    field is guaranteed present. Same for the "vcodec^=" / "acodec^="
    prefixes, which the surrounding bestvideo / bestaudio selectors
    guarantee are always present.
    max_size_bytes, when set, adds a filesize_approx<=?N clause to both
    the video side and the combined fallback. Same reasoning as fps/vbr:
    a stream whose size is unknown passes the filter, because refusing
    to download anything is worse than a download that might exceed the
    cap. When that "unknown size" case fires, the caller should warn the
    user - see utils.pick_format_under_size.
    """
    height = None
    if quality_value and quality_value != "Best":
        try:
            height = int(str(quality_value).rstrip("p"))
        except ValueError:
            height = None

    video_clauses = []
    audio_clauses = []
    if height is not None:
        video_clauses.append(f"height<={height}")
        audio_clauses.append(f"height<={height}")
    if fps:
        # <=? : "at most N, or unknown" - see docstring.
        video_clauses.append(f"fps<=?{int(fps)}")
    if max_vbr:
        # <=? : "at most N, or unknown" - see docstring.
        video_clauses.append(f"vbr<=?{int(max_vbr)}")
        audio_clauses.append(f"vbr<=?{int(max_vbr)}")
    if max_size_bytes:
        # Same "at most N, or unknown" rule as fps/vbr. A known size
        # over the cap is excluded; an unknown size passes through
        # because refusing to download anything is worse than
        # downloading a stream that might exceed the cap. The caller
        # (pick_format_under_size / main._on_tab_check_complete)
        # warns the user when the cap couldn't be enforced.
        size_clause = f"filesize_approx<=?{int(max_size_bytes)}"
        video_clauses.append(size_clause)
        audio_clauses.append(size_clause)
    vcodec_prefix = VCODEC_SELECTOR_PREFIX.get(vcodec_label or "")
    if vcodec_prefix:
        video_clauses.append(f"vcodec^={vcodec_prefix}")
    # acodec_prefix is only applied to the "bestaudio" side of the split
    # below, not the combined-format fallback - a combined format's
    # audio codec isn't filterable the same way without risking zero
    # matches for a video whose "best" fallback never gets used anyway.
    acodec_prefix = ACODEC_SELECTOR_PREFIX.get(acodec_label or "")
    video_part = "bestvideo" + ("[" + "][".join(video_clauses) + "]" if video_clauses else "")
    audio_part = "bestaudio" + (f"[acodec^={acodec_prefix}]" if acodec_prefix else "")
    fallback_part = "best" + ("[" + "][".join(audio_clauses) + "]" if audio_clauses else "")
    return f"{video_part}+{audio_part}/{fallback_part}"

def pick_format_under_size(formats: list,
                            max_size_bytes: Optional[int]) -> dict:
    """Pick the highest-quality video format whose *estimated total*
    size (video + best available audio, or a combined stream's own size)
    fits under max_size_bytes.

    Returns a dict with:

        format_id        chosen format id, or None when nothing fits
        needs_audio      True when the caller must add "+bestaudio"
        estimated_size   bytes, or 0 when unknown
        cap_enforced     True when every contributing size was known
        warning          "" on success, else a short user-facing string

    Policy notes:

      * Best-to-worst by height, then fps, then tbr. A 4K stream that
        doesn't fit falls to 1440p, then 1080p, and so on.

      * A candidate whose size is *unknown* is treated as fitting (with
        cap_enforced=False and a warning), because yt-dlp's own size
        estimates are sometimes missing and refusing to download anything
        is worse than downloading a stream that *might* exceed the cap.

      * Returns format_id=None (with a warning) when no candidate fits.
        The caller is expected to surface the warning to the user rather
        than silently downloading something over the cap.
    """
    if not max_size_bytes:
        return {
            "format_id": None, "needs_audio": False,
            "estimated_size": 0, "cap_enforced": True, "warning": "",
        }

    video_formats = [
        f for f in formats
        if f.get("vcodec") not in (None, "none") and f.get("height")
    ]
    if not video_formats:
        return {
            "format_id": None, "needs_audio": False,
            "estimated_size": 0, "cap_enforced": False,
            "warning": "No video formats available to cap.",
        }

    video_formats.sort(key=lambda f: (
        -(f.get("height") or 0),
        -(f.get("fps") or 0),
        -(f.get("tbr") or f.get("vbr") or 0),
    ))

    audio_formats = [
        f for f in formats
        if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none")
    ]
    best_audio_size = max(
        (f.get("filesize") or f.get("filesize_approx") or 0
         for f in audio_formats),
        default=0,
    )

    for fmt in video_formats:
        has_audio = fmt.get("acodec") not in (None, "none")
        v_size = fmt.get("filesize") or fmt.get("filesize_approx") or 0

        if v_size == 0:
            # Unknown size: include, but flag that the cap isn't enforced.
            return {
                "format_id": fmt["format_id"],
                "needs_audio": not has_audio,
                "estimated_size": 0, "cap_enforced": False,
                "warning": (
                    "Some formats have no size information; the size "
                    "cap may not be enforced."
                ),
            }

        if has_audio:
            total = v_size
            cap_enforced = True
        else:
            total = v_size + best_audio_size
            cap_enforced = best_audio_size > 0

        if total <= max_size_bytes:
            return {
                "format_id": fmt["format_id"],
                "needs_audio": not has_audio,
                "estimated_size": total,
                "cap_enforced": cap_enforced,
                "warning": "" if cap_enforced else (
                    "The selected format's size is an estimate; the "
                    "actual download may exceed the cap."
                ),
            }

    return {
        "format_id": None, "needs_audio": False,
        "estimated_size": 0, "cap_enforced": False,
        "warning": (
            "No format fits under the requested size cap; the download "
            "may exceed it."
        ),
    }

def available_video_bitrate_values(formats: list) -> list:
    """Distinct video bitrates in kb/s, ordered from highest to lowest."""
    values = {
        int(round(float(fmt.get("vbr") or fmt.get("tbr"))))
        for fmt in formats
        if fmt.get("vcodec") not in (None, "none") and (fmt.get("vbr") or fmt.get("tbr"))
    }
    return sorted((value for value in values if value > 0), reverse=True)


def available_fps_values(formats: list) -> list:
    """Distinct FPS values actually present among a video's formats,
    sorted descending - used to populate the friendly FPS filter combo
    with only options that exist for *this* video, not a fixed generic
    list that would mostly be dead ends."""
    values = {int(f["fps"]) for f in formats if f.get("vcodec") not in (None, "none") and f.get("fps")}
    return sorted(values, reverse=True)


def available_vcodec_labels(formats: list) -> list:
    """Distinct simplified video-codec labels present, in a fixed
    sensible order (VCODEC_LABELS) rather than whatever order the
    formats happened to list them in."""
    from core.base import VCODEC_LABELS
    present = {simplify_vcodec(f.get("vcodec")) for f in formats if f.get("vcodec") not in (None, "none")}
    return [label for label in VCODEC_LABELS if label in present]


def available_acodec_labels(formats: list) -> list:
    """Distinct simplified audio-codec labels present among a video's
    audio-bearing formats (video+audio combined, or audio-only)."""
    from core.base import ACODEC_LABELS
    present = set()
    for f in formats:
        family = source_audio_family(f)
        if family == "aac":
            present.add("AAC")
        elif family == "opus":
            present.add("Opus")
        elif family == "vorbis":
            present.add("Vorbis")
        elif family == "mp3":
            present.add("MP3")
    return [label for label in ACODEC_LABELS if label in present]

def build_technical_format_rows(formats: list) -> list:
    """One row per yt-dlp format for the LinkInfoDialog's Formats tab.

    Different from build_format_explorer_rows: that function is for
    *picking* a format in the Explorer, so it collapses video and audio
    codec into a single column. This one keeps them separate so a user
    browsing "what do I actually get with this stream?" can see at a
    glance that, say, format 137 is 1080p/30/avc1/with no audio, while
    format 18 is 360p/30/avc1+aac combined.

    Audio formats still get their own row here (as "Audio only"), which
    is intentional: the audio tab shows the standalone streams in more
    detail, but including them in the formats table too keeps the whole
    picture in one place."""
    rows = []
    for f in formats:
        vcodec = f.get("vcodec")
        acodec = f.get("acodec")
        has_video = vcodec not in (None, "none")
        has_audio = acodec not in (None, "none")
        if not has_video and not has_audio:
            continue  # storyboard / metadata-only entries

        row_type = (
            "video_audio" if (has_video and has_audio)
            else ("video" if has_video else "audio")
        )
        height = f.get("height")
        tbr = f.get("tbr") or f.get("vbr") or f.get("abr")
        filesize = f.get("filesize") or f.get("filesize_approx")

        rows.append({
            "format_id": f.get("format_id", ""),
            "type": row_type,
            "resolution": f"{height}p" if height else "—",
            "height": height or 0,
            "fps": int(f["fps"]) if f.get("fps") else None,
            "fps_label": str(int(f["fps"])) if f.get("fps") else "—",
            "vcodec": simplify_vcodec(vcodec) if has_video else "—",
            "vcodec_raw": vcodec or "—",
            "acodec": (
                {"aac": "AAC", "opus": "Opus", "vorbis": "Vorbis",
                 "mp3": "MP3", "flac": "FLAC", "wav": "WAV"}
                .get(source_audio_family(f)) or "—"
            ) if has_audio else "—",
            "acodec_raw": acodec or "—",
            "bitrate": int(tbr) if tbr else 0,
            "bitrate_label": format_bitrate(tbr) or "—",
            "size": format_size(filesize) if filesize else "—",
            "filesize": filesize or 0,
            "container": (f.get("ext") or "").upper() or "—",
            "hdr": is_hdr_format(f) if has_video else False,
            "dynamic_range": (f.get("dynamic_range") or "").upper() or "",
        })

    rows.sort(key=lambda r: (
        {"video_audio": 0, "video": 1, "audio": 2}[r["type"]],
        -(r["height"] or 0),
        -(r["fps"] or 0),
        -(r["bitrate"] or 0),
    ))
    return rows

def build_format_explorer_rows(formats: list) -> list:
    """One row per yt-dlp format, for the Format Explorer table
    (dialogs.FormatExplorerDialog): id/type/resolution/fps/codec/
    bitrate/size/hdr/container, plus whether picking it needs
    "+bestaudio/best" appended (a video-only stream) to actually
    produce playable output. Rows are pre-sorted best-first (by
    resolution, then bitrate) within each type, matching how the
    existing quality dropdowns already order things."""
    rows = []
    for f in formats:
        vcodec = f.get("vcodec")
        acodec = f.get("acodec")
        has_video = vcodec not in (None, "none")
        has_audio = acodec not in (None, "none")
        if not has_video and not has_audio:
            continue  # a handful of sites list "storyboard"/metadata-only entries with neither
        row_type = "video_audio" if (has_video and has_audio) else ("video" if has_video else "audio")
        height = f.get("height")
        tbr = f.get("tbr") or f.get("vbr") or f.get("abr")
        filesize = f.get("filesize") or f.get("filesize_approx")
        rows.append({
            "format_id": f.get("format_id", ""),
            "type": row_type,
            "resolution": f"{height}p" if height else "—",
            "height": height or 0,
            "fps": int(f["fps"]) if f.get("fps") else None,
            "fps_label": str(int(f["fps"])) if f.get("fps") else "\u2014",
            "vcodec": simplify_vcodec(vcodec) if has_video else "\u2014",
            "acodec": ({"aac": "AAC", "opus": "Opus", "vorbis": "Vorbis", "mp3": "MP3",
                        "flac": "FLAC", "wav": "WAV"}.get(source_audio_family(f)) or "\u2014") if has_audio else "\u2014",
            "bitrate": format_bitrate(tbr) or "—",
            "bitrate_kbps": int(tbr) if tbr else 0,
            "size": format_size(filesize),
            "size_bytes": int(filesize) if filesize else 0,
            "hdr": is_hdr_format(f) if has_video else False,
            "container": (f.get("ext") or "").upper() or "—",
            "needs_audio": has_video and not has_audio,
            # Item 7: audio details previously only visible in
            # LinkInfoDialog; the Format Explorer now surfaces them too
            # so a user picking a specific audio-only stream can see
            # its channel count and sample rate without leaving the
            # dialog.
            "channels": f.get("audio_channels") if has_audio else None,
            "sample_rate": (
                (f.get("asr") or f.get("sample_rate")) if has_audio else None
            ),
        })
    rows.sort(key=lambda r: (
        {"video_audio": 0, "video": 1, "audio": 2}[r["type"]],
        -(r["height"] or 0), -(r["fps"] or 0),
    ))
    return rows


def format_selector_for_row(row: dict) -> str:
    """The yt-dlp format string for a Format Explorer row the person
    picked: a video-only row needs "+bestaudio/best" appended to
    actually produce a playable file (mirrors build_video_format_map's
    "needs_audio" handling), a combined or audio-only row is used as-is."""
    fmt_id = row["format_id"]
    return f"{fmt_id}+bestaudio/best" if row.get("needs_audio") else fmt_id


def pick_quality_for_target(available_values: list, target: str) -> str:
    if target == "Best" or target not in VIDEO_QUALITY_PRESETS:
        return "Best" if "Best" in available_values else available_values[0]
    try:
        target_height = int(target.rstrip("p"))
    except ValueError:
        return "Best" if "Best" in available_values else available_values[0]

    heights = []
    for v in available_values:
        if v == "Best":
            continue
        try:
            heights.append(int(v.rstrip("p")))
        except ValueError:
            continue

    at_or_below = [h for h in heights if h <= target_height]
    if at_or_below:
        return f"{max(at_or_below)}p"
    if heights:
        return f"{min(heights)}p"
    return "Best" if "Best" in available_values else available_values[0]


def estimate_video_size(formats: list, quality_value: str) -> Optional[float]:
    def fmt_size(fmt):
        return fmt.get("filesize") or fmt.get("filesize_approx")

    video_only = [f for f in formats if f.get("vcodec") != "none" and f.get("acodec") == "none"]
    combined = [f for f in formats if f.get("vcodec") != "none" and f.get("acodec") != "none"]
    audio_only = [f for f in formats if f.get("vcodec") == "none" and f.get("acodec") != "none"]

    if quality_value and quality_value != "Best":
        try:
            target_height = int(str(quality_value).rstrip("p"))
        except ValueError:
            target_height = None
        if target_height is not None:
            video_only = [f for f in video_only if (f.get("height") or 0) <= target_height] or video_only
            combined = [f for f in combined if (f.get("height") or 0) <= target_height] or combined

    best_video = max((fmt_size(f) or 0 for f in video_only), default=0)
    best_audio = max((fmt_size(f) or 0 for f in audio_only), default=0)
    best_combined = max((fmt_size(f) or 0 for f in combined), default=0)

    total = best_video + best_audio
    total = max(total, best_combined)
    return total or None


def estimate_playlist_total_size(sample_formats: list, quality_value: str, count: int) -> Optional[int]:
    """Rough total-size estimate for a playlist about to be queued, used
    by main.py's pre-enqueue "dry run" confirmation. Playlist entries
    don't carry their own per-format info before they're actually
    downloaded (only the first video, sampled when the link was
    checked, does) - so this multiplies that one sample's estimated
    size by how many entries will actually be queued. It's a rough
    figure (real videos in the same playlist vary in length/bitrate),
    which is why the confirmation dialog labels it with a "~".
    """
    if count <= 0:
        return None
    per_video = estimate_video_size(sample_formats, quality_value)
    if per_video is None:
        return None
    return int(per_video * count)


def space_shortfall(needed_bytes: Optional[int], free_bytes: Optional[int],
                    margin: float = 0.05) -> Optional[int]:
    """How many bytes short the destination is, or None when everything
    fits (or either figure is unknown). ``margin`` keeps a little headroom
    because size estimates are rough and partial files, thumbnails and
    merges need scratch space."""
    if not needed_bytes or free_bytes is None:
        return None
    required = int(needed_bytes * (1 + margin))
    return required - free_bytes if required > free_bytes else None


def free_disk_bytes(folder) -> Optional[int]:
    """Shared with queue_manager.DownloadManager._free_disk_bytes (which
    keeps its own copy to avoid a circular import) - walks up to the
    nearest existing ancestor directory in case `folder` itself doesn't
    exist yet, then reports that filesystem's free space."""
    path = Path(folder)
    while not path.exists():
        if path.parent == path:
            return None
        path = path.parent
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


def resolve_download_folder(base_folder: Path, folder_structure: str, website: str,
                             media_type: str, subdirectory_extractor: bool = False,
                             category_folder: str = "",
                             video_folder_name: str = "Videos",
                             audio_folder_name: str = "Audio") -> Path:
    """Compute the actual destination folder for a single (non-playlist)
    download given the chosen auto-organize mode.

    Playlist downloads are handled separately by resolve_playlist_folder().

    subdirectory_extractor nests everything under a per-site folder
    first (Downloads/YouTube/...), independent of folder_structure. If
    folder_structure is already "By website" this is skipped to avoid
    nesting the same website folder twice.

    Item 51: `category_folder` (when non-empty) is appended last so a
    download lands at Downloads/<website>/<subtype>/<category>/. It's
    applied after all other structural rules so the category forms the
    innermost segment - that's what a user browsing to a category
    expects (all videos in Downloads/Videos/Music, not
    Downloads/Music/Videos).
    """
    root = base_folder
    if subdirectory_extractor:
        root = root / sanitize_filename(website or "Unknown")

    if folder_structure == "By type (Videos/Audio)":
        # Phase 5 item 7: folder names are user-configurable. Use the
        # custom names when supplied, fall back to the historical
        # "Videos"/"Audio" defaults. sanitize_filename() protects the
        # rest of the folder tree from a hand-edited name with a "/"
        # or a Windows reserved device name.
        if media_type == "audio":
            sub = sanitize_filename(audio_folder_name or "Audio")
        else:
            sub = sanitize_filename(video_folder_name or "Videos")
        root = root / sub
    elif folder_structure == "By website" and not subdirectory_extractor:
        root = root / sanitize_filename(website or "Unknown")

    if category_folder:
        root = root / sanitize_filename(category_folder)
    return root


def resolve_playlist_folder(base_folder: Path, playlist_title: str, website: str,
                             subdirectory_extractor: bool = False,
                             subdirectory_playlist_title: bool = True,
                             category_folder: str = "") -> Path:
    """Destination folder for a playlist's entries.

    Both layers are independently toggleable - Seal calls these
    SUBDIRECTORY_EXTRACTOR and SUBDIRECTORY_PLAYLIST_TITLE:

      extractor=False, playlist=True  -> Downloads/My Playlist/
      extractor=True,  playlist=True  -> Downloads/YouTube/My Playlist/
      extractor=True,  playlist=False -> Downloads/YouTube/
      extractor=False, playlist=False -> Downloads/  (flat, no grouping)

    Item 51: `category_folder` (when non-empty) is inserted BEFORE the
    playlist title so a whole playlist groups under its category:

      .../Playlists/<category>/<playlist_title>/

    A playlist of music tracks lands under
    Downloads/Music/My Album/ rather than Downloads/My Album/Music/.
    """
    root = base_folder
    if subdirectory_extractor:
        root = root / sanitize_filename(website or "Unknown")
    if category_folder:
        root = root / sanitize_filename(category_folder)
    if subdirectory_playlist_title:
        root = root / sanitize_filename(playlist_title or "Playlist")
    return root


def cookie_options_from_profile(profile: dict) -> dict:
    """Same shape as options_panel's cookie_ydl_options(), but built
    from a saved cookie profile dict instead of the quick-pick controls."""
    if not profile:
        return {}
    source = profile.get("source")
    if source == "Cookies file...":
        path = profile.get("file_path", "")
        return {"cookiefile": path} if path else {}
    browser = profile.get("browser")
    if browser:
        browser_profile = profile.get("browser_profile") or None
        return {"cookiesfrombrowser": (browser, browser_profile)}
    return {}



# ---------------------------------------------------------------------------
# Item 51: content categorisation
# ---------------------------------------------------------------------------

# Keyword sets used by detect_content_category() when the extractor
# doesn't report an explicit category. Deliberately small and
# lowercase - a false positive just routes a download to "Other"
# instead of "Music", which is recoverable; a false negative is not.
# The extractor's own `categories`/`category` field is preferred when
# available.
# C1: keyword lists are matched with \b word-boundary regexes, not
# substring `in`. The old substring match scored false positives on:
#
#   "ost"    in "Most popular tips", "Post office hours"
#   "single" in "Single player game"
#   "ep."    in "step." (as part of "step by step")
#
# Substring matching meant a cooking video called "Most popular tips"
# went to the Music folder. Word-boundary matching eliminates the
# inside-a-word cases ("Most", "Post", "step") without needing to
# enumerate every affix.
#
# "single" is additionally dropped entirely: even \bsingle\b matches
# "Single player game", which is not a music signal at all. The loss
# is that a title like "Taylor Swift - new single" no longer
# auto-classifies as music unless another keyword fires; a false
# negative (goes to "Other" folder) is much cheaper than a false
# positive (a game review goes to the Music folder).
#
# Trailing spaces / periods in the old list ("learn ", "ep.",
# " feat. ") were there to prevent substring matches; word
# boundaries handle that more precisely, so those are now bare
# words. "feat." and "ft." both match with \bfeat\b / \bft\b
# (word char followed by non-word period or space is a boundary).
# C5: "ep" and "ft" used to be bare keywords here. Bare word-boundary
# matching made both fire in contexts where the word is a completely
# different thing:
#
#   * "ep"  matches "New EP" (a music release) and "Debut EP", routing
#           them to Podcasts. Podcast episode-number titles use a
#           different shape ("Ep. 42", "Ep 12") - a bare "ep" is far
#           more likely to be a music EP.
#   * "ft"  matches "6 ft tall shelf" (a measurement), routing it to
#           Music. Featuring credits use a period ("ft. Drake") or the
#           spelled-out "feat" - a bare "ft" with no period is far
#           more likely to be a feet measurement.
#
# Both are now matched via the contextual patterns below instead of
# via this tuple. The "feat" keyword here still covers spelled-out
# featuring credits ("feat. Drake", "feat Drake"), and the "episode"
# keyword still covers spelled-out episode titles.
_MUSIC_KEYWORDS = (
    "official audio", "official video", "music video", "lyric video",
    "lyrics video", "feat", "remix", "remastered",
    "album", "soundtrack", "ost",
)
_PODCAST_KEYWORDS = (
    "episode", "podcast", "interview", "talk show", "conversation",
)
_TUTORIAL_KEYWORDS = (
    "how to", "tutorial", "guide", "walkthrough", "step by step",
    "masterclass", "course", "lesson", "learn", "explainer",
)

# Contextual patterns for words that are too ambiguous to match on
# their own. Each pattern is applied to the RAW (non-lowercased)
# title, because two of them rely on case to disambiguate.
#
#   * `\bft\.[\s(]+[A-Z]` — featuring credit. Requires the period
#     (distinguishes "Artist ft. Drake" from "6 ft tall") AND a
#     following capital letter (the featured artist's name,
#     distinguished from a lowercase measurement adjective such as
#     "tall"). "6 Ft. Tall Shelf" (title-case measurement) is the
#     one residual false positive this pattern still permits; it is
#     far rarer than lowercase "6 ft tall" and the consequence
#     (misfiled into Music/) is minor. "Artist ft. drake" (all
#     lowercase) falls through, but so does any case-stripped
#     measurement, so at least one of the two competing interpretations
#     is always chosen consistently.
#
#   * `\bnew\s+single\b(?!...)` — music-release phrasing. The
#     negative lookahead filters out the game-context false
#     positive ("new single player mode", "new single game") that
#     was the reason C2 dropped bare "single" in the first place.
#
#   * `\(\s*single\s*\)` — parenthesised music tag ("Song (Single)",
#     "Track ( single )"). Parenthesised tags are essentially never
#     used for game genres, so this needs no lookahead.
_CONTEXTUAL_MUSIC_PATTERNS = (
    re.compile(r"\bft\.[\s(]+[A-Z]"),
    re.compile(
        r"\bnew\s+single\b"
        r"(?!\s*-?\s*(?:player|mode|game|track|piece|family|story|"
        r"unit|lane|row|home|room|core|thread|task|page|file|"
        r"source|seat|sign|line))",
        re.IGNORECASE,
    ),
    re.compile(r"\(\s*single\s*\)", re.IGNORECASE),
)

# Podcast episode-number pattern. Requires a digit after the "ep" or
# "ep." so it matches "Ep. 42", "ep 12", "EP 5" but not "New EP",
# "Debut EP", "step. by step" (which wouldn't match anyway).
_CONTEXTUAL_PODCAST_PATTERNS = (
    re.compile(r"\b[Ee][Pp]\.?\s*\d"),
)


def _contextual_match(raw_title: str, patterns: tuple) -> bool:
    """True when any of the compiled regex `patterns` matches
    `raw_title`. Used for the ambiguous keywords handled above,
    where matching the *shape* the word appears in is what
    distinguishes the correct category from a false positive."""
    for pattern in patterns:
        if pattern.search(raw_title):
            return True
    return False


def detect_content_category(info: Optional[dict]) -> str:
    """Return one of CONTENT_CATEGORIES ("music", "podcast",
    "tutorial", "other") for a yt-dlp info dict.

    Preference order:

      1. The extractor's own `categories` / `category` field - the
         most reliable signal because the site itself declared it.
      2. Title-based keyword match for music and tutorials. These
         keywords are strong: "Official music video" almost never
         appears in a podcast.
      3. Duration heuristic for podcasts: a >=30-minute video without
         music/tutorial keywords and with "episode" / "podcast" in the
         title is a podcast. A >=30-minute video with no other signal
         is more likely a podcast than anything else - the alternative
         is "other", which is what a first-time user would prefer to
         see when they've watched a 45-minute interview.
      4. "other" as the catch-all.

    Never raises. Returns "other" for None or empty input.
    """
    if not info:
        return "other"
    # Extractor-reported category wins outright.
    raw_category = (
        info.get("categories") or info.get("category") or ""
    )
    if isinstance(raw_category, list):
        category_text = " ".join(str(c) for c in raw_category).lower()
    else:
        category_text = str(raw_category).lower()

    if category_text:
        if "music" in category_text:
            return "music"
        if "podcast" in category_text:
            return "podcast"
        if "education" in category_text or "tutorial" in category_text:
            return "tutorial"

    # Contextual patterns need the original case to distinguish, e.g.,
    # "ft. Drake" (featuring credit) from "ft. tall" (measurement), so
    # keep both the raw title and a lowercased version.
    raw_title = str(info.get("title") or "")
    title = raw_title.lower()
    if title:
        if (_keyword_match(title, _MUSIC_KEYWORDS)
                or _contextual_match(raw_title, _CONTEXTUAL_MUSIC_PATTERNS)):
            return "music"
        if _keyword_match(title, _TUTORIAL_KEYWORDS):
            return "tutorial"
        if (_keyword_match(title, _PODCAST_KEYWORDS)
                or _contextual_match(raw_title, _CONTEXTUAL_PODCAST_PATTERNS)):
            return "podcast"

    # C2: a bare long duration is NOT a podcast signal. A 2-hour
    # movie, documentary, or livestream used to fall into this branch
    # and land under Podcasts/. Only classify as podcast when there's
    # an additional hint beyond duration - a podcast-related word in
    # the title (already checked above), the uploader, the channel,
    # or the beginning of the description. Otherwise the file goes
    # to Other/ where the user can move it (or rename their Other
    # folder in Settings → Downloads) without an unexpected trip
    # through the Podcasts/ folder first.
    try:
        duration = float(info.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    if duration >= 1800:  # 30 minutes
        # Cheap concatenation of the three fields a podcast would
        # plausibly name itself in. Description is capped so a huge
        # metadata blob doesn't dominate the match cost.
        combined = " ".join([
            str(info.get("uploader") or ""),
            str(info.get("channel") or ""),
            str(info.get("description") or "")[:200],
        ]).lower()
        if combined and _keyword_match(
            combined, ("podcast", "episode", "radio show", "talk show"),
        ):
            return "podcast"

    return "other"


def _keyword_match(text: str, keywords: tuple) -> bool:
    """Case-insensitive word-boundary match for any keyword.

    Callers pass already-lowercased text. Each keyword is compiled as
    \\b<keyword>\\b, so "ost" matches "The OST" but not "Most" or
    "Post". Multi-word phrases work: "how to" matches "How to bake"
    but not "show total".
    """
    for kw in keywords:
        if re.search(r"\b" + re.escape(kw) + r"\b", text):
            return True
    return False



# ---------------------------------------------------------------------------
# Supported-sites diagnostics (added with the Supported Sites dialog)
#
# yt-dlp ships several hundred extractors, each with a name, a description,
# and a _VALID_URL pattern. The supported-sites checker exposes them as a
# searchable list, and the site-support hint uses the hostname embedded in
# each pattern to say "there's (or isn't) a specific extractor for this host"
# without having to run yt-dlp against the URL a second time.
# ---------------------------------------------------------------------------

# Cached after the first successful walk. yt-dlp's extractor package
# takes ~500ms–2s to import cold; the set can't change without restarting
# the app (the update flow's own dialog requires a restart), so a plain
# process-lifetime cache is correct.
_EXTRACTOR_CACHE: Optional[list] = None

# Best-effort hostname extraction from a yt-dlp _VALID_URL pattern.
# Matches sequences shaped like `sub\.domain\.tld` or `sub.domain.tld`
# (each label separated by an escaped or literal dot) and picks the
# longest, on the theory that the primary domain appears longer than
# auxiliary hosts like www. or m. — which is true for the vast
# majority of yt-dlp patterns. Non-matches (patterns with no dotted
# hostname at all) yield "", and callers treat "" as "unknown host,
# skip the host-based diagnostic."
_EXTRACTOR_HOSTNAME_RE = re.compile(
    r"(?:[a-z0-9-]+(?:\\.|\.))+[a-z]{2,}",
    re.IGNORECASE,
)



def _extractor_hostname(url_pattern: str) -> str:
    """Best-effort hostname from a yt-dlp _VALID_URL regex. Returns ""
    for patterns that don't embed a recognizable host (rare — mostly
    extractors keyed off an ID-only pattern)."""
    if not url_pattern:
        return ""
    matches = _EXTRACTOR_HOSTNAME_RE.findall(url_pattern)
    if not matches:
        return ""
    best = max(matches, key=len).replace("\\.", ".").lower()
    # The regex only matches [a-z0-9-] + dots, so there's no path tail
    # to strip. Return the whole match.
    return best


def list_yt_dlp_extractors(*, force_refresh: bool = False) -> list:
    """Sorted list of dicts describing every working yt-dlp extractor.

    Each dict has: name, description, url_pattern (string), hostname
    (best-effort inferred from url_pattern; "" when unknown).

    Cached process-wide after the first call. The first call imports
    yt-dlp's entire extractor package (several hundred modules) and
    takes ~500ms–2s. Callers must therefore run this on a worker
    thread — SupportedSitesDialog wraps it in run_in_background for
    exactly that reason.

    `force_refresh=True` bypasses the cache; intended for tests, not
    for any production code path.

    Stderr from the enumeration is filtered to drop one specific
    yt-dlp diagnostic: ``YoutubeClipIE`` (a legacy lazy-loaded
    extractor) doesn't define ``WORKING`` at the lazy-wrapper level,
    so yt-dlp prints "Falling back to normal extractor since lazy
    extractor YoutubeClipIE does not have attribute WORKING; please
    report this issue on github.com/yt-dlp". That message is a note to
    the yt-dlp maintainers, not something this app can fix, and it
    pollutes test output and the developer console every time the
    Supported Sites dialog opens. Everything else from stderr is
    re-emitted unchanged so real diagnostics aren't lost."""
    global _EXTRACTOR_CACHE
    if _EXTRACTOR_CACHE is not None and not force_refresh:
        return _EXTRACTOR_CACHE
    import sys
    from contextlib import redirect_stderr
    from io import StringIO

    import yt_dlp.extractor  # local: first call is heavy, defer it
    extractors = []
    _stderr_capture = StringIO()
    try:
        with redirect_stderr(_stderr_capture):
            for extractor_class in yt_dlp.extractor.gen_extractor_classes():
                # Skip extractors marked as broken in this yt-dlp version —
                # they'd match a URL but fail extraction, and showing them
                # as "supported" would be misleading.
                #
                # Accessing `.WORKING` on a lazy-loaded extractor triggers
                # yt-dlp's own fallback path (which loads the real class and
                # prints the warning we're filtering). That's exactly what
                # we want here — the real class's WORKING value is more
                # accurate than the lazy wrapper's default — so no change
                # to the check, just to its stderr noise.
                if not getattr(extractor_class, "WORKING", True):
                    continue
                # X1: this whole block must sit inside the for loop so it
                # runs once per extractor. Before the fix the block was
                # dedented out (still inside `with`, but outside `for`),
                # so it ran exactly once on the last extractor - the
                # Supported Sites dialog showed 1 entry instead of ~1,750,
                # and every enqueue/library-helper test that relies on
                # the extractor list matched only "generic".
                name = (
                    getattr(extractor_class, "IE_NAME", "")
                    or getattr(extractor_class, "__name__", "")
                )
                description = getattr(extractor_class, "IE_DESC", "") or ""
                valid_url = getattr(extractor_class, "_VALID_URL", "") or ""
                # _VALID_URL is usually a string but occasionally a tuple of
                # alternative patterns; join them so the dialog can display
                # and copy one blob.
                if isinstance(valid_url, (list, tuple)):
                    valid_url = " | ".join(str(p) for p in valid_url)
                else:
                    valid_url = str(valid_url)
                extractors.append({
                    "name": name,
                    "description": description if isinstance(description, str) else "",
                    "url_pattern": valid_url,
                    "hostname": _extractor_hostname(valid_url),
                })
    finally:
        _captured = _stderr_capture.getvalue()
        if _captured:
            _kept = [
                line for line in _captured.splitlines()
                if "does not have attribute WORKING" not in line
            ]
            if _kept:
                try:
                    sys.stderr.write("\n".join(_kept) + "\n")
                    sys.stderr.flush()
                except Exception:  # noqa: BLE001 - never let stderr re-emission crash the extractor walk
                    pass

    extractors.sort(key=lambda e: e["name"].lower())
    _EXTRACTOR_CACHE = extractors
    return extractors


def extractors_for_host(hostname: str, extractors: Optional[list] = None) -> list:
    """Every extractor whose inferred hostname is `hostname` or a
    subdomain of it. `extractors` may be a pre-fetched list (from a
    cached call to list_yt_dlp_extractors) or None (fetch fresh — the
    first call is heavy, so callers on the GUI thread should pass a
    cached list)."""
    if not hostname:
        return []
    if extractors is None:
        extractors = list_yt_dlp_extractors()
    normalized = hostname.lower().strip(".").rstrip(".")
    if normalized.startswith("www."):
        normalized = normalized[4:]
    matches = []
    for extractor in extractors:
        extractor_host = (extractor.get("hostname") or "").strip(".")
        if not extractor_host:
            continue
        if normalized == extractor_host or normalized.endswith("." + extractor_host):
            matches.append(extractor)
    return matches


# Short user-facing hint per categorize_error category. Only the
# categories a user can meaningfully act on have entries; anything else
# falls through to "" (no hint appended to the card, no banner
# beyond the existing error message).
_SITE_SUPPORT_HINTS = {
    "unsupported": (
        "yt-dlp has no specific extractor for this URL. "
        "Browse the full list under Tools \u2192 Supported Sites to "
        "check whether the site is supported at all."
    ),
    "login": (
        "This link requires a login. Save cookies for the site via "
        "the cookie profile manager, then pick the profile in "
        "Advanced options \u2192 Authentication."
    ),
    "region": (
        "This content is blocked in your region. A VPN or proxy may "
        "help \u2014 configure one in Advanced options \u2192 Network."
    ),
    "unavailable": (
        "The video has been removed or made private. Re-check the "
        "URL, or try a different source."
    ),
}


def site_support_hint(url: str, error_message: str) -> str:
    """One-line user-facing diagnostic for a failed link check, or ""
    when the failure isn't one of the categories users can act on.

    Used by the Download page to augment the raw yt-dlp error text
    with an explanation of *why* the site is failing and *what to do
    about it*. The hostname is only used for the "unsupported" case:
    we mention it so the user can see the exact host they pasted,
    which catches typos and unsupported-regional-variants that look
    right at a glance."""
    category = categorize_error(error_message or "").get("category")
    hint = _SITE_SUPPORT_HINTS.get(category, "")
    if not hint:
        return ""
    if category == "unsupported":
        try:
            host = (urlparse(url).hostname or "").lower()
        except (ValueError, AttributeError):
            host = ""
        if host.startswith("www."):
            host = host[4:]
        if host:
            return (
                f"yt-dlp has no specific extractor for {host}. "
                f"Browse the full list under Tools \u2192 Supported "
                f"Sites to check whether the site is supported at all."
            )
    return hint

# ============================================================================
# url_ops - Pure URL helpers extracted from main.py. No Qt.
# ============================================================================

def extract_url_candidates(text: str) -> List[str]:
    """Extract unique valid URLs from a raw text blob. Matches the
    body of main.DownloaderWindow._extract_url_candidates exactly -
    extract, then rescue any line that is itself a valid URL, then
    dedupe on the normalized form."""
    candidates = extract_urls_from_text(text)
    for line in (text or "").splitlines():
        if has_url_pattern(line):
            continue                  # a numbered batch: extract_urls_from_text already expanded it
        raw = line.strip().strip("{}[]()<>\"'")
        valid, checked = validate_url(raw)
        if valid:
            candidates.append(checked)
    unique: List[str] = []
    seen = set()
    for url in candidates:
        key = normalize_url(url)
        if key and key not in seen:
            seen.add(key)
            unique.append(url)
    return unique


def url_allowed(url: str, rules: dict) -> bool:
    """True if `url` passes the allow/block rules. `rules` is the
    dict shape returned by persistence.load_url_rules()."""
    allow = (rules or {}).get("allowlist", [])
    block = (rules or {}).get("blocklist", [])
    return url_matches_host_rules(url, allow, block)


def filter_by_rules(urls: Iterable[str], rules: dict) -> List[str]:
    """Keep only the URLs that pass the rules."""
    return [u for u in urls if url_allowed(u, rules)]


def clean_url_list(text: str, rules: dict) -> dict:
    """Clean a raw URL blob for the Download page's "Clean URL List"
    action. Returns:

        {
            "kept":              list[str]     # normalized, deduped, allowed
            "total_candidates":  int           # before any filtering
            "blocked":           int           # invalid or rule-blocked
            "removed":           int           # total_candidates - len(kept)
        }

    Matches main._clean_url_list's semantics precisely, including the
    distinction between "blocked" (rule/validation failure) and
    "removed" (blocked plus duplicates)."""
    candidates = extract_url_candidates(text)
    unique: List[str] = []
    seen = set()
    blocked = 0
    for url in candidates:
        ok, checked = validate_url(url)
        if not ok or not url_allowed(checked, rules):
            blocked += 1
            continue
        normalized = normalize_url(checked)
        if normalized not in seen:
            seen.add(normalized)
            unique.append(normalized)
    return {
        "kept": unique,
        "total_candidates": len(candidates),
        "blocked": blocked,
        "removed": len(candidates) - len(unique),
    }

# ============================================================================
# filename_preview - Live preview of a yt-dlp output template, for the filename option.
# ============================================================================

SAMPLE_INFO: Dict[str, object] = {
    "id": "dQw4w9WgXcQ",
    "title": "Sample Video: Part 1",
    "ext": "mp4",
    "uploader": "Sample Channel",
    "channel": "Sample Channel",
    "upload_date": "20260131",
    "playlist": "Sample Playlist",
    "playlist_title": "Sample Playlist",
    "playlist_index": 3,
    "n_entries": 12,
    "height": 1080,
    "width": 1920,
    "resolution": "1920x1080",
    "fps": 30,
    "vcodec": "avc1",
    "acodec": "mp4a",
    "extractor": "youtube",
    "extractor_key": "Youtube",
    "duration": 212,
    "epoch": 1769817600,
}

# (field, short description) offered as one-click insertions.
TOKENS: List[Tuple[str, str]] = [
    ("title", "Title"),
    ("uploader", "Channel / uploader"),
    ("upload_date", "Upload date (YYYYMMDD)"),
    ("id", "Video ID"),
    ("resolution", "Resolution"),
    ("height", "Height (p)"),
    ("playlist_index", "Playlist position"),
    ("playlist_title", "Playlist title"),
    ("extractor", "Site"),
    ("ext", "File extension"),
]


def token_text(field: str) -> str:
    """The template text to insert for ``field``."""
    if field == "playlist_index":
        return "%(playlist_index)03d"
    return f"%({field})s"


def preview_filename(template: str, info: Optional[dict] = None) -> Tuple[Optional[str], List[str]]:
    """Return ``(example file name or None, warnings)``.

    ``None`` means the template is unusable (the warnings say why). Warnings
    are plain English; the UI shows them under the preview.
    """
    template = (template or "").strip()
    if not template:
        return None, ["Enter a template, for example %(title)s.%(ext)s"]
    warnings: List[str] = []
    data = dict(SAMPLE_INFO)
    data.update(info or {})
    try:
        import yt_dlp
        # Never let yt-dlp print its own error: capture and report.
        class _Quiet:
            def debug(self, msg): pass
            def warning(self, msg): pass
            def error(self, msg): warnings.append(str(msg))
        ydl = yt_dlp.YoutubeDL({
            "outtmpl": template, "quiet": True, "no_warnings": True,
            "logger": _Quiet(),
        })
        name = ydl.prepare_filename(data)
    except Exception as error:  # noqa: BLE001
        text = str(error).replace("ERROR: ", "")
        return None, [f"This template isn't valid: {text}"]
    if not name:
        return None, ["This template produces an empty name."]
    if "%(ext)s" not in template and not re.search(r"\.\w{2,4}$", name):
        warnings.append(
            "No %(ext)s in the template, so files will be saved without an extension."
        )
    known = {k for k in data}
    for field_name in re.findall(r"%\(([A-Za-z_][\w]*)", template):
        if field_name not in known:
            warnings.append(
                f"%({field_name})s isn't a field this preview knows; it may be empty (NA) "
                "for some videos."
            )
    if "/" in name or "\\" in name:
        warnings.append("The / in the template creates subfolders.")
    return name, warnings

# ============================================================================
# error_display - Translations for the error categories utils.categorize_error() returns.
# ============================================================================

def translated_error_text(error_info: dict) -> tuple:
    """(title, suggestion) for an error_info dict from categorize_error().
    Falls back to error_info's own English text for "unknown" or any
    category id not listed below."""
    translations = {
        "unsupported": (
            tr("Unsupported URL", "ErrorCategories"),
            tr("This site or URL format is not supported by yt-dlp.", "ErrorCategories"),
        ),
        "network": (
            tr("Network Error", "ErrorCategories"),
            tr("Check your internet connection and try again.", "ErrorCategories"),
        ),
        "login": (
            tr("Login Required", "ErrorCategories"),
            tr("This content requires authentication. Try providing cookies.", "ErrorCategories"),
        ),
        "unavailable": (
            tr("Video Unavailable", "ErrorCategories"),
            tr("This video has been removed or is no longer available.", "ErrorCategories"),
        ),
        "region": (
            tr("Region Restricted", "ErrorCategories"),
            tr("This content is not available in your region. A VPN may help.", "ErrorCategories"),
        ),
        "ffmpeg": (
            tr("FFmpeg Error", "ErrorCategories"),
            tr("FFmpeg is missing or failed. Check the Dependencies dialog.", "ErrorCategories"),
        ),
        "extraction": (
            tr("Extraction Error", "ErrorCategories"),
            tr("Failed to extract video info. The site may have changed.", "ErrorCategories"),
        ),
        "disk": (
            tr("Disk Error", "ErrorCategories"),
            tr("Check disk space and permissions for the download folder.", "ErrorCategories"),
        ),

        "verification": (
            tr("Verification Failed", "ErrorCategories"),
            tr(
                "The downloaded file failed the post-download decode check. "
                "The source may be corrupt, or the download may have been "
                "truncated.", "ErrorCategories",
            ),
        ),

        # Item 8: stalled-download category.
        "stalled": (
            tr("Download Stalled", "ErrorCategories"),
            tr(
                "The download stopped making progress for too long. "
                "Retrying usually resolves a stalled connection - "
                "partial data is kept so the retry resumes where it "
                "left off.", "ErrorCategories",
            ),
        ),

        "unknown": (
            tr("Unknown Error", "ErrorCategories"),
            tr("An unexpected error occurred. Check the log for details.", "ErrorCategories"),
        ),
    }
    translated = translations.get(error_info.get("category", ""))
    if translated:
        return translated
    # BUG-51: categories without a translation entry (timeout, rate_limit,
    # http, fragment, drm, age_restricted, expired_url, postprocessing)
    # used to come back as an empty title, giving "Failed: " in History.
    title = error_info.get("title") or ""
    suggestion = error_info.get("suggestion") or ""
    if not title:
        from core.base import ERROR_CATEGORIES
        entry = ERROR_CATEGORIES.get(error_info.get("category", ""), {})
        title = entry.get("title", "")
        suggestion = suggestion or entry.get("suggestion", "")
    return title, suggestion


def translated_error_title(category: str, fallback_title: str = "") -> str:
    """Just the title, for call sites (history_widget.py) that only
    stored the category id, not the full error_info dict."""
    title, _ = translated_error_text({"category": category, "title": fallback_title, "suggestion": ""})
    return title

# ============================================================================
# error_actions - What the app can offer to do about a failed download.
# ============================================================================

# category id (constants.ERROR_CATEGORIES) -> ordered fix actions
_FIX_ACTIONS: Dict[str, List[Tuple[str, str]]] = {
    "login": [("login", "Log in / add cookies")],
    "age_restricted": [("login", "Log in / add cookies")],
    "extraction": [("update_ytdlp", "Update yt-dlp")],
    "http": [("update_ytdlp", "Update yt-dlp")],
    "fragment": [("update_ytdlp", "Update yt-dlp")],
    "unknown": [("update_ytdlp", "Update yt-dlp")],
    "ffmpeg": [("diagnostics", "Open Diagnostics Center")],
    "postprocessing": [("diagnostics", "Open Diagnostics Center")],
    "disk": [("open_folder", "Open download folder")],
    "expired_url": [("open_url", "Open page in browser")],
}

# Option keys that carry a cookie source; replaced as a set.
_COOKIE_KEYS = ("cookiefile", "cookiesfrombrowser")

RETRY_KINDS = ("best_quality", "audio_only", "no_proxy", "cookies")


def fix_actions_for(category: str) -> List[Tuple[str, str]]:
    return list(_FIX_ACTIONS.get(category or "", []))


def retry_overrides(kind: str, options: Optional[dict] = None,
                    cookie_profile: Optional[dict] = None) -> Optional[dict]:
    """Option changes for a "Retry with..." choice, or None when the
    choice doesn't apply (unknown kind, no proxy to drop, empty profile)."""
    options = options or {}
    if kind == "best_quality":
        return {"format": "bestvideo*+bestaudio/best", "format_sort": None}
    if kind == "audio_only":
        return {"format": "bestaudio/best", "format_sort": None}
    if kind == "no_proxy":
        return {"proxy": ""} if options.get("proxy") else None
    if kind == "cookies":
        fresh = cookie_options_from_profile(cookie_profile or {})
        if not fresh:
            return None
        changes = {key: None for key in _COOKIE_KEYS}
        changes.update(fresh)
        return changes
    return None


def apply_overrides(options: dict, overrides: Optional[dict]) -> dict:
    """Return a copy of ``options`` with ``overrides`` applied
    (``None`` values delete the key)."""
    result = dict(options or {})
    for key, value in (overrides or {}).items():
        if value is None:
            result.pop(key, None)
        else:
            result[key] = value
    return result

# ============================================================================
# command_search - Command palette ranking (Part 6). Qt-free.
# ============================================================================

@dataclass
class Command:
    id: str
    title: str
    group: str = ""
    keywords: Tuple[str, ...] = ()
    shortcut: str = ""
    icon: str = ""
    run: Optional[Callable[[], None]] = field(default=None, compare=False, repr=False)
    enabled: Callable[[], bool] = field(default=lambda: True, compare=False, repr=False)


def _subsequence(needle: str, text: str) -> Optional[int]:
    """Spread of an in-order letter match (smaller = tighter), None if absent."""
    pos = -1
    first = -1
    for ch in needle:
        pos = text.find(ch, pos + 1)
        if pos < 0:
            return None
        if first < 0:
            first = pos
    return pos - first - len(needle) + 1


def score_text(query: str, text: str) -> float:
    q, t = query.casefold().strip(), text.casefold()
    if not q:
        return 0.0
    if t == q:
        return 100.0
    if t.startswith(q):
        return 90.0 - min(len(t) - len(q), 20) * 0.1
    words = t.replace("-", " ").replace("/", " ").split()
    if any(w.startswith(q) for w in words):
        return 80.0
    if q in t:
        return 65.0 - min(t.find(q), 20) * 0.2
    if all(w in t for w in q.split()) and " " in q:
        return 60.0
    spread = _subsequence(q.replace(" ", ""), t)
    if spread is not None and len(q) >= 2:
        return max(20.0, 45.0 - spread)
    return 0.0


def command_score(query: str, command: Command) -> float:
    best = score_text(query, command.title)
    for word in command.keywords:
        best = max(best, score_text(query, word) * 0.9)
    if command.group:
        best = max(best, score_text(query, command.group) * 0.5)
    return best


def rank(commands: Iterable[Command], query: str, recent: Sequence[str] = ()) -> List[Command]:
    available = []
    for c in commands:
        try:
            if c.enabled():
                available.append(c)
        except Exception:
            continue
    query = (query or "").strip()
    order = {cid: i for i, cid in enumerate(recent)}
    if not query:
        return sorted(available, key=lambda c: (order.get(c.id, 10 ** 6), c.group, c.title.casefold()))
    scored = [(command_score(query, c), c) for c in available]
    scored = [(s, c) for s, c in scored if s > 0]
    scored.sort(key=lambda sc: (-sc[0], order.get(sc[1].id, 10 ** 6), sc[1].title.casefold()))
    return [c for _, c in scored]

# ============================================================================
# link_router - Decide whether a pasted link is a media page (yt-dlp) or a plain file.
# ============================================================================

MEDIA = "media"
DIRECT = "direct"

DIRECT_EXTENSIONS = frozenset({
    ".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".zst",
    ".iso", ".img", ".dmg", ".exe", ".msi", ".msix", ".appx", ".deb", ".rpm", ".apk", ".appimage", ".whl",
    ".pdf", ".epub", ".mobi", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".csv", ".txt",
    ".bin", ".dat", ".torrent", ".metalink", ".meta4",
    ".vhd", ".vhdx", ".vmdk", ".qcow2", ".cab", ".jar", ".rtf", ".odt", ".ods", ".odp",
})

# What kind of file a plain download is. The window uses this to leave out video and audio choices that mean
# nothing for a zip, and to draw a matching icon where a video would have a thumbnail.
FILE_KIND_LABELS = {
    "disc": "Disc image", "archive": "Archive", "installer": "Program or installer",
    "document": "Document", "torrent": "Torrent file", "video": "Video", "audio": "Audio",
    "image": "Image", "other": "File",
}
_FILE_KIND_EXTENSIONS = {
    "disc": {".iso", ".img", ".dmg", ".vhd", ".vhdx", ".vmdk", ".qcow2"},
    "archive": {".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".zst", ".cab"},
    "installer": {".exe", ".msi", ".msix", ".appx", ".deb", ".rpm", ".apk", ".appimage", ".whl", ".jar"},
    "document": {".metalink", ".meta4", ".pdf", ".epub", ".mobi", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".csv", ".txt",
                 ".rtf", ".odt", ".ods", ".odp"},
    "torrent": {".torrent"},
    "video": {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi", ".flv", ".wmv", ".ts", ".mpg", ".mpeg", ".3gp"},
    "audio": {".mp3", ".m4a", ".aac", ".opus", ".ogg", ".oga", ".flac", ".wav", ".wma"},
    "image": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg", ".tif", ".tiff"},
}


def link_file_kind(name_or_url: str) -> str:
    """One of FILE_KIND_LABELS' keys for a file name or link, judged by its extension ("other" when unknown)."""
    text = str(name_or_url or "")
    ext = file_extension(text) if "://" in text else (
        ("." + text.rsplit(".", 1)[-1].lower()) if "." in text.rsplit("/", 1)[-1] else "")
    for kind, extensions in _FILE_KIND_EXTENSIONS.items():
        if ext in extensions:
            return kind
    return "other"


def _yt_dlp_site(url: str) -> bool:
    """True when a non-generic yt-dlp extractor claims this URL."""
    try:
        from yt_dlp.extractor import gen_extractor_classes
    except Exception:  # noqa: BLE001 - yt-dlp missing or reorganised: treat as unknown
        return False
    for ie in gen_extractor_classes():
        if ie.IE_NAME == "generic" or ie.ie_key() == "Generic":
            continue
        try:
            if ie.suitable(url):
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def file_extension(url: str) -> str:
    path = unquote(urlparse(url).path or "")
    name = path.rsplit("/", 1)[-1]
    return ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""


def classify_url(url: str, is_media_site: Optional[Callable[[str], bool]] = None) -> str:
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return MEDIA
    if parsed.scheme.lower() in ("ftp", "ftps"):
        # yt-dlp has no FTP support: any file address goes to the direct engine (a folder address does not)
        return DIRECT if parsed.hostname and parsed.path and not parsed.path.endswith("/") else MEDIA
    if parsed.scheme not in ("http", "https"):
        return MEDIA
    if file_extension(url) not in DIRECT_EXTENSIONS:
        return MEDIA
    return MEDIA if (is_media_site or _yt_dlp_site)(url) else DIRECT


def normalize_sha256(text) -> str:
    """A SHA-256 as 64 lowercase hex digits (an optional ``sha256:`` prefix is allowed), or "" when it is not one."""
    value = str(text or "").strip().lower()
    if value.startswith("sha256:"):
        value = value[7:].strip()
    return value if re.fullmatch(r"[0-9a-f]{64}", value) else ""


def parse_checksum_text(text: str, filename: str) -> str:
    """The SHA-256 for ``filename`` from the text of a checksum file, or "" when it holds none we can trust.

    Understands ``HASH  name`` and ``HASH *name`` (sha256sum), ``SHA256 (name) = HASH`` (BSD) and a file that is
    just one hash. With several lines it needs an exact name match, so a hash can never be taken for another file.
    """
    entries = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        bsd = re.match(r"(?i)^SHA256 \((.+)\) = ([0-9a-f]{64})$", line)
        if bsd:
            entries.append((bsd.group(1), bsd.group(2).lower()))
            continue
        gnu = re.match(r"^([0-9a-fA-F]{64})(?:\s+\*?(.+))?$", line)
        if gnu:
            entries.append((gnu.group(2) or "", gnu.group(1).lower()))
    for name, digest in entries:
        if name and Path(name.replace("\\", "/")).name == filename:
            return digest
    if len(entries) == 1 and not entries[0][0]:
        return entries[0][1]
    return ""


def find_sidecar_checksum(url: str, policy=None, headers: Optional[dict] = None, timeout: float = 8.0) -> str:
    """Look for ``<url>.sha256`` or ``<url>.sha256sum`` beside a file link; returns its SHA-256 or "".

    Two small requests at most (4 KB read limit each). Any failure just means "no checksum found".
    """
    import urllib.request
    parts = urlparse(url)
    filename = direct_filename(url)
    opener = (policy or NetworkPolicy()).opener()
    for suffix in (".sha256", ".sha256sum"):
        candidate = parts._replace(path=parts.path + suffix, query="", fragment="").geturl()
        try:
            request = urllib.request.Request(candidate, headers={"User-Agent": "Mozilla/5.0", **(headers or {})})
            with opener.open(request, timeout=timeout) as response:
                if response.status != 200:
                    continue
                found = parse_checksum_text(response.read(4096).decode("utf-8", "replace"), filename)
        except Exception:  # noqa: BLE001 - no sidecar, a 404, a timeout: all mean "nothing to check against"
            continue
        if found:
            return found
    return ""


def _direct_result(url: str, name: str, size, kind: Optional[str] = None) -> dict:
    host = urlparse(url).netloc or "Unknown"
    kind = kind or link_file_kind(name)
    return {
        "valid": True, "direct": True, "file_kind": kind, "is_playlist": False, "url_type": "file",
        "playlist_count": None, "playlist_id": None, "selected_video_id": None,
        "selected_video_entry": None, "total_duration": None, "first_titles": [], "entries": None,
        "website": host, "video_id": None, "like_count": None, "upload_date": None,
        "resolutions": [], "formats": [], "audio_formats": [], "subtitle_langs": [],
        "size_bytes": size,
        "info": {"title": name, "uploader": host, "duration": None, "filesize": size, "file_kind": kind},
    }


def _ftp_size(url: str, timeout: float = 8.0):
    """The size an FTP server reports for a file, or None (the download still works without it)."""
    try:
        from core.ftp import FtpDownloader
        downloader = FtpDownloader(url, ".", timeout=timeout, retries=0)
        ftp = downloader._connect()
        try:
            return ftp.size(downloader.info["path"])
        finally:
            downloader._close(ftp)
    except Exception:  # noqa: BLE001
        return None


def _checks_opener(cookie_opts):
    """Opener for the file probes: the configured proxy (carried in ``cookie_opts["proxy"]``) and no
    Cookie/Authorization header sent on to another server after a redirect."""
    return NetworkPolicy(proxy=str((cookie_opts or {}).get("proxy") or "").strip()).opener()


def check_direct_link(url: str, cookie_opts=None) -> dict:
    """The window's equivalent of ``check_link_status`` for a plain file: no yt-dlp, just a size probe.

    The result has every key the download page reads from a media result, so a file link gets a
    normal card. ``direct`` marks it for the direct engine; the size is None when the server
    won't say (the download still works).
    """
    import urllib.request
    from core.logins import auth_headers_for, strip_url_credentials
    size = None
    if urlparse(url.strip()).scheme.lower() in ("ftp", "ftps"):
        return _direct_result(strip_url_credentials(url), direct_filename(strip_url_credentials(url)), _ftp_size(url))
    try:
        request = urllib.request.Request(strip_url_credentials(url), method="HEAD",
                                         headers={"User-Agent": "Mozilla/5.0", **auth_headers_for(url)})
        with _checks_opener(cookie_opts).open(request, timeout=10) as response:
            length = response.headers.get("Content-Length")
            size = int(length) if length and length.isascii() and length.isdigit() else None
    except Exception:  # noqa: BLE001 - many servers refuse HEAD; the file may still download fine
        size = None
    return _direct_result(strip_url_credentials(url), direct_filename(strip_url_credentials(url)), size)


# What a server's Content-Type says about a file when the link has no useful extension.
_CONTENT_TYPE_KINDS = {
    "application/zip": "archive", "application/x-zip-compressed": "archive", "application/x-7z-compressed": "archive",
    "application/vnd.rar": "archive", "application/x-rar-compressed": "archive", "application/gzip": "archive",
    "application/x-gzip": "archive", "application/x-tar": "archive", "application/x-bzip2": "archive",
    "application/x-xz": "archive", "application/zstd": "archive",
    "application/x-iso9660-image": "disc", "application/x-cd-image": "disc", "application/x-apple-diskimage": "disc",
    "application/x-msdownload": "installer", "application/vnd.microsoft.portable-executable": "installer",
    "application/x-msi": "installer", "application/vnd.android.package-archive": "installer",
    "application/x-debian-package": "installer", "application/x-rpm": "installer",
    "application/pdf": "document", "application/epub+zip": "document", "application/msword": "document",
    "application/vnd.ms-excel": "document", "application/vnd.ms-powerpoint": "document",
    "application/x-bittorrent": "torrent",
}


def probe_file_link(url: str, cookie_opts=None, timeout: float = 10.0) -> Optional[dict]:
    """A ``check_direct_link``-style result when ``url`` serves a plain file even though its address says nothing
    (``/download?id=3``, a redirect to a CDN), or None when it is a web page or media for yt-dlp.

    One HEAD request (a one-byte GET when the server refuses HEAD). A file is recognised by an attachment
    Content-Disposition or by a binary Content-Type; web pages, text, JSON, audio and video are left to yt-dlp.
    """
    import urllib.request
    from email.message import Message
    if urlparse(url.strip()).scheme not in ("http", "https"):
        return None
    from core.logins import auth_headers_for, strip_url_credentials
    login = auth_headers_for(url)
    url = strip_url_credentials(url)
    headers = None
    for method, extra in (("HEAD", {}), ("GET", {"Range": "bytes=0-0"})):
        try:
            request = urllib.request.Request(url, method=method,
                                             headers={"User-Agent": "Mozilla/5.0", **login, **extra})
            with _checks_opener(cookie_opts).open(request, timeout=timeout) as response:
                headers = response.headers
                final_url = response.geturl()
                if method == "GET":
                    response.read(1)
            break
        except Exception:  # noqa: BLE001 - this server won't tell us: leave the link to yt-dlp
            continue
    if headers is None:
        return None
    content_type = (headers.get("Content-Type") or "").split(";")[0].strip().lower()
    disposition = headers.get("Content-Disposition") or ""
    name = ""
    if disposition:
        msg = Message()
        msg["content-disposition"] = disposition
        name = msg.get_filename() or ""
        match = re.search(r"filename\*\s*=\s*([^']*)'[^']*'([^;]+)", disposition, re.I)
        if match:
            try:
                name = unquote(match.group(2), encoding=match.group(1) or "utf-8")
            except LookupError:
                name = unquote(match.group(2))
    is_attachment = disposition.lower().lstrip().startswith("attachment") or bool(name)
    mediaish = content_type.startswith(("text/", "audio/", "video/", "image/")) or content_type in (
        "application/json", "application/xhtml+xml", "application/xml", "application/vnd.apple.mpegurl",
        "application/x-mpegurl", "application/dash+xml")
    known_kind = _CONTENT_TYPE_KINDS.get(content_type)
    binary = content_type == "application/octet-stream" or known_kind is not None
    if not (known_kind or (is_attachment and content_type != "text/html") or (binary and not mediaish)):
        return None
    name = name or direct_filename(final_url or url)
    length = headers.get("Content-Length")
    size = int(length) if length and length.isascii() and length.isdigit() else None
    range_total = re.search(r"/(\d+)$", headers.get("Content-Range") or "")
    if range_total:
        size = int(range_total.group(1))
    kind = link_file_kind(name)
    if kind == "other" and known_kind:
        kind = known_kind
    return _direct_result(url, name, size, kind)


def check_link_auto(url: str, cookie_opts=None) -> dict:
    """Pick the checker for a link and run it. Meant for a worker thread: telling a file link from a media
    page asks every yt-dlp extractor, which is slow the first time."""
    return (check_direct_link if classify_url(url) == DIRECT else check_link_smart)(url, cookie_opts)


def check_link_smart(url: str, cookie_opts=None) -> dict:
    """What the window runs for a link: yt-dlp first; when yt-dlp has no extractor for it, look at what the server
    actually sends, so a file behind an address with no extension still gets file treatment."""
    result = check_link_status(url, cookie_opts)
    if result.get("valid") or categorize_error(result.get("error", "")).get("category") != "unsupported":
        return result
    return probe_file_link(url, cookie_opts) or result


def direct_filename(url: str) -> str:
    try:
        parsed = urlparse(url)
    except ValueError:                       # e.g. an unclosed IPv6 bracket
        return "download"
    name = unquote(parsed.path.rsplit("/", 1)[-1])
    return name or parsed.netloc or "download"


# ============================================================================
# network policy - one place that decides how a download talks to the network
# ============================================================================

class HostLimiter:
    """Shared cap on simultaneous connections per server, across every file and every engine.

    A server that answers 429 or 503 gets its cap halved; it climbs back one connection every
    `recovery_seconds` without further complaints. Every download is always allowed one connection
    (`force`), so a busy host slows files down but never starves them.
    """

    def __init__(self, default_cap: int = 8, recovery_seconds: float = 30.0, clock: Callable[[], float] = None):
        import time as _time
        self._clock = clock or _time.monotonic
        self.default_cap = max(1, int(default_cap))
        self.recovery_seconds = recovery_seconds
        self._lock = threading.Lock()
        self._in_use: Dict[str, int] = {}
        self._penalty: Dict[str, Tuple[int, float]] = {}      # host -> (cap, time of last complaint)

    def set_default_cap(self, cap: int) -> None:
        self.default_cap = max(1, int(cap))

    def _cap_locked(self, host: str) -> int:
        entry = self._penalty.get(host)
        if entry is None:
            return self.default_cap
        cap, when = entry
        cap += int((self._clock() - when) // self.recovery_seconds)
        if cap >= self.default_cap:
            del self._penalty[host]
            return self.default_cap
        return max(1, cap)

    def cap(self, host: str) -> int:
        with self._lock:
            return self._cap_locked(host)

    def in_use(self, host: str) -> int:
        with self._lock:
            return self._in_use.get(host, 0)

    def try_acquire(self, host: str, force: bool = False) -> bool:
        with self._lock:
            if force or self._in_use.get(host, 0) < self._cap_locked(host):
                self._in_use[host] = self._in_use.get(host, 0) + 1
                return True
            return False

    def release(self, host: str) -> None:
        with self._lock:
            left = self._in_use.get(host, 0) - 1
            if left > 0:
                self._in_use[host] = left
            else:
                self._in_use.pop(host, None)

    def penalize(self, host: str) -> int:
        """The server pushed back: halve its cap (never below 1) and return the new cap."""
        with self._lock:
            new_cap = max(1, self._cap_locked(host) // 2)
            self._penalty[host] = (new_cap, self._clock())
            return new_cap


HOST_LIMITER = HostLimiter()


def _make_redirect_handler():
    import urllib.request

    class SameHostCredentialsRedirect(urllib.request.HTTPRedirectHandler):
        """Follows redirects but never sends Cookie or Authorization to a different server, nor on a step down
        from https to http (the same name, but the request would travel in the clear)."""

        def redirect_request(self, req, fp, code, msg, headers, newurl):
            new = super().redirect_request(req, fp, code, msg, headers, newurl)
            origin, target = urlparse(req.full_url), urlparse(newurl)
            if new is not None and (target.netloc.lower() != origin.netloc.lower()
                                    or (origin.scheme.lower() == "https" and target.scheme.lower() != "https")):
                for name in list(new.headers):
                    if name.lower() in ("cookie", "authorization"):
                        del new.headers[name]
                for name in list(new.unredirected_hdrs):
                    if name.lower() in ("cookie", "authorization"):
                        del new.unredirected_hdrs[name]
            return new

    return SameHostCredentialsRedirect


_SameHostCredentialsRedirect = _make_redirect_handler()


def cookie_header_for(url: str, cookie_opts: Optional[dict]) -> str:
    """The ``Cookie`` header the user's chosen cookie source holds for this URL ("" when none).

    ``cookie_opts`` has the same shape the window passes to yt-dlp (``cookiefile`` or
    ``cookiesfrombrowser``). Cookies are read when a download starts and are never written to the
    queue file or history.
    """
    if not cookie_opts:
        return ""
    try:
        import yt_dlp
        opts = dict(cookie_opts)
        if opts.get("cookiesfrombrowser"):
            opts["cookiesfrombrowser"] = tuple(opts["cookiesfrombrowser"])
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "logger": QuietLogger(), **opts}) as ydl:
            return ydl.cookiejar.get_cookie_header(url) or ""
    except Exception:  # noqa: BLE001 - unreadable cookie source: download without being logged in
        return ""


_non_negative_int = non_negative_int   # shared helper in core/safe.py


@dataclass(frozen=True)
class NetworkPolicy:
    """Proxy, extra headers, speed limit and per-host cap for one job, read once from its options.

    Both download engines build their requests from this, so a setting added here reaches yt-dlp
    jobs and direct-file jobs alike.
    """
    proxy: str = ""
    headers: Tuple[Tuple[str, str], ...] = ()
    rate_limit: int = 0                     # bytes per second, 0 = unlimited
    max_per_host: int = 0                   # 0 = use the shared HostLimiter default

    @classmethod
    def from_options(cls, options: dict) -> "NetworkPolicy":
        headers = options.get("direct_headers") or options.get("http_headers") or {}
        return cls(
            proxy=str(options.get("proxy") or "").strip(),
            headers=tuple(sorted((str(k), str(v)) for k, v in dict(headers).items())),
            rate_limit=_non_negative_int(options.get("ratelimit")),
            max_per_host=_non_negative_int(options.get("host_connection_cap")),
        )

    def header_dict(self) -> Dict[str, str]:
        return dict(self.headers)

    def opener(self):
        """urllib opener that honours the proxy; used by the direct-file engine."""
        import urllib.request
        handlers = [_SameHostCredentialsRedirect()]
        if self.proxy:
            handlers.append(urllib.request.ProxyHandler({"http": self.proxy, "https": self.proxy}))
        return urllib.request.build_opener(*handlers)


def on_battery(status=None) -> bool:
    """True when this computer runs on battery power (Windows only; anywhere else, or when unknown, False).
    ``status`` is a test hook: a function returning the AC line status byte (0 battery, 1 mains, 255 unknown)."""
    try:
        if status is None:
            if sys.platform != "win32":
                return False
            import ctypes

            class _Power(ctypes.Structure):
                _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte), ("BatteryLifePercent", ctypes.c_ubyte),
                            ("SystemStatusFlag", ctypes.c_ubyte), ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]
            power = _Power()
            if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(power)):
                return False
            return power.ACLineStatus == 0
        return status() == 0
    except Exception:  # noqa: BLE001
        return False
