"""Pure utility functions: formatting, validation, yt-dlp helpers.

The URL rules, filename preview, error text, retry actions, command search, link router and network policy live in
their own modules (see _MOVED below); they are still importable from here for existing callers."""

import http.client
import ipaddress
import logging
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlencode, urlparse

import yt_dlp

from core.system import suppressed

# ============================================================================
# utils - Pure utility functions - formatting, validation, yt-dlp helpers.
# ============================================================================

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_URL_IN_TEXT_RE = re.compile(r"(?:https?://|ftps?://|www\.)[^\s<>\"{}]+", re.IGNORECASE)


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
        if any((candidate / marker).exists() for marker in ("pyproject.toml", "setup.py", "setup.cfg", ".git")):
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
        add(home / ".local" / "bin")  # pipx / uv tool installs
        add("/usr/local/bin")
        add("/opt/homebrew/bin")

    return dirs


def _find_binary(name: str) -> str | None:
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


def _bundled_binary(name: str) -> str | None:
    """Path to a bundled or user-supplied executable, or None.

    Delegates to _find_binary, which searches the project's bin/, the
    project root, ~/Downloads, ~/bin, the standard POSIX bin dirs, and
    PATH (in that order), plus an MD_BIN_DIR override. This is what
    lets the user drop ffmpeg.exe into ~/Downloads and have it work
    without configuring PATH or symlinking it into the project."""
    return _find_binary(name)


def find_bundled_ffmpeg() -> str | None:
    return _bundled_binary("ffmpeg")


def find_bundled_ffprobe() -> str | None:
    return _bundled_binary("ffprobe")


def find_ffmpeg() -> str | None:
    """Locate an ffmpeg binary - bundled copy first, then PATH.

    Same precedence as find_aria2c(): a bundled/portable binary beats
    whatever the system PATH happens to resolve to. Used by the audio
    and video processing pipelines, which should not have to import a
    UI-adjacent module (media_tools) just to locate a binary.
    """
    bundled = find_bundled_ffmpeg()
    if bundled:
        return bundled
    return shutil.which("ffmpeg")


def find_bundled_deno() -> str | None:
    """Path to a Deno executable (bundled or on PATH), or None."""
    return _bundled_binary("deno")


def find_bundled_node() -> str | None:
    """Path to a Node.js executable (bundled or on PATH), or None."""
    return _bundled_binary("node")


NODE_MIN_MAJOR = 20  # the oldest Node.js yt-dlp accepts as a JavaScript runtime
_NODE_VERSIONS: dict[str, tuple[int, str]] = {}


