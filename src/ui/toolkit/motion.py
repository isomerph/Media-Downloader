"""Motion helpers: duration and easing tokens, plus a small value tween (split out of kit.py)."""

import os
import sys as _sys
import time
import weakref
from collections.abc import Callable

from PySide6.QtCore import (
    QEasingCurve,
    QObject,
    QVariantAnimation,
)

import core.base
from ui.toolkit.kit_input import (  # noqa: F401  (re-exported: other modules use these through kit)
    FlowLayout,
    NavItemDelegate,
    UrlDropTextEdit,
    _extract_urls_from_mime,
    _read_text_file_safely,
)

# Former module names. Call sites such as `icons.pixmap(...)` read the same as before the merge.


motion = _sys.modules[__name__]


# ============================================================================
# motion - Motion helpers: duration and easing tokens, plus a small value tween.
# ============================================================================

_CACHE_SECONDS = 2.0
_cached_reduced = False
_cached_at = -1e9


def reset_cache() -> None:
    """Forget the cached reduced-motion answer (used by tests)."""
    global _cached_at
    _cached_at = -1e9


def reduced() -> bool:
    """True when animation should be skipped. Cached for a couple of seconds so
    animations don't query the OS on every start."""
    global _cached_reduced, _cached_at
    override = os.environ.get("MD_REDUCED_MOTION")
    if override == "1":
        return True
    if override == "0":
        return False
    now = time.monotonic()
    if now - _cached_at > _CACHE_SECONDS:
        try:
            from ui.toolkit import kit as accessibility

            _cached_reduced = bool(accessibility.reduced_motion_enabled())
        except Exception:  # noqa: BLE001 - motion is cosmetic
            _cached_reduced = False
        _cached_at = now
    return _cached_reduced


def duration(token: str) -> int:
    """Milliseconds for a motion token ('fast', 'standard', 'emphasized', 'spring'); 0 when reduced."""
    return core.base.motion_ms(token, reduced())


def easing(token: str) -> QEasingCurve:
    name = core.base.MOTION_EASING.get(token, "InOutCubic")
    return QEasingCurve(getattr(QEasingCurve.Type, name))


class Tween(QObject):
    """Animates one float toward a target.

    Retargeting mid-flight starts from the current value, so hover in/out
    flicker never jumps. `on_value` is called after every change (usually the
    owning widget's update()).
    """

    def __init__(
        self,
        parent: QObject | None = None,
        value: float = 0.0,
        on_value: Callable[[], None] | None = None,
        token: str = "standard",  # noqa: S107 (an animation speed name)
    ):
        super().__init__(parent)
        self._value = float(value)
        self._target = float(value)
        self._token = token
        self._on_value = on_value
        self._anim = QVariantAnimation(self)
        # Connect through a closure holding a weak reference rather than the
        # bound method. PySide registers a bound QObject method as a named
        # slot on the receiver; if a tick arrives while the Tween is being
        # torn down (app closing, owner widget deleted) that lookup fails
        # with "Slot 'Tween::' not found".
        ref = weakref.ref(self)

        def _forward(value, _ref=ref):
            tween = _ref()
            if tween is not None:
                tween._tick(value)

        self._anim.valueChanged.connect(_forward)

    @property
    def value(self) -> float:
        return self._value

    @property
    def target(self) -> float:
        return self._target

    @property
    def running(self) -> bool:
        return self._anim.state() == QVariantAnimation.Running

    def _set(self, value: float) -> None:
        self._value = float(value)
        if self._on_value is not None:
            self._on_value()

    def _tick(self, value) -> None:
        self._set(value)

    def to(self, target: float, token: str | None = None) -> None:
        """Animate to `target` (instantly when motion is reduced)."""
        target = float(target)
        self._target = target
        use = token or self._token
        ms = duration(use)
        self._anim.stop()
        if ms <= 0 or abs(target - self._value) < 1e-6:
            self._set(target)
            return
        self._anim.setStartValue(self._value)
        self._anim.setEndValue(target)
        self._anim.setDuration(ms)
        self._anim.setEasingCurve(easing(use))
        self._anim.start()

    def jump(self, value: float) -> None:
        """Set the value with no animation."""
        self._anim.stop()
        self._target = float(value)
        self._set(value)
