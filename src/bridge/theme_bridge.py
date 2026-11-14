"""Colours, shape and effect level for QML, taken from the existing palettes.

``core.constants.THEMES`` stays the single source of colours and
``core.design_tokens`` the source of radii and spacing; QML never hard-codes
them. A *rendering profile* trades visual effects for speed on weaker GPUs.
"""

from typing import Optional

from PySide6.QtCore import Property, QObject, QVariantAnimation, Signal, Slot

from bridge import palette as palette_module

PROFILES = ("full", "balanced", "reduced")
THEME_NAMES = ("dark", "light")


def _palettes() -> dict:
    """The two theme names; colours themselves come from bridge.palette (derived from a seed)."""
    return {"dark": {}, "light": {}}


def _tokens():
    from core import design_tokens
    return design_tokens


class ThemeBridge(QObject):
    changed = Signal()
    shownChanged = Signal()
    userThemeChanged = Signal(str)   # the person flipped light/dark (header button); persisted by QmlApp

    def __init__(self, theme: str = "dark", profile: str = "balanced", parent: Optional[QObject] = None):
        super().__init__(parent)
        self._theme = theme if theme in _palettes() else "dark"
        self._profile = profile if profile in PROFILES else "balanced"
        self._seed = palette_module.DEFAULT_SEED
        self._content_seed = ""            # set while something with artwork is on screen
        self._wavy = False
        self._font_scale = 1.0
        self._density = "comfortable"
        self._rtl = False
        self._animate = True               # QmlApp turns this off while motion is reduced
        self._target = self.palette
        self._shown = dict(self._target)   # what QML reads; eases toward `palette`
        self._from = dict(self._shown)
        self._tween = QVariantAnimation(self)
        self._tween.setDuration(450)
        self._tween.setStartValue(0.0)
        self._tween.setEndValue(1.0)
        self._tween.valueChanged.connect(self._on_tween)
        self.changed.connect(self._retarget)

    # -- theme ------------------------------------------------------------------------------
    @Property(str, notify=changed)
    def themeName(self) -> str:  # noqa: N802
        return self._theme

    @Property(bool, notify=changed)
    def dark(self) -> bool:
        return self._theme == "dark"

    @Slot(str)
    def setTheme(self, name: str) -> None:  # noqa: N802
        if name in _palettes() and name != self._theme:
            self._theme = name
            self.changed.emit()

    @Slot()
    def toggleTheme(self) -> None:  # noqa: N802
        self.setTheme("light" if self._theme == "dark" else "dark")
        self.userThemeChanged.emit(self._theme)

    @Property("QVariantMap", notify=changed)
    def palette(self) -> dict:
        return palette_module.derive_roles(self._content_seed or self._seed, self._theme == "dark")

    # -- smooth recolouring ----------------------------------------------------------------------------
    @Property("QVariantMap", notify=shownChanged)
    def displayPalette(self) -> dict:  # noqa: N802
        return dict(self._shown)

    def set_animate_colors(self, on: bool) -> None:
        self._animate = bool(on)

    def _retarget(self) -> None:
        target = self.palette
        if target == getattr(self, "_target", None):
            return
        self._target = target
        self._tween.stop()
        if not self._animate:
            self._shown = dict(target)
            self.shownChanged.emit()
            return
        self._from = dict(self._shown)
        self._tween.start()

    def _on_tween(self, t) -> None:
        t = float(t)
        out = {}
        for key, goal in self._target.items():
            start = self._from.get(key, goal)
            try:
                a, b = palette_module.hex_to_rgb(start), palette_module.hex_to_rgb(goal)
                out[key] = palette_module.rgb_to_hex(tuple(a[i] + (b[i] - a[i]) * t for i in range(3)))
            except (ValueError, IndexError):
                out[key] = goal
        self._shown = out
        self.shownChanged.emit()

    # -- content-driven colour ("artwork recolours the interface") -------------------------------
    @Property(str, notify=changed)
    def seedColor(self) -> str:  # noqa: N802
        return self._content_seed or self._seed

    @Slot(str)
    def setContentSeed(self, color: str) -> None:  # noqa: N802
        """Recolour the interface from ``color`` (e.g. a thumbnail's accent)."""
        try:
            palette_module.hex_to_rgb(color)
        except (ValueError, IndexError):
            return
        if color.upper() != self._content_seed.upper():
            self._content_seed = color
            self.changed.emit()

    @Slot(str, result=bool)
    def setContentSeedFromImage(self, path: str) -> bool:  # noqa: N802
        color = palette_module.extract_accent(path)
        if not color:
            return False
        self.setContentSeed(color)
        return True

    @Slot()
    def clearContentSeed(self) -> None:  # noqa: N802
        if self._content_seed:
            self._content_seed = ""
            self.changed.emit()

    # -- optional wavy progress (off by default) --------------------------------------------------
    @Property(bool, notify=changed)
    def wavyProgress(self) -> bool:  # noqa: N802
        return self._wavy

    @Slot(bool)
    def setWavyProgress(self, on: bool) -> None:  # noqa: N802
        if bool(on) != self._wavy:
            self._wavy = bool(on)
            self.changed.emit()

    # -- appearance settings (text size, density, direction, accent) -------------------------------------
    @Property(float, notify=changed)
    def fontScale(self) -> float:  # noqa: N802
        return self._font_scale

    @Property(str, notify=changed)
    def density(self) -> str:
        return self._density

    @Property(float, notify=changed)
    def spaceFactor(self) -> float:  # noqa: N802
        return 0.8 if self._density == "compact" else 1.0

    @Property(bool, notify=changed)
    def rtl(self) -> bool:
        return self._rtl

    @Slot(str)
    def setSeed(self, color: str) -> None:  # noqa: N802
        """Base accent used when no artwork is driving the colours."""
        try:
            palette_module.hex_to_rgb(color)
        except (ValueError, IndexError):
            color = palette_module.DEFAULT_SEED
        if color.upper() != self._seed.upper():
            self._seed = color
            self.changed.emit()

    def apply_settings(self, settings: dict, system_dark=None, system_accent=None, wallpaper_accent=None) -> None:
        """Mirror the saved appearance settings (same keys as the classic window)."""
        if settings.get("theme_mode") == "system" and system_dark is not None:
            dark = bool(system_dark)
        else:
            dark = bool(settings.get("dark_mode", True))
        changed = False
        theme = "dark" if dark else "light"
        if theme != self._theme and theme in _palettes():
            self._theme = theme
            changed = True
        source = settings.get("accent_source", "default")
        seed = {"color": settings.get("accent_color"), "system": system_accent, "wallpaper": wallpaper_accent}.get(source) \
            or palette_module.DEFAULT_SEED
        try:
            palette_module.hex_to_rgb(seed)
        except (ValueError, IndexError):
            seed = palette_module.DEFAULT_SEED
        if seed.upper() != self._seed.upper():
            self._seed = seed
            changed = True
        try:
            scale = int(settings.get("ui_font_scale", 100)) / 100.0
        except (TypeError, ValueError):
            scale = 1.0
        if abs(scale - self._font_scale) > 1e-6:
            self._font_scale = scale
            changed = True
        density = settings.get("ui_density", "comfortable")
        if density in ("comfortable", "compact") and density != self._density:
            self._density = density
            changed = True
        direction = settings.get("ui_layout_direction", "auto")
        rtl = direction == "rtl"
        if direction == "auto":
            from PySide6.QtCore import QLocale
            rtl = QLocale().textDirection().name == "RightToLeft"
        if rtl != self._rtl:
            self._rtl = rtl
            changed = True
        if changed:
            self.changed.emit()

    # -- shape / spacing ----------------------------------------------------------------------
    @Property("QVariantMap", constant=True)
    def radius(self) -> dict:
        return dict(_tokens().RADIUS)

    @Property("QVariantMap", constant=True)
    def spacing(self) -> dict:
        return dict(_tokens().SPACE)

    # -- rendering profile ------------------------------------------------------------------------
    @Property(str, notify=changed)
    def profile(self) -> str:
        return self._profile

    @Slot(str)
    def setProfile(self, name: str) -> None:  # noqa: N802
        if name in PROFILES and name != self._profile:
            self._profile = name
            self.changed.emit()

    @Property(bool, notify=changed)
    def blurEnabled(self) -> bool:  # noqa: N802
        return self._profile == "full"

    @Property(bool, notify=changed)
    def shadowsEnabled(self) -> bool:  # noqa: N802
        return self._profile in ("full", "balanced")

    @Property(bool, notify=changed)
    def glowEnabled(self) -> bool:  # noqa: N802
        return self._profile != "reduced"