def node_major_version(path: str) -> tuple[int, str]:
    """``(major version, first output line)`` of the Node.js at ``path``; major 0 when it cannot be run."""
    if path in _NODE_VERSIONS:
        return _NODE_VERSIONS[path]
    try:
        done = subprocess.run(
            [path, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            check=False,
            **_subprocess_creation_flags(),
        )
        line = ((done.stdout or "").strip().splitlines() or [""])[0]
        match = re.match(r"v?(\d+)\.", line)
        result = (int(match.group(1)), line[:40]) if match and done.returncode == 0 else (0, line[:40])
    except (OSError, subprocess.SubprocessError):
        result = (0, "")
    _NODE_VERSIONS[path] = result
    return result


def usable_node() -> str | None:
    """A Node.js new enough for yt-dlp, or None."""
    found = find_bundled_node()
    if found and node_major_version(found)[0] >= NODE_MIN_MAJOR:
        return found
    return None


def update_ytdlp_with_rollback(python: str, previous: str, run=None, timeout: int = 120) -> tuple[bool, str]:
    """``pip install -U yt-dlp``, then check the new copy still starts; if it does not, put ``previous`` back.

    Returns (ok, text): on success the text is pip's error tail (empty); on failure it explains what happened,
    including whether the old version was restored. ``run`` is injectable for tests."""
    import subprocess

    run = run or subprocess.run
    flags = _subprocess_creation_flags()

    def pip(*args):
        return run(
            [python, "-m", "pip", "install", "--disable-pip-version-check", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **flags,
        )

    result = pip("-U", "yt-dlp")
    tail = (result.stderr or "").strip()[-600:]
    if result.returncode != 0:
        return False, tail
    try:
        check = run(
            [python, "-c", "import yt_dlp.version as v; print(v.__version__)"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            **flags,
        )
        started = check.returncode == 0 and bool((check.stdout or "").strip())
        detail = (check.stderr or "").strip()[-300:]
    except (OSError, subprocess.SubprocessError) as exc:
        started, detail = False, str(exc)
    if started:
        return True, ""
    if not previous or previous == "unknown":
        return (
            False,
            "The new yt-dlp did not start and the old version is not known, so it could not be put back. " + detail,
        )
    back = pip(f"yt-dlp=={previous}")
    if back.returncode == 0:
        return False, f"The new yt-dlp did not start, so version {previous} was put back. {detail}".strip()
    return False, (
        f"The new yt-dlp did not start and version {previous} could not be put back "
        f"({(back.stderr or '').strip()[-200:]}). {detail}"
    ).strip()


def find_bundled_ytdlp() -> str | None:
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
    extras: dict[str, Any] = {}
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
    else:  # Deno is preferred; a recent Node.js does the same job
        node_found = usable_node()
        if node_found:
            extras["js_runtimes"] = {"node": {"path": node_found}}
    return extras


def find_bundled_aria2c() -> str | None:
    """Path to an aria2c executable, or None.

    Delegates to _bundled_binary, which searches the project's bin/,
    the project root, ~/Downloads/bin, ~/Downloads, ~/bin, the
    standard POSIX bin dirs, PATH, and an MD_BIN_DIR override. This
    is the same search the ffmpeg / ffprobe / deno finders use -
    the previous implementation hard-coded <base_path>/bin/aria2c.exe
    and only fell back to PATH via find_aria2c, so an aria2c.exe
    dropped into ~/Downloads was never found."""
    return _bundled_binary("aria2c")


def find_aria2c() -> str | None:
    """Bundled copy takes priority over whatever's on PATH, matching
    find_bundled_ffmpeg()'s precedence."""
    bundled = find_bundled_aria2c()
    if bundled:
        return bundled
    return shutil.which("aria2c")


CancelledError: Any
try:
    CancelledError = yt_dlp.utils.DownloadCancelled
except AttributeError:

    class CancelledError(Exception):  # type: ignore[no-redef]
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


def _is_network_path(path: str) -> bool:
    """UNC shares, URLs and device paths: opening one would contact a server somebody else chose."""
    return "\x00" in path or "://" in path or path.startswith(("\\\\", "//"))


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
    if not path or _is_network_path(path):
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
                    ["explorer", "/select,", target],
                    check=False,
                    timeout=15,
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
        suppressed.note()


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
        suppressed.note()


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
    if not path or _is_network_path(path) or not os.path.isfile(path):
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
    if not path or _is_network_path(path):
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
        suppressed.note()


_BATCH_DANGEROUS = '&|<>^%!"\r\n'


def batch_args_unsafe(args: list[str]) -> bool:
    """True when ``args`` would run a Windows ``.bat``/``.cmd`` script with an argument that ``cmd.exe`` would treat as
    commands: it re-parses the command line even without shell=True, so a file name with & | ^ % ! or quotes could
    run extra commands. Always False elsewhere."""
    return bool(
        os.name == "nt"
        and args
        and os.path.splitext(args[0])[1].lower() in (".bat", ".cmd")
        and any(ch in a for a in args[1:] for ch in _BATCH_DANGEROUS)
    )


def run_post_download_command(command: str, file_path: str, timeout: float = 60.0) -> tuple[bool, str]:
    """The one way the app runs the user's post-download command (``post_download_command``); called from
    ``core.downloads.completion``. Never use ``shell=True`` or ``os.system`` for this:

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

    # Windows runs .bat/.cmd through cmd.exe, which re-parses the arguments: a file name with & | ^ % ! or
    # quotes would then run extra commands even without shell=True.
    if batch_args_unsafe(args):
        return False, "Refused: the file name has characters that a batch script would treat as commands."

    try:
        result = subprocess.run(
            args,
            shell=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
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


_HOST_LABEL_RE = re.compile(r"^[a-z0-9\-_\u00a1-\uffff]+$")


def validate_url(url: str) -> tuple[bool, str]:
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
            host = netloc_host[: close + 1]
            # Everything after the closing bracket must be optional
            # ":port" (or empty) — anything else is malformed.
            remainder = netloc_host[close + 1 :]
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
_TRACKING_QUERY_KEYS = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "fbclid",
        "gclid",
        "mc_eid",
        "ref_src",
    }
)


def normalize_url(url: str) -> str:
    """Strip tracking parameters from a URL's query string.

    Parameter order and blank values are preserved. Only keys in
    _TRACKING_QUERY_KEYS are removed.

    This is the form saved in the "ignored links" list, so its output must not change (a change would silently
    un-ignore saved links). Duplicate detection uses the stricter ``core.downloads.guards.normalize_url``."""
    try:
        parsed = urlparse(url)
        # parse_qsl preserves order and blank values, unlike parse_qs
        # which builds a dict (losing order) and by default drops
        # blanks. Both properties matter here.
        pairs = parse_qsl(parsed.query, keep_blank_values=True)
        filtered = [(key, value) for key, value in pairs if key.lower() not in _TRACKING_QUERY_KEYS]
        new_query = urlencode(filtered)
        return parsed._replace(query=new_query).geturl()
    except Exception:
        return url


# Numbered batches: http://h/img[001-100].jpg, [a-e], [1-99:2] (step), [jpg,png] (a list).
PATTERN_LIMIT = 2000
_PATTERN_RE = re.compile(r"\[([^\[\]\s]+)\]")
_RANGE_RE = re.compile(r"^(\d+)-(\d+)(?::(\d+))?$")
_LETTER_RE = re.compile(r"^([A-Za-z])-([A-Za-z])(?::(\d+))?$")


def _pattern_values(body: str) -> list | None:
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
        head = url[position : match.start()]
        results = [r + head + v for r in results for v in values][:limit]
        position = match.end()
    if not found:
        return [url]
    tail = url[position:]
    return [r + tail for r in results][:limit]


def extract_urls_from_text(text: str) -> list:
    urls: list[str] = []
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


def normalize_host_rule(value: str) -> str | None:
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


def detect_url_type(url: str, info: dict | None = None) -> str:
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
            path = path[: -len(suffix)]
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
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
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


def _refuse_unsafe_peer(sock) -> None:
    """Check the address the socket really connected to: a name that changed its answer between the check and the
    connection (DNS rebinding) cannot reach an internal host this way."""
    try:
        peer = ipaddress.ip_address(sock.getpeername()[0])
    except (OSError, ValueError, IndexError, AttributeError):
        return
    if _is_unsafe_ip(peer):
        sock.close()
        raise urllib.error.URLError(f"refused a connection to an internal address ({peer})")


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
                    req.get_full_url(),
                    code,
                    "refused non-http redirect",
                    headers,
                    fp,
                )
            safe, reason = _is_public_http_url(newurl)
            if not safe:
                logging.getLogger("MediaDownloader").warning(
                    f"Refusing redirect {req.get_full_url()!r} -> {newurl!r}: {reason}"
                )
                raise urllib.error.HTTPError(
                    req.get_full_url(),
                    code,
                    f"refused unsafe redirect: {reason}",
                    headers,
                    fp,
                )
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    class _PeerCheckedHTTP(http.client.HTTPConnection):
        def connect(self):
            super().connect()
            _refuse_unsafe_peer(self.sock)

    class _PeerCheckedHTTPS(http.client.HTTPSConnection):
        def connect(self):
            super().connect()
            _refuse_unsafe_peer(self.sock)

    class _HTTPHandler(urllib.request.HTTPHandler):
        def http_open(self, req):
            return self.do_open(_PeerCheckedHTTP, req)

    class _HTTPSHandler(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(_PeerCheckedHTTPS, req)

    handlers: list[Any] = [_SafeRedirectHandler()]
    if not proxy:  # with a proxy the peer is the proxy itself; the address check ran on the URL
        handlers += [_HTTPHandler(), _HTTPSHandler()]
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
        logging.getLogger("MediaDownloader").warning(f"Refusing URL preview for {normalized!r}: {reason}")
        return normalized
    opener = _build_preview_opener(proxy)
    for method in ("HEAD", "GET"):
        request = urllib.request.Request(
            normalized,
            method=method,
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
            "original": url,
            "normalized": url,
            "redirected": url,
            "url_type": "invalid",
            "error": normalized_input,
        }
    normalized = normalize_url(normalized_input)
    redirected = expand_url_redirect(normalized, proxy=proxy)
    return {
        "original": url,
        "normalized": normalized,
        "redirected": normalize_url(redirected),
        "url_type": detect_url_type(redirected),
        "error": "",
    }


# M18: Windows reserved device names. Any of these as a *stem* is
# reserved regardless of extension, so "CON", "CON.txt", "con.mp4"
# all refer to the console device (or fail to create) on Windows.
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
        # Windows also reserves the superscript forms (COM¹, COM², COM³, LPT¹, LPT², LPT³).
        *(f"{base}{digit}" for base in ("COM", "LPT") for digit in "¹²³"),
        "CONIN$",
        "CONOUT$",
    }
)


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
    # Invisible format characters (category Cf: direction overrides, zero-width, byte-order mark) and line or paragraph
    # separators let a name display as something else ("invoice<RLO>gpj.exe" shows as "invoiceexe.jpg").
    name = "".join(c for c in name if unicodedata.category(c) not in ("Cf", "Zl", "Zp"))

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
        from core.system.app_update import parse_version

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
            [path, "-version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            **_subprocess_creation_flags(),
        )
        first_line = (result.stdout or "").splitlines()[0] if result.stdout else ""
        # Typical: "ffmpeg version 6.1.1 Copyright (c) 2000-2023 ..."
        import re as _re

        match = _re.search(r"ffmpeg version n?(\d+)\.", first_line)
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


def check_node() -> tuple:
    found = find_bundled_node()
    if not found:
        return False, "Not installed - optional; Deno or Node.js lets yt-dlp run the JavaScript some sites need"
    major, line = node_major_version(found)
    if major >= NODE_MIN_MAJOR:
        return True, f"Found ({found}) {line}"
    return False, f"Found ({found}) but it is {line or 'not runnable'}; yt-dlp needs Node.js {NODE_MIN_MAJOR} or newer"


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
    node_ok, node_detail = check_node()
    aria2c_ok, aria2c_detail = check_aria2c()
    folder_ok, folder_detail = check_folder_writable(folder_path)
    return [
        {"name": "yt-dlp", "ok": yt_dlp_ok, "detail": yt_dlp_detail, "required": True},
        {"name": "ffmpeg", "ok": ffmpeg_ok, "detail": ffmpeg_detail, "required": True},
        {"name": "Deno", "ok": deno_ok, "detail": deno_detail, "required": False},
        {"name": "Node.js", "ok": node_ok, "detail": node_detail, "required": False},
        {"name": "aria2c", "ok": aria2c_ok, "detail": aria2c_detail, "required": False},
        {"name": "Download folder", "ok": folder_ok, "detail": folder_detail, "required": True},
    ]


def _diagnostic_result(name: str, check, required: bool = True) -> dict:
    try:
        ok, detail = check()
        return {"name": name, "ok": bool(ok), "detail": str(detail), "required": required}
    except Exception as error:
        return {"name": name, "ok": False, "detail": clean_error_text(str(error)), "required": required}


def _probe_url(url: str, opener=None, timeout: float = 6.0) -> tuple[bool, str]:
    request = urllib.request.Request(
        url,
        method="GET",
        headers={"User-Agent": "MediaDownloader-Diagnostics/1.0", "Range": "bytes=0-0"},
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


def _check_binary_version(binary: str | None, args: list, label: str) -> tuple[bool, str]:
    if not binary:
        return False, f"{label} executable not found"
    try:
        result = subprocess.run(
            [binary, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            check=False,
            **_subprocess_creation_flags(),
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, clean_error_text(str(error))
    output = (result.stdout or result.stderr).strip().splitlines()
    detail = output[0] if output else f"Exited with code {result.returncode}"
    return result.returncode == 0, detail[:300]


def run_diagnostic_checks(
    folder_path: str,
    proxy: str = "",
    cookie_opts: dict | None = None,
    website_url: str = "https://www.youtube.com/",
    selected_tests: list | None = None,
) -> list:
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

    add(
        "Internet test",
        lambda: _probe_url(
            "https://connectivitycheck.gstatic.com/generate_204",
            opener=proxy_opener,
        ),
    )

    def dns_check():
        # DNS resolution is deliberately still done on the system
        # resolver, not through the proxy: HTTP proxies get a hostname
        # and resolve it themselves, so if this fails but the checks
        # below succeed, the fix is on the resolver side (VPN, hosts
        # file, corporate DNS), not the proxy.
        addresses = sorted(
            {record[4][0] for record in socket.getaddrinfo("www.youtube.com", 443, type=socket.SOCK_STREAM)}
        )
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
    add(
        "FFmpeg test",
        lambda: _check_binary_version(
            find_bundled_ffmpeg() or shutil.which("ffmpeg"),
            ["-version"],
            "FFmpeg",
        ),
    )
    # FFprobe lives in the same bundle as ffmpeg but is resolved
    # independently (it can be present without ffmpeg, or vice versa) -
    # see find_bundled_ffprobe()'s note.
    ffprobe = find_bundled_ffprobe() or shutil.which("ffprobe")
    add("FFprobe test", lambda: _check_binary_version(ffprobe, ["-version"], "FFprobe"))
    add("aria2c test", lambda: _check_binary_version(find_aria2c(), ["--version"], "aria2c"), required=False)
    deno_binary = find_bundled_deno()
    add("Deno test", lambda: _check_binary_version(deno_binary, ["--version"], "Deno"), required=False)
    add("Download folder", lambda: check_folder_writable(folder_path))

    def login_storage():
        from core.net.logins import storage_status

        kind, text = storage_status()
        return kind != "file", text  # a plain file is a warning, never a failure

    add("Login storage", login_storage, required=False)

    def database_check():
        from core.base import check_database

        report = check_database()
        return report["ok"], report["detail"] + (
            "" if report["ok"] else " - run `python main.py --db-rebuild` to repair"
        )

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


def resolve_entry_url(entry: dict) -> str | None:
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


def space_shortfall(needed_bytes: int | None, free_bytes: int | None, margin: float = 0.05) -> int | None:
    """How many bytes short the destination is, or None when everything
    fits (or either figure is unknown). ``margin`` keeps a little headroom
    because size estimates are rough and partial files, thumbnails and
    merges need scratch space."""
    if not needed_bytes or free_bytes is None:
        return None
    required = int(needed_bytes * (1 + margin))
    return required - free_bytes if required > free_bytes else None


def free_disk_bytes(folder) -> int | None:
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


def resolve_download_folder(
    base_folder: Path,
    folder_structure: str,
    website: str,
    media_type: str,
    subdirectory_extractor: bool = False,
    category_folder: str = "",
    video_folder_name: str = "Videos",
    audio_folder_name: str = "Audio",
) -> Path:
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


def resolve_playlist_folder(
    base_folder: Path,
    playlist_title: str,
    website: str,
    subdirectory_extractor: bool = False,
    subdirectory_playlist_title: bool = True,
    category_folder: str = "",
) -> Path:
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


# ---------------------------------------------------------------------------
# Supported-sites diagnostics (added with the Supported Sites dialog)
#
# yt-dlp ships several hundred extractors, each with a name, a description,
# and a _VALID_URL pattern. The supported-sites checker exposes them as a
# searchable list, and the site-support hint uses the hostname embedded in
# each pattern to say "there's (or isn't) a specific extractor for this host"
# without having to run yt-dlp against the URL a second time.
# ---------------------------------------------------------------------------


from core.formatting import format_size  # noqa: E402,F401 (used inside this module)
from core.history.error_classify import _IPV4_RE, categorize_error  # noqa: E402,F401 (used inside this module)

# Code that moved to its own module is still reachable as core.utils.<name>. The lookup is lazy because those
# modules import from this one (a plain import here would be circular).
_MOVED = {
    "resolve_private_folder": "core.net.cookie_files",
    "_set_windows_hidden_attribute": "core.net.cookie_files",
    "write_netscape_cookiefile": "core.net.cookie_files",
    "_restrict_to_owner": "core.net.cookie_files",
    "read_netscape_cookiefile": "core.net.cookie_files",
    "cookie_profile_expiry_info": "core.net.cookie_files",
    "_EXTRACTOR_CACHE": "core.history.extractor_info",
    "_EXTRACTOR_HOSTNAME_RE": "core.history.extractor_info",
    "_extractor_hostname": "core.history.extractor_info",
    "list_yt_dlp_extractors": "core.history.extractor_info",
    "extractors_for_host": "core.history.extractor_info",
    "_SITE_SUPPORT_HINTS": "core.history.extractor_info",
    "site_support_hint": "core.history.extractor_info",
    "_MUSIC_KEYWORDS": "core.processing.content_category",
    "_PODCAST_KEYWORDS": "core.processing.content_category",
    "_TUTORIAL_KEYWORDS": "core.processing.content_category",
    "_CONTEXTUAL_MUSIC_PATTERNS": "core.processing.content_category",
    "_CONTEXTUAL_PODCAST_PATTERNS": "core.processing.content_category",
    "_contextual_match": "core.processing.content_category",
    "detect_content_category": "core.processing.content_category",
    "_keyword_match": "core.processing.content_category",
    "_CLASSIFY_STRIP_RE": "core.history.error_classify",
    "_sanitize_for_classification": "core.history.error_classify",
    "_CATEGORY_RULES": "core.history.error_classify",
    "_EXTRA_CATEGORY_META": "core.history.error_classify",
    "_UNKNOWN_ERROR_META": "core.history.error_classify",
    "categorize_error": "core.history.error_classify",
    "_IPV4_RE": "core.history.error_classify",
    "_IPV6_BRACKETED_INNER_RE": "core.history.error_classify",
    "_PRERELEASE_RANK": "core.system.app_update",
    "_FINAL_RANK": "core.system.app_update",
    "parse_version": "core.system.app_update",
    "app_update_repo_configured": "core.system.app_update",
    "check_app_update": "core.system.app_update",
    "_PLATFORM_ASSET_TAGS": "core.system.app_update",
    "platform_asset_tag": "core.system.app_update",
    "_pick_release_asset": "core.system.app_update",
    "_TRUSTED_UPDATE_HOSTS": "core.system.app_update",
    "_is_trusted_release_host": "core.system.app_update",
    "_fetch_checksum": "core.system.app_update",
    "download_and_apply_app_update": "core.system.app_update",
    "_PENDING_UPDATE_FILENAME": "core.system.app_update",
    "_MAX_UPDATE_BYTES": "core.system.app_update",
    "_MAX_UPDATE_UNPACKED_BYTES": "core.system.app_update",
    "_MAX_UPDATE_MEMBERS": "core.system.app_update",
    "_save_pending_update": "core.system.app_update",
    "apply_pending_app_update": "core.system.app_update",
    "_BACKUP_NAME_RE": "core.system.app_update",
    "list_app_backups": "core.system.app_update",
    "restore_app_backup": "core.system.app_update",
    "source_audio_family": "core.downloads.format_selection",
    "build_audio_postprocessor": "core.downloads.format_selection",
    "_CLIP_PLAIN_NUMBER_RE": "core.downloads.format_selection",
    "parse_clip_time": "core.downloads.format_selection",
    "validate_clip": "core.downloads.format_selection",
    "check_link_status": "core.downloads.format_selection",
    "audio_label": "core.downloads.format_selection",
    "_VCODEC_LABELS": "core.downloads.format_selection",
    "simplify_vcodec": "core.downloads.format_selection",
    "format_bitrate": "core.downloads.format_selection",
    "is_hdr_format": "core.downloads.format_selection",
    "build_video_format_label": "core.downloads.format_selection",
    "build_video_format_map": "core.downloads.format_selection",
    "build_audio_format_map": "core.downloads.format_selection",
    "dedupe_audio_formats": "core.downloads.format_selection",
    "video_format_selector": "core.downloads.format_selection",
    "pick_format_under_size": "core.downloads.format_selection",
    "available_video_bitrate_values": "core.downloads.format_selection",
    "available_fps_values": "core.downloads.format_selection",
    "available_vcodec_labels": "core.downloads.format_selection",
    "available_acodec_labels": "core.downloads.format_selection",
    "build_technical_format_rows": "core.downloads.format_selection",
    "build_format_explorer_rows": "core.downloads.format_selection",
    "format_selector_for_row": "core.downloads.format_selection",
    "pick_quality_for_target": "core.downloads.format_selection",
    "estimate_video_size": "core.downloads.format_selection",
    "estimate_playlist_total_size": "core.downloads.format_selection",
    "format_upload_date": "core.formatting",
    "format_duration": "core.formatting",
    "format_count": "core.formatting",
    "_locale_lock": "core.formatting",
    "_locale_ready": "core.formatting",
    "_ensure_user_locale": "core.formatting",
    "_locale_number": "core.formatting",
    "_locale_short_date": "core.formatting",
    "format_count_localized": "core.formatting",
    "format_date_localized": "core.formatting",
    "format_speed": "core.formatting",
    "_SPEED_UNIT_MULTIPLIERS": "core.formatting",
    "_SPEED_RE": "core.formatting",
    "parse_speed": "core.formatting",
    "format_eta": "core.formatting",
    "format_size": "core.formatting",
    "format_bytes_progress": "core.formatting",
    "parse_language_list": "core.formatting",
    "format_language_list": "core.formatting",
    "extract_url_candidates": "core.net.url_ops",
    "url_allowed": "core.net.url_ops",
    "filter_by_rules": "core.net.url_ops",
    "clean_url_list": "core.net.url_ops",
    "SAMPLE_INFO": "core.downloads.filename_preview",
    "TOKENS": "core.downloads.filename_preview",
    "token_text": "core.downloads.filename_preview",
    "preview_filename": "core.downloads.filename_preview",
    "translated_error_text": "core.history.error_display",
    "translated_error_title": "core.history.error_display",
    "_FIX_ACTIONS": "core.history.error_actions",
    "_COOKIE_KEYS": "core.history.error_actions",
    "RETRY_KINDS": "core.history.error_actions",
    "fix_actions_for": "core.history.error_actions",
    "retry_overrides": "core.history.error_actions",
    "apply_overrides": "core.history.error_actions",
    "Command": "core.history.command_search",
    "_subsequence": "core.history.command_search",
    "score_text": "core.history.command_search",
    "command_score": "core.history.command_search",
    "rank": "core.history.command_search",
    "MEDIA": "core.net.link_router",
    "DIRECT": "core.net.link_router",
    "DIRECT_EXTENSIONS": "core.net.link_router",
    "FILE_KIND_LABELS": "core.net.link_router",
    "_FILE_KIND_EXTENSIONS": "core.net.link_router",
    "link_file_kind": "core.net.link_router",
    "_yt_dlp_site": "core.net.link_router",
    "file_extension": "core.net.link_router",
    "classify_url": "core.net.link_router",
    "normalize_sha256": "core.net.link_router",
    "parse_checksum_text": "core.net.link_router",
    "find_sidecar_checksum": "core.net.link_router",
    "_direct_result": "core.net.link_router",
    "_ftp_size": "core.net.link_router",
    "_checks_opener": "core.net.link_router",
    "check_direct_link": "core.net.link_router",
    "_CONTENT_TYPE_KINDS": "core.net.link_router",
    "probe_file_link": "core.net.link_router",
    "check_link_auto": "core.net.link_router",
    "check_link_smart": "core.net.link_router",
    "direct_filename": "core.net.link_router",
    "HostLimiter": "core.net.netpolicy",
    "HOST_LIMITER": "core.net.netpolicy",
    "_make_redirect_handler": "core.net.netpolicy",
    "_SameHostCredentialsRedirect": "core.net.netpolicy",
    "cookie_header_for": "core.net.netpolicy",
    "_non_negative_int": "core.net.netpolicy",
    "NetworkPolicy": "core.net.netpolicy",
    "on_battery": "core.net.netpolicy",
}


def __getattr__(name):
    module = _MOVED.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    value = getattr(importlib.import_module(module), name)
    globals()[name] = value
    return value
