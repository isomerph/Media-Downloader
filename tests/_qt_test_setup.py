"""Shared Qt test bootstrap.

Import this module FIRST in every test file - it must run before any
PySide6 or app import. Importing it has three side effects:

1. **Silence the cosmetic QFontDatabase warning** that Qt emits on
   headless runs when it can't find the packaged fonts directory. Every
   widget renders fine via Qt's built-in font fallback, but the warning
   floods stderr and hides real ones. The installed handler drops only
   the three known cosmetic lines; everything else passes through.

2. **Set up sys.path** so all three import styles resolve:

       import theme                 # flat UI module (needs src/ui/)
       from ui import theme         # package UI module (alias, see #3)
       from core.queue_manager ...  # core package (needs src/)
       from utils import ...        # top-level helper (needs src/)

3. **Install two module-alias finders**:

     * _UiAliasFinder resolves ``ui.X`` to the flat module ``X`` - so
       ``ui.motion`` and ``motion`` are the SAME module object (no two
       themes, no two caches, no two schedulers).

     * _CoreFlatAliasFinder resolves a bare ``queue_manager`` (etc.) to
       ``core.queue_manager``. This repairs legacy tests that use the
       flat form; the correct form is ``from core.X import Y`` and the
       finder is a compatibility shim, not a substitute.

   Both finders share the already-imported module object, so
   ``id(ui.motion) == id(sys.modules['motion'])`` and
   ``id(core.persistence) == id(sys.modules['persistence'])``. Nothing
   is ever imported twice under different names.
"""

import importlib
import importlib.abc
import importlib.util
import os as _os
import sys

# =====================================================================
# (1) Qt font warning filter
# =====================================================================

_INSTALLED = False
_SUPPRESSED_FRAGMENTS = (
    "Cannot find font directory",
    "Qt no longer ships fonts",
    "switch to fontconfig",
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
        pass
    _INSTALLED = True


install_quiet_qt_handler()

# =====================================================================
# (2) sys.path setup
# =====================================================================
_TESTS = _os.path.dirname(_os.path.abspath(__file__))
_SRC = _os.path.join(_os.path.dirname(_TESTS), "src")
_UI = _os.path.join(_SRC, "ui")
_CORE = _os.path.join(_SRC, "core")

for _p in (_TESTS, _UI, _SRC):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# =====================================================================
# (3a) ui.X  ->  X  alias
# =====================================================================


class _UiAliasLoader(importlib.abc.Loader):
    def __init__(self, flat_name):
        self._flat = flat_name

    def create_module(self, spec):
        return importlib.import_module(self._flat)

    def exec_module(self, module):
        pass


class _UiAliasFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if not fullname.startswith("ui.") or fullname.count(".") != 1:
            return None
        flat = fullname.split(".", 1)[1]
        if not _os.path.isfile(_os.path.join(_UI, flat + ".py")):
            return None
        return importlib.util.spec_from_loader(fullname, _UiAliasLoader(flat))


# =====================================================================
# (3b) flat core name  ->  core.X  alias
# =====================================================================
#
# The finder resolves the flat name that a legacy test wrote, to the
# canonical package path. `_CORE_MODULES` is discovered from the source
# tree at import time, so adding a new file to src/core/ is picked up
# automatically.
#
# "utils" is deliberately EXCLUDED: src/utils.py (top-level) shadows
# src/core/utils.py, and every test that imports `utils` expects the
# top-level helper (validators, size formatters, check_link_status,
# ...). Tests that need core.utils write `from core.utils import ...`
# explicitly.

_EXCLUDED_CORE_MODULES = {"utils"}
_CORE_MODULES = (
    frozenset(
        name[:-3]
        for name in _os.listdir(_CORE)
        if name.endswith(".py")
        and name != "__init__.py"
        and name[:-3] not in _EXCLUDED_CORE_MODULES
    )
    if _os.path.isdir(_CORE)
    else frozenset()
)


class _CoreFlatAliasLoader(importlib.abc.Loader):
    def __init__(self, flat_name):
        self._flat = flat_name

    def create_module(self, spec):
        return importlib.import_module(f"core.{self._flat}")

    def exec_module(self, module):
        pass


class _CoreFlatAliasFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if "." in fullname:
            return None
        if fullname not in _CORE_MODULES:
            return None
        return importlib.util.spec_from_loader(
            fullname, _CoreFlatAliasLoader(fullname),
        )


# Install both, once. The order does not matter for correctness
# (`ui.X` and a flat `X` are two different fullnames), but installing
# them at the front keeps both priorities predictable under the
# default PathFinder.
if not any(isinstance(f, _UiAliasFinder) for f in sys.meta_path):
    sys.meta_path.insert(0, _UiAliasFinder())
if not any(isinstance(f, _CoreFlatAliasFinder) for f in sys.meta_path):
    sys.meta_path.insert(0, _CoreFlatAliasFinder())