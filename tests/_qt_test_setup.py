"""Shared Qt test bootstrap: silence the cosmetic QFontDatabase warning.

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

The handler filters ONLY the two known font-warning lines and forwards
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