"""Patch a name wherever the main window's modules use it.

The window is split into main.py plus mixin modules (main_win_*, ...) and controllers (window/controllers). Each module imports the names it
uses, so a patch has to land on every module that holds the name. This does that."""

import glob
import os
import sys
from unittest.mock import MagicMock, patch

_UI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "ui")
_NAMES = (
    ["ui.main"]
    + sorted(
        "ui.window." + os.path.splitext(os.path.basename(p))[0]
        for p in glob.glob(os.path.join(_UI, "window", "main*.py"))
    )
    + sorted(
        "ui.window.controllers." + os.path.splitext(os.path.basename(p))[0]
        for p in glob.glob(os.path.join(_UI, "window", "controllers", "[a-z]*.py"))
    )
)


class main_patch:
    """Like patch("main.<name>", ...), applied to every main* module that has <name>.

    Works as a context manager and with start()/stop(), like unittest.mock.patch."""

    def __init__(self, name, *args, **kwargs):
        self._name, self._args, self._kwargs = name, args, kwargs
        self._patches = []
        # One shared replacement for every module, so assertions on it see all calls.
        self._new = args[0] if args else MagicMock(**kwargs)

    def start(self):
        for mod_name in _NAMES:
            mod = sys.modules.get(mod_name)
            if mod is not None and hasattr(mod, self._name):
                p = patch.object(mod, self._name, self._new)
                p.start()
                self._patches.append(p)
        if not self._patches:
            raise AttributeError(self._name)
        return self._new

    def stop(self):
        while self._patches:
            self._patches.pop().stop()

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()
        return False
