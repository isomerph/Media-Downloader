"""Python 3.15 lazy-import repair.

Python 3.15 (PEP 810) made some standard-library names lazy (``concurrent.futures.ThreadPoolExecutor``,
``contextlib``'s helpers, ...). Once Shiboken (PySide6) is loaded, a plain ``module.name`` lookup can hand back the
raw ``lazy_import`` placeholder instead of the real object, so ordinary code such as yt-dlp's
``concurrent.futures.ThreadPoolExecutor(...)`` fails with ``'lazy_import' object is not callable``. That only shows up
on code paths that touch such a name for the first time, e.g. fragmented (HLS/DASH) downloads.

``repair_lazy_imports()`` resolves every placeholder in every loaded module and stores the real object in its place.
It is a no-op on Python < 3.15 and cheap to repeat; call it once after PySide6 is imported and again before work that
imports new libraries (the download worker does).
"""
from __future__ import annotations

import sys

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
