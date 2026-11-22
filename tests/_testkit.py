"""Everything the tests share, in one place.

Importing this module (``import _testkit``) does these things as side effects:

* sets ``QT_QPA_PLATFORM=offscreen`` unless it is already set, so no test opens a visible window;
* silences the cosmetic Qt warnings (fonts, propagateSizeHints, window opacity) and forwards every other
  Qt message to stderr unchanged;
* puts ``src/`` and ``src/ui/`` on ``sys.path`` and makes ``ui.<name>`` the same module object as ``<name>``.

It also provides:

* ``QuietThreadingHTTPServer``: a test HTTP server that does not print when a client hangs up;
* ``FFMPEG``, ``FFPROBE``, ``requires_ffmpeg``, ``requires_ffmpeg_and_ffprobe``, ``need_ffmpeg``: ffmpeg found
  exactly the way the application finds it;
* ``make_launcher``: a stand-in command-line tool written in Python that runs the same on Windows and POSIX.
"""

import os
import sys

# Tests never open real windows: without this a Windows run flashes every window it builds.
# (The application itself never sets this; a test checks that.)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_INSTALLED = False

# Fragments from the two lines Qt emits. Matching any one is enough,
# but listing all three tolerates a future Qt version that rewords
# one of the lines.
_SUPPRESSED_FRAGMENTS = (
    "Cannot find font directory",
    "Qt no longer ships fonts",
    "switch to fontconfig",
    # Offscreen / headless platform plugins: cosmetic, printed once per window.
    "This plugin does not support propagateSizeHints()",
    "This plugin does not support setting window opacity",
    "This plugin does not support raise()",
)


def _quiet_handler(mode, context, message):
    if any(fragment in message for fragment in _SUPPRESSED_FRAGMENTS):
        return
    try:
        sys.stderr.write(message + "\n")
        sys.stderr.flush()
    except Exception:  # noqa: BLE001 - never let the handler crash a test
        pass


def install_quiet_qt_handler():
    """Idempotent. Safe to call multiple times."""
    global _INSTALLED
    if _INSTALLED:
        return
    try:
        from PySide6.QtCore import qInstallMessageHandler
        qInstallMessageHandler(_quiet_handler)
    except ImportError:
        # PySide6 not installed - nothing to do, and importing this
        # module from a test that doesn't need Qt won't fail because
        # of us.
        pass
    _INSTALLED = True


install_quiet_qt_handler()

# ---------------------------------------------------------------------------
# Import paths (shared by every test)
#
# The app imports in two styles: UI siblings flat (`import motion`) and the
# rest as packages (`core.utils`, `ui.tools`). A test may use either style
# for UI modules. This block makes that safe:
#   * src/ and src/ui/ are on sys.path, so both styles resolve;
#   * `ui.<name>` is aliased to the very same module object as `<name>`, so
#     `ui.kit.reset_cache()` resets the module the widgets actually use and
#     there is never a second copy of a module (two themes, two schedulers...).
# ---------------------------------------------------------------------------

import importlib
import importlib.abc
import importlib.util
import os as _os

_TESTS = _os.path.dirname(_os.path.abspath(__file__))
_SRC = _os.path.join(_os.path.dirname(_TESTS), "src")
_UI = _os.path.join(_SRC, "ui")
for _p in (_TESTS, _UI, _SRC):
    if _p not in sys.path:
        sys.path.insert(0, _p)


class _UiAliasLoader(importlib.abc.Loader):
    def __init__(self, flat_name):
        self._flat = flat_name

    def create_module(self, spec):
        return importlib.import_module(self._flat)

    def exec_module(self, module):
        pass


class _UiAliasFinder(importlib.abc.MetaPathFinder):
    """Resolve `ui.<name>` to the already-importable flat module `<name>`."""

    def find_spec(self, fullname, path=None, target=None):
        if not fullname.startswith("ui.") or fullname.count(".") != 1:
            return None
        flat = fullname.split(".", 1)[1]
        if not _os.path.isfile(_os.path.join(_UI, flat + ".py")):
            return None
        return importlib.util.spec_from_loader(fullname, _UiAliasLoader(flat))


if not any(isinstance(f, _UiAliasFinder) for f in sys.meta_path):
    sys.meta_path.insert(0, _UiAliasFinder())


# The FTP test server logs every login and transfer; those lines are noise in a test run.
import logging  # noqa: E402

logging.getLogger("pyftpdlib").addHandler(logging.NullHandler())
logging.getLogger("pyftpdlib").propagate = False
try:
    from pyftpdlib import log as _ftp_log  # noqa: E402
    _ftp_log.config_logging = lambda *args, **kwargs: None      # its own setup would add a console handler
    _ftp_log.logger.setLevel(logging.CRITICAL + 1)
except ImportError:                                              # the FTP tests report the missing package themselves
    pass


# ---------------------------------------------------------------------------
# Quiet test HTTP server
# ---------------------------------------------------------------------------

from http.server import ThreadingHTTPServer

EXPECTED_DISCONNECTS = (ConnectionAbortedError, BrokenPipeError, ConnectionResetError)


class QuietThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], EXPECTED_DISCONNECTS):
            return
        super().handle_error(request, client_address)


# ---------------------------------------------------------------------------
# ffmpeg and ffprobe
# ---------------------------------------------------------------------------

import functools
import stat
import unittest
from pathlib import Path

from core.media import find_ffprobe  # noqa: E402
from core.utils import find_ffmpeg  # noqa: E402

FFMPEG = find_ffmpeg()
FFPROBE = find_ffprobe()

_WHERE = ("not found. The app looks in its bin/ folder, the project root, ~/Downloads, ~/bin, PATH and $MD_BIN_DIR; "
          "put ffmpeg and ffprobe in any of those to run this test")

def _require(available, message):
    """A decorator for a test or a test class that FAILS, with ``message``, when the tool is missing.
    A skipped test proves nothing, so a missing tool is reported as a failure."""
    def decorate(target):
        if isinstance(target, type):
            original = target.setUp

            def setUp(self):
                if not available:
                    self.fail(message)
                original(self)
            target.setUp = setUp
            return target

        @functools.wraps(target)
        def wrapper(self, *args, **kwargs):
            if not available:
                self.fail(message)
            return target(self, *args, **kwargs)
        return wrapper
    return decorate


requires_ffmpeg = _require(FFMPEG, "ffmpeg " + _WHERE)
requires_ffmpeg_and_ffprobe = _require(FFMPEG and FFPROBE, "ffmpeg and ffprobe " + _WHERE)


def need_ffmpeg(case: unittest.TestCase) -> str:
    """For use inside a test: fail with the diagnostic when ffmpeg is missing, otherwise return its path."""
    if not FFMPEG:
        case.fail("ffmpeg " + _WHERE)
    return FFMPEG


# ---------------------------------------------------------------------------
# Stand-in tools
# ---------------------------------------------------------------------------


def make_launcher(directory, name: str, python_source: str) -> Path:
    """Write ``python_source`` as a command-line tool and return the path to run it.

    The tool is a Python script plus a tiny launcher (a ``.cmd`` file on Windows, an executable shell script
    elsewhere), so tests that need a fake scanner or archiver behave the same on every platform. The script
    can find its own folder through ``__file__``."""
    directory = Path(directory)
    script = directory / (name + ".py")
    script.write_text(python_source)
    if os.name == "nt":
        launcher = directory / (name + ".cmd")
        launcher.write_text('@"%s" "%s" %%*\r\n' % (sys.executable, script))
    else:
        launcher = directory / name
        launcher.write_text('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, script))
        launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR | stat.S_IRUSR)
    return launcher
