"""Reduced-motion / high-contrast state for QML.

Detection stays in ``ui.accessibility`` (Windows, macOS, GNOME, the
MD_REDUCED_MOTION override). This bridge only exposes it and adds the user's
*application* preference, which never overwrites the operating-system setting.
"""

from typing import Callable, Optional

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

MOTION_MODES = ("auto", "on", "off")          # follow the OS / always reduce / never reduce


def _default_motion() -> bool:
    from ui.accessibility import reduced_motion_enabled
    return reduced_motion_enabled()


def _default_contrast() -> bool:
    from ui.accessibility import high_contrast_enabled
    return high_contrast_enabled()


class AccessibilityBridge(QObject):
    changed = Signal()

    def __init__(self, motion_mode: str = "auto", motion_probe: Optional[Callable[[], bool]] = None,
                 contrast_probe: Optional[Callable[[], bool]] = None, poll_ms: int = 0,
                 parent: Optional[QObject] = None):
        super().__init__(parent)
        self._motion_probe = motion_probe or _default_motion
        self._contrast_probe = contrast_probe or _default_contrast
        self._mode = motion_mode if motion_mode in MOTION_MODES else "auto"
        self._os_motion = bool(self._motion_probe())
        self._os_contrast = bool(self._contrast_probe())
        self._timer = None
        if poll_ms > 0:                       # the OS setting can change while the app runs
            self._timer = QTimer(self)
            self._timer.setInterval(poll_ms)
            self._timer.timeout.connect(self.refresh)
            self._timer.start()

    # -- read-only facts ---------------------------------------------------------------
    @Property(bool, notify=changed)
    def osReducedMotion(self) -> bool:  # noqa: N802
        return self._os_motion

    @Property(bool, notify=changed)
    def highContrast(self) -> bool:  # noqa: N802
        return self._os_contrast

    # -- user preference ---------------------------------------------------------------
    @Property(str, notify=changed)
    def motionMode(self) -> str:  # noqa: N802
        return self._mode

    @Slot(str)
    def setMotionMode(self, mode: str) -> None:  # noqa: N802
        if mode in MOTION_MODES and mode != self._mode:
            self._mode = mode
            self.changed.emit()

    # -- what QML should obey ------------------------------------------------------------
    @Property(bool, notify=changed)
    def reducedMotion(self) -> bool:  # noqa: N802
        if self._mode == "on":
            return True
        if self._mode == "off":
            return False
        return self._os_motion

    @Slot()
    def refresh(self) -> None:
        motion, contrast = bool(self._motion_probe()), bool(self._contrast_probe())
        if (motion, contrast) != (self._os_motion, self._os_contrast):
            self._os_motion, self._os_contrast = motion, contrast
            self.changed.emit()
