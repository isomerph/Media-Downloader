"""Shared Qt test bootstrap: silence cosmetic Qt warnings (fonts, propagateSizeHints, window opacity).

The warning

    QFontDatabase: Cannot find font directory ...
    Note that Qt no longer ships fonts. Deploy some ...

fires on QApplication construction in headless / offscreen runs when Qt
can't find the packaged fonts directory. Qt falls back to its built-in
fonts and every widget renders normally, so it's cosmetic - but it
pollutes every test run's stderr and makes real warnings harder to
spot.

Installing a Qt message handler is the only reliable way to filter it:
the warning is a raw qWarning(), not a QLoggingCategory message, so
QT_LOGGING_RULES does not apply.

Usage (importing the module is enough - installation is a side
effect):

    import _qt_test_setup  # noqa: F401

The handler filters ONLY the known cosmetic lines (font warnings and the offscreen
plugin's propagateSizeHints / window-opacity notices) and forwards
everything else to stderr unchanged, so genuine Qt warnings still
surface.
"""

import sys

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
# rest as packages (`core.utils`, `ui.qt_bridge`). A test may use either style
# for UI modules. This block makes that safe:
#   * src/ and src/ui/ are on sys.path, so both styles resolve;
#   * `ui.<name>` is aliased to the very same module object as `<name>`, so
#     `ui.motion.reset_cache()` resets the module the widgets actually use and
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
